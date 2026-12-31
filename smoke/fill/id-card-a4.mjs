// End-to-end check for /tools/id-card-a4/ on desktop and a 390px phone with
// the photos in scripts/e2e/fixtures/idcard: a tilted phone photo (edge
// detection + perspective), an upside-down photo (rotation), an iPhone HEIC,
// a very large PNG made in the browser (~10 MB), the three layouts and ×1.5,
// card size in the PDF measured in mm, JPG at 300 dpi, printing on A4,
// "مسح الصور", GA4 events without image data, and — the main promise — no
// request carrying the photos and nothing stored in the browser.
//
//   LANG=C.UTF-8 node scripts/e2e/id-card-a4.mjs http://localhost:4321
//   (UTF-8 locale: Chromium on Linux needs it to keep the Arabic file name)
import { chromium, devices } from 'playwright';
import { readFileSync, mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { PDFDocument, PDFArray, PDFRef, decodePDFRawStream } from 'pdf-lib';

const base = (process.argv[2] ?? 'http://localhost:4321').replace(/\/$/, '');
const URL_ = `${base}/tools/id-card-a4/`;
const shots = process.env.SHOTS;
if (shots) mkdirSync(shots, { recursive: true });
const here = dirname(fileURLToPath(import.meta.url));
const FX = process.env.IDCARD_FIXTURES ?? join(here, 'fixtures', 'idcard');
// Where the card's corners are in the fixture photos (see make-idcard-fixtures.py).
const TILTED = [[300, 260], [1720, 170], [1800, 1200], [230, 1300]];

let failed = false;
const report = (ok, msg) => {
  if (!ok) failed = true;
  console.log(`${ok ? 'PASS' : 'FAIL'} ${msg}`);
};
const mm = (pt) => (pt * 25.4) / 72;

async function placements(bytes) {
  const doc = await PDFDocument.load(bytes);
  const page = doc.getPage(0);
  const c = page.node.Contents();
  const refs = c instanceof PDFArray ? c.asArray() : [c];
  let text = '';
  for (const r of refs) text += new TextDecoder().decode(decodePDFRawStream(r instanceof PDFRef ? doc.context.lookup(r) : r).decode());
  const re = /1 0 0 1 ([\d.-]+) ([\d.-]+) cm\s+1 0 0 1 0 0 cm\s+([\d.-]+) 0 0 ([\d.-]+) 0 0 cm\s+1 0 0 1 0 0 cm\s+\/Image/g;
  return { size: page.getSize(), cards: [...text.matchAll(re)].map((m) => ({ x: +m[1], y: +m[2], w: +m[3], h: +m[4] })) };
}
function jpegSize(buf) {
  for (let i = 2; i < buf.length; ) {
    if (buf[i] !== 0xff) return null;
    const marker = buf[i + 1];
    const len = buf.readUInt16BE(i + 2);
    if (marker >= 0xc0 && marker <= 0xc3) return { h: buf.readUInt16BE(i + 5), w: buf.readUInt16BE(i + 7) };
    i += 2 + len;
  }
  return null;
}

const browser = await chromium.launch(process.env.PW_CHANNEL ? { channel: process.env.PW_CHANNEL } : {});

for (const [vp, opts] of [
  ['phone 390px', { ...devices['iPhone 13'] }],
  ['desktop', { viewport: { width: 1280, height: 900 } }],
]) {
  const slug = vp.replace(/\W+/g, '-');
  const ctx = await browser.newContext({ ...opts, locale: 'ar', acceptDownloads: true });
  await ctx.addInitScript(() => {
    try { localStorage.setItem('pdfmasry_cookie_consent_v2', JSON.stringify({ analytics: false, ads: false, clarity: false, ts: Date.now() })); } catch {}
    window.__printCalls = 0;
    window.print = () => { window.__printCalls++; };
    // Netlify's deploy-preview toolbar (previews only) floats over the bottom of the screen.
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
  await page.goto(URL_);
  await page.waitForTimeout(800);

  // Every request from here on: the photos must never be sent anywhere.
  const requests = [];
  page.on('request', (r) => requests.push({ method: r.method(), url: r.url(), body: r.postDataBuffer()?.length ?? 0 }));
  const storageBefore = await page.evaluate(async () => ({ ls: Object.keys(localStorage).sort(), dbs: (await indexedDB.databases?.())?.map((d) => d.name) ?? [] }));

  // The one privacy line above the tool (older pages: a box at the top of the tool).
  const promise = page.locator('[data-privacy-badge], #ic-root > p').first();
  const banner = await promise.innerText();
  report(/ما بتترفعش على أي سيرفر/.test(banner) && (await promise.isVisible()), `[${vp}] privacy promise shown above the tool: «${banner.slice(0, 60)}»`);
  // Photo tips shown before the camera opens (not folded away).
  const tips = page.locator('#ic-tips li');
  // Daily copy: checks whichever version is live (the new one shows the tips) until the site merge.
  const NEW = (await tips.count()) > 0;
  if (NEW) {
    const tipText = (await tips.allTextContents()).map((t) => t.trim());
    report(tipText.length === 3 && (await tips.first().isVisible()), `[${vp}] photo tips visible before the camera: ${tipText.join(' / ')}`);
  }
  report(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `[${vp}] no horizontal scrolling`);
  report((await page.getAttribute('.ic-camera[data-side="front"]', 'capture')) === 'environment', `[${vp}] «صوّر» opens the back camera (capture=environment)`);
  if (shots) await page.screenshot({ path: `${shots}/idcard-${slug}-top.png` });

  const dbg = (expr, arg) => page.evaluate(expr, arg);
  const waitCrop = async () => {
    for (let i = 0; i < 400; i++) {
      if (await page.locator('#ic-crop').isVisible()) return true;
      await page.waitForTimeout(150);
    }
    return false;
  };
  const apply = async () => {
    await page.click('#ic-apply');
    await page.waitForTimeout(500);
  };
  /** Mean of a band of rows of the corrected card (small copy). */
  const band = async (side, y0, y1) => {
    const px = await dbg((s) => window.__idcard.cardPixels(s), side);
    const [w, h] = [214, 135];
    let r = 0, g = 0, b = 0, n = 0;
    for (let y = Math.round(y0 * h); y < Math.round(y1 * h); y++) for (let x = 0; x < w; x++) { const i = (y * w + x) * 4; r += px[i]; g += px[i + 1]; b += px[i + 2]; n++; }
    return { r: r / n, g: g / n, b: b / n };
  };
  const isGreenBand = (c) => c.g > c.r + 15 && c.r < 110; // the card's dark green header band

  // ── Front: tilted phone photo through the camera input.
  await page.setInputFiles('.ic-camera[data-side="front"]', join(FX, 'front-tilted.jpg'));
  report(await waitCrop(), `[${vp}] the corner editor opens after taking the photo`);
  let ed = await dbg(() => window.__idcard.editing());
  const err = Math.max(...ed.quad.map((p, i) => Math.hypot(p.x - TILTED[i][0], p.y - TILTED[i][1])));
  report(err < 25 && /كشف حواف البطاقة/.test(await page.locator('#ic-crop-auto').innerText()), `[${vp}] card edges found automatically on the tilted photo (worst corner ${err.toFixed(1)} px off on a ${ed.w}×${ed.h} photo)`);
  const handlesOnScreen = await page.evaluate(() => [...document.querySelectorAll('.ic-handle')].every((h) => { const r = h.getBoundingClientRect(); return r.left >= -1 && r.right <= innerWidth + 1 && r.top >= 0 && r.bottom <= innerHeight; }));
  report(handlesOnScreen, `[${vp}] the four corner handles fit on the screen`);
  // Drag the top-left handle away and back (the editor follows the finger).
  const h0 = await page.locator('.ic-handle[data-i="0"]').boundingBox();
  await page.mouse.move(h0.x + h0.width / 2, h0.y + h0.height / 2);
  await page.mouse.down();
  await page.mouse.move(h0.x + h0.width / 2 + 30, h0.y + h0.height / 2 + 20, { steps: 5 });
  await page.mouse.up();
  const moved = (await dbg(() => window.__idcard.editing())).quad[0];
  report(moved.x > ed.quad[0].x + 20, `[${vp}] dragging a corner moves it (${ed.quad[0].x.toFixed(0)} → ${moved.x.toFixed(0)} px)`);
  await page.click('#ic-detect');
  await page.waitForTimeout(200);
  if (shots) await page.screenshot({ path: `${shots}/idcard-${slug}-crop.png` });
  await apply();
  const flat = readFileSync(join(FX, 'card-front-flat.png')).toString('base64');
  const diff = await page.evaluate(async (b64) => {
    const img = new Image();
    img.src = `data:image/png;base64,${b64}`;
    await img.decode();
    const c = document.createElement('canvas');
    c.width = 214; c.height = 135;
    const x = c.getContext('2d');
    x.drawImage(img, 0, 0, 214, 135);
    const ref = x.getImageData(0, 0, 214, 135).data;
    const got = window.__idcard.cardPixels('front');
    let d = 0;
    for (let i = 0; i < ref.length; i += 4) d += (Math.abs(ref[i] - got[i]) + Math.abs(ref[i + 1] - got[i + 1]) + Math.abs(ref[i + 2] - got[i + 2])) / 3;
    return d / (ref.length / 4);
  }, flat);
  report(diff < 22 && isGreenBand(await band('front', 0, 0.1)), `[${vp}] the straightened front matches the flat card (mean difference ${diff.toFixed(1)} / 255)`);

  // ── Back: upside-down photo, turned twice.
  await page.setInputFiles('.ic-file[data-side="back"]', join(FX, 'back-upside-down.jpg'));
  await waitCrop();
  await page.click('#ic-rotate');
  await page.click('#ic-rotate');
  await page.waitForTimeout(200);
  ed = await dbg(() => window.__idcard.editing());
  await apply();
  const top = await band('back', 0, 0.1);
  const bottom = await band('back', 0.9, 1);
  report(ed.turns === 2 && isGreenBand(top) && !isGreenBand(bottom), `[${vp}] upside-down photo turned 180°: the card's green band is at the top`);
  if (shots) await page.screenshot({ path: `${shots}/idcard-${slug}-slots.png` });

  // ── Layouts, size in mm.
  for (const [layout, n, enlarge] of [['single', 2, false], ['double', 4, false], ['quad', 8, false], ['single', 2, true]]) {
    await page.check(`input[name="ic-layout"][value="${layout}"]`, { force: true });
    if (enlarge) await page.check('#ic-enlarge');
    else if (await page.isEnabled('#ic-enlarge')) await page.uncheck('#ic-enlarge');
    await page.waitForTimeout(200);
    const [dl] = await Promise.all([page.waitForEvent('download'), page.click('#ic-pdf')]);
    const bytes = readFileSync(await dl.path());
    const { size, cards } = await placements(bytes);
    const w = enlarge ? 128.4 : 85.6;
    const h = enlarge ? 81 : 54;
    const exact = cards.every((c) => Math.abs(mm(c.w) - w) < 0.01 && Math.abs(mm(c.h) - h) < 0.01);
    report(dl.suggestedFilename() === 'بطاقة-وش-وضهر.pdf' && Math.abs(mm(size.width) - 210) < 0.01 && Math.abs(mm(size.height) - 297) < 0.01 && cards.length === n && exact,
      `[${vp}] ${layout}${enlarge ? ' ×1.5' : ''}: «${dl.suggestedFilename()}», A4, ${cards.length} cards, each ${mm(cards[0].w).toFixed(2)} × ${mm(cards[0].h).toFixed(2)} mm`);
    if (shots && vp === 'desktop') writeFileSync(`${shots}/idcard-${layout}${enlarge ? '-x1.5' : ''}.pdf`, bytes);
    if (layout === 'double') report(!(await page.isEnabled('#ic-enlarge')), `[${vp}] ×1.5 is off for two copies (doesn't fit A4)`);
  }
  await page.uncheck('#ic-enlarge');
  await page.check('input[name="ic-layout"][value="single"]', { force: true });

  // ── Side by side: each copy a row, front on the right, back on the left, 85.60 × 54.00 mm in the PDF.
  // (Skipped on a page without the option, so this script can run against the live site before it ships.)
  const hasArrange = (await page.locator('input[name="ic-arrange"]').count()) > 0;
  if (hasArrange) {
  await page.check('input[name="ic-arrange"][value="side_by_side"]', { force: true });
  await page.waitForTimeout(200);
  report(!(await page.isEnabled('#ic-enlarge')), `[${vp}] side by side: ×1.5 is off (two enlarged cards don't fit across A4)`);
  if (shots) await page.locator('#ic-sheet-card').screenshot({ path: `${shots}/idcard-${slug}-side-by-side.png` });
  for (const [layout, n] of [['single', 2], ['double', 4], ['quad', 8]]) {
    await page.check(`input[name="ic-layout"][value="${layout}"]`, { force: true });
    await page.waitForTimeout(200);
    const [dl] = await Promise.all([page.waitForEvent('download'), page.click('#ic-pdf')]);
    const bytes = readFileSync(await dl.path());
    const { size, cards } = await placements(bytes);
    const exact = cards.every((c) => mm(c.w).toFixed(2) === '85.60' && mm(c.h).toFixed(2) === '54.00');
    const margin = Math.min(...cards.flatMap((c) => [mm(c.x), mm(size.width - c.x - c.w), mm(c.y), mm(size.height - c.y - c.h)]));
    // Drawn per row as front then back; PDF x grows to the right, so the front sits right of the back.
    let rowsOk = cards.length === n;
    for (let i = 0; i + 1 < cards.length; i += 2) rowsOk &&= cards[i].y === cards[i + 1].y && cards[i].x > cards[i + 1].x + cards[i + 1].w && Math.abs(mm(cards[i].x - cards[i + 1].x - cards[i + 1].w) - 5) < 0.01;
    report(exact && rowsOk && margin >= 10 && Math.abs(mm(size.width) - 210) < 0.01,
      `[${vp}] side by side ${layout}: ${cards.length} cards in ${cards.length / 2} row(s), front right of back 5 mm apart, each ${mm(cards[0].w).toFixed(2)} × ${mm(cards[0].h).toFixed(2)} mm, ≥ ${margin.toFixed(1)} mm from the page edge`);
    if (shots && vp === 'desktop') writeFileSync(`${shots}/idcard-side-by-side-${layout}.pdf`, bytes);
  }
  await page.check('input[name="ic-layout"][value="single"]', { force: true });
  {
    const [sj] = await Promise.all([page.waitForEvent('download'), page.click('#ic-jpg')]);
    const sjs = jpegSize(readFileSync(await sj.path()));
    report(sjs?.w === 2480 && sjs?.h === 3508, `[${vp}] side by side JPG: ${sjs?.w}×${sjs?.h} px = A4 at 300 dpi`);
  }
  // Previews keep the events on window.__idcardEvents; on pdfmasry.com they only go to GA4, through
  // the page's own gtag (dataLayer), so read them there.
  const lay = await page.evaluate(() => {
    const seen = (window.__idcardEvents || []).filter((e) => e.name === 'idcard_layout').map((e) => e.params.layout);
    if (seen.length) return seen;
    return (window.dataLayer || []).filter((x) => x && x[0] === 'event' && x[1] === 'idcard_layout').map((x) => x[2] && x[2].layout);
  });
  report(lay.length === 2 && lay[0] === 'stacked' && lay[1] === 'side_by_side', `[${vp}] idcard_layout sent once per arrangement used (${lay.join(', ')})`);
  // Where visitors get to: each step once, in order (counted in /stats as the tool's funnel).
  const steps = await page.evaluate(() => {
    const seen = (window.__idcardEvents || []).filter((e) => e.name === 'idcard_step').map((e) => e.params.step);
    if (seen.length) return seen;
    return (window.dataLayer || []).filter((x) => x && x[0] === 'event' && x[1] === 'idcard_step').map((x) => x[2] && x[2].step);
  });
  if (NEW) report(steps.join(',') === 'upload,corners,preview,download', `[${vp}] idcard_step once each, in order (${steps.join(' → ')})`);
  await page.check('input[name="ic-arrange"][value="stacked"]', { force: true });
  await page.waitForTimeout(200);
  } else console.log(`INFO [${vp}] no «جنب بعض» option on this page yet: side-by-side checks skipped`);

  // ── JPG and print.
  const [jdl] = await Promise.all([page.waitForEvent('download'), page.click('#ic-jpg')]);
  const jpg = readFileSync(await jdl.path());
  const js = jpegSize(jpg);
  report(jdl.suggestedFilename() === 'بطاقة-وش-وضهر.jpg' && js?.w === 2480 && js?.h === 3508, `[${vp}] JPG «${jdl.suggestedFilename()}»: ${js?.w}×${js?.h} px = A4 at 300 dpi (${Math.round(jpg.length / 1024)} KB)`);
  await page.click('#ic-print');
  for (let i = 0; i < 60 && !(await page.evaluate(() => window.__printCalls > 0)); i++) await page.waitForTimeout(100);
  await page.evaluate(() => document.body.classList.add('ic-printing'));
  const printed = await PDFDocument.load(await page.pdf({ preferCSSPageSize: true, printBackground: true }));
  await page.evaluate(() => document.body.classList.remove('ic-printing'));
  const ps = printed.getPage(0).getSize();
  report(printed.getPageCount() === 1 && Math.abs(mm(ps.width) - 210) < 1 && Math.abs(mm(ps.height) - 297) < 1, `[${vp}] print: one A4 page (${mm(ps.width).toFixed(0)} × ${mm(ps.height).toFixed(0)} mm)`);
  if (shots) {
    await page.locator('#ic-sheet-card').scrollIntoViewIfNeeded();
    await page.screenshot({ path: `${shots}/idcard-${slug}-sheet.png` });
  }

  // ── Black and white, brightness.
  await page.check('#ic-gray');
  await page.waitForTimeout(200);
  const g = await band('front', 0.3, 0.7);
  report(Math.abs(g.r - g.g) < 1 && Math.abs(g.g - g.b) < 1, `[${vp}] black and white: grey pixels (r ${g.r.toFixed(0)}, g ${g.g.toFixed(0)}, b ${g.b.toFixed(0)})`);
  await page.uncheck('#ic-gray');

  // ── HEIC from an iPhone (decoded in the page) and a very large PNG.
  await page.setInputFiles('.ic-file[data-side="front"]', join(FX, 'front-iphone.heic')).catch(() => {});
  // The front slot shows "صورة تانية" now; its hidden file input still takes the file.
  const heicOpened = await waitCrop();
  ed = heicOpened ? await dbg(() => window.__idcard.editing()) : null;
  const heicErr = ed ? Math.max(...ed.quad.map((p, i) => Math.hypot(p.x - TILTED[i][0], p.y - TILTED[i][1]))) : 1e9;
  report(heicOpened && heicErr < 25, `[${vp}] iPhone HEIC opens in the page (${ed?.w}×${ed?.h}), edges found (${heicErr.toFixed(1)} px)`);
  if (heicOpened) await apply();
  const bigPng = await page.evaluate(async (b64) => {
    const img = new Image();
    img.src = `data:image/jpeg;base64,${b64}`;
    await img.decode();
    const c = document.createElement('canvas');
    c.width = 4000; c.height = 3000;
    const x = c.getContext('2d');
    x.drawImage(img, 0, 0, 4000, 3000);
    const d = x.getImageData(0, 0, 4000, 3000);
    let s = 1;
    for (let i = 0; i < d.data.length; i += 4) { s = (s * 16807) % 2147483647; const n = (s % 5) - 2; d.data[i] += n; d.data[i + 1] += n; d.data[i + 2] -= n; }
    x.putImageData(d, 0, 0);
    const blob = await new Promise((r) => c.toBlob(r, 'image/png'));
    const buf = new Uint8Array(await blob.arrayBuffer());
    let bin = '';
    for (let i = 0; i < buf.length; i += 0x8000) bin += String.fromCharCode(...buf.subarray(i, i + 0x8000));
    return btoa(bin);
  }, readFileSync(join(FX, 'front-tilted.jpg')).toString('base64'));
  const bigBuf = Buffer.from(bigPng, 'base64');
  const t0 = Date.now();
  await page.setInputFiles('.ic-file[data-side="front"]', { name: 'big-photo.png', mimeType: 'image/png', buffer: bigBuf });
  const bigOpened = await waitCrop();
  ed = bigOpened ? await dbg(() => window.__idcard.editing()) : null;
  report(bigOpened && (NEW ? ed.w * ed.h === 4000 * 3000 : Math.max(ed.w, ed.h) === 3000), `[${vp}] large PNG (${(bigBuf.length / 1e6).toFixed(1)} MB, 4000×3000) opens in ${((Date.now() - t0) / 1000).toFixed(1)} s, kept at ${ed?.w}×${ed?.h}${NEW ? ' (whole: no shrinking before the crop)' : ' (old version: 3000 px)'}`);
  if (bigOpened) await apply();

  // ── GA4: tool name and method only.
  const ev = await page.evaluate(() => (window.__toolEvents || []).map((e) => ({ name: e.name, ...e.params })).concat((window.dataLayer || []).filter((a) => a && a[0] === 'event' && /^tool_/.test(a[1])).map((a) => ({ name: a[1], ...(a[2] || {}) }))));
  const keys = [...new Set(ev.flatMap((e) => Object.keys(e)))].sort();
  report(ev.filter((e) => e.name === 'tool_upload').length === 1 && ev.filter((e) => e.name === 'tool_success').length === 1 && ['pdf', 'jpg', 'print'].every((m) => ev.some((e) => e.name === 'tool_download' && e.method === m)) && ev.every((e) => e.tool_name === 'id-card-a4') && keys.join(',') === 'method,name,processing_side,tool_name',
    `[${vp}] GA4: ${ev.map((e) => e.name + (e.method ? `(${e.method})` : '')).join(', ')} — fields: ${keys.join(', ')}`);

  // ── Clear.
  await page.click('#ic-clear');
  await page.waitForTimeout(200);
  const cleared = await page.evaluate(() => ({ f: window.__idcard.side('front'), b: window.__idcard.side('back'), pdf: document.getElementById('ic-pdf').disabled }));
  report(!cleared.f && !cleared.b && cleared.pdf && (await page.locator('.ic-slot[data-side="front"] .ic-empty').isVisible()), `[${vp}] «مسح الصور» removes both photos from the page`);

  // ── Privacy: nothing sent, nothing stored.
  const storageAfter = await page.evaluate(async () => ({ ls: Object.keys(localStorage).sort(), ss: Object.keys(sessionStorage), dbs: (await indexedDB.databases?.())?.map((d) => d.name) ?? [] }));
  // A photo could only leave in a request body or a (very long) URL. GET requests for the site's own files and
  // for the footer's badge images (loaded when the page scrolls) carry neither.
  const sent = requests.filter((r) => r.method !== 'GET' || r.body > 0 || r.url.length > 1500 || /^(blob|data):/.test(r.url));
  const hosts = [...new Set(requests.map((r) => new URL(r.url).host))];
  report(sent.length === 0, `[${vp}] no request sent the photos: ${requests.length} requests after the first photo, all plain GETs without a body (hosts: ${hosts.join(', ')})${sent.length ? ' — SENT: ' + sent.map((r) => `${r.method} ${r.url.slice(0, 80)}`).join(' | ') : ''}`);
  // Only the arrangement word may be added (never a photo).
  const arrangeSaved = await page.evaluate(() => localStorage.getItem('pdfmasry_idcard_arrangement'));
  const lsExtra = storageAfter.ls.filter((k) => !storageBefore.ls.includes(k));
  report(lsExtra.every((k) => k === 'pdfmasry_idcard_arrangement') && [null, 'stacked', 'side_by_side'].includes(arrangeSaved) && storageAfter.ss.length === 0 && JSON.stringify(storageAfter.dbs) === JSON.stringify(storageBefore.dbs),
    `[${vp}] no photo stored in the browser (localStorage: only the arrangement «${arrangeSaved}» added, IndexedDB ${storageAfter.dbs.length} database(s))`);
  // The arrangement is remembered for next time.
  if (hasArrange) {
    await page.check('input[name="ic-arrange"][value="side_by_side"]', { force: true });
    await page.reload();
    await page.waitForTimeout(500);
    report(await page.isChecked('input[name="ic-arrange"][value="side_by_side"]'), `[${vp}] «جنب بعض» is still chosen after reloading the page`);
    await page.check('input[name="ic-arrange"][value="stacked"]', { force: true });
  }
  report(errors.length === 0, `[${vp}] no errors in the console${errors.length ? ': ' + errors.slice(0, 2).join(' | ') : ''}`);
  await ctx.close();
}
await browser.close();
process.exit(failed ? 1 : 0);
