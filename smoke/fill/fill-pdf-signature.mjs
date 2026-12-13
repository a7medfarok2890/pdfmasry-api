// End-to-end check for the fill-pdf signature: draw it (mouse on desktop,
// finger on a 390px phone), place it in the form's signature box, move it,
// resize it from its corner, download, and check the PDF has the drawing at
// the same place and size as the preview, with a transparent background.
//
// Usage (needs Playwright with Chromium):
//   node scripts/e2e/fill-pdf-signature.mjs http://localhost:4321
//   PW_CHANNEL=chromium node scripts/e2e/fill-pdf-signature.mjs <url>   # full Chromium instead of the headless shell
import { chromium, devices } from 'playwright';
import { PDFDocument, PDFName, PDFRawStream, rgb } from 'pdf-lib';
import { getDocument, OPS } from 'pdfjs-dist/legacy/build/pdf.mjs';
import { mkdtempSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const base = (process.argv[2] ?? 'http://localhost:4321').replace(/\/$/, '');
const out = process.env.SHOTS ?? mkdtempSync(join(tmpdir(), 'fill-sig-'));
const W = 595.28;
const H = 841.89;
const sigBox = { x: 40, y: 420, w: 520, h: 54 }; // top-left origin, points
const TOL_PT = 0.5;

async function makeFixture() {
  const doc = await PDFDocument.create();
  const page = doc.addPage([W, H]);
  page.drawRectangle({ x: sigBox.x, y: H - sigBox.y - sigBox.h, width: sigBox.w, height: sigBox.h, borderColor: rgb(0, 0, 0), borderWidth: 1.2 });
  const path = join(out, 'form.pdf');
  writeFileSync(path, await doc.save());
  return path;
}

/** Where pdf.js paints each image: [x, yTop, width, height] in points with a top-left origin. */
async function imagePlacements(path) {
  const pdf = await getDocument({ data: new Uint8Array(readFileSync(path)), verbosity: 0 }).promise;
  const page = await pdf.getPage(1);
  const { fnArray, argsArray } = await page.getOperatorList();
  let ctm = [1, 0, 0, 1, 0, 0];
  const stack = [];
  const placed = [];
  const mul = (m, c) => [m[0] * c[0] + m[1] * c[2], m[0] * c[1] + m[1] * c[3], m[2] * c[0] + m[3] * c[2], m[2] * c[1] + m[3] * c[3], m[4] * c[0] + m[5] * c[2] + c[4], m[4] * c[1] + m[5] * c[3] + c[5]];
  fnArray.forEach((fn, i) => {
    if (fn === OPS.save) stack.push(ctm);
    else if (fn === OPS.restore) ctm = stack.pop() ?? ctm;
    else if (fn === OPS.transform) ctm = mul(argsArray[i], ctm);
    else if (fn === OPS.paintImageXObject) placed.push([ctm[4], H - (ctm[5] + ctm[3]), ctm[0], ctm[3]]);
  });
  return placed;
}

async function hasSoftMask(path) {
  const doc = await PDFDocument.load(readFileSync(path));
  return doc.context.enumerateIndirectObjects().some(([, obj]) => obj instanceof PDFRawStream && obj.dict.get(PDFName.of('Subtype'))?.toString() === '/Image' && obj.dict.has(PDFName.of('SMask')));
}

const fixture = await makeFixture();
const browser = await chromium.launch(process.env.PW_CHANNEL ? { channel: process.env.PW_CHANNEL } : {});
let failed = false;
const report = (ok, msg) => {
  if (!ok) failed = true;
  console.log(`${ok ? 'PASS' : 'FAIL'} ${msg}`);
};

for (const [vp, opts] of [
  ['desktop', { viewport: { width: 1280, height: 900 } }],
  ['phone 390px', { ...devices['iPhone 13'] }],
]) {
  const touch = vp !== 'desktop';
  const ctx = await browser.newContext({ ...opts, acceptDownloads: true });
  await ctx.addInitScript(() => {
    try { localStorage.setItem('pdfmasry_cookie_consent_v2', JSON.stringify({ analytics: false, ads: false, clarity: false, ts: Date.now() })); } catch {}
  });
  const page = await ctx.newPage();
  await page.route('**/*', (r) => (/googletagmanager|google-analytics|doubleclick|googlesyndication|facebook|clarity/.test(r.request().url()) ? r.abort() : r.continue()));
  const cdp = touch ? await ctx.newCDPSession(page) : null;
  const slug = vp.replace(/\W+/g, '-');

  // A drag: mouse on desktop, a real touch sequence (pointerType "touch") on the phone.
  const drag = async (points) => {
    if (!touch) {
      await page.mouse.move(points[0][0], points[0][1]);
      await page.mouse.down();
      for (const [x, y] of points.slice(1)) await page.mouse.move(x, y, { steps: 3 });
      await page.mouse.up();
    } else {
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x: points[0][0], y: points[0][1] }] });
      for (const [x, y] of points.slice(1)) await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x, y }] });
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
    }
    await page.waitForTimeout(250);
  };
  const tap = async (x, y) => (touch ? page.touchscreen.tap(x, y) : page.mouse.click(x, y));
  const sigRectPt = () =>
    page.evaluate((W) => {
      const img = document.querySelector('.pf-box-image img');
      if (!img) return null;
      const ov = document.querySelector('#pf-overlay').getBoundingClientRect();
      const k = ov.width / W;
      const r = img.getBoundingClientRect();
      return [(r.left - ov.left) / k, (r.top - ov.top) / k, r.width / k, r.height / k];
    }, W);

  await page.goto(`${base}/tools/fill-pdf/`);
  await page.setInputFiles('#pf-file-input', fixture);
  await page.waitForSelector('#pf-editor:not(.hidden)');
  await page.waitForTimeout(1200);

  // 1. Draw.
  await page.locator('[data-tool="signature"]').click();
  report(await page.locator('#pf-sig-dialog').isVisible(), `[${vp}] the signature pad opens`);
  report(await page.locator('#pf-sig-use').isDisabled(), `[${vp}] "use" waits until something is drawn`);
  const pad = await page.locator('#pf-sig-canvas').boundingBox();
  const at = (fx, fy) => [pad.x + pad.width * fx, pad.y + pad.height * fy];
  const stroke = [];
  for (let i = 0; i <= 24; i++) stroke.push(at(0.15 + i * 0.028, 0.55 - 0.25 * Math.sin(i / 2.5)));
  await drag(stroke);
  await drag([at(0.55, 0.35), at(0.6, 0.6), at(0.7, 0.4), at(0.85, 0.55)]);
  // No screenshot here on the phone: taking one while touch is emulated upsets it (later taps stop producing clicks).
  if (!touch) await page.screenshot({ path: join(out, `sig-pad-${slug}.png`) });
  report(await page.locator('#pf-sig-use').isEnabled(), `[${vp}] drawing with ${touch ? 'a finger' : 'the mouse'} leaves ink`);
  await page.locator('#pf-sig-use').click();
  report(!(await page.locator('#pf-sig-dialog').isVisible()), `[${vp}] the pad closes after "use"`);
  report((await page.locator('[data-tool="signature"]').getAttribute('aria-pressed')) === 'true', `[${vp}] then waits for a tap to place it`);

  // 2. Place it by tapping inside the signature box.
  const canvasBox = await page.locator('#pf-canvas').boundingBox();
  const k = canvasBox.width / W;
  await page.locator('#pf-canvas').evaluate((c, y) => {
    const r = c.getBoundingClientRect();
    scrollBy({ top: r.top + y * (r.width / 595.28) - innerHeight / 2, behavior: 'instant' });
  }, sigBox.y);
  await page.waitForTimeout(400);
  const cb = await page.locator('#pf-canvas').boundingBox();
  const tx = cb.x + (sigBox.x + 200) * k;
  const ty = cb.y + (sigBox.y + sigBox.h / 2) * k;
  await tap(tx, ty);
  await page.waitForTimeout(400);
  let r = await sigRectPt();
  report(!!r, `[${vp}] tapping the signature box places the signature`);
  if (!r) {
    await ctx.close();
    continue;
  }
  const inside = r[0] >= sigBox.x - 0.5 && r[1] >= sigBox.y - 0.5 && r[0] + r[2] <= sigBox.x + sigBox.w + 0.5 && r[1] + r[3] <= sigBox.y + sigBox.h + 0.5;
  report(inside, `[${vp}] it fits inside the box (${r.map((v) => v.toFixed(1)).join(', ')} in a box at ${sigBox.x}, ${sigBox.y}, ${sigBox.w}×${sigBox.h})`);
  const aspect = r[3] / r[2];

  // 3. Move it by dragging the drawing itself.
  const before = r;
  let img = await page.locator('.pf-box-image img').boundingBox();
  await drag([[img.x + img.width / 2, img.y + img.height / 2], [img.x + img.width / 2 + 20, img.y + img.height / 2 + 6], [img.x + img.width / 2 + 40, img.y + img.height / 2 + 12]]);
  r = await sigRectPt();
  const moved = [(r[0] - before[0]) * k, (r[1] - before[1]) * k];
  report(Math.abs(moved[0] - 40) < 1.5 && Math.abs(moved[1] - 12) < 1.5, `[${vp}] dragging moves it with the ${touch ? 'finger' : 'mouse'} (moved ${moved[0].toFixed(1)}, ${moved[1].toFixed(1)} px for 40, 12)`);

  // 4. Resize it from the corner; proportions are kept.
  const handle = await page.locator('.pf-box-image .pf-box-resize').boundingBox();
  const hx = handle.x + handle.width / 2;
  const hy = handle.y + handle.height / 2;
  await drag([[hx, hy], [hx + 30, hy + 5], [hx + 60, hy + 10]]);
  const resized = await sigRectPt();
  report(resized[2] > r[2] + 20 / k && Math.abs(resized[3] / resized[2] - aspect) < 0.01, `[${vp}] the corner handle resizes it and keeps its proportions (width ${r[2].toFixed(1)} → ${resized[2].toFixed(1)} pt, height/width ${aspect.toFixed(3)} → ${(resized[3] / resized[2]).toFixed(3)})`);
  await page.locator('#pf-canvas-wrap').screenshot({ path: join(out, `sig-preview-${slug}.png`) });

  // 5. Download and compare with the PDF.
  const download = page.waitForEvent('download', { timeout: 15000 }).catch(() => null);
  await page.locator('#pf-download-btn').click();
  const dl = await download;
  report(!!dl, `[${vp}] the file downloads`);
  if (!dl) {
    await ctx.close();
    continue;
  }
  const pdfPath = join(out, `sig-${slug}.pdf`);
  await dl.saveAs(pdfPath);
  const placed = await imagePlacements(pdfPath);
  const p = placed[0];
  const d = p ? p.map((v, i) => v - resized[i]) : [];
  report(placed.length === 1 && d.every((v) => Math.abs(v) <= TOL_PT), `[${vp}] the PDF has the signature at the same place and size (Δx ${d[0]?.toFixed(2)}, Δy ${d[1]?.toFixed(2)}, Δw ${d[2]?.toFixed(2)}, Δh ${d[3]?.toFixed(2)} pt; limit ${TOL_PT})`);
  report(await hasSoftMask(pdfPath), `[${vp}] the signature keeps its transparent background (image has a soft mask)`);
  await ctx.close();
}

await browser.close();
console.log(`files in ${out}`);
process.exit(failed ? 1 : 0);
