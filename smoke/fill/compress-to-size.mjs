// End-to-end check for "compress to a size" on /tools/compress-pdf-to-size/
// and the size tab of /tools/compress/, with PDFs made on the fly:
//   1. a 10-page scan (~15 MB of 300 dpi JPEG pages) → 200 KB
//   2. a small text PDF → "already small", file left untouched
//   3. 40 mixed pages → 1 MB
//   4. 60 photo pages → 100 KB, which cannot fit: smallest file + target_unreachable
// It also checks ?size= preselects, canonicals and cross links, the level
// mode on /tools/compress/ unchanged, GA4 events, an invalid custom size,
// and a 390px phone. The table at the end is the one in the PR.
//
//   LANG=C.UTF-8 node scripts/e2e/compress-to-size.mjs http://localhost:4321
import { chromium, devices } from 'playwright';
import { readFileSync, mkdirSync } from 'node:fs';
import { PDFDocument, StandardFonts } from 'pdf-lib';

const base = (process.argv[2] ?? 'http://localhost:4321').replace(/\/$/, '');
const shots = process.env.SHOTS;
if (shots) mkdirSync(shots, { recursive: true });

let failed = false;
const report = (ok, msg) => {
  if (!ok) failed = true;
  console.log(`${ok ? 'PASS' : 'FAIL'} ${msg}`);
};
const fmt = (b) => (b >= 1e6 ? `${(b / 1e6).toFixed(2)} MB` : `${Math.round(b / 1000)} KB`);

const browser = await chromium.launch(process.env.PW_CHANNEL ? { channel: process.env.PW_CHANNEL } : {});

// ── Fixtures: JPEG pages drawn in a browser canvas, put together with pdf-lib ──
async function makeJpegs(kind, count, w, h, quality, first = 0) {
  const p = await browser.newPage();
  const out = [];
  for (let i = first; i < first + count; i++) {
    const b64 = await p.evaluate(
      ({ kind, i, w, h, quality }) => {
        let seed = 1234 + i * 7919;
        const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
        const c = document.createElement('canvas');
        c.width = w;
        c.height = h;
        const g = c.getContext('2d');
        if (kind === 'scan') {
          // Off-white paper, paragraphs of "words" with uneven spacing and
          // ragged line ends (a real page is not a regular grid), a stamp and a photo.
          g.fillStyle = '#f4f1e8';
          g.fillRect(0, 0, w, h);
          const s = w / 2480;
          g.fillStyle = '#262626';
          g.filter = 'blur(1.2px)';
          let y = (280 + rnd() * 60) * s;
          while (y < h - 320 * s) {
            const lines = 3 + Math.floor(rnd() * 6);
            for (let l = 0; l < lines && y < h - 320 * s; l++) {
              const end = l === lines - 1 ? w * (0.35 + rnd() * 0.4) : w - (200 + rnd() * 60) * s;
              let x = (200 + (l === 0 ? 80 : 0)) * s;
              const th = (22 + rnd() * 8) * s;
              while (x < end) {
                const ww = (30 + rnd() * 170) * s;
                g.fillRect(x, y + rnd() * 3 * s, Math.min(ww, end - x), th);
                x += ww + (16 + rnd() * 14) * s;
              }
              y += (52 + rnd() * 22) * s;
            }
            y += (40 + rnd() * 90) * s;
          }
          g.filter = 'none';
          const grd = g.createLinearGradient(0, 0, 600 * s, 700 * s);
          grd.addColorStop(0, '#7a5c3a');
          grd.addColorStop(1, '#c9a27a');
          g.fillStyle = grd;
          g.fillRect(w - 800 * s, 250 * s, 600 * s, 700 * s);
          const img = g.getImageData(0, 0, w, h);
          const d = img.data;
          for (let k = 0; k < d.length; k += 4) {
            const n = (rnd() - 0.5) * 14;
            d[k] += n;
            d[k + 1] += n;
            d[k + 2] += n;
          }
          g.putImageData(img, 0, 0);
        } else {
          // Photo-like page: soft gradients and shapes with fine grain.
          const grd = g.createLinearGradient(0, 0, w, h);
          grd.addColorStop(0, `hsl(${(i * 47) % 360},60%,45%)`);
          grd.addColorStop(1, `hsl(${(i * 47 + 120) % 360},55%,70%)`);
          g.fillStyle = grd;
          g.fillRect(0, 0, w, h);
          for (let k = 0; k < 60; k++) {
            g.fillStyle = `hsla(${rnd() * 360},${40 + rnd() * 40}%,${30 + rnd() * 50}%,0.6)`;
            g.beginPath();
            g.arc(rnd() * w, rnd() * h, 20 + rnd() * w * 0.15, 0, Math.PI * 2);
            g.fill();
          }
          const img = g.getImageData(0, 0, w, h);
          const d = img.data;
          for (let k = 0; k < d.length; k += 4) {
            const n = (rnd() - 0.5) * 12;
            d[k] += n;
            d[k + 1] += n * 0.8;
            d[k + 2] += n * 0.6;
          }
          g.putImageData(img, 0, 0);
        }
        return c.toDataURL('image/jpeg', quality).split(',')[1];
      },
      { kind, i, w, h, quality },
    );
    out.push(Buffer.from(b64, 'base64'));
  }
  await p.close();
  return out;
}
async function imagePdf(jpegs) {
  const doc = await PDFDocument.create();
  for (const j of jpegs) {
    const img = await doc.embedJpg(j);
    const page = doc.addPage([595.28, 841.89]);
    page.drawImage(img, { x: 0, y: 0, width: 595.28, height: 841.89 });
  }
  return Buffer.from(await doc.save());
}
async function scanPdf(bytes) {
  const pages = [];
  let total = 0;
  for (let i = 0; total < bytes * 0.97 && i < 20; i++) {
    const [j] = await makeJpegs('scan', 1, 2480, 3508, 0.95, i);
    pages.push(j);
    total += j.length;
  }
  return imagePdf(pages);
}
async function textPdf() {
  const doc = await PDFDocument.create();
  const font = await doc.embedFont(StandardFonts.Helvetica);
  const page = doc.addPage([595.28, 841.89]);
  for (let i = 0; i < 30; i++) page.drawText(`Line ${i + 1}: a small text document for the size check.`, { x: 50, y: 790 - i * 22, size: 12, font });
  return Buffer.from(await doc.save());
}

console.log('Making fixtures…');
const fx = {
  // A phone/scanner scan: 300 dpi colour pages at JPEG 95%, as many as make ~15 MB.
  scan: await scanPdf(15e6),
  text: await textPdf(),
  forty: await imagePdf(await makeJpegs('photo', 40, 1240, 1754, 0.85)),
  sixty: await imagePdf(await makeJpegs('photo', 60, 1240, 1754, 0.85)),
};
for (const [k, v] of Object.entries(fx)) console.log(`  ${k}: ${fmt(v.length)} (${v.length} bytes)`);
report(fx.scan.length > 13e6 && fx.scan.length < 18e6, `scanned fixture is ~15 MB (${fmt(fx.scan.length)})`);

// ── Helpers ──
async function newPage(opts = { viewport: { width: 1280, height: 900 } }) {
  const ctx = await browser.newContext({ ...opts, locale: 'ar', acceptDownloads: true });
  await ctx.addInitScript(() => {
    try { localStorage.setItem('pdfmasry_cookie_consent_v2', JSON.stringify({ analytics: false, ads: false, clarity: false, ts: Date.now() })); } catch {}
    document.addEventListener('DOMContentLoaded', () => {
      const st = document.createElement('style');
      st.textContent = 'iframe[title="Netlify Drawer"], [data-netlify-deploy-id], netlify-drawer { display: none !important; }';
      document.head.appendChild(st);
    });
  });
  const page = await ctx.newPage();
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  page.on('console', (m) => { if (m.type() === 'error' && !/favicon|ERR_FAILED|Failed to load resource|app\.netlify\.com/.test(m.text())) errors.push(m.text()); });
  await page.route('**/*', (r) => (/googletagmanager|google-analytics|doubleclick|googlesyndication|facebook|clarity/.test(r.request().url()) ? r.abort() : r.continue()));
  return { ctx, page, errors };
}
// Off production the site records events in window.__toolEvents; on pdfmasry.com
// they go through gtag into window.dataLayer (gtag.js itself is blocked above, so nothing is sent).
// Google Ads conversions queued by the page: gtag('event', 'conversion', { send_to }) in window.dataLayer.
const conversions = (page) =>
  page.evaluate(() => (window.dataLayer ?? []).filter((a) => a && a[0] === 'event' && a[1] === 'conversion').map((a) => a[2]?.send_to ?? ''));
const events = (page) =>
  page.evaluate(() =>
    (window.__toolEvents ?? []).concat(
      (window.dataLayer ?? []).filter((a) => a && a[0] === 'event' && /^tool_/.test(a[1])).map((a) => ({ name: a[1], params: a[2] ?? {} })),
    ),
  );
async function waitResult(page, ms = 600_000) {
  const t0 = Date.now();
  while (Date.now() - t0 < ms) {
    const done = await page.evaluate(() => {
      const r = document.getElementById('result-zone');
      const u = document.getElementById('upload-zone');
      return (r && !r.classList.contains('hidden')) || (u && !u.classList.contains('hidden') && document.querySelector('[role="alert"]:not(.hidden)')?.textContent?.trim()) ? true : false;
    });
    if (done) return true;
    await page.waitForTimeout(500);
  }
  return false;
}
async function upload(page, name, buf) {
  await page.setInputFiles('#file-input', { name, mimeType: 'application/pdf', buffer: buf });
  await page.waitForTimeout(600);
}
async function start(page) {
  await page.click('#start-process-btn');
}
async function downloaded(page) {
  const [dl] = await Promise.all([page.waitForEvent('download', { timeout: 30_000 }), page.click('#download-btn')]);
  const path = await dl.path();
  return { name: dl.suggestedFilename(), bytes: readFileSync(path) };
}

const table = [];
async function runSize({ label, name, buf, size, custom, gray, expect }) {
  const { ctx, page, errors } = await newPage();
  await page.goto(`${base}/tools/compress-pdf-to-size/${size ? `?size=${size}` : ''}`);
  await page.waitForTimeout(500);
  await upload(page, name, buf);
  if (custom) {
    await page.fill('#compress-target-custom', custom.value);
    await page.selectOption('#compress-target-unit', custom.unit);
  }
  if (gray) await page.check('#compress-gray');
  const t0 = Date.now();
  await start(page);
  // The progress bar shows while attempts run (skip for the instant case).
  if (expect !== 'already-small') {
    let sawProgress = false;
    for (let i = 0; i < 40 && !sawProgress; i++) {
      sawProgress = await page.evaluate(() => {
        const w = document.getElementById('client-progress-wrap');
        const h = document.querySelector('#loading-zone h3')?.textContent ?? '';
        return !!w && !w.classList.contains('hidden') && /المحاولة|تقدير/.test(h);
      });
      if (!sawProgress) await page.waitForTimeout(250);
    }
    report(sawProgress, `${label}: progress bar and attempt text shown`);
    if (shots && sawProgress) await page.screenshot({ path: `${shots}/${label.replace(/\W+/g, '-')}-progress.png` });
  }
  const ok = await waitResult(page);
  const wall = Date.now() - t0;
  report(ok, `${label}: finished`);
  const r = await page.evaluate(() => window.__compressToSize);
  const info = await page.evaluate(() => document.getElementById('info-box')?.innerText ?? '');
  report(r?.status === expect, `${label}: status ${r?.status} (expected ${expect})`);
  const dl = await downloaded(page);
  const target = r?.target ?? 0;
  if (expect === 'ok') {
    report(dl.bytes.length <= target, `${label}: downloaded ${fmt(dl.bytes.length)} ≤ ${fmt(target)}`);
    report(dl.bytes.length === r.size, `${label}: download matches reported size`);
    const doc = await PDFDocument.load(dl.bytes);
    report(doc.getPageCount() === r.pages, `${label}: all ${r.pages} pages kept`);
    report(r.attempts <= 8, `${label}: ${r.attempts} attempts (≤ 8)`);
    report(/الإعدادات المستخدمة/.test(info) && /DPI/.test(info), `${label}: settings shown`);
  }
  if (expect === 'already-small') {
    report(Buffer.compare(dl.bytes, buf) === 0, `${label}: original file returned byte for byte`);
    report(dl.name === name, `${label}: original file name kept (${dl.name})`);
    report(/مش محتاج ضغط/.test(info), `${label}: says no compression needed`);
  }
  // Never a dead end (PR "compress to size never fails"): option buttons under the smallest file.
  const NEW = await page.evaluate(() => !!document.querySelector('[data-cts]') || document.getElementById('compress-estimate') !== null);
  if (expect === 'unreachable') {
    const links = await page.evaluate(() => [...document.querySelectorAll('#info-box a')].map((a) => a.getAttribute('href')));
    if (NEW) {
      const head = await page.evaluate(() => document.querySelector('#success-box h3 span')?.textContent ?? '');
      report(/أقل حجم قدرنا نوصله/.test(head) && /كان/.test(head), `${label}: «أقل حجم قدرنا نوصله X (كان Y)» (${head.replace(/[\u2066\u2069]/g, '')})`);
      const opts = await page.evaluate(() => [...document.querySelectorAll('[data-cts]')].map((b) => b.dataset.cts));
      report(opts.includes('screen') && opts.includes('parts'), `${label}: buttons lower quality + split into parts (${opts.join(', ')})`);
      report(links.includes('/tools/delete-pages/'), `${label}: link to delete pages`);
    } else {
      report(/أقل حجم ممكن/.test(info) && /تحذف صفحات أو تقسم الملف/.test(info), `${label}: "أقل حجم ممكن …" message`);
      report(links.includes('/tools/delete-pages/') && links.includes('/tools/split/'), `${label}: links to delete pages and split`);
    }
    report(r.settings?.grayscale === true, `${label}: black and white was tried`);
    report(dl.bytes.length === r.size && r.size < buf.length, `${label}: smallest file (${fmt(r.size)}) still downloadable`);
  }
  if (expect !== 'already-small') {
    // 1 محاولة / محاولتين / 3–10 محاولات / 11+ محاولة
    const n = r.attempts;
    const word = n === 2 ? 'محاولتين' : n >= 3 && n <= 10 ? `${n} محاولات` : `${n} محاولة`;
    report(info.includes(`${word} في`), `${label}: attempts written as «${word}»`);
  }
  const conv = await conversions(page);
  const wantConv = expect === 'ok' ? 2 : 0;
  report(conv.length === wantConv, `${label}: Google Ads conversions ${conv.length} (expected ${wantConv}${wantConv ? ', one per account' : ', nothing was really done'})${conv.length ? ' → ' + conv.map((x) => x.split('/')[0]).join(' ') : ''}`);
  const ev = await events(page);
  const names = ev.map((e) => `${e.name}:${e.params.tool_name}`);
  report(ev.some((e) => e.name === 'tool_upload' && e.params.tool_name === 'compress-to-size'), `${label}: tool_upload tool_name=compress-to-size`);
  if (expect === 'unreachable' && NEW) {
    // Downloaded the smallest file: a partial result, counted as success marked "partial", not an error.
    const e = ev.find((x) => x.name === 'tool_success');
    report(e?.params.engine === 'partial' && e.params.tool_name === 'compress-to-size' && !!e.params.target_bucket, `${label}: downloaded → tool_success engine=partial (${JSON.stringify(e?.params)})`);
    report(!ev.some((x) => x.name === 'tool_error'), `${label}: no tool_error after the download`);
  } else if (expect === 'unreachable') {
    const e = ev.find((x) => x.name === 'tool_error');
    report(e?.params.error_type === 'target_unreachable' && e.params.tool_name === 'compress-to-size', `${label}: tool_error target_unreachable (${JSON.stringify(e?.params)})`);
    report(!ev.some((x) => x.name === 'tool_success'), `${label}: no tool_success`);
  } else {
    const e = ev.find((x) => x.name === 'tool_success');
    report(e?.params.tool_name === 'compress-to-size' && !!e.params.target_bucket, `${label}: tool_success target_bucket=${e?.params.target_bucket}`);
  }
  report(ev.some((e) => e.name === 'tool_download' && e.params.tool_name === 'compress-to-size'), `${label}: tool_download (${names.join(', ')})`);
  report(errors.length === 0, `${label}: no console errors ${errors.join(' | ')}`);
  if (shots) await page.screenshot({ path: `${shots}/${label.replace(/\W+/g, '-')}.png`, fullPage: false });
  for (const t of r?.tried ?? []) console.log(`    pass: ${t.dpi} dpi q${Math.round(t.quality * 100)}${t.grayscale ? ' B&W' : ''} → ${fmt(t.size)} (estimate ${fmt(t.estimate)})`);
  table.push({ label, original: buf.length, target, result: r?.status === 'already-small' ? buf.length : r?.size, status: r?.status, attempts: r?.attempts, ms: r?.ms, wall, settings: r?.settings, pages: r?.pages });
  await ctx.close();
  return r;
}

// ── 1–4: the four cases ──
await runSize({ label: 'scan 15MB → 200KB', name: 'scan.pdf', buf: fx.scan, size: '200', expect: 'ok' });
await runSize({ label: 'small text → 200KB', name: 'letter.pdf', buf: fx.text, size: '200', expect: 'already-small' });
await runSize({ label: '40 pages → 1MB', name: 'forty.pdf', buf: fx.forty, size: '1mb', expect: 'ok' });
await runSize({ label: '60 photo pages → 100KB', name: 'sixty.pdf', buf: fx.sixty, size: '100', expect: 'unreachable' });
// Custom size typed in, plus manual black and white.
await runSize({ label: 'scan → 350 KB custom, B&W', name: 'scan.pdf', buf: fx.scan, custom: { value: '٣٥٠', unit: 'KB' }, gray: true, expect: 'ok' });

// ── Page checks ──
{
  const { ctx, page, errors } = await newPage();
  await page.goto(`${base}/tools/compress-pdf-to-size/?size=200`);
  await page.waitForTimeout(500);
  const s = await page.evaluate(() => ({
    canonical: document.querySelector('link[rel=canonical]')?.href,
    mode: document.querySelector('input[name=compress-mode]:checked')?.value,
    target: document.querySelector('input[name=compress-target]:checked')?.value,
    sizeVisible: !document.querySelector('[data-compress-panel=size]').classList.contains('hidden'),
    linkToCompress: [...document.querySelectorAll('a')].some((a) => a.getAttribute('href') === '/tools/compress/'),
    faq: [...document.querySelectorAll('script[type="application/ld+json"]')].some((x) => /FAQPage/.test(x.textContent)),
    h1: document.querySelector('h1')?.textContent?.trim(),
  }));
  report(s.canonical === 'https://pdfmasry.com/tools/compress-pdf-to-size/', `to-size canonical ${s.canonical}`);
  report(s.mode === 'size' && s.sizeVisible, 'to-size page opens on the size tab');
  report(s.target === '200000', `?size=200 selects 200KB (${s.target})`);
  report(s.linkToCompress, 'to-size page links to /tools/compress/');
  report(s.faq, 'to-size page has FAQPage schema');
  await page.goto(`${base}/tools/compress-pdf-to-size/?size=1.5mb`);
  await page.waitForTimeout(400);
  const c = await page.evaluate(() => ({
    target: document.querySelector('input[name=compress-target]:checked')?.value,
    v: document.getElementById('compress-target-custom').value,
    u: document.getElementById('compress-target-unit').value,
  }));
  report(c.target === 'custom' && c.v === '1.5' && c.u === 'MB', `?size=1.5mb fills custom (${JSON.stringify(c)})`);
  // Invalid custom size → clear error, no crash.
  await upload(page, 'letter.pdf', fx.text);
  await page.fill('#compress-target-custom', 'abc');
  await start(page);
  await page.waitForTimeout(1500);
  const err = await page.evaluate(() => document.body.innerText.includes('اكتب الحجم المطلوب بالأرقام'));
  report(err, 'invalid custom size shows an Arabic message');
  const ev = await events(page);
  report(ev.some((e) => e.name === 'tool_error' && e.params.error_type === 'invalid_input' && e.params.tool_name === 'compress-to-size'), 'invalid size → tool_error invalid_input');
  report(errors.length === 0, `page checks: no console errors ${errors.join(' | ')}`);

  await page.goto(`${base}/tools/compress/`);
  await page.waitForTimeout(400);
  const l = await page.evaluate(() => ({
    canonical: document.querySelector('link[rel=canonical]')?.href,
    mode: document.querySelector('input[name=compress-mode]:checked')?.value,
    levelVisible: !document.querySelector('[data-compress-panel=level]').classList.contains('hidden'),
    level: document.querySelector('input[name=compress-level]:checked')?.value,
    link: [...document.querySelectorAll('a')].some((a) => a.getAttribute('href') === '/tools/compress-pdf-to-size/'),
  }));
  report(l.canonical === 'https://pdfmasry.com/tools/compress/', `compress canonical ${l.canonical}`);
  report(l.mode === 'level' && l.levelVisible && l.level === 'recommended', 'compress page opens on the level tab, recommended checked');
  report(l.link, 'compress page links to /tools/compress-pdf-to-size/');
  await ctx.close();
}

// ── Level mode unchanged on /tools/compress/ ──
{
  const { ctx, page, errors } = await newPage();
  await page.goto(`${base}/tools/compress/`);
  await page.waitForTimeout(400);
  await upload(page, 'forty.pdf', fx.forty);
  await start(page);
  report(await waitResult(page), 'level mode: finished');
  const info = await page.evaluate(() => document.getElementById('info-box')?.innerText ?? '');
  report(/مقارنة الحجم/.test(info) && /قبل/.test(info) && /بعد/.test(info), 'level mode: usual before/after box');
  report((await page.evaluate(() => window.__compressToSize)) === undefined, 'level mode: size search not used');
  const ev = await events(page);
  report(ev.some((e) => e.name === 'tool_success' && e.params.tool_name === 'compress' && !e.params.target_bucket), 'level mode: tool_success tool_name=compress');
  const lc = await conversions(page);
  report(lc.length === 2 && lc.some((x) => x.startsWith('AW-10892413752/')) && lc.some((x) => x.startsWith('AW-18378087640/')), `level mode: Google Ads conversions unchanged (${lc.length}: ${lc.map((x) => x.split('/')[0]).join(' ')})`);
  const dl = await downloaded(page);
  report(dl.bytes.length < fx.forty.length, `level mode: smaller file (${fmt(dl.bytes.length)})`);
  report(errors.length === 0, `level mode: no console errors ${errors.join(' | ')}`);
  // The size tab on /tools/compress/ works too.
  await page.goto(`${base}/tools/compress/?size=300`);
  await page.waitForTimeout(400);
  const m = await page.evaluate(() => [document.querySelector('input[name=compress-mode]:checked')?.value, document.querySelector('input[name=compress-target]:checked')?.value]);
  report(m[0] === 'size' && m[1] === '300000', `?size=300 on /tools/compress/ opens the size tab (${m})`);
  await ctx.close();
}

// ── Home page, footer, sitemap, blog links ──
{
  const { ctx, page } = await newPage();
  await page.goto(`${base}/`);
  const home = await page.evaluate(() => document.querySelectorAll('a[href="/tools/compress-pdf-to-size/"]').length);
  report(home >= 1, `home page links to the tool (${home})`);
  const footer = await page.evaluate(() => !!document.querySelector('footer a[href="/tools/compress-pdf-to-size/"]'));
  report(footer, 'footer links to the tool');
  for (const slug of ['compress-pdf-size', 'send-large-pdf-email']) {
    await page.goto(`${base}/blog/${slug}/`);
    const n = await page.evaluate(() => [...document.querySelectorAll('a')].filter((a) => (a.getAttribute('href') ?? '').startsWith('/tools/compress-pdf-to-size/')).length);
    report(n >= 1, `blog ${slug} links to the tool (${n})`);
  }
  const sm = await (await page.request.get(`${base}/sitemap-0.xml`)).text();
  report(sm.includes('/tools/compress-pdf-to-size/'), 'sitemap lists the tool');
  await ctx.close();
}

// ── Phone 390px ──
{
  const { ctx, page, errors } = await newPage({ ...devices['iPhone 13'] });
  await page.goto(`${base}/tools/compress-pdf-to-size/`);
  await page.waitForTimeout(500);
  await upload(page, 'scan.pdf', fx.scan);
  const over = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  report(over <= 0, `phone: no horizontal scroll (${over})`);
  const tabs = await page.evaluate(() => [...document.querySelectorAll('.cmp-tab')].map((t) => Math.round(t.getBoundingClientRect().height)));
  report(tabs.length === 2 && tabs.every((h) => h >= 40), `phone: two tabs, tap-sized (${tabs})`);
  if (shots) await page.screenshot({ path: `${shots}/phone-options.png`, fullPage: true });
  await page.click('label:has(input[value="500000"])');
  await start(page);
  report(await waitResult(page), 'phone: 15MB scan → 500KB finished');
  const r = await page.evaluate(() => window.__compressToSize);
  report(r?.status === 'ok' && r.size <= 500000, `phone: ${fmt(r?.size ?? 0)} ≤ 500 KB in ${r?.attempts} attempts`);
  if (shots) await page.screenshot({ path: `${shots}/phone-result.png`, fullPage: true });
  report(errors.length === 0, `phone: no console errors ${errors.join(' | ')}`);
  await ctx.close();
}

await browser.close();

console.log('\n| الحالة | الأصلي | المطلوب | الناتج | النتيجة | المحاولات | الوقت | الإعدادات |');
console.log('|---|---|---|---|---|---|---|---|');
for (const r of table) {
  const s = r.settings ? `${r.settings.dpi} DPI، جودة ${Math.round(r.settings.quality * 100)}%${r.settings.grayscale ? '، أبيض وأسود' : ''}` : '—';
  console.log(`| ${r.label} (${r.pages} ص) | ${fmt(r.original)} | ${fmt(r.target)} | ${fmt(r.result)} | ${r.status} | ${r.attempts} | ${(r.ms / 1000).toFixed(1)} ث | ${s} |`);
}
console.log(failed ? '\nSOME CHECKS FAILED' : '\nALL CHECKS PASSED');
process.exit(failed ? 1 : 0);
