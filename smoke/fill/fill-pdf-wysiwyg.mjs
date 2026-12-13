// End-to-end check for /tools/fill-pdf/: what the visitor sees in the
// preview must be where the text lands in the downloaded PDF.
//
// Usage (needs Playwright with Chromium, e.g. `npm i -D playwright && npx playwright install chromium`):
//   npm run build && npx astro preview --port 4321 &
//   node scripts/e2e/fill-pdf-wysiwyg.mjs http://localhost:4321
//
// For a desktop and a 390px phone viewport it builds a small form, taps two
// table cells and an underline, types Arabic / digits / English, fills an
// AcroForm field with Arabic, downloads the result, then compares every line
// of text in the preview with the same line in the PDF (read with pdf.js).
// Fails when any edge or baseline is off by more than 1.5 screen pixels, or
// when a download doesn't happen.
import { chromium, devices } from 'playwright';
import { PDFDocument, rgb } from 'pdf-lib';
import { getDocument } from 'pdfjs-dist/legacy/build/pdf.mjs';
import { mkdtempSync, writeFileSync, readFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const base = (process.argv[2] ?? 'http://localhost:4321').replace(/\/$/, '');
const ASCENT = 1.303; // public/fonts/cairo-fill.ttf, same as FILL_FONT_METRICS
const TOLERANCE_PX = 1.5;
const dir = mkdtempSync(join(tmpdir(), 'fill-pdf-'));
import { mkdirSync } from 'node:fs';
mkdirSync('shots', { recursive: true });

// A4 form: two table rows (label cell on the right), an underline, and one AcroForm field.
const W = 595.28;
const H = 841.89;
const rows = [
  { y: 100, h: 26 },
  { y: 126, h: 26 },
];
const valueCell = { x: 40, w: 370 };
const underline = { x: 40, y: 220, w: 480 };
const field = { x: 40, y: 260, w: 370, h: 22 };

async function makeFixture() {
  const doc = await PDFDocument.create();
  const page = doc.addPage([W, H]);
  const line = (x1, y1, x2, y2) => page.drawLine({ start: { x: x1, y: H - y1 }, end: { x: x2, y: H - y2 }, thickness: 1.2, color: rgb(0, 0, 0) });
  for (const r of rows) {
    line(valueCell.x, r.y, 555, r.y);
    line(valueCell.x, r.y + r.h, 555, r.y + r.h);
    for (const x of [valueCell.x, valueCell.x + valueCell.w, 555]) line(x, r.y, x, r.y + r.h);
  }
  line(underline.x, underline.y, underline.x + underline.w, underline.y);
  doc.getForm().createTextField('city').addToPage(page, { x: field.x, y: H - field.y - field.h, width: field.w, height: field.h, borderWidth: 1 });
  const path = join(dir, 'form.pdf');
  writeFileSync(path, await doc.save());
  return path;
}

async function pdfLines(path) {
  const pdf = await getDocument({ data: new Uint8Array(readFileSync(path)), useSystemFonts: false, verbosity: 0 }).promise;
  const page = await pdf.getPage(1);
  const { items } = await page.getTextContent();
  const lines = [];
  for (const it of items) {
    if (!it.str.trim()) continue;
    const baseline = H - it.transform[5];
    const x0 = it.transform[4];
    const x1 = x0 + it.width;
    const same = lines.find((l) => Math.abs(l.baseline - baseline) < 0.5 && x0 <= l.x1 + 6 && x1 >= l.x0 - 6);
    if (same) {
      same.x0 = Math.min(same.x0, x0);
      same.x1 = Math.max(same.x1, x1);
    } else {
      lines.push({ baseline, x0, x1 });
    }
  }
  return lines;
}

const fixture = await makeFixture();
const browser = await chromium.launch();
let failed = false;

for (const [vp, opts] of [
  ['desktop', { viewport: { width: 1280, height: 900 } }],
  ['phone 390px', { ...devices['iPhone 13'] }],
]) {
  const ctx = await browser.newContext({ ...opts, acceptDownloads: true });
  const page = await ctx.newPage();
  await page.route('**/*', (r) => (/googletagmanager|google-analytics|doubleclick|googlesyndication|facebook|clarity/.test(r.request().url()) ? r.abort() : r.continue()));
  await page.goto(`${base}/tools/fill-pdf/`);
  await page.getByRole('button', { name: 'الضروري فقط' }).click({ timeout: 3000 }).catch(() => {});
  await page.setInputFiles('#pf-file-input', fixture);
  await page.waitForSelector('#pf-editor:not(.hidden)');
  await page.waitForTimeout(1200);

  const tap = async (xPt, yPt) => {
    await page.locator('#pf-canvas').evaluate((c, y) => {
      const r = c.getBoundingClientRect();
      const t = r.top + y * (r.width / 595.28);
      if (t < 120 || t > innerHeight - 80) scrollBy(0, t - innerHeight / 2);
    }, yPt);
    await page.waitForTimeout(600);
    const bb = await page.locator('#pf-canvas').boundingBox();
    const s = bb.width / W;
    const [x, y] = [bb.x + xPt * s, bb.y + yPt * s];
    if (opts.viewport?.width === 1280) await page.mouse.click(x, y);
    else await page.touchscreen.tap(x, y);
    await page.waitForTimeout(300);
  };
  const entries = [
    [valueCell.x + valueCell.w * 0.6, rows[0].y + rows[0].h / 2, 'أحمد فاروق'],
    [valueCell.x + valueCell.w * 0.6, rows[1].y + rows[1].h / 2, '01012345678'],
    [underline.x + underline.w * 0.7, underline.y - 8, 'شارع التحرير 12، القاهرة'],
  ];
  for (const [x, y, text] of entries) {
    await tap(x, y);
    await page.keyboard.insertText(text);
    await page.waitForTimeout(300);
  }
  await page.locator('#pf-fields-list input[type=text]').first().fill('القاهرة');
  await page.keyboard.press('Escape');

  const preview = await page.evaluate((ascent) => {
    const ov = document.querySelector('#pf-overlay').getBoundingClientRect();
    const k = ov.width / 595.28;
    const out = [];
    for (const el of document.querySelectorAll('.pf-box-text, .pf-field-line')) {
      const fontPx = parseFloat(getComputedStyle(el).fontSize);
      const range = document.createRange();
      range.selectNodeContents(el);
      for (const q of range.getClientRects()) {
        if (q.width < 1) continue;
        const line = { text: el.textContent, baseline: (q.top - ov.top + ascent * fontPx) / k, x0: (q.left - ov.left) / k, x1: (q.right - ov.left) / k };
        const same = out.find((l) => l.text === line.text && Math.abs(l.baseline - line.baseline) < 0.5);
        if (same) {
          same.x0 = Math.min(same.x0, line.x0);
          same.x1 = Math.max(same.x1, line.x1);
        } else out.push(line);
      }
    }
    return { lines: out, scale: k };
  }, ASCENT);

  await page.locator('#pf-canvas-wrap').screenshot({ path: `shots/${vp.replace(/\W+/g, '-')}-preview.png` });
  const diag = await page.evaluate(() => {
    const el = document.querySelector('.pf-box-text');
    const cs = el ? getComputedStyle(el) : null;
    return { fontsReady: document.fonts.check('16px PdfFill'), status: [...document.fonts].filter((f) => f.family.includes('PdfFill')).map((f) => f.status), family: cs?.fontFamily, size: cs?.fontSize, ua: navigator.userAgent, dpr: devicePixelRatio,
      boxes: [...document.querySelectorAll('.pf-box-text')].map((e) => ({ t: e.textContent, w: e.getBoundingClientRect().width, lines: e.getClientRects().length })) };
  });
  console.log('DIAG', vp, JSON.stringify(diag));
  const download = page.waitForEvent('download', { timeout: 15000 }).catch(() => null);
  await page.locator('#pf-download-btn').click();
  const dl = await download;
  if (!dl) {
    console.log(`FAIL [${vp}] no download: ${await page.locator('#pf-error-box').textContent()}`);
    failed = true;
    await ctx.close();
    continue;
  }
  const out = join(dir, `${vp.replace(/\W+/g, '-')}.pdf`);
  await dl.saveAs(out);
  await dl.saveAs(`shots/${vp.replace(/\W+/g, '-')}.pdf`);
  const pdf = await pdfLines(out);
  const tolPt = TOLERANCE_PX / preview.scale;

  for (const p of preview.lines) {
    const match = pdf
      .filter((l) => l.x0 < p.x1 && l.x1 > p.x0)
      .sort((a, b) => Math.abs(a.baseline - p.baseline) - Math.abs(b.baseline - p.baseline))[0];
    if (!match) {
      console.log(`FAIL [${vp}] "${p.text}" is in the preview but not in the PDF`);
      failed = true;
      continue;
    }
    const d = { left: match.x0 - p.x0, right: match.x1 - p.x1, baseline: match.baseline - p.baseline };
    const worst = Math.max(...Object.values(d).map(Math.abs));
    const ok = worst <= tolPt;
    if (!ok) failed = true;
    console.log(
      `${ok ? 'PASS' : 'FAIL'} [${vp}] "${p.text}": Δleft ${d.left.toFixed(2)}pt, Δright ${d.right.toFixed(2)}pt, Δbaseline ${d.baseline.toFixed(2)}pt (limit ${tolPt.toFixed(2)}pt = ${TOLERANCE_PX}px on screen)`,
    );
  }
  await ctx.close();
}

await browser.close();
process.exit(failed ? 1 : 0);
