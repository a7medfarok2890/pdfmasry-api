// Production check: does pdfmasry.com send the new tool_* events to GA4?
// Captures the real GA4 collect requests a browser makes and their HTTP status.
const { chromium } = require('playwright');
const { PDFDocument } = require('pdf-lib');
const SITE = 'https://pdfmasry.com';
const GA = 'G-XFTXB61F2C';
const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36';

const hits = [];
function parseHit(url, body, status, label) {
  const u = new URL(url);
  if (u.searchParams.get('tid') !== GA) return;
  const shared = Object.fromEntries(u.searchParams);
  const lines = body ? body.split('\r\n').filter(Boolean) : [''];
  for (const line of lines) {
    const p = { ...shared, ...Object.fromEntries(new URLSearchParams(line)) };
    if (!p.en) continue;
    hits.push({ label, status, en: p.en, tool: p['ep.tool_name'] || '', side: p['ep.processing_side'] || '',
      ftype: p['ep.file_type'] || '', size: p['ep.file_size_bucket'] || '', count: p['epn.file_count'] || '',
      method: p['ep.method'] || '', err: p['ep.error_type'] || '', gcs: p.gcs || '', dbg: p._dbg || '' });
  }
}

async function page(browser, label, accept) {
  const ctx = await browser.newContext({ acceptDownloads: true, locale: 'ar-EG', userAgent: UA });
  await ctx.grantPermissions(['clipboard-read', 'clipboard-write'], { origin: SITE });
  const pg = await ctx.newPage();
  pg.on('dialog', (d) => d.accept());
  // Intercept GA4 hits: record what the page sends, forward it to Google
  // unchanged and keep Google's real response status.
  await ctx.route(/google-analytics\.com\/g\/collect/, async (route) => {
    const req = route.request();
    try {
      const resp = await route.fetch();
      parseHit(req.url(), req.postData(), resp.status(), label);
      await route.fulfill({ response: resp });
    } catch (e) {
      hits.push({ label, status: 'FETCH-ERR ' + e.message.slice(0, 60), en: '?' });
      await route.abort().catch(() => {});
    }
  });
  pg.accept = accept;
  return pg;
}

async function open(pg, path) {
  await pg.goto(SITE + path, { waitUntil: 'load' });
  if (pg.accept) { const b = pg.locator('#cookie-accept'); if (await b.isVisible().catch(() => false)) await b.click(); }
  await pg.waitForFunction(() => typeof window.gtag === 'function');
  // Mark these test hits as debug so they show in GA4 DebugView.
  await pg.evaluate((ga) => window.gtag('config', ga, { debug_mode: true, send_page_view: false }), GA);
  await pg.waitForTimeout(1500);
}

(async () => {
  const browser = await chromium.launch();
  const out = [];

  // 1) Wait until the new build (with tool events) is live.
  let live = false;
  for (let i = 0; i < 30 && !live; i++) {
    const ctx = await browser.newContext(); const p = await ctx.newPage();
    await p.goto(SITE + '/tools/reverse-text/?v=' + Date.now(), { waitUntil: 'load' });
    await p.fill('#rt-input', 'x');
    live = await p.evaluate(() => (window.dataLayer || []).some((a) => a[0] === 'event' && a[1] === 'tool_success'));
    await ctx.close();
    if (!live) await new Promise((r) => setTimeout(r, 30000));
  }
  out.push('new build live on pdfmasry.com: ' + live);
  if (!live) { console.log(out.join('\n')); console.log('::error title=GA4 check::' + out.join('%0A')); process.exit(1); }

  const doc = await PDFDocument.create(); doc.addPage([300, 400]); doc.addPage([300, 400]);
  const pdf = Buffer.from(await doc.save());

  for (const [label, accept] of [['consent-accepted', true], ['no-consent', false]]) {
    // reverse-text: success + copy
    let pg = await page(browser, label, accept);
    await open(pg, '/tools/reverse-text/');
    await pg.fill('#rt-input', 'مرحبا');
    await pg.click('#rt-copy-btn');
    await pg.waitForTimeout(6000);
    await pg.context().close();

    // merge: upload + success + download
    pg = await page(browser, label, accept);
    await open(pg, '/tools/merge/');
    await pg.setInputFiles('#file-input', [{ name: 'a.pdf', mimeType: 'application/pdf', buffer: pdf }, { name: 'b.pdf', mimeType: 'application/pdf', buffer: pdf }]);
    await pg.click('#start-process-btn');
    await pg.waitForSelector('#result-zone:not(.hidden)', { timeout: 30000 });
    const dl = pg.waitForEvent('download'); await pg.click('#download-btn'); await dl;
    await pg.waitForTimeout(6000);
    await pg.context().close();

    // compress: corrupted file -> tool_error
    pg = await page(browser, label, accept);
    await open(pg, '/tools/compress/');
    await pg.setInputFiles('#file-input', [{ name: 'bad.pdf', mimeType: 'application/pdf', buffer: Buffer.from('not a pdf') }]);
    await pg.click('#start-process-btn').catch(() => {});
    await pg.waitForTimeout(6000);
    await pg.context().close();
  }
  await browser.close();

  for (const h of hits.filter((h) => h.en !== 'page_view' && h.en !== 'user_engagement' && h.en !== 'scroll'))
    out.push([h.label, h.status, h.en, h.tool, h.side, h.ftype, h.size, h.count, h.method, h.err, 'gcs=' + h.gcs, 'dbg=' + h.dbg].join(' | '));
  out.push('other GA4 hits: ' + hits.filter((h) => ['page_view', 'user_engagement', 'scroll'].includes(h.en)).map((h) => h.label + ':' + h.en + ':' + h.status).join(', '));
  console.log(out.join('\n'));
  console.log('::notice title=GA4 events on pdfmasry.com::' + out.join('%0A'));
})().catch((e) => { console.log('::error title=GA4 check crashed::' + String(e.stack || e).replace(/\n/g, '%0A')); process.exit(1); });
