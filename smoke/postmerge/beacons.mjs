// pdfmasry.com in a real Chrome profile (no automation flag): which beacons
// each page and tool sends, and which cookies end up set. Beacons are
// answered here with 204 and never reach the production counter.
// MODE=baseline: only list cookies.   node beacons.mjs
import { chromium } from 'playwright';
import { readFileSync, writeFileSync, existsSync } from 'node:fs';
const base = 'https://pdfmasry.com';
const mode = process.env.MODE || 'check';
const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36';
const out = [];
const P = (ok, msg) => out.push(`${ok ? 'PASS' : 'FAIL'} | ${msg}`);
const b = await chromium.launch();
async function visit(consent) {
  const ctx = await b.newContext({ userAgent: UA, acceptDownloads: true });
  await ctx.addInitScript(() => Object.defineProperty(navigator, 'webdriver', { get: () => false }));
  if (consent) await ctx.addInitScript(() => { try { localStorage.setItem('pdfmasry_cookie_consent_v2', JSON.stringify({ analytics: false, ads: false, clarity: false, ts: Date.now() })); } catch {} });
  const hits = [];
  await ctx.route('**/api/hit', async (route) => {
    const r = route.request();
    hits.push({ body: JSON.parse(r.postData() || '{}'), cookie: r.headers()['cookie'] || '', page: '' });
    await route.fulfill({ status: 204, body: '' });
  });
  const p = await ctx.newPage();
  const errors = [];
  p.on('pageerror', (e) => errors.push(String(e)));
  const pages = ['/', '/tools/', '/blog/pdf-to-excel-tables/', '/tools/merge/'];
  const perPage = {};
  for (const path of pages) {
    const before = hits.length;
    await p.goto(base + path, { waitUntil: 'networkidle' });
    await p.waitForTimeout(500);
    perPage[path] = hits.slice(before).filter((h) => h.body.t === 'pageview').length;
  }
  // a missing page: its pageview must carry nf (site PR #39), real pages must not
  let nfHit = null;
  if (process.env.CHECK_404) {
    const before = hits.length;
    await p.goto(base + '/e9a298cf-d785-4180-a9c5-84037f180da6', { waitUntil: 'networkidle' });
    await p.waitForTimeout(500);
    nfHit = hits.slice(before).find((h) => h.body.t === 'pageview') || null;
    await p.goto(base + '/tools/merge/', { waitUntil: 'networkidle' });
  }
  let toolHits = [];
  if (mode !== 'baseline') {
    const pdf = readFileSync('files/dc-other-english_table.pdf');
    const before = hits.length;
    await p.setInputFiles('#file-input', [{ name: 'عقد-سري.pdf', mimeType: 'application/pdf', buffer: pdf }, { name: 'b.pdf', mimeType: 'application/pdf', buffer: pdf }]);
    await p.waitForTimeout(600); await p.click('#start-process-btn');
    await p.waitForSelector('#result-zone:not(.hidden)', { timeout: 60000 });
    const dl = p.waitForEvent('download', { timeout: 15000 }).catch(() => null);
    await p.click('#download-btn'); await dl; await p.waitForTimeout(1500);
    toolHits = hits.slice(before);
  }
  const cookies = (await ctx.cookies()).map((c) => `${c.domain}:${c.name}`).sort();
  await ctx.close();
  return { hits, perPage, toolHits, cookies, errors, nfHit };
}
const results = { fresh: await visit(false), declined: await visit(true) };
if (mode === 'baseline') {
  writeFileSync('cookies-baseline.json', JSON.stringify({ fresh: results.fresh.cookies, declined: results.declined.cookies }, null, 1));
  out.push(`INFO | baseline cookies, fresh visitor: ${results.fresh.cookies.join(', ') || '(none)'}`);
  out.push(`INFO | baseline cookies, cookies declined: ${results.declined.cookies.join(', ') || '(none)'}`);
  out.push(`INFO | beacons before the site change: ${results.fresh.hits.length}`);
} else {
  const base0 = existsSync('cookies-baseline.json') ? JSON.parse(readFileSync('cookies-baseline.json', 'utf8')) : { fresh: [], declined: [] };
  for (const [k, r] of Object.entries(results)) {
    out.push(`INFO | ${k}: pageviews per page ${JSON.stringify(r.perPage)}`);
    P(Object.values(r.perPage).every((n) => n === 1), `${k}: one pageview beacon on every page`);
    const names = r.toolHits.map((h) => h.body.t);
    out.push(`INFO | ${k}: tool beacons ${JSON.stringify(r.toolHits.map((h) => h.body))}`);
    P(['tool_upload', 'tool_success', 'tool_download'].every((t) => names.includes(t)) && r.toolHits.every((h) => h.body.tool === 'merge'), `${k}: tool_upload, tool_success, tool_download sent for merge`);
    P(!JSON.stringify(r.hits).includes('عقد') && !JSON.stringify(r.hits).includes('.pdf'), `${k}: no file name in any beacon`);
    P(r.hits.every((h) => !h.cookie), `${k}: beacons carry no cookie`);
    const added = r.cookies.filter((c) => !base0[k].includes(c));
    out.push(`INFO | ${k}: cookies now ${r.cookies.join(', ') || '(none)'}`);
    P(added.length === 0, `${k}: no new cookies compared with before the change ${added.length ? '(new: ' + added.join(', ') + ')' : ''}`);
    P(r.errors.length === 0, `${k}: no page errors ${r.errors.join(' / ')}`);
    if (process.env.CHECK_404) {
      out.push(`INFO | ${k}: 404 page beacon ${JSON.stringify(r.nfHit && r.nfHit.body)}`);
      P(!!r.nfHit && r.nfHit.body.nf === true, `${k}: the 404 page's pageview carries nf: true`);
      const flagged = r.hits.filter((h) => h.body.nf);
      out.push(`INFO | ${k}: every beacon with nf: ${JSON.stringify(flagged.map((h) => h.body))}`);
      // nf must match what the server really answers for that path: 404 flagged, 200 not
      const status = async (path) => (await fetch(base + path, { redirect: 'follow' })).status;
      let match = true;
      for (const h of r.hits.filter((x) => x.body.t === 'pageview')) {
        const st = await status(h.body.p);
        out.push(`INFO | ${k}: ${h.body.p} -> HTTP ${st}, nf=${!!h.body.nf}`);
        if ((st === 404) !== !!h.body.nf) match = false;
      }
      P(match, `${k}: nf is set exactly on the pages the server answers with 404`);
    }
  }
}
await b.close();
console.log(out.join('\n'));
