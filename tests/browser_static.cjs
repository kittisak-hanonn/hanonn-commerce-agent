// Optional real-browser smoke test. Install Playwright and Chrome, then use
// node tests/browser_static.cjs <directory | Pages URL> [new-screenshot-directory].
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const { chromium } = require('playwright');

const sitePages = [
  'index.html', 'decision-demo/index.html', 'decision-demo/output/customer.html',
  'decision-demo/output/review.html', 'dashboard/index.html', 'm1-trace.html',
  'composer-m1.html', 'parcel-trace.html', 'examples/customer/M1-v2.html',
  'examples/customer/Q7-v2.html', 'pilot/demo/index.html', 'pilot/demo/review.html',
  'pilot/demo/deposit.html', 'pilot/demo/registration.html', 'pilot/demo/warranty.html'
];

async function checkLayouts(page, root) {
  for (const width of [320, 390, 1280]) {
    await page.setViewportSize({width, height: 850});
    for (const file of sitePages) {
      await page.goto(new URL(file, root).href);
      assert.ok(await page.title(), file);
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
        file + ' overflows a ' + width + 'px viewport');
    }
  }
}

async function check(page, root, width, screenshots) {
  await page.setViewportSize({width, height: 900});
  await page.goto(root);
  assert.match(await page.title(), /HaNonn Commerce Agent/);
  await page.getByRole('link', {name: 'เปิดตัวอย่าง Decision Need'}).click();
  await page.getByRole('link', {name: 'เปิดคำตอบสำหรับลูกค้า'}).click();
  assert.match(await page.locator('body').innerText(), /ร้านจำลอง|ข้อมูลสมมติ/);
  assert.match(await page.locator('#need-1').innerText(), /180/);
  assert.match(await page.locator('#need-2').innerText(), /ยัง/);
  const next = page.locator('#need-1 a[href^="#source-"]').first();
  const source = await next.getAttribute('href');
  await next.click();
  assert.equal(new URL(page.url()).hash, source);
  assert.match(await page.locator(source + ' mark').innerText(), /180/);
  await page.locator(source + ' a[href="#need-1"]').click();
  assert.equal(new URL(page.url()).hash, '#need-1');
  await page.goto(new URL('decision-demo/index.html',root).href);
  await page.getByRole('link', {name: /สำหรับทีม/}).click();
  const need = page.locator('#need-2');
  assert.match(await need.innerText(), /พิสูจน์ได้ย้อนหลัง/);
  assert.match(await need.innerText(), /ยังไม่ได้รับในเวลานี้/);
  const approval = need.getByRole('link', {name: 'DECISION',exact: true}).first();
  const approvalRef = await approval.getAttribute('href');
  await approval.click();
  assert.match(await page.locator(approvalRef).innerText(), /145/);
  await page.locator(approvalRef+' a[href="#need-2"]').click();
  assert.equal(new URL(page.url()).hash, '#need-2');
  for (const id of ['Q7','M1']) {
    await page.goto(new URL('examples/customer/'+id+'-v2.html',root).href);
    assert.match(await page.locator('main').innerText(), /เอกสารตัวอย่างจากร้านจำลอง/);
    const origin = page.locator('main a[href^="#"]').first();
    const destination = await origin.getAttribute('href');
    await origin.click();
    assert.equal(new URL(page.url()).hash, destination);
  }
  await page.goto(root);
  await page.getByRole('link', {name:'เปิด Dashboard',exact:true}).click();
  for (const [n,scenario,state] of [[6,'WARRANTY-CONFLICT','แก้ก่อนเปิดใช้'],[5,'WARRANTY-MISSING','เสนอเปิดใช้'],[4,'WARRANTY-EXACT','เสนอเปิดใช้']]) {
    const row=page.locator('tr[data-case-row="case-'+n+'"]');
    assert.ok((await row.innerText()).includes(scenario));
    const target='#case-'+n+'-decisions';
    await row.locator('a[href="'+target+'"]').click();
    assert.equal(new URL(page.url()).hash,target);
    assert.ok((await page.locator(target).innerText()).includes(state));
  }
  await page.goto(root);
  await page.getByRole('link', {name: /ตามคำตอบ M1 ถึงเอกสาร ข/}).click();
  assert.equal(new URL(page.url()).hash, '#w2');
  const attribution='#core-W2-1-C-attribution', judgment='#core-W2-1-C-judgment-3', documentB='#core-W2-1-C-document-3-1';
  await page.locator('a[href="'+attribution+'"]').first().click();
  await page.locator(attribution).click();
  await page.locator(judgment+' a[href="'+documentB+'"]').click();
  assert.match(await page.locator(documentB).innerText(),/M1 รุ่นมาตรฐานรับประกันสองปีนับจากวันที่ซื้อ/);
  await page.goBack();
  assert.equal(new URL(page.url()).hash, judgment);
  assert.ok(await page.locator(judgment).isVisible());
  await page.goForward();
  assert.equal(new URL(page.url()).hash, documentB);
  assert.ok(await page.locator(documentB).isVisible());
  await page.locator(documentB+' a[href="'+judgment+'"]').click();
  await page.locator(judgment+' a[href="'+attribution+'"]').click();
  assert.equal(new URL(page.url()).hash,attribution);
  await page.goto(root);
  const fits = await page.evaluate(()=>document.documentElement.scrollWidth <= window.innerWidth);
  assert.ok(fits, 'Landing page overflows viewport');
  if (screenshots) await page.screenshot({path:path.join(screenshots,'home-'+width+'.png'),fullPage:true});
  return {width, routes:['landing','customer-need-source-back','staff-late-approval-source-back','Q7','M1','P02','P08','P06','W2-document-B-back']};
}

async function main() {
  const input = process.argv[2] || '.';
  const root = /^https?:\/\//.test(input) ? new URL(input.endsWith('/') || input.endsWith('.html') ? input : input+'/').href
    : pathToFileURL(path.resolve(input,'index.html')).href;
  const screenshots = process.argv[3];
  if (screenshots) await fs.mkdir(screenshots,{recursive:true});
  const browser = await chromium.launch({channel:'chrome', headless:true});
  try {
    const context = await browser.newContext({offline:root.startsWith('file:'), reducedMotion:'reduce'});
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror',err=>errors.push(String(err)));
    const visits = [];
    for (const width of [390,1280]) visits.push(await check(page, root, width, screenshots));
    await checkLayouts(page, root);
    assert.deepEqual(errors, []);
    console.log(JSON.stringify({chrome:browser.version(),visits,layoutChecks:sitePages.length*3,errors}));
  } finally {
    await browser.close();
  }
}
main().catch(error=>{console.error(error);process.exitCode=1});
