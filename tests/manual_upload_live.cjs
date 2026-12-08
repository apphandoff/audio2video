// Explicit live check: uploads FOZE8868's 10-second source once, no mocks.
const assert = require('node:assert/strict');
const { chromium } = require('C:/Users/hp/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');

(async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto('http://localhost:5189/individual');
    await page.getByLabel('Select a genre').click();
    await page.getByRole('option', { name: 'stick-figure', exact: true }).click();
    await page.getByText('English', { exact: true }).click();
    await page.getByLabel('Source audio', { exact: true }).setInputFiles('C:/Users/hp/Documents/audio2video/output/FOZE8868/input.mp3');
    await page.getByRole('button', { name: 'Check providers', exact: true }).waitFor({ timeout: 30000 });
    const submit = page.getByRole('button', { name: 'Start individual run', exact: true });
    await submit.waitFor();
    const submitted = page.waitForResponse(response =>
      response.url().endsWith('/api/sessions') && response.request().method() === 'POST', { timeout: 60000 });
    await submit.click();
    const response = await submitted;
    assert.equal(response.status(), 202);
    const session = await response.json();
    await page.waitForURL(`**/individual/${session.session_id}`, { timeout: 5000 });
    await page.getByText(`Session ${session.session_id}`, { exact: true }).waitFor({ timeout: 15000 });
    await page.reload();
    await page.getByText(`Session ${session.session_id}`, { exact: true }).waitFor({ timeout: 15000 });
    assert.deepEqual(errors, []);
    await page.screenshot({ path: '.audio2video/launcher/manual-upload-live.png', fullPage: true });
    console.log(JSON.stringify({ session_id: session.session_id, url: page.url(), status: response.status(),
      verified: 'Real upload redirected to individual detail; browser refresh retained detail; no page errors.' }));
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
