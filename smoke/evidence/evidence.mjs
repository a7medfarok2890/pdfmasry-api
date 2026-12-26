// Runs our own tools on pdfmasry.com with small test files, for the facts in
// three blog articles (diacritics, Hindi digits). Analytics and ads blocked.
import { chromium } from 'playwright';
import { writeFileSync, readFileSync, mkdirSync } from 'node:fs';
import { execFileSync } from 'node:child_process';
const base = process.argv[2] ?? 'https://pdfmasry.com';
mkdirSync('out', { recursive: true });
const b = await chromium.launch();
const ctx = await b.newContext({ locale: 'ar', viewport: { width: 1280, height: 900 } });
await ctx.route(/pdfmasry-api-production\.up\.railway\.app\/api\/pdf-to-(word|excel)/, (r) => { const u = new URL(r.request().url()); u.searchParams.set('test', '1'); r.continue({ url: u.toString() }); }); // a test: no Document AI page spent
await ctx.addInitScript(() => { try { localStorage.setItem('pdfmasry_cookie_consent_v2', JSON.stringify({ analytics: false, ads: false, clarity: false, ts: Date.now() })); } catch {} });
await ctx.route('**/*', (r) => (/googletagmanager|google-analytics|doubleclick|googlesyndication|googleadservices|google\.com\/(pagead|ccm)|facebook|clarity/.test(r.request().url()) ? r.abort() : r.continue()));
const marks = (s) => [...s].filter((c) => /\p{Mn}/u.test(c)).length;
const xmlText = (xml) => xml.replace(/<\/w:p>/g, '\n').replace(/<[^>]+>/g, '').replace(/&amp;/g, '&').split('\n').map((l) => l.trim()).filter(Boolean);

async function convert(tool, file, ext) {
  const page = await ctx.newPage();
  await page.goto(`${base}/tools/${tool}/`);
  await page.setInputFiles('#file-input', `files/${file}`);
  await page.waitForTimeout(800);
  await page.click('#start-process-btn');
  for (let i = 0; i < 240; i++) {
    const href = await page.evaluate(() => { const r = document.getElementById('result-zone'); const a = document.getElementById('download-btn'); return r && !r.classList.contains('hidden') && a ? a.href : null; });
    if (href) {
      const res = await page.request.get(href);
      const out = `out/${file}.${ext}`;
      writeFileSync(out, await res.body());
      await page.close();
      return out;
    }
    const err = await page.evaluate(() => document.querySelector('[role="alert"]:not(.hidden)')?.textContent?.trim());
    if (err) { await page.close(); throw new Error(err); }
    await page.waitForTimeout(500);
  }
  await page.close();
  throw new Error('timeout');
}

const lines = [];
const log = (s) => { lines.push(s); console.log(s); };
for (const f of ['tashkeel.pdf', 'numerals-mixed.pdf']) {
  try {
    const out = await convert('pdf-to-word', f, 'docx');
    const text = xmlText(execFileSync('unzip', ['-p', out, 'word/document.xml']).toString());
    log(`== pdf-to-word ${f}`);
    for (const t of text) log(`   ${JSON.stringify(t)}  marks=${marks(t)}`);
  } catch (e) { log(`== pdf-to-word ${f} ERROR ${e.message}`); }
}
try {
  const out = await convert('pdf-to-excel', 'hindi-table.pdf', 'xlsx');
  const sheet = execFileSync('unzip', ['-p', out, 'xl/worksheets/sheet1.xml']).toString();
  let shared = [];
  try { shared = [...execFileSync('unzip', ['-p', out, 'xl/sharedStrings.xml']).toString().matchAll(/<si>([\s\S]*?)<\/si>/g)].map((m) => m[1].replace(/<[^>]+>/g, '')); } catch {}
  log('== pdf-to-excel hindi-table.pdf');
  for (const m of sheet.matchAll(/<c r="([A-Z]+\d+)"([^>]*?)(?:\/>|>([\s\S]*?)<\/c>)/g)) {
    const t = /t="(\w+)"/.exec(m[2])?.[1] ?? 'n';
    const v = /<v>([\s\S]*?)<\/v>/.exec(m[3] ?? '')?.[1] ?? (/<t[^>]*>([\s\S]*?)<\/t>/.exec(m[3] ?? '')?.[1] ?? '');
    log(`   ${m[1]} type=${t} value=${JSON.stringify(t === 's' ? shared[+v] : v)}`);
  }
} catch (e) { log(`== pdf-to-excel ERROR ${e.message}`); }
try {
  const page = await ctx.newPage();
  await page.goto(`${base}/tools/ocr/`);
  await page.setInputFiles('#file-input', 'files/tashkeel-ocr.png');
  await page.waitForTimeout(800);
  await page.click('#start-process-btn');
  let text = '';
  for (let i = 0; i < 240 && !text; i++) { text = await page.evaluate(() => document.getElementById('ocr-output')?.value ?? ''); if (!text) await page.waitForTimeout(500); }
  log('== ocr tashkeel-ocr.png (expected 21 marks)');
  for (const t of text.split('\n').filter((l) => l.trim())) log(`   ${JSON.stringify(t)}  marks=${marks(t)}`);
  await page.screenshot({ path: 'out/ocr.png', fullPage: false });
} catch (e) { log(`== ocr ERROR ${e.message}`); }
await b.close();
writeFileSync('report.txt', lines.join('\n') + '\n');
