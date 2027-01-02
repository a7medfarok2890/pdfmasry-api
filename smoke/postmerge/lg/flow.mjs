import { chromium, devices } from 'playwright';
const [,, base, tag] = process.argv;
const F = process.env.LG_FILES;
const SH = process.env.LG_SHOTS;
import fs from 'node:fs'; fs.mkdirSync(SH, { recursive: true });
const b = await chromium.launch();
const ctx = await b.newContext({ ...devices['Pixel 7'], bypassCSP: true, acceptDownloads: true });
const page = await ctx.newPage();
const errText = () => page.evaluate(() => { const e = document.getElementById('tool-error'); return e && !e.classList.contains('hidden') ? document.getElementById('tool-error-message')?.innerText.replace(/\n/g, ' ⏎ ') : ''; });
const ev = () => page.evaluate(() => (window.__toolEvents || []).map((e) => `${e.name}${e.params.error_type ? ':' + e.params.error_type : ''}${e.params.file_size_bucket ? '(' + e.params.file_size_bucket + ')' : ''}`).join(','));
await page.goto(`${base}/tools/compress/`);
console.log('INFO |', tag, '| compress page limit line:', await page.evaluate(() => document.getElementById('upload-limit')?.textContent || '(none)'));
// 180 MB: too big even for split
await page.setInputFiles('#file-input', F + 'scan-180mb.pdf');
await page.waitForTimeout(1500);
console.log('INFO |', tag, '| 180 MB on compress:', (await errText()).slice(0, 230), '|', await ev());
await page.screenshot({ path: `${SH}${tag}-180.png` });
// 120 MB: split first, with the same file
await page.goto(`${base}/tools/compress/`);
await page.setInputFiles('#file-input', F + 'scan-120mb.pdf');
await page.waitForTimeout(1500);
console.log('INFO |', tag, '| 120 MB on compress:', (await errText()).slice(0, 230), '|', await ev());
await page.screenshot({ path: `${SH}${tag}-120.png` });
const link = page.locator('#tool-error a').first();
if (!(await link.count())) { console.log('INFO |', tag, '| no button'); await b.close(); process.exit(0); }
console.log('INFO |', tag, '| button:', await link.textContent(), '→', await link.getAttribute('href'));
await Promise.all([page.waitForURL(/\/tools\/split\//), link.click()]);
await page.waitForTimeout(2500);
const onSplit = await page.evaluate(() => ({ url: location.pathname + location.search, picked: document.getElementById('file-name-label')?.textContent || document.querySelector('#preview-before-zone:not(.hidden)') ? 'file shown' : 'no file', bySize: document.getElementById('split-by-size')?.checked, mb: document.getElementById('split-size-mb')?.value }));
console.log('INFO |', tag, '| on split:', JSON.stringify(onSplit), '|', await ev());
const t0 = Date.now();
await page.click('#start-process-btn');
await page.waitForSelector('#result-zone:not(.hidden), #tool-error:not(.hidden)', { timeout: 300000 });
const res = await page.evaluate(() => ({ head: document.querySelector('#success-box h3 span')?.textContent, dl: document.getElementById('download-btn')?.getAttribute('download'), parts: [...document.querySelectorAll('#split-parts li')].map((li) => li.innerText.replace(/\n/g, ' ')) }));
console.log('INFO |', tag, '| split result in', ((Date.now() - t0) / 1000).toFixed(1), 's:', JSON.stringify(res), await errText());
await page.screenshot({ path: `${SH}${tag}-parts.png`, fullPage: false });
await page.locator('#split-parts li').first().scrollIntoViewIfNeeded();
await page.screenshot({ path: `${SH}${tag}-parts-list.png` });
const go = page.locator('#split-parts li a', { hasText: /اضغطه/ }).first();
if (await go.count()) {
  await Promise.all([page.waitForURL(/\/tools\/compress\//), go.click()]);
  await page.waitForTimeout(2500);
  console.log('INFO |', tag, '| back on compress with part:', await page.evaluate(() => document.querySelector('#preview-before-zone:not(.hidden)') ? 'file shown' : 'no file'), '|', await ev());
  const t1 = Date.now();
  await page.click('#start-process-btn');
  await page.waitForSelector('#result-zone:not(.hidden), #tool-error:not(.hidden)', { timeout: 300000 });
  console.log('INFO |', tag, '| compress part in', ((Date.now() - t1) / 1000).toFixed(1), 's:', await page.evaluate(() => document.querySelector('#success-box:not(.hidden) h3')?.textContent?.trim() || document.querySelector('#result-zone')?.innerText.slice(0, 120)), await errText(), '|', await ev());
}
await b.close();
