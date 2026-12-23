// Runs the image compression tool in Chromium on BASE with real files and
// saves what it produces. node imgtest.mjs <base> <in-dir> <out-dir>
import { createRequire } from 'node:module';
const { chromium } = createRequire(import.meta.url)('playwright');
import { mkdirSync, writeFileSync, readdirSync, existsSync } from 'node:fs';
import { join } from 'node:path';
const [base, IN, OUT] = process.argv.slice(2);
mkdirSync(OUT, { recursive: true });
const CASES = JSON.parse(process.env.CASES);
const b = await chromium.launch();
const report = [];
for (const c of CASES) {
  const need = c.files === '*batch' ? [] : c.files;
  if (need.some((f) => !existsSync(join(IN, f)))) { console.log('skip', c.id, '(no input file)'); continue; }
  console.log('case', c.id, new Date().toISOString());
  const ctx = await b.newContext({ acceptDownloads: true, viewport: { width: 1280, height: 900 }, locale: 'ar' });
  await ctx.addInitScript(() => { try { localStorage.setItem('pdfmasry_cookie_consent_v2', JSON.stringify({ analytics: false, ads: false, clarity: false, ts: Date.now() })); } catch {} });
  await ctx.route(/googletagmanager|google-analytics|googlesyndication|clarity|facebook|railway\.app\/api\/hit/, (r) => r.abort());
  const p = await ctx.newPage();
  const errors = [];
  p.on('pageerror', (e) => errors.push(String(e)));
  p.on('console', (m) => { if (m.type() === 'error') errors.push('console: ' + m.text().slice(0, 300)); });
  p.on('crash', () => errors.push('page crashed'));
  try {
  await p.goto(`${base}/tools/${c.page}/${c.query ?? ''}`, { waitUntil: 'load' });
  const files = c.files === '*batch' ? readdirSync(IN).filter((f) => f.startsWith('batch')).map((f) => join(IN, f)) : c.files.map((f) => join(IN, f));
  await p.setInputFiles('#ci-file', files);
  if (c.mode) await p.check(`input[name="ci-mode"][value="${c.mode}"]`, { force: true });
  if (c.level) await p.check(`input[name="ci-level"][value="${c.level}"]`, { force: true });
  if (c.custom) { await p.fill('#ci-target-custom', c.custom); await p.selectOption('#ci-target-unit', 'KB'); }
  if (c.format) await p.selectOption('#ci-format', c.format);
  if (c.width) await p.selectOption('#ci-width', c.width);
  const t0 = Date.now();
  await p.click('#ci-go');
  // The site's CSP has no 'unsafe-eval', so waitForFunction cannot run there: poll with evaluate instead.
  for (const end = Date.now() + 180000; ; ) {
    const done = await p.evaluate(() => document.getElementById('ci-progress')?.classList.contains('hidden') && document.querySelectorAll('#ci-list li').length > 0);
    if (done) break;
    if (Date.now() > end) throw new Error('timeout waiting for results');
    await p.waitForTimeout(150);
  }
  const seconds = (Date.now() - t0) / 1000;
  const items = await p.$$eval('#ci-list li', (lis) => lis.map((li) => li.innerText.replace(/\s+/g, ' ').trim()));
  const summary = await p.$eval('#ci-summary', (e) => e.innerText.replace(/\s+/g, ' ').trim());
  const saved = [];
  if (c.zip) {
    const dl = p.waitForEvent('download');
    await p.click('#ci-zip');
    const d = await dl;
    const path = join(OUT, `${c.id}.zip`);
    await d.saveAs(path);
    saved.push(path);
  } else {
    const n = await p.locator('#ci-list .ci-dl').count();
    for (let i = 0; i < n; i++) {
      const dl = p.waitForEvent('download');
      await p.locator('#ci-list .ci-dl').nth(i).click();
      const d = await dl;
      const path = join(OUT, `${c.id}-${i}-${d.suggestedFilename()}`);
      await d.saveAs(path);
      saved.push(path);
    }
  }
  const events = await p.evaluate(() => (window.__toolEvents ?? []).map((e) => ({ name: e.name, params: e.params })));
  report.push({ id: c.id, seconds, summary, items, saved, events, errors });
  } catch (e) {
    const state = await p.evaluate(() => ({ progress: document.getElementById('ci-progress')?.innerText, list: document.querySelectorAll('#ci-list li').length,
      status: document.querySelector('[role=status],[aria-live]')?.innerText })).catch(() => null);
    await p.screenshot({ path: join(OUT, `fail-${c.id}.png`) }).catch(() => {});
    console.log('FAIL', c.id, String(e).split('\n')[0], JSON.stringify(state), errors);
    report.push({ id: c.id, failed: String(e).split('\n')[0], state, seconds: 0, summary: '', items: [], saved: [], events: [], errors });
  }
  await ctx.close();
  writeFileSync(join(OUT, 'report.json'), JSON.stringify(report, null, 1));
}
await b.close();
writeFileSync(join(OUT, 'report.json'), JSON.stringify(report, null, 1));
console.log(JSON.stringify(report.map((r) => ({ id: r.id, seconds: r.seconds, summary: r.summary, items: r.items.slice(0, 2), events: r.events.map((e) => e.name + ' ' + JSON.stringify(e.params)), errors: r.errors })), null, 1));
