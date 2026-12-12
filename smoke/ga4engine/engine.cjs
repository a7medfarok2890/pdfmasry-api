// After pdfmasry #15: on pdfmasry.com, a real Word and Excel conversion must
// send tool_success to GA4 with ep.engine (and ep.fallback_reason on fallback).
const { chromium } = require('playwright');
const { PDFDocument, StandardFonts } = require('pdf-lib');
const SITE = 'https://pdfmasry.com';
const GA = 'G-XFTXB61F2C';
const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36';
const out = [];
let failures = 0;
const say = (ok, line) => { failures += ok ? 0 : 1; out.push((ok ? 'PASS | ' : 'FAIL | ') + line); };

async function bundleLive(browser) {
  const ctx = await browser.newContext();
  const page = await ctx.newPage();
  const scripts = [];
  page.on('response', async (r) => { if (/\/_astro\/.*\.js/.test(r.url())) { try { scripts.push(await r.text()); } catch {} } });
  await page.goto(SITE + '/tools/pdf-to-word/?v=' + Date.now(), { waitUntil: 'networkidle' });
  await ctx.close();
  return scripts.some((s) => s.includes('fallback_reason'));
}

(async () => {
  const browser = await chromium.launch();
  let live = false;
  for (let i = 0; i < 40 && !live; i++) {
    live = await bundleLive(browser);
    if (!live) await new Promise((r) => setTimeout(r, 20000));
  }
  say(live, 'new site build live on pdfmasry.com (engine code in the bundle)');
  if (live) {
    const doc = await PDFDocument.create();
    const font = await doc.embedFont(StandardFonts.Helvetica);
    const p = doc.addPage([595, 842]);
    [['Item', 'Qty', 'Price'], ['Pens', '10', '1,500'], ['Paper', '20', '2,250']].forEach((row, i) =>
      row.forEach((cell, j) => p.drawText(cell, { x: 60 + j * 120, y: 760 - i * 24, size: 12, font })));
    const pdf = Buffer.from(await doc.save());
    for (const tool of ['pdf-to-word', 'pdf-to-excel']) {
      const ctx = await browser.newContext({ userAgent: UA });
      const hits = [];
      await ctx.route(/google-analytics\.com\/g\/collect/, async (route) => {
        const req = route.request();
        const resp = await route.fetch();
        const lines = (req.postData() || '').split('\r\n').filter(Boolean);
        const shared = Object.fromEntries(new URL(req.url()).searchParams);
        for (const l of lines.length ? lines : ['']) {
          const prm = { ...shared, ...Object.fromEntries(new URLSearchParams(l)) };
          if (prm.tid === GA && prm.en === 'tool_success') hits.push({ status: resp.status(), tool: prm['ep.tool_name'], engine: prm['ep.engine'], reason: prm['ep.fallback_reason'] });
        }
        await route.fulfill({ response: resp });
      });
      const page = await ctx.newPage();
      page.on('dialog', (d) => d.accept());
      await page.goto(`${SITE}/tools/${tool}/`, { waitUntil: 'load' });
      const accept = page.locator('#cookie-accept');
      if (await accept.isVisible().catch(() => false)) await accept.click();
      await page.setInputFiles('#file-input', [{ name: 'table.pdf', mimeType: 'application/pdf', buffer: pdf }]);
      await page.click('#start-process-btn');
      await page.waitForSelector('#result-zone:not(.hidden)', { timeout: 90000 }).catch(() => {});
      await page.waitForTimeout(8000);
      await ctx.close();
      const h = hits.find((x) => x.tool === tool);
      const ok = h && h.status === 204 && ['docai', 'fallback'].includes(h.engine) && (h.engine === 'docai' ? !h.reason : !!h.reason);
      say(ok, `${tool}: tool_success sent to GA4 ${h ? `HTTP ${h.status} engine=${h.engine} fallback_reason=${h.reason || '-'}` : 'NOT SEEN'}`);
    }
  }
  await browser.close();
  console.log(out.join('\n'));
  console.log((failures ? '::error' : '::notice') + ' title=GA4 engine on pdfmasry.com::' + out.join('%0A'));
  process.exit(failures ? 1 : 0);
})().catch((e) => { console.log('::error title=GA4 engine check crashed::' + String(e.stack || e).replace(/\n/g, '%0A')); process.exit(1); });
