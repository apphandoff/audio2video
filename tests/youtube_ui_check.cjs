// Live interaction check against the local API; no mocked responses.
const assert = require('node:assert/strict');
const { chromium } = require('C:/Users/hp/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');

(async () => {
  const browser = await chromium.launch({ headless: true, timeout: 10000 });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 1100 } });
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto('http://127.0.0.1:5189/youtube');
    await page.getByRole('button', { name: 'Edit', exact: true }).waitFor({ timeout: 15000 });
    await page.getByRole('button', { name: 'Edit', exact: true }).click();
    assert.equal(await page.getByLabel('Channel slug').inputValue(), 'homo-apparently');
    assert.equal(await page.getByLabel('Genre module').inputValue(), 'stick-figure');
    assert.equal(await page.getByLabel('Video language').inputValue(), 'english');
    assert.equal(await page.getByLabel('Reasoning effort').inputValue(), 'medium');
    await page.getByRole('button', { name: 'Save channel', exact: true }).click();
    await page.getByText('Saved homo-apparently. Put dated MP3 files directly in its folder.').waitFor();
    await page.getByLabel('Audio date').fill('2026-10-07');
    await page.getByRole('button', { name: 'Run matching audio', exact: true }).click();
    await page.getByText('0 new jobs queued · 1 already recorded · 2026-10-07').waitFor();
    assert.deepEqual(errors, []);
    await page.screenshot({ path: '.audio2video/launcher/youtube-desktop.png', fullPage: true });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForFunction(() => {
      const sidebar = document.querySelector('[data-slot="sidebar"]');
      return !sidebar || sidebar.getBoundingClientRect().right <= 0;
    });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), true);
    await page.screenshot({ path: '.audio2video/launcher/youtube-mobile.png', fullPage: true });
    console.log('PASS: real channel settings save, idempotent date-run action, no page errors, desktop and mobile screenshots.');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
