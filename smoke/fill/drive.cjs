// Drives /tools/fill-pdf/ like a visitor and saves the preview + downloaded PDF.
// usage: node drive.cjs <baseUrl> <outDir> [scenario...]
const { chromium, devices } = require('playwright');
const fs = require('fs'); const path = require('path');
const FX = path.join(__dirname, 'fixtures'); const R = JSON.parse(fs.readFileSync(path.join(FX, 'rects.json')));
const [base, out, ...only] = process.argv.slice(2); fs.mkdirSync(out, { recursive: true });
const mid = ([x, y, w, h], fx = 0.5) => [x + w * fx, y + h / 2];
const S = {
  'fields-arabic': { file: '10-form-with-fields.pdf', fields: { 2: 'القاهرة' } },
  'fields-digits': { file: '10-form-with-fields.pdf', fields: { 1: '01012345678' } },
  'fields-all': { file: '10-form-with-fields.pdf', fields: { 0: 'أحمد فاروق', 1: '01012345678', 2: 'القاهرة', 3: 'ahmed@example.com' }, checks: [0] },
  'fields-english': { file: '10-form-with-fields.pdf', fields: { 0: 'Ahmed Farouk', 2: 'Cairo' } },
  'free-09': { file: '09-form-no-fields.pdf', type: [[mid(R.cells[0], 0.6), 'أحمد فاروق'], [mid(R.cells[1], 0.6), '01012345678'], [mid(R.cells[2], 0.6), 'Cairo'], [mid(R.lines[0], 0.7), 'شارع التحرير 12، القاهرة']], marks: [mid(R.checks[0])] },
  'free-07': { file: '07-scanned.pdf', type: [[mid(R.cells[0], 0.6), 'أحمد فاروق'], [mid(R.cells[1], 0.6), '01012345678'], [mid(R.cells[2], 0.6), 'Cairo']], marks: [mid(R.checks[0])] },
};
(async () => {
  const browser = await chromium.launch(process.env.PW_CHANNEL ? { channel: process.env.PW_CHANNEL } : {});
  const results = [];
  for (const vp of ['desktop', 'mobile']) {
    for (const [name, sc] of Object.entries(S)) {
      if (only.length && !only.includes(name)) continue;
      const ctx = await browser.newContext(vp === 'mobile' ? { ...devices['iPhone 13'], acceptDownloads: true } : { viewport: { width: 1280, height: 900 }, acceptDownloads: true }); await ctx.addInitScript(() => { try { localStorage.setItem('pdfmasry_cookie_consent_v2', JSON.stringify({ analytics: false, ads: false, clarity: false, ts: Date.now() })); } catch {} });
      const page = await ctx.newPage();
      const errors = []; page.on('pageerror', (e) => errors.push(String(e)));
      await page.route('**/*', (r) => (/googletagmanager|google-analytics|facebook|clarity|doubleclick|googlesyndication/.test(r.request().url()) ? r.abort() : r.continue()));
      await page.goto(base + '/tools/fill-pdf/', { waitUntil: 'load' });
      await page.evaluate(() => { window.__events = []; const dl = (window.dataLayer = window.dataLayer || []); const p = dl.push.bind(dl); dl.push = (a) => { if (a && a[0] === 'event') window.__events.push([a[1], a[2] || {}]); return p(a); }; });
      await page.getByRole('button', { name: 'الضروري فقط' }).click({ timeout: 3000 }).catch(() => {});
      await page.setInputFiles('#pf-file-input', path.join(FX, sc.file));
      await page.waitForSelector('#pf-editor:not(.hidden)', { timeout: 20000 });
      await page.waitForTimeout(800);
      const scrollAfterLoad = await page.evaluate(() => Math.round(window.scrollY));
      const canvasBox = async () => page.locator('#pf-canvas').boundingBox();
      const pageW = await page.evaluate(() => 0); // filled below
      const toScreen = async ([xPt, yPt]) => { const b = await canvasBox(); const s = b.width / 594.96; return [b.x + xPt * s, b.y + yPt * s]; };
      const settle = async () => { await page.waitForTimeout(300); let last = -1; for (let i = 0; i < 20; i++) { const y = await page.evaluate(() => scrollY); if (y === last) break; last = y; await page.waitForTimeout(100); } };
      const tap = async ([x, y]) => { if (vp === 'mobile') await page.touchscreen.tap(x, y); else await page.mouse.click(x, y); };
      if (sc.fields) {
        const inputs = page.locator('#pf-fields-list input[type=text]');
        for (const [i, v] of Object.entries(sc.fields)) { await inputs.nth(+i).fill(v); }
        for (const i of sc.checks || []) await page.locator('#pf-fields-list input[type=checkbox]').nth(i).check();
      }
      for (const [pt, text] of sc.type || []) {
        await page.locator('#pf-canvas').scrollIntoViewIfNeeded(); await settle();
        const [x, y] = await toScreen(pt);
        await tap([x, y]); await page.waitForTimeout(150);
        await page.keyboard.insertText(text); await page.waitForTimeout(100);
      }
      for (const pt of sc.marks || []) {
        const tool = page.locator('[data-quick="check"], [data-tool="check"]');
        await tool.click(); await settle();
        const [x, y] = await toScreen(pt);
        if (await page.evaluate(() => !!document.querySelector('[data-tool="check"][aria-pressed="true"]'))) await tap([x, y]);
        await page.waitForTimeout(150);
      }
      // Leave the last box, as a visitor would before downloading.
      await page.keyboard.press('Escape').catch(() => {});
      await page.locator('#pf-canvas-scroll').scrollIntoViewIfNeeded();
      await page.locator('#pf-canvas-scroll').screenshot({ path: path.join(out, `${vp}-${name}-preview.png`) });
      const pageWpt = sc.file.startsWith('07') ? 595.28 : 594.96;
      const previewText = await page.evaluate((pageWpt) => {
        const ov = document.querySelector('#pf-overlay').getBoundingClientRect(); const k = ov.width / pageWpt; const out = [];
        for (const el of document.querySelectorAll('.pf-box-text, .pf-field-line')) {
          const r = document.createRange(); r.selectNodeContents(el);
          for (const q of r.getClientRects()) if (q.width > 1) out.push({ text: el.textContent, x0: (q.left - ov.left) / k, y0: (q.top - ov.top) / k, x1: (q.right - ov.left) / k, y1: (q.bottom - ov.top) / k });
        }
        return out;
      }, pageWpt);
      fs.writeFileSync(path.join(out, `${vp}-${name}-preview-text.json`), JSON.stringify(previewText));
      let file = null, err = '';
      const dl = page.waitForEvent('download', { timeout: 15000 }).catch(() => null);
      await page.locator('#pf-download-btn').click();
      const d = await dl;
      if (d) { file = path.join(out, `${vp}-${name}.pdf`); await d.saveAs(file); }
      err = ((await page.locator('#pf-error-box').textContent().catch(() => '')) || '').trim();
      const events = await page.evaluate(() => (window.__toolEvents || []).map((e) => e.name + (e.params.error_type ? ':' + e.params.error_type : '')));
      const r = { vp, name, downloaded: !!file, error: err, events: events.join(','), scrollAfterLoad, pageErrors: errors.join(' | ') };
      results.push(r); console.log(JSON.stringify(r));
      await ctx.close();
    }
  }
  fs.writeFileSync(path.join(out, 'results.json'), JSON.stringify(results, null, 1));
  await browser.close();
})();
