// Drives the ID card tool on a build: one photo for both sides, auto corners, PDF + JPG downloaded.
// node run.cjs <baseUrl> <photosDir> <outDir> [names...]
const { chromium } = require('playwright');
const fs = require('fs'), path = require('path');
const [base, photos, outDir, ...names] = process.argv.slice(2);
fs.mkdirSync(outDir, { recursive: true });
(async () => {
  const b = await chromium.launch();
  const rows = [];
  for (const name of names.length ? names : ['good', 'weak', 'dark', 'tilted']) {
    const ctx = await b.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 1, acceptDownloads: true, serviceWorkers: 'block' });
    const page = await ctx.newPage();
    const errors = []; page.on('pageerror', (e) => errors.push(String(e)));
    await page.goto(base + '/tools/id-card-a4/', { waitUntil: 'load' });
    const t0 = Date.now();
    const notes = {};
    for (const side of ['front', 'back']) {
      await page.setInputFiles(`#ic-camera-${side}`, path.join(photos, name + '.jpg'));
      await page.waitForSelector('#ic-crop:not(.hidden)', { timeout: 60000 });
      notes[side + '_crop'] = (await page.textContent('#ic-crop-auto'))?.trim();
      await page.click('#ic-apply');
      await page.waitForSelector('#ic-crop.hidden', { state: 'attached', timeout: 60000 });
      await page.waitForTimeout(300);
      notes[side + '_msg'] = (await page.textContent('#ic-msg'))?.trim();
      const warn = await page.$(`.ic-slot[data-side="${side}"] .ic-warn`);
      if (warn) notes[side + '_warn'] = (await warn.isVisible()) ? (await warn.textContent()).replace(/\s+/g, ' ').trim() : '';
      notes[side + '_q'] = await page.evaluate((s) => window.__idcard.quality ? window.__idcard.quality(s) : null, side);
    }
    const ms = Date.now() - t0;
    const [dl] = await Promise.all([page.waitForEvent('download', { timeout: 60000 }), page.click('#ic-pdf')]);
    const pdf = path.join(outDir, name + '.pdf'); await dl.saveAs(pdf);
    const [dj] = await Promise.all([page.waitForEvent('download', { timeout: 60000 }), page.click('#ic-jpg')]);
    const jpg = path.join(outDir, name + '-sheet.jpg'); await dj.saveAs(jpg);
    const events = await page.evaluate(() => [...(window.__toolEvents || []).map((e) => e.name + ':' + (e.params.error_type || e.params.method || '')), ...((window.__privateHits || []).filter((h) => h.t !== 'pageview').map((h) => 'hit:' + (h.et || '') ))]);
    rows.push({ name, ms, pdfKB: Math.round(fs.statSync(pdf).size / 1024), jpgKB: Math.round(fs.statSync(jpg).size / 1024), notes, events, errors });
    await ctx.close();
  }
  fs.writeFileSync(path.join(outDir, 'run.json'), JSON.stringify(rows, null, 1));
  for (const r of rows) console.log(JSON.stringify(r));
  await b.close();
})();
