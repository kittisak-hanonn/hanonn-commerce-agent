// Run with Playwright and Chrome: node tests/browser_dashboard.cjs <project directory or Pages URL>
const assert = require('node:assert/strict');
const path = require('node:path');
const {pathToFileURL} = require('node:url');
const {chromium} = require('playwright');

async function run() {
  const base = process.argv[2] || '.';
  const home = /^https?:/.test(base)
    ? new URL('index.html', base.replace(/\/?$/, '/')).href
    : pathToFileURL(path.resolve(base, 'index.html')).href;
  const dashboard = new URL('dashboard/index.html', home).href;
  const browser = await chromium.launch({channel: 'chrome', headless: true});
  try {
    const context = await browser.newContext({offline: home.startsWith('file:'), reducedMotion: 'reduce'});
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    page.on('console', message => { if (message.type() === 'error') errors.push(message.text()); });
    await page.setViewportSize({width: 1280, height: 900});
    await page.goto(home);
    await page.goto(dashboard);
    const picks = page.locator('[data-wb-case]:visible');
    assert.equal(await picks.count(), 13);
    await page.selectOption('[name=caseId]', 'case-1');
    await page.selectOption('[name=domain]', 'warranty');
    assert.equal(await page.locator('#filter-status').innerText(), 'แสดง 0 เคส · นับ 0 รัน');
    assert.equal(await picks.count(), 0);
    assert.ok(await page.locator('#wb-empty').isVisible());
    assert.ok(await page.locator('#wb-next').isDisabled());
    assert.ok(await page.locator('#wb-prev').isDisabled());
    await page.getByRole('button', {name: 'ล้างตัวกรอง'}).click();
    await page.waitForFunction(() => document.querySelectorAll('[data-wb-case]:not([hidden])').length === 13);
    const tableLink = page.locator('[data-case-row="case-6"] a[href="#case-6"]').first();
    await tableLink.click();
    await page.waitForURL(dashboard + '#case-6');
    await page.goBack();
    await page.waitForURL(dashboard);
    await page.goForward();
    await page.waitForURL(dashboard + '#case-6');
    assert.ok(await page.locator('#case-6').isVisible());

    const overviewTab = page.locator('[data-overview-tab="table"]');
    await overviewTab.focus();
    await page.keyboard.press('ArrowRight');
    assert.equal(await page.locator(':focus').getAttribute('data-overview-tab'), 'triage');
    assert.ok(await page.locator('[data-overview-pane="triage"]').isVisible());
    const retro = '#case-6-run-2-item-1-retrospective';
    await page.goto(dashboard + retro);
    await page.locator(retro).waitFor({state: 'visible'});
    const stageLink = page.locator(retro + ' a[href$="-evidence-1"]').first();
    const evidence = await stageLink.getAttribute('href');
    await stageLink.click();
    await page.waitForURL(dashboard + evidence);
    await page.goBack();
    await page.waitForURL(dashboard + retro);
    assert.ok(await page.locator(retro).isVisible());
    await page.goForward();
    await page.waitForURL(dashboard + evidence);
    assert.ok(await page.locator(evidence).isVisible());

    for (const width of [320, 390]) {
      await page.setViewportSize({width, height: 844});
      await page.goto(dashboard);
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      const opener = page.locator('#dock-cases');
      await opener.focus();
      await page.keyboard.press('Enter');
      const dialog = page.getByRole('dialog');
      assert.equal(await page.locator(':focus').getAttribute('data-wb-case'), 'case-1');
      await page.keyboard.press('Tab');
      assert.ok(await dialog.locator(':focus').count());
      await dialog.locator('button:visible').last().focus();
      await page.keyboard.press('Tab');
      assert.equal(await page.locator(':focus').getAttribute('id'), 'drawer-close');
      await page.keyboard.press('Escape');
      assert.equal(await page.locator(':focus').getAttribute('id'), 'dock-cases');
      assert.equal(await dialog.count(), 0);
    }
    assert.deepEqual(errors, []);
    console.log('Dashboard passed in Chrome ' + browser.version() + ' at widths 320, 390 and 1280');
  } finally {
    await browser.close();
  }
}
run().catch(error => {console.error(error); process.exitCode = 1;});
