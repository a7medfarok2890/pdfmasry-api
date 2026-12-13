// End-to-end check for /tools/fill-pdf/: the blue hint bar must never move
// the page. Picking ✓ / ✗ / date shows it and the first entry hides it; the
// page must stay exactly where it was on screen each time, and a tap on the
// page under the bar must still reach the page.
//
// Usage (needs Playwright with Chromium):
//   node scripts/e2e/fill-pdf-hint.mjs http://localhost:4321
//   PW_CHANNEL=chromium node scripts/e2e/fill-pdf-hint.mjs <url>   # full Chromium instead of the headless shell
import { chromium, devices } from 'playwright';
import { PDFDocument, rgb } from 'pdf-lib';
import { mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const base = (process.argv[2] ?? 'http://localhost:4321').replace(/\/$/, '');
const W = 595.28;
const H = 841.89;

async function makeFixture() {
  const doc = await PDFDocument.create();
  const page = doc.addPage([W, H]);
  // A box near the top of the page (so it sits under the hint bar) and a checkbox lower down.
  page.drawRectangle({ x: 40, y: H - 70, width: 300, height: 26, borderColor: rgb(0, 0, 0), borderWidth: 1.2 });
  page.drawRectangle({ x: 400, y: H - 300, width: 14, height: 14, borderColor: rgb(0, 0, 0), borderWidth: 1.2 });
  const path = join(mkdtempSync(join(tmpdir(), 'fill-hint-')), 'form.pdf');
  writeFileSync(path, await doc.save());
  return path;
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
  const ctx = await browser.newContext(opts);
  await ctx.addInitScript(() => {
    try { localStorage.setItem('pdfmasry_cookie_consent_v2', JSON.stringify({ analytics: false, ads: false, clarity: false, ts: Date.now() })); } catch {}
  });
  const page = await ctx.newPage();
  await page.route('**/*', (r) => (/googletagmanager|google-analytics|doubleclick|googlesyndication|facebook|clarity/.test(r.request().url()) ? r.abort() : r.continue()));
  await page.goto(`${base}/tools/fill-pdf/`);
  await page.setInputFiles('#pf-file-input', fixture);
  await page.waitForSelector('#pf-editor:not(.hidden)');
  await page.waitForTimeout(1200);

  const pageTop = () => page.evaluate(() => document.querySelector('#pf-canvas').getBoundingClientRect().top);
  const hintShown = () => page.evaluate(() => !document.querySelector('#pf-hint').classList.contains('hidden'));
  const tapAt = async (xPt, yPt) => {
    const bb = await page.locator('#pf-canvas').boundingBox();
    const s = bb.width / W;
    const [x, y] = [bb.x + xPt * s, bb.y + yPt * s];
    if (vp === 'desktop') await page.mouse.click(x, y);
    else await page.touchscreen.tap(x, y);
    await page.waitForTimeout(400);
  };
  const step = async (label, action, expectHint) => {
    const before = await pageTop();
    await action();
    await page.waitForTimeout(500);
    const after = await pageTop();
    const shown = await hintShown();
    report(Math.abs(after - before) < 0.5, `[${vp}] ${label}: page moved ${(after - before).toFixed(1)}px on screen`);
    if (expectHint !== undefined) report(shown === expectHint, `[${vp}] ${label}: hint ${shown ? 'shown' : 'hidden'}`);
  };

  // Bring the page's top edge to just below the site header, where the bar sits over it.
  await page.locator('#pf-canvas').evaluate((c) => scrollBy({ top: c.getBoundingClientRect().top - 140, behavior: 'instant' }));
  await page.waitForTimeout(600);

  await step('first entry hides the hint', async () => {
    await tapAt(190, 57); // inside the top box, under the hint bar
    await page.keyboard.insertText('أحمد');
  }, false);
  const boxes = await page.evaluate(() => [...document.querySelectorAll('.pf-box-text')].map((e) => e.textContent));
  report(boxes.includes('أحمد'), `[${vp}] a tap on the page under the hint bar reaches the page (boxes: ${JSON.stringify(boxes)})`);

  await step('picking ✓ shows the tool hint', () => page.locator('[data-tool="check"]').click(), true);
  const coverage = await page.evaluate(() => {
    const h = document.querySelector('#pf-hint').getBoundingClientRect();
    const c = document.querySelector('#pf-canvas').getBoundingClientRect();
    return { overlapsPage: h.bottom > c.top && h.top < c.bottom, top: Math.round(h.top) };
  });
  report(coverage.top >= 0, `[${vp}] the tool hint is on screen (top at ${coverage.top}px)`);
  await step('tapping the checkbox with ✓', () => tapAt(407, 292));
  report((await page.evaluate(() => document.querySelectorAll('.pf-box .pf-mark').length)) === 1, `[${vp}] the ✓ landed (1 mark)`);
  await step('Esc leaves the tool and hides the hint', () => page.keyboard.press('Escape'), false);
  await step('picking the date shows the hint', () => page.locator('[data-tool="date"]').click(), true);
  await step('picking the date again hides it', () => page.locator('[data-tool="date"]').click(), false);

  // Scrolled down into the page: the bar must still show, just below the site header, without moving anything.
  await page.locator('#pf-canvas').evaluate((c) => scrollBy({ top: c.getBoundingClientRect().top + 250, behavior: 'instant' }));
  await page.waitForTimeout(600);
  // Pressed without Playwright's scroll-into-view, so only the bar can move the page.
  await step('picking ✗ while scrolled down into the page', () => page.locator('[data-tool="cross"]').evaluate((b) => b.click()), true);
  const pos = await page.evaluate(() => {
    const h = document.querySelector('#pf-hint').getBoundingClientRect();
    const nav = document.querySelector('nav').getBoundingClientRect();
    return { hintTop: Math.round(h.top), navBottom: Math.round(nav.bottom) };
  });
  report(pos.hintTop >= pos.navBottom && pos.hintTop <= pos.navBottom + 24, `[${vp}] the bar stays just below the site header (bar top ${pos.hintTop}px, header bottom ${pos.navBottom}px)`);
  await page.screenshot({ path: process.env.SHOTS ? `${process.env.SHOTS}/hint-${vp.replace(/\W+/g, '-')}.png` : '/dev/null' }).catch(() => {});
  await page.keyboard.press('Escape');
  await ctx.close();
}

await browser.close();
process.exit(failed ? 1 : 0);
