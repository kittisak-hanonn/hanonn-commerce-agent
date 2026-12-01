// Run with node tests/browser_traces.cjs <project directory or Pages URL>.
const assert = require('node:assert/strict');
const path = require('node:path');
const {pathToFileURL} = require('node:url');
const {chromium} = require('playwright');

async function at(page, fragment) {
  await page.waitForFunction(id => location.hash === '#' + id &&
    document.getElementById(id)?.getClientRects().length > 0, fragment);
}

async function check(page, root, width) {
  await page.setViewportSize({width, height:860});
  const attribution = 'core-W2-1-C-attribution';
  const judgment = 'core-W2-1-C-judgment-3';
  const documentB = 'core-W2-1-C-document-3-1';
  await page.goto(new URL('m1-trace.html#' + attribution, root).href);
  await at(page, attribution);
  await page.locator('#' + attribution).click();
  await at(page, judgment);
  await page.locator('#' + judgment + ' a[href="#' + documentB + '"]').click();
  await at(page, documentB);
  assert.match(await page.locator('#' + documentB).innerText(), /M1 รุ่นมาตรฐานรับประกันสองปีนับจากวันที่ซื้อ/);
  await page.goBack(); await at(page, judgment);
  await page.goBack(); await at(page, attribution);
  await page.goForward(); await at(page, judgment);
  await page.goForward(); await at(page, documentB);
  await page.locator('#' + documentB + ' a[href="#' + judgment + '"]').click();
  await page.locator('#' + judgment + ' a[href="#' + attribution + '"]').click();
  await at(page, attribution);
  if (width < 921) {
    const launcher = page.locator('#dock-runs');
    await launcher.focus(); await page.keyboard.press('Enter');
    assert.equal(await launcher.getAttribute('aria-expanded'), 'true');
    await page.waitForFunction(() => document.getElementById('wb-sidebar').contains(document.activeElement));
    await page.keyboard.press('Tab');
    assert.equal(await page.locator('#wb-sidebar').evaluate(el => el.contains(document.activeElement)), true);
    await page.keyboard.press('Escape');
    assert.equal(await launcher.evaluate(el => el === document.activeElement), true);
    await launcher.click();
  }
  await page.getByRole('button', {name:'ดูทั้งหมด', exact:true}).click();
  await at(page, 'all');
  await page.waitForFunction(() => document.querySelectorAll('.m1-group article:not(.wb-hidden)').length === 9);
  await page.reload();
  assert.equal(await page.locator('.m1-group article:visible').count(), 9);
  await page.goBack(); await at(page, attribution);
  await page.waitForFunction(() => document.querySelectorAll('.m1-group article:not(.wb-hidden)').length === 1);

  await page.goto(new URL('composer-m1.html#w1',root).href);
  await page.locator('.tab-buttons a[href="#w2"]').click();
  await at(page,'w2');
  await page.locator('#w2-claim a[href="#w2-b"]').click();
  await at(page,'w2-b');
  await page.goBack(); await at(page,'w2');
  await page.goBack(); await at(page,'w1');
  await page.goForward(); await at(page,'w2');

  await page.goto(new URL('parcel-trace.html#late',root).href);
  await page.locator('#late .parcel-left blockquote a[href="#late-carrier-final"]').click();
  await at(page,'late-carrier-final');
  const evidence = page.locator('#late-carrier-final .chip-row a').last();
  const event = (await evidence.getAttribute('href')).slice(1);
  await evidence.click(); await at(page,event);
  await page.goBack(); await at(page,'late-carrier-final');
  await page.goForward(); await at(page,event);
  await page.reload(); await at(page,event);
  assert.equal(await page.locator('main > article:visible').count(), 1);
  await page.locator('.tab-buttons a[href="#all"]').click();
  await at(page,'all');
  await page.waitForFunction(() => document.querySelectorAll('main > article:not(.wb-hidden)').length === 4);
  await page.goBack(); await at(page,event);
}

async function main() {
  const arg=process.argv[2] || '.';
  const root = /^https?:/.test(arg) ? new URL(arg.endsWith('/') ? arg : arg + '/') : pathToFileURL(path.resolve(arg,'index.html'));
  const browser = await chromium.launch({channel:'chrome', headless:true});
  try {
    const errors = [];
    const context = await browser.newContext({offline:root.protocol === 'file:'});
    const page = await context.newPage();
    page.setDefaultTimeout(6000);
    page.on('pageerror',e => errors.push(String(e)));
    for (const width of [320,390,1280]) await check(page,root,width);
    assert.deepEqual(errors,[]);
    console.log('Trace navigation passed at 320, 390 and 1280 px in Chrome ' + browser.version());
  } finally {
    await browser.close();
  }
}
main().catch(e => { console.error(e); process.exitCode=1; });
