// Runs the server tools on pdfmasry.com with known files and saves outputs,
// timings and screenshots for the tool pages and articles. Analytics/ads blocked.
import { chromium } from 'playwright';
import { writeFileSync, mkdirSync } from 'node:fs';
const base = process.argv[2] ?? 'https://pdfmasry.com';
mkdirSync('out', { recursive: true });
const b = await chromium.launch();
const ctx = await b.newContext({ locale: 'ar', viewport: { width: 1100, height: 900 }, deviceScaleFactor: 2 });
await ctx.route(/pdfmasry-api-production\.up\.railway\.app\/api\/pdf-to-(word|excel)/, (r) => { const u = new URL(r.request().url()); u.searchParams.set('test', '1'); r.continue({ url: u.toString() }); }); // a test: no Document AI page spent
await ctx.addInitScript(() => { try { localStorage.setItem('pdfmasry_cookie_consent_v2', JSON.stringify({ analytics: false, ads: false, clarity: false, ts: Date.now() })); } catch {} });
await ctx.route('**/*', (r) => (/googletagmanager|google-analytics|doubleclick|googlesyndication|googleadservices|google\.com\/(pagead|ccm)|facebook|clarity|saashub|turbo0/.test(r.request().url()) ? r.abort() : r.continue()));
const results = [];
async function run(tool, file, outName, { password } = {}) {
  const page = await ctx.newPage();
  await page.goto(`${base}/tools/${tool}/`);
  await page.setInputFiles('#file-input', `files/${file}`);
  await page.waitForTimeout(900);
  if (password !== undefined) await page.fill('#pdf-password', password);
  if (password !== undefined) await page.locator('#tool-options-zone').screenshot({ path: `out/${outName}-options.png` }).catch(() => {});
  const t0 = Date.now();
  await page.click('#start-process-btn');
  let r = { tool, file, outName };
  for (let i = 0; i < 360; i++) {
    const s = await page.evaluate(() => {
      const z = document.getElementById('result-zone'); const a = document.getElementById('download-btn');
      if (z && !z.classList.contains('hidden') && a?.href && !a.href.endsWith('#')) return { href: a.href };
      const e = [...document.querySelectorAll('[role="alert"]')].find((x) => !x.classList.contains('hidden') && x.textContent.trim());
      return e ? { error: e.textContent.trim() } : null;
    });
    if (s) { r = { ...r, ...s, seconds: (Date.now() - t0) / 1000 }; break; }
    await page.waitForTimeout(250);
  }
  if (r.href) {
    const res = await page.request.get(r.href);
    writeFileSync(`out/${outName}`, await res.body());
    await page.locator('#result-zone').screenshot({ path: `out/${outName}-result.png` }).catch(() => {});
  } else {
    await page.screenshot({ path: `out/${outName}-error.png` });
  }
  delete r.href;
  results.push(r); console.log(JSON.stringify(r));
  await page.close();
}
await run('pdf-to-excel', 'statement.pdf', 'statement.xlsx');
await run('pdf-to-excel', 'statement-borders.pdf', 'statement-borders.xlsx');
await run('pdf-to-word', 'report-arial.pdf', 'report-from-pdf.docx');
await run('word-to-pdf', 'report-arial.docx', 'report-arial.pdf');
await run('word-to-pdf', 'report-simplified.docx', 'report-simplified.pdf');
await run('word-to-pdf', 'report-traditional.docx', 'report-traditional.pdf');
await run('excel-to-pdf', 'wide.xlsx', 'wide.pdf');
await run('excel-to-pdf', 'wide-fit.xlsx', 'wide-fit.pdf');
await run('excel-to-pdf', 'statement.xlsx', 'statement.pdf');
await run('protect', 'report-arial.pdf', 'protected.pdf', { password: 'Masry-2026' });
// Unlock: the file we just protected, right and wrong password, and a file with only permission limits.
const { copyFileSync } = await import('node:fs');
copyFileSync('out/protected.pdf', 'files/protected.pdf');
await run('unlock', 'protected.pdf', 'unlocked.pdf', { password: 'Masry-2026' });
await run('unlock', 'protected.pdf', 'unlocked-wrong.pdf', { password: 'wrong-pass' });
await run('unlock', 'restricted.pdf', 'restricted-unlocked.pdf', { password: '' });
// OCR (in the browser, Tesseract) on a printed paragraph.
{
  const page = await ctx.newPage();
  await page.goto(`${base}/tools/ocr/`);
  await page.setInputFiles('#file-input', 'files/ocr-printed.png');
  await page.waitForTimeout(800);
  const t0 = Date.now();
  await page.click('#start-process-btn');
  let text = '';
  for (let i = 0; i < 480 && !text; i++) { text = await page.evaluate(() => document.getElementById('ocr-output')?.value ?? ''); if (!text) await page.waitForTimeout(250); }
  writeFileSync('out/ocr.txt', text);
  const conf = await page.evaluate(() => document.querySelector('#result-zone')?.innerText.match(/(\d+)%/)?.[1] ?? '');
  results.push({ tool: 'ocr', file: 'ocr-printed.png', seconds: (Date.now() - t0) / 1000, confidence: conf });
  await page.locator('#result-zone').screenshot({ path: 'out/ocr-result.png' }).catch(() => {});
  await page.close();
}
writeFileSync('out/results.json', JSON.stringify(results, null, 1));
await b.close();
