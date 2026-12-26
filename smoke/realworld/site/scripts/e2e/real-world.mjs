// Every tool that takes a file, tried with the real-world fixtures in
// tests/fixtures/real-world (a big phone photo, an iPhone HEIC, a photo stored
// sideways, a scanned Arabic PDF, a protected PDF, a corrupt PDF, an 80 MB PDF
// made by make_fixtures.py). For each pair the tool must either do its job or
// say clearly why not: a visible message, in Arabic, long enough to read, with
// no technical text (Error:, undefined, stack…), and never a silent page or a
// spinner that never ends. Runs on a phone (Pixel 7) like most visitors.
//
//   python3 tests/fixtures/real-world/make_fixtures.py big 80
//   LANG=C.UTF-8 node scripts/e2e/real-world.mjs https://pdfmasry.com [tool …]
import { chromium, devices } from 'playwright';
import { existsSync, mkdirSync, statSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

const BASE = (process.argv[2] ?? 'http://localhost:4321').replace(/\/$/, '');
const ONLY = process.argv.slice(3);
const DIR = process.env.FIXTURES ?? 'tests/fixtures/real-world';
const SHOTS = process.env.SHOTS;
if (SHOTS) mkdirSync(SHOTS, { recursive: true });
const WAIT_MS = Number(process.env.WAIT_MS ?? 180000);

const F = {
  photo: 'phone-large.jpg',
  heic: 'iphone.heic',
  rotated: 'portrait-rotated.jpg',
  scan: 'arabic-scanned.pdf',
  locked: 'protected.pdf',
  corrupt: 'corrupt.pdf',
  big: 'big-80mb.pdf',
};
const ALL = Object.keys(F);
const PDFS = ['scan', 'locked', 'corrupt', 'big', 'photo', 'heic'];
const IMAGES = ['photo', 'heic', 'rotated', 'scan'];

// kind: engine = the shared tool page (#file-input …); custom ones have their own markup.
const TOOLS = [
  { id: 'merge', kind: 'engine', files: PDFS, twice: true },
  { id: 'split', kind: 'engine', files: PDFS, fill: { '#split-ranges': '1' } },
  { id: 'compress', kind: 'engine', files: PDFS },
  { id: 'compress-pdf-to-size', kind: 'engine', files: PDFS },
  { id: 'rotate', kind: 'engine', files: PDFS },
  { id: 'delete-pages', kind: 'engine', files: PDFS, fill: { '#pages-to-delete': '2' } },
  { id: 'extract-pages', kind: 'engine', files: PDFS, fill: { '#extract-ranges': '1' } },
  { id: 'reorder-pages', kind: 'engine', files: PDFS },
  { id: 'watermark', kind: 'engine', files: PDFS, fill: { '#watermark-text': 'نسخة' } },
  { id: 'page-numbers', kind: 'engine', files: PDFS },
  { id: 'pdf-info', kind: 'engine', files: PDFS },
  { id: 'protect', kind: 'engine', files: ['scan', 'locked', 'corrupt', 'photo'], fill: { '#pdf-password': 'Test-1234' } },
  { id: 'unlock', kind: 'engine', files: ['scan', 'locked', 'corrupt', 'photo'], fill: { '#pdf-password': 'Masry-2026' } },
  { id: 'pdf-to-image', kind: 'engine', files: ['scan', 'locked', 'corrupt', 'photo'] },
  { id: 'pdf-to-word', kind: 'engine', files: ['scan', 'locked', 'corrupt', 'photo'] },
  { id: 'pdf-to-excel', kind: 'engine', files: ['scan', 'locked', 'corrupt', 'photo'] },
  { id: 'word-to-pdf', kind: 'engine', files: ['scan', 'photo'] },
  { id: 'excel-to-pdf', kind: 'engine', files: ['scan', 'photo'] },
  { id: 'image-to-pdf', kind: 'engine', files: IMAGES },
  { id: 'ocr', kind: 'engine', files: IMAGES },
  { id: 'compress-image', kind: 'images', files: [...IMAGES, 'corrupt'] },
  { id: 'id-card-a4', kind: 'idcard', files: [...IMAGES, 'corrupt'] },
  { id: 'fill-pdf', kind: 'fill', files: PDFS },
].filter((t) => !ONLY.length || ONLY.includes(t.id));

/** A message a visitor can act on: Arabic, a full sentence, nothing technical. */
export function clearMessage(text) {
  const t = (text ?? '').replace(/\s+/g, ' ').trim();
  const arabic = (t.match(/[\u0600-\u06FF]/g) ?? []).length;
  const technical = /\b(Error|TypeError|undefined|null|NaN|stack|exception|Uncaught|at [\w.]+ \()|\{|\}|https?:\/\//i.test(t);
  // "Server error, try later" for a file we know is wrong tells the visitor nothing useful.
  const generic = /حدث خطأ في الخادم|حدث خطأ غير متوقع|حاول مرة أخرى بعد قليل/.test(t);
  return { ok: arabic >= 15 && t.length >= 20 && !technical && !generic, text: t, technical, generic };
}

async function outcome(p, t) {
  // What the page shows after the file (and the start button): done, a message, or nothing.
  const end = Date.now() + WAIT_MS;
  while (Date.now() < end) {
    const s = await p.evaluate((kind) => {
      const vis = (el) => !!el && !el.classList.contains('hidden') && el.getClientRects().length > 0 && getComputedStyle(el).visibility !== 'hidden';
      const txt = (el) => (el?.innerText ?? '').trim();
      if (kind === 'engine') {
        if (vis(document.getElementById('tool-error'))) return { k: 'message', text: txt(document.getElementById('tool-error-message')) };
        if (vis(document.getElementById('result-zone'))) return { k: 'done', text: txt(document.getElementById('result-zone')).slice(0, 160) };
      } else if (kind === 'images') {
        const m = txt(document.getElementById('ci-msg'));
        if (m) return { k: 'message', text: m };
        if (vis(document.getElementById('ci-results'))) {
          const li = document.querySelector('#ci-list li');
          const failed = li && /مقدرناش|تعذر|مش صورة|مش مدعوم|ما قدرناش/.test(li.innerText);
          return { k: failed ? 'message' : 'done', text: txt(li ?? document.getElementById('ci-summary')).slice(0, 220) };
        }
      } else if (kind === 'idcard') {
        if (vis(document.getElementById('ic-crop'))) return { k: 'done', text: 'شاشة القص اتفتحت' };
        const m = txt(document.getElementById('ic-msg'));
        if (m && !/^جاري/.test(m)) return { k: 'message', text: m }; // "جاري تجهيز الصورة…" is progress, not the answer
      } else if (kind === 'fill') {
        if (vis(document.getElementById('pf-error-box'))) return { k: 'message', text: txt(document.getElementById('pf-error-box')) };
        if (vis(document.getElementById('pf-download-btn'))) return { k: 'done', text: 'المحرر اتفتح' };
      }
      return null;
    }, t.kind);
    if (s) return s;
    await p.waitForTimeout(500);
  }
  return { k: 'nothing', text: '' };
}

async function tryOne(b, t, key) {
  const file = join(DIR, F[key]);
  if (!existsSync(file)) return { tool: t.id, fixture: key, verdict: 'skip', text: `${F[key]} missing` };
  const ctx = await b.newContext({ ...devices['Pixel 7'], locale: 'ar', acceptDownloads: true });
  await ctx.addInitScript(() => {
    try {
      localStorage.setItem('pdfmasry_cookie_consent_v2', JSON.stringify({ analytics: false, ads: false, clarity: false, ts: Date.now() }));
      sessionStorage.setItem('pdfmasry_inapp_stay', '1');
    } catch {}
  });
  await ctx.route(/googletagmanager|google-analytics|googlesyndication|clarity|facebook\.net|saashub|turbo0|railway\.app\/api\/hit/, (r) => r.abort());
  await ctx.route(/pdfmasry-api-production\.up\.railway\.app\/api\/pdf-to-(word|excel)/, (r) => { const u = new URL(r.request().url()); u.searchParams.set('test', '1'); r.continue({ url: u.toString() }); }); // a test: no Document AI page spent
  const p = await ctx.newPage();
  const errors = [];
  p.on('pageerror', (e) => errors.push(String(e).split('\n')[0].slice(0, 140)));
  p.on('crash', () => errors.push('page crashed'));
  const t0 = Date.now();
  let res = { k: 'nothing', text: '' };
  try {
    await p.goto(`${BASE}/tools/${t.id}/`, { waitUntil: 'load', timeout: 60000 });
    await p.evaluate(() => document.querySelectorAll('[data-netlify-deploy-id]').forEach((e) => e.remove()));
    if (t.kind === 'engine') {
      // Some fields (the password) only show once a file is chosen: try briefly now, again after the file.
      for (const [sel, v] of Object.entries(t.fill ?? {})) await p.fill(sel, v, { timeout: 500 }).catch(() => {});
      await p.setInputFiles('#file-input', t.twice ? [file, file] : [file]);
      await p.waitForTimeout(700);
      const early = await p.locator('#tool-error').isVisible().catch(() => false);
      if (!early) {
        for (const [sel, v] of Object.entries(t.fill ?? {})) await p.fill(sel, v, { timeout: 3000 }).catch(() => {});
        const start = p.locator('#start-process-btn');
        // The message can replace the button mid-click (the PDF is read first): let the outcome decide.
        if (await start.isVisible().catch(() => false)) await start.click({ timeout: 15000 }).catch(() => {});
      }
    } else if (t.kind === 'images') {
      await p.setInputFiles('#ci-file', file);
      await p.waitForTimeout(500);
      if (!(await p.locator('#ci-msg').innerText().catch(() => ''))) await p.click('#ci-go', { timeout: 15000 }).catch(() => {});
    } else if (t.kind === 'idcard') {
      await p.setInputFiles('#ic-file-front', file);
    } else if (t.kind === 'fill') {
      await p.setInputFiles('#pf-file-input', file);
    }
    res = await outcome(p, t);
    if (res.k === 'done' && t.id === 'image-to-pdf' && key === 'rotated') {
      // The portrait photo is stored sideways (EXIF 6): the PDF page must come out portrait.
      const b64 = await p.evaluate(async () => {
        const href = document.getElementById('download-btn')?.getAttribute('href');
        const buf = new Uint8Array(await (await fetch(href)).arrayBuffer());
        let s = '';
        for (let i = 0; i < buf.length; i += 0x8000) s += String.fromCharCode(...buf.subarray(i, i + 0x8000));
        return btoa(s);
      });
      const { PDFDocument } = await import('pdf-lib');
      const pdf = await PDFDocument.load(Buffer.from(b64, 'base64'));
      const { width, height } = pdf.getPage(0).getSize();
      const box = [Math.round(width), Math.round(height)];
      if (!box || box[0] >= box[1]) res = { k: 'wrong result', text: `PDF page ${box ? box.join('×') : '?'}: sideways` };
      else res.text += ` (portrait page ${box.join('×')})`;
    }
  } catch (e) {
    res = { k: 'crash', text: String(e).split('\n')[0] };
  }
  const seconds = Math.round((Date.now() - t0) / 100) / 10;
  const msg = clearMessage(res.text);
  const verdict = res.k === 'done' ? 'done' : res.k === 'message' && msg.ok ? 'clear message' : res.k === 'message' ? 'unclear message' : res.k;
  const ok = verdict === 'done' || verdict === 'clear message';
  if (!ok && SHOTS) await p.screenshot({ path: join(SHOTS, `${t.id}--${key}.png`) }).catch(() => {});
  await ctx.close();
  return { tool: t.id, fixture: key, verdict, ok, seconds, text: res.text.replace(/\s+/g, ' ').slice(0, 200), errors };
}

const b = await chromium.launch();
const rows = [];
for (const t of TOOLS) {
  for (const key of t.files) {
    const r = await tryOne(b, t, key);
    rows.push(r);
    console.log(`${r.verdict === 'skip' ? 'SKIP' : r.ok ? 'PASS' : 'FAIL'} | ${r.tool} × ${F[key]} → ${r.verdict} (${r.seconds ?? 0} s)${r.text ? ': ' + r.text : ''}${r.errors?.length ? ' ⚠ ' + r.errors.join(' | ') : ''}`);
  }
}
await b.close();

const sizes = Object.fromEntries(ALL.map((k) => [k, existsSync(join(DIR, F[k])) ? `${(statSync(join(DIR, F[k])).size / 1e6).toFixed(1)} MB` : '—']));
const head = `| الأداة | ${ALL.map((k) => `${F[k]} (${sizes[k]})`).join(' | ')} |`;
const sep = `|---|${ALL.map(() => '---').join('|')}|`;
const icon = (r) => (!r ? '' : r.verdict === 'skip' ? '—' : r.verdict === 'done' ? '✅ اشتغلت' : r.verdict === 'clear message' ? '✅ رسالة' : `❌ ${r.verdict}`);
const table = [head, sep, ...TOOLS.map((t) => `| ${t.id} | ${ALL.map((k) => icon(rows.find((r) => r.tool === t.id && r.fixture === k))).join(' | ')} |`)];
const messages = rows.filter((r) => r.verdict !== 'done' && r.verdict !== 'skip').map((r) => `- **${r.tool} × ${F[r.fixture]}** (${r.verdict}): ${r.text || '—'}`);
const done = rows.filter((r) => r.verdict !== 'skip');
const pass = done.filter((r) => r.ok).length;
const md = `${table.join('\n')}\n\n**${pass}/${done.length}**\n\n### الرسائل\n${messages.join('\n')}\n`;
writeFileSync(process.env.REPORT ?? 'real-world-report.md', md);
console.log(`== ${pass}/${done.length} passed`);
process.exitCode = pass === done.length ? 0 : 1;
