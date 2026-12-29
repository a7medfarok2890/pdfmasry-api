// Returning visitors on a site build: the bucket each pageview carries (window.__privateHits off production).
const { chromium } = require('playwright');
const base = process.argv[2];
const day = (s) => new Date(`${s}T10:00:00`);
(async () => {
  const b = await chromium.launch();
  let pass = 0, fail = 0;
  const check = (ok, msg) => { ok ? pass++ : fail++; console.log(`${ok ? 'PASS' : 'FAIL'} | ${msg}`); };
  const ctx = await b.newContext({ viewport: { width: 390, height: 844 }, serviceWorkers: 'block' });
  const page = await ctx.newPage();
  const visit = async (when, path = '/') => {
    await page.clock.setFixedTime(day(when));
    await page.goto(base + path, { waitUntil: 'load' });
    await page.waitForTimeout(400);
    return page.evaluate(() => ({ hits: (window.__privateHits || []).filter((h) => h.t === 'pageview'),
      store: Object.fromEntries(Object.keys(localStorage).filter((k) => /visit/.test(k)).map((k) => [k, localStorage.getItem(k)])) }));
  };
  let r = await visit('2026-12-29');
  check(r.hits[0]?.rb === 'new', `first visit → ${r.hits[0]?.rb}`);
  check(r.store.pdfmasry_first_visit === '2026-12-29' && r.store.pdfmasry_last_visit === '2026-12-29' && Object.keys(r.store).length === 2, `kept in the browser: ${JSON.stringify(r.store)}`);
  r = await visit('2026-12-29', '/tools/');
  check(r.hits[0] && r.hits[0].rb === undefined, `another page the same day → no bucket (${r.hits[0]?.rb})`);
  r = await visit('2026-12-30');
  check(r.hits[0]?.rb === 'd1_7', `the next day → ${r.hits[0]?.rb}`);
  r = await visit('2027-01-08');
  check(r.hits[0]?.rb === 'd8_30', `10 days after the first visit → ${r.hits[0]?.rb}`);
  r = await visit('2027-02-10');
  check(r.hits[0]?.rb === 'd30p', `43 days after → ${r.hits[0]?.rb}`);
  r = await visit('2027-02-11', '/?source=pwa');
  check(r.hits[0]?.rb === 'd30p' && r.hits[0]?.us === 'pwa', `from the installed app → ${r.hits[0]?.rb}, us=${r.hits[0]?.us}`);
  const keys = await page.evaluate(() => Object.keys(localStorage));
  check(!keys.some((k) => /id|uuid|fingerprint|visitor/i.test(k.replace(/_visit$/, ''))), `no id kept (localStorage keys: ${keys.join(', ')})`);
  const cookies = await ctx.cookies();
  // Cookies the host sets on previews (Netlify) aren't ours; ours would be on the page's own origin from JS.
  const jsCookie = await page.evaluate(() => document.cookie);
  console.log(`INFO | cookies in the browser: ${cookies.map((c) => c.name + ' @' + c.domain + (c.httpOnly ? ' httpOnly' : '')).join(', ') || 'none'}`);
  check(!/pdfmasry|visit/i.test(cookies.map((c) => c.name).join(' ')) && !/visit/i.test(jsCookie), `the counter set no cookie`);
  await ctx.close();

  // Storage blocked (site data off; private mode in some browsers): reading localStorage throws.
  const blocked = await b.newContext({ serviceWorkers: 'block' });
  await blocked.addInitScript(() => Object.defineProperty(window, 'localStorage', { get() { throw new DOMException('denied', 'SecurityError'); } }));
  const p2 = await blocked.newPage();
  const errors = [];
  p2.on('pageerror', (e) => errors.push(String(e)));
  await p2.goto(base + '/', { waitUntil: 'load' });
  await p2.waitForTimeout(400);
  const h2 = await p2.evaluate(() => (window.__privateHits || []).filter((h) => h.t === 'pageview'));
  check(h2[0]?.rb === 'unknown', `storage blocked → ${h2[0]?.rb}`);
  check(!errors.some((e) => /private-hit|return-visit|takeReturnBucket/.test(e)), `the counter threw nothing into the page`);
  await blocked.close();

  // A fresh private window (Chromium incognito keeps storage until it closes): new, then nothing more that day.
  const priv = await b.newContext({ serviceWorkers: 'block' });
  const p3 = await priv.newPage();
  await p3.goto(base + '/', { waitUntil: 'load' }); await p3.waitForTimeout(300);
  const h3 = await p3.evaluate(() => (window.__privateHits || []).map((h) => h.rb));
  check(h3[0] === 'new', `fresh private window (storage works there) → ${h3[0]}`);
  await priv.close();
  await b.close();
  console.log(`RESULT ${pass} passed, ${fail} failed`);
})();
