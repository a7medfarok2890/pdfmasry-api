import { chromium } from 'playwright';
import fs from 'node:fs';
const [,, base, tag] = process.argv;
const F = process.env.CTS_FILES || 'files/';
const SHOTS = process.env.CTS_SHOTS || 'out/cts/'; fs.mkdirSync(SHOTS, { recursive: true });
const cases = [
  { id: 'A', file: 'scan-30p.pdf', target: 100_000 },
  { id: 'B', file: 'scan-30p.pdf', target: 500_000 },
  { id: 'C', file: 'scan-3p.pdf', target: 100_000 },
  { id: 'D', file: 'text-12p.pdf', target: 20_000 },
  { id: 'E', file: 'scan-3p.pdf', target: 500_000 },
  { id: 'F', file: 'text-40p.pdf', target: 20_000 },
];
const browser = await chromium.launch();
const out = [];
for (const c of cases) {
  const page = await browser.newPage({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 1, bypassCSP: true });
  await page.goto(`${base}/tools/compress-pdf-to-size/?debug_events=1`);
  await page.setInputFiles('#file-input', F + c.file);
  await page.evaluate((kb) => {
    const r = document.querySelector('input[name="compress-target"][value="custom"]'); r.checked = true; r.dispatchEvent(new Event('change', { bubbles: true }));
    const i = document.getElementById('compress-target-custom'); i.value = String(kb); i.dispatchEvent(new Event('input', { bubbles: true }));
    const u = document.getElementById('compress-target-unit'); u.value = 'KB'; u.dispatchEvent(new Event('change', { bubbles: true }));
  }, c.target / 1000);
  await page.waitForTimeout(4500);
  const estimate = await page.evaluate(() => { const e = document.getElementById('compress-estimate'); return e && !e.classList.contains('hidden') ? e.textContent : ''; });
  const t0 = Date.now();
  await page.click('#start-process-btn');
  await page.waitForSelector('#result-zone:not(.hidden), #tool-error:not(.hidden)', { timeout: 600_000 });
  const r = await page.evaluate(() => ({
    cts: window.__compressToSize,
    head: document.querySelector('#success-box h3 span')?.textContent?.trim(),
    info: document.getElementById('info-box')?.innerText.replace(/\s+/g, ' ').slice(0, 400),
    buttons: [...document.querySelectorAll('[data-cts]')].map((b) => b.textContent.trim()),
    events: (window.__toolEvents || []).map((e) => `${e.name}${e.params.error_type ? ':' + e.params.error_type : ''}${e.params.engine ? ':' + e.params.engine : ''}`),
    dl: document.getElementById('download-btn')?.getAttribute('href') ? 'yes' : 'no',
  }));
  await page.screenshot({ path: `${SHOTS}${tag}-${c.id}.png`, fullPage: false });
  const row = { case: c.id, file: c.file, target: c.target, estimate, ms: Date.now() - t0, status: r.cts?.status, size: r.cts?.size, head: r.head, buttons: r.buttons, eventsAfterResult: r.events.filter((e) => !e.startsWith('tool_upload')), dl: r.dl };
  if (tag === 'after' && r.cts?.status === 'unreachable') {
    // download = partial success
    const before = r.events.length;
    await page.evaluate(() => document.getElementById('download-btn').addEventListener('click', (e) => e.preventDefault(), { once: true }));
    await page.click('#download-btn');
    row.onDownload = await page.evaluate((n) => (window.__toolEvents || []).slice(n).map((e) => `${e.name}${e.params.engine ? ':' + e.params.engine : ''}${e.params.error_type ? ':' + e.params.error_type : ''}`), before);
    if (r.buttons.some((b) => b.includes('جودة أقل'))) {
      await page.click('[data-cts="screen"]');
      await page.waitForSelector('#result-zone:not(.hidden)', { timeout: 600_000 });
      await page.waitForFunction(() => window.__compressToSize?.screen === true, null, { timeout: 600_000 });
      row.screen = await page.evaluate(() => ({ status: window.__compressToSize.status, size: window.__compressToSize.size, settings: window.__compressToSize.settings, head: document.querySelector('#success-box h3 span')?.textContent?.trim() }));
      await page.screenshot({ path: `${SHOTS}${tag}-${c.id}-screen.png` });
    }
    if ((await page.locator('[data-cts="parts"]').count()) > 0) {
      const n0 = await page.evaluate(() => (window.__toolEvents || []).length);
      await page.click('[data-cts="parts"]');
      await page.waitForSelector('.cts-part', { timeout: 600_000 });
      row.parts = await page.evaluate(() => [...document.querySelectorAll('#info-box li')].map((li) => li.innerText.replace(/\s+/g, ' ').replace('تحميل', '').trim()));
      row.partsHead = await page.evaluate(() => document.querySelector('#info-box h3')?.textContent?.trim());
      row.partsEvents = await page.evaluate((n) => (window.__toolEvents || []).slice(n).map((e) => `${e.name}${e.params.engine ? ':' + e.params.engine : ''}${e.params.error_type ? ':' + e.params.error_type : ''}`), n0);
      await page.screenshot({ path: `${SHOTS}${tag}-${c.id}-parts.png`, fullPage: true });
    }
  }
  out.push(row);
  console.log('INFO | ' + JSON.stringify(row));
  await page.close();
}
await browser.close();
fs.writeFileSync(SHOTS + `pdf-${tag}.json`, JSON.stringify(out, null, 1));
