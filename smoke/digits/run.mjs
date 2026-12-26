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
await run('pdf-to-excel', 'hindi_digits_table.pdf', 'hindi.xlsx');
await run('pdf-to-excel', 'xlsx_rtl_arabic.pdf', 'rtl_arabic.xlsx');
await run('pdf-to-excel', 'statement.pdf', 'statement.xlsx');
await run('pdf-to-word', 'numerals_mixed.pdf', 'numerals.docx');
await run('pdf-to-word', 'hindi_digits_table.pdf', 'hindi.docx');
await run('pdf-to-word', 'report-arial.pdf', 'report.docx');
writeFileSync('out/results.json', JSON.stringify(results, null, 1));
await b.close();
