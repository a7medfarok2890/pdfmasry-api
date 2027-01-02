import { chromium } from 'playwright';
import fs from 'node:fs';
const [,, base, tag] = process.argv;
const F = process.env.CTS_FILES || 'files/';
const SHOTS = process.env.CTS_SHOTS || 'out/cts/'; fs.mkdirSync(SHOTS, { recursive: true });
const cases = [
  { id: 'I1', file: 'photo.jpg', kb: 20 },
    { id: 'I3', file: 'screenshot.png', kb: 100 },
  { id: 'I4', file: 'photo.jpg', kb: 400 },
];
const ev = (n) => (window.__toolEvents || []).slice(n).map((e) => `${e.name}${e.params.engine ? ':' + e.params.engine : ''}${e.params.error_type ? ':' + e.params.error_type : ''}`);
const browser = await chromium.launch();
for (const c of cases) {
  const page = await browser.newPage({ viewport: { width: 390, height: 844 }, bypassCSP: true });
  await page.goto(`${base}/tools/compress-image-to-kb/`);
  await page.evaluate((kb) => {
    const r = document.querySelector('input[name="ci-target"][value="custom"]'); r.checked = true; r.dispatchEvent(new Event('change', { bubbles: true }));
    const i = document.getElementById('ci-target-custom'); i.value = String(kb); i.dispatchEvent(new Event('input', { bubbles: true }));
  }, c.kb);
  await page.setInputFiles('#ci-file', F + c.file);
  await page.waitForTimeout(5000);
  const estimate = await page.evaluate(() => { const e = document.getElementById('ci-estimate'); return e && !e.classList.contains('hidden') ? e.textContent : ''; });
  const n0 = await page.evaluate(() => (window.__toolEvents || []).length);
  await page.click('#ci-go');
  await page.waitForSelector('#ci-list li', { timeout: 300000 });
  await page.waitForTimeout(500);
  const row = { case: c.id, file: c.file, kb: c.kb, estimate };
  Object.assign(row, await page.evaluate((n0) => ({
    item: document.querySelector('#ci-list li')?.innerText.replace(/\s+/g, ' ').slice(0, 300),
    more: [...document.querySelectorAll('.ci-more')].map((b) => b.dataset.more),
    events: (window.__toolEvents || []).slice(n0).map((e) => `${e.name}${e.params.engine ? ':' + e.params.engine : ''}${e.params.error_type ? ':' + e.params.error_type : ''}`),
  }), n0));
  await page.screenshot({ path: `${SHOTS}${tag}-${c.id}.png`, fullPage: true });
  if (tag === 'after') {
    for (const m of ['gray', 'screen', 'jpeg']) {
      if (!(await page.locator(`.ci-more[data-more="${m}"]`).count())) continue;
      const n1 = await page.evaluate(() => (window.__toolEvents || []).length);
      await page.click(`.ci-more[data-more="${m}"]`);
      await page.waitForFunction(() => !document.querySelector('#ci-list .fa-spinner'), null, { timeout: 300000 });
      await page.waitForTimeout(300);
      row[m] = await page.evaluate((n1) => ({ item: document.querySelector('#ci-list li')?.innerText.replace(/\s+/g, ' ').slice(0, 220), events: (window.__toolEvents || []).slice(n1).map((e) => `${e.name}${e.params.engine ? ':' + e.params.engine : ''}${e.params.error_type ? ':' + e.params.error_type : ''}`) }), n1);
      await page.screenshot({ path: `${SHOTS}${tag}-${c.id}-${m}.png`, fullPage: true });
    }
    const n2 = await page.evaluate(() => (window.__toolEvents || []).length);
    await page.click('#ci-list .ci-dl');
    await page.waitForTimeout(300);
    row.onDownload = await page.evaluate((n2) => (window.__toolEvents || []).slice(n2).map((e) => `${e.name}${e.params.engine ? ':' + e.params.engine : ''}${e.params.error_type ? ':' + e.params.error_type : ''}`), n2);
  }
  console.log('INFO | ' + JSON.stringify(row));
  await page.close();
}
await browser.close();
