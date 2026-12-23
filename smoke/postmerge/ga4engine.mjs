// PDF to Excel in a normal browser (CORS checks on) on BASE: the engine the
// API reports reaches the GA4 tool_success event.  node ga4engine.mjs
import { chromium } from 'playwright';
import { readFileSync } from 'node:fs';
const base = process.env.BASE;
const browser = await chromium.launch();
const out = [];
async function run(file, want) {
  const ctx = await browser.newContext({ locale: 'ar', acceptDownloads: true });
  await ctx.addInitScript(() => {
    try { localStorage.setItem('pdfmasry_cookie_consent_v2', JSON.stringify({ analytics: false, ads: false, clarity: false, ts: Date.now() })); } catch {}
  });
  const page = await ctx.newPage();
  const errors = [];
  page.on('console', (m) => { if (m.type() === 'error' && !/favicon|ERR_FAILED|Failed to load resource|app\.netlify\.com/.test(m.text())) errors.push(m.text()); });
  await page.route('**/*', (r) => (/googletagmanager|google-analytics|doubleclick|googlesyndication|facebook|clarity/.test(r.request().url()) ? r.abort() : r.continue()));
  await page.goto(`${base}/tools/pdf-to-excel/`, { waitUntil: 'networkidle' });
  await page.setInputFiles('#file-input', { name: file.split('/').pop(), mimeType: 'application/pdf', buffer: readFileSync(file) });
  await page.waitForTimeout(600);
  await page.click('#start-process-btn');
  const t0 = Date.now();
  let state = '';
  while (Date.now() - t0 < 180_000) {
    state = await page.evaluate(() => {
      const r = document.getElementById('result-zone');
      if (r && !r.classList.contains('hidden')) return 'done';
      const a = document.querySelector('[role="alert"]:not(.hidden)')?.textContent?.trim();
      return a ? 'error: ' + a : '';
    });
    if (state) break;
    await page.waitForTimeout(500);
  }
  const evs = await page.evaluate(() =>
    (window.__toolEvents ?? []).concat((window.dataLayer ?? []).filter((a) => a && a[0] === 'event' && /^tool_/.test(a[1])).map((a) => ({ name: a[1], params: a[2] ?? {} }))));
  const ok = evs.find((e) => e.name === 'tool_success');
  const name = file.split('/').pop();
  out.push(`INFO | ${name}: ${state || 'timeout'} | tool_success ${JSON.stringify(ok?.params ?? null)}`);
  const pass = state === 'done' && ok?.params?.engine === want && !('fallback_reason' in (ok?.params ?? {})) && errors.length === 0;
  out.push(`${pass ? 'PASS' : 'FAIL'} | ${name}: converted in a normal browser, GA4 tool_success engine=${want}${errors.length ? ' errors: ' + errors.join(' / ') : ''}`);
  await ctx.close();
}
await run('files/dc/statement.pdf', 'textlayer');
await run('files/dc-other-english_table.pdf', 'docai');
await browser.close();
console.log(out.join('\n'));
