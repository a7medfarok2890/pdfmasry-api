// The "before" preview on every upload tool: after choosing a file, a PDF shows
// in Chrome's PDF viewer (an iframe on a blob: URL, which the CSP's frame-src
// must allow) and an image shows as an <img>. For each tool it checks that
// there is no CSP error and, for PDFs, that the page really draws: the
// screenshot of the preview has the viewer's dark frame and the black
// "PREVIEW" text on a white page. Needs a Chromium with the PDF viewer
// (PW_CHANNEL=chromium, the default here); the headless shell has none, and
// older Playwright builds (1.49) do not capture the viewer in screenshots, so
// run it with a recent one (checked with 1.63).
//
//   node scripts/e2e/pdf-preview.mjs https://pdfmasry.com
import { chromium } from 'playwright';
import { mkdirSync } from 'node:fs';
import { PDFDocument, StandardFonts } from 'pdf-lib';

const base = (process.argv[2] ?? 'http://localhost:4321').replace(/\/$/, '');
const shots = process.env.SHOTS;
if (shots) mkdirSync(shots, { recursive: true });
const PDF_TOOLS = [
  'merge', 'split', 'compress', 'compress-pdf-to-size', 'pdf-to-word', 'pdf-to-excel', 'pdf-to-image', 'protect',
  'unlock', 'watermark', 'page-numbers', 'rotate', 'delete-pages', 'pdf-info', 'extract-pages',
];
// reorder-pages shows page thumbnails (pdf.js → data: images) instead of the iframe.
const THUMB_TOOLS = ['reorder-pages'];
const IMAGE_TOOLS = ['image-to-pdf', 'ocr'];

let failed = false;
const report = (ok, msg) => {
  if (!ok) failed = true;
  console.log(`${ok ? 'PASS' : 'FAIL'} ${msg}`);
};

const doc = await PDFDocument.create();
const font = await doc.embedFont(StandardFonts.Helvetica);
doc.addPage([400, 300]).drawText('PREVIEW', { x: 30, y: 180, size: 70, font });
const pdf = Buffer.from(await doc.save());
doc.addPage([400, 300]).drawText('PAGE 2', { x: 30, y: 180, size: 70, font });
const pdf2 = Buffer.from(await doc.save()); // reorder-pages needs two pages

const browser = await chromium.launch({ channel: process.env.PW_CHANNEL ?? 'chromium' });
const csp = await (await fetch(`${base}/tools/merge/`)).headers.get('content-security-policy');
const frameSrc = /frame-src ([^;]*)/.exec(csp ?? '')?.[1] ?? '';
report(/(^|\s)blob:(\s|$)/.test(frameSrc), `CSP frame-src allows blob: (${frameSrc})`);

// A PNG for the image tools, drawn in a blank page (no site CSP there).
const scratch = await browser.newPage();
const png = Buffer.from(
  await scratch.evaluate(() => {
    const c = document.createElement('canvas');
    c.width = 300;
    c.height = 200;
    const g = c.getContext('2d');
    g.fillStyle = '#fff';
    g.fillRect(0, 0, 300, 200);
    g.fillStyle = '#000';
    g.font = 'bold 48px sans-serif';
    g.fillText('IMAGE', 60, 120);
    return c.toDataURL('image/png').split(',')[1];
  }),
  'base64',
);
// Share of dark-grey (viewer frame), white (page) and black (text) pixels in a screenshot.
const pixels = (buf) =>
  scratch.evaluate(async (b64) => {
    const img = new Image();
    img.src = `data:image/png;base64,${b64}`;
    await img.decode();
    const c = document.createElement('canvas');
    c.width = img.width;
    c.height = img.height;
    const g = c.getContext('2d');
    g.drawImage(img, 0, 0);
    const d = g.getImageData(0, 0, c.width, c.height).data;
    let frame = 0, white = 0, black = 0;
    for (let i = 0; i < d.length; i += 4) {
      const [r, gg, b] = [d[i], d[i + 1], d[i + 2]];
      if (Math.abs(r - 40) < 12 && Math.abs(gg - 40) < 12 && Math.abs(b - 40) < 12) frame++;
      else if (r > 245 && gg > 245 && b > 245) white++;
      else if (r < 30 && gg < 30 && b < 30) black++;
    }
    const n = d.length / 4;
    return { frame: frame / n, white: white / n, black: black / n };
  }, buf.toString('base64'));

const ctx = await browser.newContext({ viewport: { width: 1280, height: 1000 }, locale: 'ar' });
await ctx.addInitScript(() => {
  try { localStorage.setItem('pdfmasry_cookie_consent_v2', JSON.stringify({ analytics: false, ads: false, clarity: false, ts: Date.now() })); } catch {}
  document.addEventListener('DOMContentLoaded', () => {
    const st = document.createElement('style');
    st.textContent = 'iframe[title="Netlify Drawer"], [data-netlify-deploy-id], netlify-drawer { display: none !important; }';
    document.head.appendChild(st);
  });
});
await ctx.route('**/*', (r) => (/googletagmanager|google-analytics|doubleclick|googlesyndication|facebook|clarity/.test(r.request().url()) ? r.abort() : r.continue()));

for (const id of [...PDF_TOOLS, ...THUMB_TOOLS, ...IMAGE_TOOLS]) {
  const isPdf = PDF_TOOLS.includes(id) || THUMB_TOOLS.includes(id);
  const page = await ctx.newPage();
  const cspErrors = [];
  // app.netlify.com is the deploy-preview toolbar (previews only), not the site.
  page.on('console', (m) => { if (m.type() === 'error' && /Content Security Policy|Refused to/.test(m.text()) && !/app\.netlify\.com/.test(m.text())) cspErrors.push(m.text().slice(0, 140)); });
  await page.goto(`${base}/tools/${id}/`);
  await page.setInputFiles(
    '#file-input',
    isPdf ? { name: 'preview.pdf', mimeType: 'application/pdf', buffer: THUMB_TOOLS.includes(id) ? pdf2 : pdf } : { name: 'preview.png', mimeType: 'image/png', buffer: png },
  );
  const el = page.locator(THUMB_TOOLS.includes(id) ? '#page-thumb-list' : '#original-file-preview');
  if (THUMB_TOOLS.includes(id)) {
    let w = 0;
    for (let i = 0; i < 20 && !w; i++) {
      await page.waitForTimeout(500);
      w = await page.evaluate(() => document.querySelector('#page-thumb-list img')?.naturalWidth ?? 0);
    }
    report(w > 0, `${id}: page thumbnail shows (${w}px wide)`);
  } else if (isPdf) {
    // The viewer draws asynchronously: poll the screenshot until the text shows.
    let p = { frame: 0, white: 0, black: 0 };
    for (let i = 0; i < 20 && !(p.frame > 0.05 && p.white > 0.05 && p.black > 0.005); i++) {
      await page.waitForTimeout(500);
      p = await pixels(await el.screenshot());
    }
    const hasFrame = page.frames().some((f) => f.url().startsWith('blob:'));
    report(hasFrame && p.frame > 0.05 && p.white > 0.05 && p.black > 0.005,
      `${id}: PDF preview draws (blob frame ${hasFrame}, viewer ${(p.frame * 100).toFixed(0)}%, page ${(p.white * 100).toFixed(0)}%, text ${(p.black * 100).toFixed(1)}%)`);
  } else {
    await page.waitForTimeout(800);
    const w = await page.evaluate(() => document.querySelector('#original-file-preview img')?.naturalWidth ?? 0);
    report(w === 300, `${id}: image preview shows (${w}px wide)`);
  }
  report(cspErrors.length === 0, `${id}: no CSP errors ${cspErrors.join(' | ')}`);
  if (shots) await el.screenshot({ path: `${shots}/${id}.png` });
  await page.close();
}

await browser.close();
console.log(failed ? '\nSOME CHECKS FAILED' : '\nALL CHECKS PASSED');
process.exit(failed ? 1 : 0);
