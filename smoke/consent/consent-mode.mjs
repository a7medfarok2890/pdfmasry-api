// Consent Mode v2 (advanced) check. gtag.js loads for real; every collection
// request (GA4 /g/collect, Google Ads, Meta /tr, Clarity /collect) is caught
// and answered locally with 204, so the test sends nothing to the real
// accounts, and AdSense is blocked outright (no ad requests from a test).
//
// Scenarios, each in a fresh browser profile:
//   none      no choice (banner left open): GA4 hits with gcs=G100, no _ga/_gcl
//             cookies, no Meta Pixel or Clarity, tool events still sent
//   accept    "قبول الكل": gcs=G111, cookies set, Pixel and Clarity load
//   reject    "الضروري فقط": gcs=G100, no cookies, no Pixel or Clarity
//   custom    analytics only: gcs=G101 (ads denied, analytics granted), no Pixel
//   stored-*  a choice saved earlier: the very first page_view already carries it
//
//   node scripts/e2e/consent-mode.mjs https://pdfmasry.com
//   SHOTS=dir also writes requests.json and a screenshot of the captured requests.
import { chromium } from 'playwright';
import { mkdirSync, writeFileSync } from 'node:fs';
import { PDFDocument, StandardFonts } from 'pdf-lib';

const base = (process.argv[2] ?? 'http://localhost:4321').replace(/\/$/, '');
const isProd = /^https:\/\/(www\.)?pdfmasry\.com$/.test(base);
// Off production the site only sends tool events with ?ga_debug (they are recorded locally otherwise).
const q = isProd ? '' : '?ga_debug=1';
const shots = process.env.SHOTS;
if (shots) mkdirSync(shots, { recursive: true });

let failed = false;
const report = (ok, msg) => {
  if (!ok) failed = true;
  console.log(`${ok ? 'PASS' : 'FAIL'} ${msg}`);
};

const doc = await PDFDocument.create();
const font = await doc.embedFont(StandardFonts.Helvetica);
doc.addPage([400, 300]).drawText('consent', { x: 40, y: 150, size: 40, font });
const pdf = Buffer.from(await doc.save());

const COLLECT = [
  /google-analytics\.com\/g\/collect/,
  /analytics\.google\.com\/g\/collect/,
  /googleadservices\.com\//,
  /google\.com\/(pagead|ccm)\//,
  /googletagmanager\.com\/td/,
  /facebook\.com\/tr/,
  /clarity\.ms\/collect/,
];
const BLOCK = /googlesyndication\.com|doubleclick\.net|adservice\.google|fundingchoicesmessages/;
const TRACKING_COOKIE = /^(_ga|_gid|_gat|_gcl|_fbp|_fbc|_clck|_clsk|FPID|FPLC|IDE|NID)/;

const browser = await chromium.launch(process.env.PW_CHANNEL ? { channel: process.env.PW_CHANNEL } : {});

function parseGa(req) {
  const u = new URL(req.url());
  if (!/\/g\/collect/.test(u.pathname)) return null;
  const body = req.postData() ?? '';
  const lines = body ? body.split('\n').filter(Boolean) : [''];
  return lines.map((line) => {
    const p = new URLSearchParams(line);
    return { en: p.get('en') ?? u.searchParams.get('en'), gcs: u.searchParams.get('gcs'), gcd: u.searchParams.get('gcd'), dl: u.searchParams.get('dl') };
  });
}

async function scenario(name, { stored } = {}) {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 }, locale: 'ar', acceptDownloads: true });
  if (stored) {
    await ctx.addInitScript((s) => {
      try { localStorage.setItem('pdfmasry_cookie_consent_v2', JSON.stringify({ ...s, ts: Date.now() })); } catch {}
    }, stored);
  }
  await ctx.addInitScript(() => {
    document.addEventListener('DOMContentLoaded', () => {
      const st = document.createElement('style');
      st.textContent = 'iframe[title="Netlify Drawer"], [data-netlify-deploy-id], netlify-drawer { display: none !important; }';
      document.head.appendChild(st);
    });
  });
  const log = []; // every tracking request, in order, with the phase it happened in
  let phase = 'load';
  await ctx.route('**/*', (r) => {
    const url = r.request().url();
    if (BLOCK.test(url)) return r.abort();
    if (COLLECT.some((re) => re.test(url))) return r.fulfill({ status: 204, body: '' });
    return r.continue();
  });
  ctx.on('request', (req) => {
    const url = req.url();
    const host = new URL(url).hostname;
    if (/connect\.facebook\.net|facebook\.com|clarity\.ms/.test(host)) log.push({ phase, kind: /facebook/.test(host) ? 'meta' : 'clarity', url: url.slice(0, 120) });
    const ga = parseGa(req);
    if (ga) for (const h of ga) log.push({ phase, kind: 'ga4', ...h, url: url.slice(0, 160) });
    if (/googleadservices\.com|google\.com\/(pagead|ccm)/.test(url)) log.push({ phase, kind: 'ads', gcs: new URL(url).searchParams.get('gcs'), label: new URL(url).searchParams.get('label'), page: (new URL(url).searchParams.get('url') ?? '').slice(0, 80), url: url.slice(0, 120) });
  });
  const page = await ctx.newPage();
  await page.goto(`${base}/tools/hijri-date-converter/`);
  await page.waitForTimeout(3000);
  const bannerShown = await page.evaluate(() => !document.getElementById('cookie-banner')?.classList.contains('hidden'));
  // gtag commands in the order they were queued on the first page.
  const dl = await page.evaluate(() =>
    (window.dataLayer ?? []).filter((x) => x && typeof x === 'object' && 'length' in x && typeof x[0] === 'string').map((x) => `${x[0]}:${typeof x[1] === 'string' ? x[1] : ''}`),
  );

  if (name === 'accept' || name === 'reject') {
    phase = 'after-choice';
    await page.click(name === 'accept' ? '#cookie-accept' : '#cookie-reject');
    await page.waitForTimeout(2500);
    await page.reload();
    await page.waitForTimeout(3000);
  }
  if (name === 'custom') {
    phase = 'after-choice';
    await page.click('#cookie-customize');
    await page.check('#cookie-opt-analytics');
    await page.click('#cookie-details-save');
    await page.waitForTimeout(2500);
    await page.reload();
    await page.waitForTimeout(3000);
  }

  // Tool events: upload → success → download on rotate, and an error on compress-to-size.
  phase = 'tools';
  await page.goto(`${base}/tools/rotate/${q}`);
  await page.waitForTimeout(1500);
  await page.setInputFiles('#file-input', { name: 'consent.pdf', mimeType: 'application/pdf', buffer: pdf });
  await page.waitForTimeout(800);
  await page.click('#start-process-btn');
  for (let i = 0; i < 40; i++) {
    if (await page.evaluate(() => !document.getElementById('result-zone')?.classList.contains('hidden'))) break;
    await page.waitForTimeout(250);
  }
  await Promise.all([page.waitForEvent('download', { timeout: 20000 }).catch(() => null), page.click('#download-btn')]);
  await page.waitForTimeout(1000);
  await page.goto(`${base}/tools/compress-pdf-to-size/${q}`);
  await page.waitForTimeout(1500);
  await page.setInputFiles('#file-input', { name: 'consent.pdf', mimeType: 'application/pdf', buffer: pdf });
  await page.waitForTimeout(600);
  await page.fill('#compress-target-custom', 'abc');
  await page.click('#start-process-btn');
  await page.waitForTimeout(2500);
  // Leaving the page flushes gtag's batch.
  await page.goto(`${base}/about/`);
  await page.waitForTimeout(2500);

  const cookies = (await ctx.cookies()).map((c) => `${c.name}@${c.domain}`);
  const tracking = cookies.filter((c) => TRACKING_COOKIE.test(c));
  const lsKeys = await page.evaluate(() => Object.keys(localStorage).filter((k) => /^_gcl|^_ga/.test(k)));
  await ctx.close();
  return { name, log, cookies, tracking, lsKeys, bannerShown, dl };
}

const ga = (r, phase) => r.log.filter((x) => x.kind === 'ga4' && (!phase || x.phase === phase));
const gcsSet = (hits) => [...new Set(hits.map((h) => h.gcs))].join(',') || 'none';
const toolEvents = (r) => ga(r, 'tools').filter((h) => /^tool_/.test(h.en ?? ''));
const results = [];

// ── no choice ──
{
  const r = await scenario('none');
  results.push(r);
  report(r.dl.includes('set:url_passthrough') && r.dl.includes('set:ads_data_redaction'), `none: url_passthrough and ads_data_redaction set (${r.dl.filter((x) => x.startsWith('set:')).join(' ') || 'none'})`);
  report(r.dl.indexOf('consent:default') === 0 && r.dl.indexOf('consent:default') < r.dl.indexOf('config:G-XFTXB61F2C'), `none: consent default queued before config (${r.dl.slice(0, 6).join(' → ')})`);
  const pv = ga(r).filter((h) => h.en === 'page_view');
  report(r.bannerShown, 'none: banner shown');
  report(pv.length > 0 && pv.every((h) => h.gcs === 'G100'), `none: page_view sent with gcs=G100 (${pv.length} hits, gcs ${gcsSet(pv)})`);
  report(ga(r).every((h) => h.gcs === 'G100'), `none: every GA4 hit G100 (${gcsSet(ga(r))})`);
  report(r.tracking.length === 0 && r.lsKeys.length === 0, `none: no _ga/_gcl cookies (${r.tracking.join(' ') || 'none'}; localStorage ${r.lsKeys.join(' ') || 'none'})`);
  report(!r.log.some((x) => x.kind === 'meta' || x.kind === 'clarity'), 'none: Meta Pixel and Clarity not loaded');
  const te = toolEvents(r).map((h) => h.en);
  for (const e of ['tool_upload', 'tool_success', 'tool_download', 'tool_error']) report(te.includes(e), `none: ${e} sent (gcs ${gcsSet(toolEvents(r).filter((h) => h.en === e))})`);
}
// ── accept all ──
{
  const r = await scenario('accept');
  results.push(r);
  const after = ga(r).filter((h) => h.phase !== 'load');
  const pv = after.filter((h) => h.en === 'page_view');
  report(pv.length > 0 && pv.every((h) => h.gcs === 'G111'), `accept: page_view after choice gcs=G111 (${gcsSet(pv)})`);
  report(after.every((h) => h.gcs === 'G111'), `accept: every GA4 hit after choice G111 (${gcsSet(after)})`);
  report(r.tracking.some((c) => c.startsWith('_ga')), `accept: _ga cookie set (${r.tracking.join(' ')})`);
  report(r.tracking.some((c) => c.startsWith('_gcl')) || r.lsKeys.length > 0, `accept: Google Ads _gcl storage set (${[...r.tracking.filter((c) => c.startsWith('_gcl')), ...r.lsKeys].join(' ') || 'none'})`);
  report(!r.log.some((x) => x.phase === 'load' && (x.kind === 'meta' || x.kind === 'clarity')), 'accept: Meta Pixel and Clarity not loaded before the click');
  report(r.log.some((x) => x.kind === 'meta') && r.log.some((x) => x.kind === 'clarity'), 'accept: Meta Pixel and Clarity load after the click');
  const te = toolEvents(r).map((h) => h.en);
  for (const e of ['tool_upload', 'tool_success', 'tool_download', 'tool_error']) report(te.includes(e), `accept: ${e} sent (gcs ${gcsSet(toolEvents(r).filter((h) => h.en === e))})`);
}
// ── essential only ──
{
  const r = await scenario('reject');
  results.push(r);
  report(ga(r).length > 0 && ga(r).every((h) => h.gcs === 'G100'), `reject: every GA4 hit G100 (${gcsSet(ga(r))})`);
  report(r.tracking.length === 0 && r.lsKeys.length === 0, `reject: no _ga/_gcl cookies (${r.tracking.join(' ') || 'none'})`);
  report(!r.log.some((x) => x.kind === 'meta' || x.kind === 'clarity'), 'reject: Meta Pixel and Clarity never loaded');
  const te = toolEvents(r).map((h) => h.en);
  for (const e of ['tool_upload', 'tool_success', 'tool_download', 'tool_error']) report(te.includes(e), `reject: ${e} sent (gcs ${gcsSet(toolEvents(r).filter((h) => h.en === e))})`);
}
// ── analytics only ──
{
  const r = await scenario('custom');
  results.push(r);
  const after = ga(r).filter((h) => h.phase !== 'load');
  report(after.length > 0 && after.every((h) => h.gcs === 'G101'), `custom (analytics only): GA4 hits G101 (${gcsSet(after)})`);
  report(r.tracking.some((c) => c.startsWith('_ga')) && !r.tracking.some((c) => c.startsWith('_gcl')), `custom: _ga set, no _gcl (${r.tracking.join(' ')})`);
  report(!r.log.some((x) => x.kind === 'meta' || x.kind === 'clarity'), 'custom: Meta Pixel and Clarity not loaded');
}
// ── choice saved earlier: the first page_view already carries it ──
for (const [name, stored, want] of [
  ['stored-accept', { analytics: true, ads: true, clarity: true }, 'G111'],
  ['stored-reject', { analytics: false, ads: false, clarity: false }, 'G100'],
]) {
  const r = await scenario(name, { stored });
  results.push(r);
  const first = ga(r).find((h) => h.en === 'page_view');
  report(first?.gcs === want, `${name}: first page_view gcs=${first?.gcs} (expected ${want})`);
  report(!r.bannerShown, `${name}: banner not shown again`);
  const upd = r.dl.indexOf('consent:update');
  report(upd > 0 && upd < r.dl.indexOf('config:G-XFTXB61F2C') && r.dl.filter((x) => x === 'consent:update').length === 1,
    `${name}: saved choice sent once, in <head> before config (${r.dl.slice(0, 7).join(' → ')})`);
  report(ga(r).every((h) => h.gcs === want), `${name}: every GA4 hit ${want} (${gcsSet(ga(r))})`);
}

await browser.close();

console.log('\n| الحالة | طلبات GA4 | gcs | page_view | أحداث الأدوات | كوكيز تتبع | Meta / Clarity |');
console.log('|---|---|---|---|---|---|---|');
for (const r of results) {
  const g = ga(r);
  const te = [...new Set(toolEvents(r).map((h) => h.en))].join(' ');
  const mc = `${r.log.some((x) => x.kind === 'meta') ? 'Meta ✓' : 'Meta ✗'} / ${r.log.some((x) => x.kind === 'clarity') ? 'Clarity ✓' : 'Clarity ✗'}`;
  console.log(`| ${r.name} | ${g.length} | ${gcsSet(g)} | ${g.filter((h) => h.en === 'page_view').length} | ${te || '—'} | ${r.tracking.join(' ') || 'لا شيء'} | ${mc} |`);
}

if (shots) {
  writeFileSync(`${shots}/requests.json`, JSON.stringify(results, null, 2));
  // A readable picture of the captured requests (what DevTools' Network tab would list).
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: 1400, height: 800 } });
  const esc = (s) => String(s ?? '').replace(/[&<>]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' })[c]);
  for (const r of results.filter((x) => ['none', 'accept', 'reject'].includes(x.name))) {
    const rows = r.log
      .filter((x) => x.kind === 'ga4')
      .map((x) => `<tr><td>${esc(x.phase)}</td><td>${esc(x.en)}</td><td class="${x.gcs === 'G111' ? 'g' : 'd'}">${esc(x.gcs)}</td><td>${esc(x.gcd)}</td><td class="u">${esc(x.url)}</td></tr>`)
      .join('');
    await p.setContent(`<!doctype html><meta charset="utf-8"><style>body{font:13px system-ui;margin:16px}h2{margin:0 0 8px}table{border-collapse:collapse;width:100%}td,th{border:1px solid #ccc;padding:4px 6px;text-align:left}th{background:#eee}.g{background:#d1fae5;font-weight:bold}.d{background:#fee2e2;font-weight:bold}.u{font-family:monospace;font-size:11px;color:#555}</style>
      <h2>${esc(r.name)} — ${esc(base)} — GA4 /g/collect requests</h2>
      <p>Tracking cookies after the run: <b>${esc(r.tracking.join(' ') || 'none')}</b></p>
      <table><tr><th>phase</th><th>en</th><th>gcs</th><th>gcd</th><th>request URL</th></tr>${rows}</table>`);
    await p.screenshot({ path: `${shots}/network-${r.name}.png`, fullPage: true });
  }
  await b.close();
}

console.log(failed ? '\nSOME CHECKS FAILED' : '\nALL CHECKS PASSED');
process.exit(failed ? 1 : 0);
