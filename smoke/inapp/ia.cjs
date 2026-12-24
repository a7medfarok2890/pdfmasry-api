// In-app browser checks: node ia.cjs <base> <shots-dir>
const { chromium, devices } = require('playwright');
const path = require('path');
const BASE = process.argv[2];
const SHOTS = process.argv[3] || 'shots';
const IN = path.join(__dirname, 'in');
const UA = {
  fbAndroid: 'Mozilla/5.0 (Linux; Android 13; SM-A515F Build/TP1A.220624.014; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/120.0.6099.230 Mobile Safari/537.36 [FB_IAB/FB4A;FBAV/447.0.0.40.110;]',
  fbIphone: 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_2 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 [FBAN/FBIOS;FBDV/iPhone14,5;FBMD/iPhone;FBSN/iOS;FBSV/17.2;FBSS/3;FBID/phone;FBLC/en_US;FBOP/5;FBRV/0]',
  igAndroid: 'Mozilla/5.0 (Linux; Android 14; SM-S911B Build/UP1A.231005.007; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/120.0.6099.193 Mobile Safari/537.36 Instagram 312.0.0.32.112 Android (34/14; 450dpi; 1080x2340; samsung; SM-S911B; dm1q; qcom; ar_EG; 548323758)',
};
let pass = 0, fail = 0;
const ok = (c, m) => { console.log(`${c ? 'PASS' : 'FAIL'} | ${m}`); c ? pass++ : fail++; };

// A stand-in for navigator.share (headless Chromium on Linux has none), recording what it gets.
const shareStub = () => {
  window.__shared = [];
  navigator.canShare = (d) => !!(d && d.files && d.files.length);
  navigator.share = async (d) => { window.__shared.push(d.files.map((f) => ({ name: f.name, type: f.type, size: f.size }))); };
};

async function ctxFor(b, kind, { share = false, gate = false } = {}) {
  const dev = kind === 'fbIphone' ? devices['iPhone 13'] : devices['Pixel 7'];
  const ctx = await b.newContext({ ...dev, ...(UA[kind] ? { userAgent: UA[kind] } : {}), locale: 'ar', acceptDownloads: true, permissions: ['clipboard-read', 'clipboard-write'] });
  await ctx.addInitScript(() => { try { localStorage.setItem('pdfmasry_cookie_consent_v2', JSON.stringify({ analytics: false, ads: false, clarity: false, ts: Date.now() })); } catch {} });
  if (share) await ctx.addInitScript(shareStub);
  // The older flows start as if the visitor tapped «كمّل هنا على أي حال»; the gate has its own checks.
  if (!gate) await ctx.addInitScript(() => { try { sessionStorage.setItem('pdfmasry_inapp_stay', '1'); } catch {} });
  await ctx.route(/googletagmanager|google-analytics|googlesyndication|clarity|facebook\.net|saashub|turbo0|railway\.app\/api\/hit|netlify-cdp-never/, (r) => r.abort());
  return ctx;
}
// The site's own CSS must hide Netlify's preview drawer (previews only): record what it looks like.
const drawer = [];
async function go(p, url) {
  await p.goto(url, { waitUntil: 'load' });
  await p.waitForTimeout(1200);
  drawer.push(await p.evaluate(() => {
    const el = document.querySelector('[data-netlify-deploy-id]');
    return el ? getComputedStyle(el).display : 'absent';
  }));
}
// Previews keep tool events in window.__toolEvents; on pdfmasry.com they go to gtag → dataLayer
// (Google's script itself is blocked above, so nothing reaches GA4 from this test).
const events = (p) => p.evaluate(() => {
  const own = (window.__toolEvents ?? []).map((e) => ({ name: e.name, ...e.params }));
  if (own.length) return own;
  return (window.dataLayer ?? [])
    .map((a) => Array.from(a))
    .filter((a) => a[0] === 'event' && /^tool_/.test(a[1]))
    .map((a) => ({ name: a[1], ...a[2] }));
});
async function noDownload(p, fn, ms = 2500) {
  let got = false;
  const h = () => { got = true; };
  p.on('download', h);
  await fn();
  await p.waitForTimeout(ms);
  p.off('download', h);
  return !got;
}
async function sheetImages(p) {
  await p.waitForSelector('#fd-sheet', { timeout: 15000 });
  for (let i = 0; i < 100; i++) {
    const n = await p.locator('#fd-sheet img.fd-img').count();
    const txt = await p.locator('#fd-sheet [data-fd-images]').innerText();
    if (n > 0 || !/بنجهّز/.test(txt)) break;
    await p.waitForTimeout(200);
  }
  return p.$$eval('#fd-sheet img.fd-img', (imgs) => imgs.map((i) => ({ src: i.src.slice(0, 22), w: i.naturalWidth, h: i.naturalHeight })));
}
const closeSheet = (p) => p.click('#fd-sheet [data-fd-close]');

async function idCard(p) {
  await go(p, `${BASE}/tools/id-card-a4/`);
  for (const [side, f] of [['front', 'card.jpg'], ['back', 'card2.jpg']]) {
    await p.setInputFiles(`#ic-file-${side}`, path.join(IN, f));
    await p.waitForSelector('#ic-apply', { state: 'visible', timeout: 15000 });
    await p.click('#ic-apply');
    await p.waitForTimeout(400);
  }
  await p.waitForFunction(() => !document.getElementById('ic-pdf').disabled, null, { timeout: 15000 }).catch(() => {});
}

async function run() {
  const b = await chromium.launch();
  for (const kind of ['fbAndroid', 'fbIphone']) {
    const label = kind === 'fbAndroid' ? 'Facebook Android' : 'Facebook iPhone';
    const ctx = await ctxFor(b, kind);
    const p = await ctx.newPage();
    const errors = [];
    p.on('pageerror', (e) => errors.push(p.url().replace(BASE, '') + ' ' + String(e.stack || e).replace(/\s+/g, ' ').slice(0, 400)));

    // Banner + ID card
    await idCard(p);
    const banner = p.locator('#inapp-banner');
    {
      // Crop screen: «تم» and «إلغاء» keep a gap above the bottom edge.
      await p.setInputFiles('#ic-file-front', path.join(IN, 'card.jpg'));
      await p.waitForSelector('#ic-apply', { state: 'visible', timeout: 15000 });
      const gap = await p.evaluate(() => Math.min(...['ic-apply', 'ic-cancel'].map((id) => window.innerHeight - document.getElementById(id).getBoundingClientRect().bottom)));
      ok(gap >= 20, `${label}: crop buttons sit ${Math.round(gap)}px above the bottom of the screen (≥ 20)`);
      await p.screenshot({ path: `${SHOTS}/${kind}-crop.png` });
      await p.click('#ic-apply');
      await p.waitForTimeout(300);
    }
    {
      // A JS error and an unhandled rejection: reported without the message.
      await p.evaluate(() => {
        const boom = () => { throw new TypeError('secret أحمد 0100'); };
        setTimeout(boom, 0);
        setTimeout(boom, 0); // the same error again: counted once
        Promise.reject(new RangeError('secret 2'));
      });
      await p.waitForTimeout(500);
      const je = (await events(p)).filter((e) => e.name === 'tool_error' && e.error_type === 'in_app_js_error');
      ok(je.length === 2 && je.some((e) => e.js_error_kind === 'error' && e.js_error_name === 'TypeError') && je.some((e) => e.js_error_kind === 'rejection' && e.js_error_name === 'RangeError'), `${label}: JS error + rejection reported once each ${JSON.stringify(je.map(({ js_error_kind, js_error_name, js_error_where, js_error_line, tool_name, in_app }) => ({ js_error_kind, js_error_name, js_error_where, js_error_line, tool_name, in_app })))}`);
      ok(!JSON.stringify(je).includes('secret'), `${label}: no error message sent`);
      errors.length = 0; // the errors above were thrown on purpose
    }
    ok(await banner.isVisible(), `${label}: banner shown on the ID card page`);
    const btxt = await banner.innerText();
    ok(/افتح الصفحة في (Chrome|Safari) عشان التحميل يشتغل/.test(btxt), `${label}: banner says open in ${kind === 'fbIphone' ? 'Safari' : 'Chrome'}: "${btxt.split('\n')[0]}"`);
    ok(kind === 'fbIphone' ? /···/.test(btxt) && /Safari/.test(btxt) : /⋮/.test(btxt) && /Chrome/.test(btxt), `${label}: steps use the right menu`);
    await p.screenshot({ path: `${SHOTS}/${kind}-banner.png` });
    await banner.locator('[data-fd-copy]').click();
    await p.waitForTimeout(300);
    const copied = await p.evaluate(() => navigator.clipboard.readText().catch(() => ''));
    ok(copied === `${BASE}/tools/id-card-a4/?from_inapp=1`, `${label}: «نسخ اللينك» copies the page link + from_inapp=1 (${copied})`);
    const openHref = await banner.locator('[data-fd-open]').getAttribute('href');
    ok(kind === 'fbIphone' ? openHref.startsWith('x-safari-http') : openHref.startsWith('intent://'), `${label}: open-in-browser link ${openHref.slice(0, 40)}…`);

    let none = await noDownload(p, () => p.click('#ic-pdf'));
    const imgs = await sheetImages(p);
    ok(none, `${label}: ID card PDF did not try a download that would fail`);
    ok(imgs.length === 1 && imgs[0].src.startsWith('data:image/jpeg') && imgs[0].w >= 2000, `${label}: ID card shown as one A4 picture (${imgs.map((i) => `${i.w}×${i.h}`)})`);
    const hint = await p.locator('#fd-sheet').innerText();
    ok(/اضغط مطوّل على الصورة واختار/.test(hint), `${label}: long-press hint shown`);
    await p.screenshot({ path: `${SHOTS}/${kind}-idcard-sheet.png` });
    await p.locator('#fd-sheet [data-fd-list]').scrollIntoViewIfNeeded();
    await p.screenshot({ path: `${SHOTS}/${kind}-idcard-sheet-image.png` });
    await closeSheet(p);
    await p.click('#ic-pdf');
    await sheetImages(p);
    await closeSheet(p);
    let ev = await events(p);
    const inapp = ev.filter((e) => e.name === 'tool_error' && e.error_type === 'in_app_browser');
    ok(inapp.length === 1 && inapp[0].tool_name === 'id-card-a4' && inapp[0].in_app === 'facebook' && inapp[0].in_app_os === (kind === 'fbIphone' ? 'ios' : 'android'), `${label}: one in_app_browser event for 2 tries ${JSON.stringify(inapp[0] || {})}`);
    ok(!ev.some((e) => e.name === 'tool_download'), `${label}: no tool_download counted for a download that did not happen`);
    none = await noDownload(p, () => p.click('#ic-jpg'));
    const jimgs = await sheetImages(p);
    ok(none && jimgs.length === 1, `${label}: ID card JPG also goes to the picture sheet`);
    await closeSheet(p);

    // Image compression
    await go(p, `${BASE}/tools/compress-image/`);
    ok(await p.locator('#inapp-banner').isVisible(), `${label}: banner on compress-image`);
    await p.setInputFiles('#ci-file', [path.join(IN, 'card.jpg'), path.join(IN, 'card2.jpg')]);
    await p.click('#ci-go');
    for (let i = 0; i < 200; i++) { if (await p.evaluate(() => document.getElementById('ci-progress')?.classList.contains('hidden') && document.querySelectorAll('#ci-list li').length > 0)) break; await p.waitForTimeout(150); }
    none = await noDownload(p, () => p.locator('#ci-list .ci-dl').first().click());
    let ci = await sheetImages(p);
    ok(none && ci.length === 1, `${label}: one compressed image shown in the sheet (${ci.length})`);
    await closeSheet(p);
    none = await noDownload(p, () => p.click('#ci-zip'));
    ci = await sheetImages(p);
    ok(none && ci.length === 2, `${label}: ZIP becomes the 2 images (${ci.length})`);
    await closeSheet(p);

    // A PDF tool on the shared engine (merge)
    await go(p, `${BASE}/tools/merge/`);
    ok(await p.locator('#inapp-banner').isVisible(), `${label}: banner on merge`);
    await p.setInputFiles('#file-input', [path.join(IN, 'a.pdf'), path.join(IN, 'b.pdf')]);
    await p.click('#start-process-btn');
    await p.waitForSelector('#download-btn', { state: 'visible', timeout: 30000 });
    none = await noDownload(p, () => p.click('#download-btn'));
    const pages = await sheetImages(p);
    ok(none && pages.length === 3, `${label}: merged PDF shown as its 3 pages (${pages.map((i) => `${i.w}×${i.h}`)})`);
    await p.screenshot({ path: `${SHOTS}/${kind}-merge-sheet.png` });
    await closeSheet(p);
    ev = await events(p);
    ok(ev.some((e) => e.name === 'tool_error' && e.error_type === 'in_app_browser' && e.tool_name === 'merge'), `${label}: in_app_browser event for merge`);

    // Fill PDF
    await go(p, `${BASE}/tools/fill-pdf/`);
    await p.setInputFiles('#pf-file-input', path.join(IN, 'a.pdf'));
    await p.waitForSelector('#pf-download-btn', { state: 'visible', timeout: 30000 });
    none = await noDownload(p, () => p.click('#pf-download-btn'), 4000);
    const fp = await sheetImages(p);
    ok(none && fp.length === 2, `${label}: filled PDF shown as 2 pages (${fp.length})`);
    await closeSheet(p);

    // Vouchers
    await go(p, `${BASE}/tools/receipt-voucher/`);
    await p.fill('#vc-party', 'مؤسسة الأفق');
    await p.fill('#vc-amount', '1250');
    await p.waitForTimeout(1500);
    none = await noDownload(p, () => p.click(kind === 'fbIphone' || kind === 'fbAndroid' ? '#vc-download-m' : '#vc-download'), 4000);
    const vp = await sheetImages(p);
    ok(none && vp.length === 1, `${label}: voucher shown as a picture (${vp.map((i) => `${i.w}×${i.h}`)})`);
    await closeSheet(p);
    ok(errors.length === 0, `${label}: no page errors ${errors.slice(0, 2)}`);
    await ctx.close();
  }

  // A server tool (unlock): the API's file is fetched and shown as pages. Needs the real API, so not on localhost.
  if (!/localhost/.test(BASE)) {
    const ctx = await ctxFor(b, 'fbAndroid');
    const p = await ctx.newPage();
    await go(p, `${BASE}/tools/unlock/`);
    await p.setInputFiles('#file-input', path.join(IN, 'locked.pdf'));
    await p.fill('#pdf-password', 'Masry-2026');
    await p.click('#start-process-btn');
    await p.waitForSelector('#download-btn', { state: 'visible', timeout: 90000 });
    const href = await p.getAttribute('#download-btn', 'href');
    const none = await noDownload(p, () => p.click('#download-btn'), 4000);
    const pages = await sheetImages(p);
    ok(none && pages.length === 2, `Facebook Android: unlock (server) result fetched from the API and shown as 2 pages (${href.slice(0, 50)}…)`);
    const ev = await events(p);
    ok(ev.some((e) => e.name === 'tool_error' && e.error_type === 'in_app_browser' && e.tool_name === 'unlock' && e.processing_side === 'server'), 'Facebook Android: in_app_browser event for unlock (server)');
    await p.screenshot({ path: `${SHOTS}/fbAndroid-unlock-sheet.png` });
    await ctx.close();
  }


  // ── Full-screen "open in Chrome / Safari" message ──
  {
    const ctx = await ctxFor(b, 'fbAndroid', { gate: true });
    const p = await ctx.newPage();
    const navs = [];
    p.on('request', (r) => { if (r.isNavigationRequest()) navs.push(r.url()); });
    await p.goto(`${BASE}/tools/id-card-a4/?utm_source=fb_test&utm_campaign=gate`, { waitUntil: 'load' });
    await p.waitForTimeout(300);
    const g = p.locator('#inapp-gate');
    ok(await g.isVisible(), 'Messenger/Facebook Android: full-screen message on arrival, before any photo');
    const gt = await g.innerText();
    ok(/عشان الأداة تشتغل والتحميل يتم، هنفتح الصفحة في Chrome/.test(gt), `Facebook Android: message text "${gt.split('\n').find((l) => /عشان/.test(l))}"`);
    const href = await g.locator('[data-g-open]').getAttribute('href');
    ok(href.startsWith('intent://') && href.includes('package=com.android.chrome') && href.includes('utm_source=fb_test') && href.includes('utm_campaign=gate') && href.includes('from_inapp=1') && href.includes('S.browser_fallback_url='), `Facebook Android: «افتح في Chrome» = Chrome intent with the utm + from_inapp=1 + fallback (${href.slice(0, 110)}…)`);
    ok(/خلال 2/.test(await g.locator('[data-g-countdown]').innerText()), 'Facebook Android: visible countdown before opening by itself');
    await p.screenshot({ path: `${SHOTS}/gate-android.png` });
    await p.waitForTimeout(2600);
    const ev = await events(p).catch(() => []);
    ok(navs.some((u) => u.startsWith('intent://')) || ev.some((e) => e.error_type === 'in_app_open_auto'), `Facebook Android: tried to open Chrome by itself after 2 s (${navs.filter((u) => !u.startsWith('http')).map((u) => u.slice(0, 30))})`);
    await ctx.close();
  }
  {
    const ctx = await ctxFor(b, 'fbAndroid', { gate: true });
    const p = await ctx.newPage();
    await p.goto(`${BASE}/tools/id-card-a4/`, { waitUntil: 'load' });
    await p.click('#inapp-gate [data-g-stay]');
    await p.waitForTimeout(300);
    ok(!(await p.locator('#inapp-gate').isVisible()) && (await p.locator('#inapp-banner').isVisible()), 'Facebook Android: «كمّل هنا على أي حال» closes it, the banner stays above the tool');
    let ev = await events(p);
    ok(['in_app_gate_shown', 'in_app_stay'].every((t) => ev.some((e) => e.name === 'tool_error' && e.error_type === t && e.tool_name === 'id-card-a4')) && !ev.some((e) => e.error_type === 'in_app_open_auto'), `Facebook Android: shown + stay counted, no auto-open after «كمّل هنا» (${ev.filter((e) => /in_app_/.test(e.error_type || '')).map((e) => e.error_type)})`);
    await p.waitForTimeout(2500);
    ok(p.url().startsWith(BASE), 'Facebook Android: staying cancels the automatic opening');
    await go(p, `${BASE}/tools/merge/`);
    ok(!(await p.locator('#inapp-gate').isVisible()), 'Facebook Android: after «كمّل هنا» the next tool does not ask again (this visit)');
    await ctx.close();
  }
  {
    const ctx = await ctxFor(b, 'fbIphone', { gate: true });
    const p = await ctx.newPage();
    await p.goto(`${BASE}/tools/compress-image/?utm_source=ig`, { waitUntil: 'load' });
    await p.waitForTimeout(300);
    const g = p.locator('#inapp-gate');
    ok(await g.isVisible() && /هنفتح الصفحة في Safari/.test(await g.innerText()), 'Facebook iPhone: message says Safari');
    const href = await g.locator('[data-g-open]').getAttribute('href');
    ok(href.startsWith(`x-safari-${BASE}/tools/compress-image/`) && href.includes('utm_source=ig') && href.includes('from_inapp=1'), `Facebook iPhone: «افتح في Safari» = ${href}`);
    ok((await g.locator('[data-g-countdown]').innerText()) === '', 'Facebook iPhone: no automatic opening');
    await g.locator('[data-g-open]').click({ noWaitAfter: true }).catch(() => {});
    await p.waitForTimeout(2300);
    const help = g.locator('[data-g-help]');
    ok(await help.isVisible() && /···/.test(await help.innerText()) && /Safari/.test(await help.innerText()), 'Facebook iPhone: Safari did not open → steps «··· ← فتح في Safari» + copy link shown');
    await help.locator('[data-fd-copy]').click();
    await p.waitForTimeout(300);
    const copied = await p.evaluate(() => navigator.clipboard.readText().catch(() => ''));
    ok(copied === `${BASE}/tools/compress-image/?utm_source=ig&from_inapp=1`, `Facebook iPhone: «نسخ اللينك» copies ${copied}`);
    await p.screenshot({ path: `${SHOTS}/gate-iphone-help.png` });
    const ev = await events(p);
    ok(ev.some((e) => e.error_type === 'in_app_open_click' && e.in_app_os === 'ios'), 'Facebook iPhone: button tap counted');
    await ctx.close();
  }
  {
    // Arrival in the real browser
    const ctx = await ctxFor(b, 'normal');
    const p = await ctx.newPage();
    await p.goto(`${BASE}/tools/id-card-a4/?utm_source=fb_test&from_inapp=1`, { waitUntil: 'load' });
    await p.waitForTimeout(500);
    const ev = await events(p);
    ok(ev.filter((e) => e.error_type === 'in_app_arrived' && e.tool_name === 'id-card-a4').length === 1, 'Chrome: visit with from_inapp=1 counted as an arrival');
    ok(p.url() === `${BASE}/tools/id-card-a4/?utm_source=fb_test`, `Chrome: from_inapp removed from the address, utm kept (${p.url()})`);
    ok(!(await p.locator('#inapp-gate').isVisible()), 'Chrome: no message');
    // The card boxes open the rear camera
    const fc = p.waitForEvent('filechooser', { timeout: 5000 });
    await p.click('.ic-slot[data-side="front"] .ic-thumb');
    const chooser = await fc.catch(() => null);
    const attrs = chooser ? await chooser.element().evaluate((el) => ({ id: el.id, accept: el.accept, capture: el.getAttribute('capture') })) : null;
    ok(attrs && attrs.id === 'ic-camera-front' && attrs.accept === 'image/*' && attrs.capture === 'environment', `ID card: tapping the box opens the camera input ${JSON.stringify(attrs)}`);
    await chooser?.setFiles(path.join(IN, 'card.jpg'));
    ok(!!(await p.waitForSelector('#ic-apply', { state: 'visible', timeout: 10000 }).catch(() => null)), 'ID card: a photo from the box goes to the crop screen');
    await ctx.close();
  }

  // Instagram: wording
  {
    const ctx = await ctxFor(b, 'igAndroid');
    const p = await ctx.newPage();
    await go(p, `${BASE}/tools/merge/`);
    ok(/من جوه إنستجرام/.test(await p.locator('#inapp-banner').innerText()), 'Instagram Android: banner names Instagram');
    await ctx.close();
  }

  // Normal phone browser: nothing changes
  {
    const ctx = await ctxFor(b, 'normal');
    const p = await ctx.newPage();
    await idCard(p);
    ok(!(await p.locator('#inapp-banner').isVisible()), 'Chrome Android: no banner');
    await p.evaluate(() => { setTimeout(() => { throw new TypeError('x'); }, 0); });
    await p.waitForTimeout(300);
    ok(!(await events(p)).some((e) => e.error_type === 'in_app_js_error'), 'Chrome Android: JS errors not reported outside in-app browsers');
    const dl = p.waitForEvent('download', { timeout: 15000 });
    await p.click('#ic-pdf');
    const d = await dl;
    ok(/\.pdf$/.test(d.suggestedFilename()) && !(await p.locator('#fd-sheet').count()), `Chrome Android: ID card PDF downloads as before (${d.suggestedFilename()})`);
    ok(!(await p.locator('#ic-share .fd-share').isVisible()), 'Chrome Android without share support: no share button');
    await go(p, `${BASE}/tools/merge/`);
    await p.setInputFiles('#file-input', [path.join(IN, 'a.pdf'), path.join(IN, 'b.pdf')]);
    await p.click('#start-process-btn');
    await p.waitForSelector('#download-btn', { state: 'visible', timeout: 30000 });
    const dl2 = p.waitForEvent('download', { timeout: 15000 });
    await p.click('#download-btn');
    ok(!!(await dl2.catch(() => null)), 'Chrome Android: merge downloads as before');
    const ev = await events(p);
    ok(ev.some((e) => e.name === 'tool_download' && e.tool_name === 'merge') && !ev.some((e) => e.error_type === 'in_app_browser'), 'Chrome Android: tool_download counted, no in-app event');
    await ctx.close();
  }

  // A browser that shares files (as Chrome Android / Safari do): share button sends the file
  for (const kind of ['normal', 'fbIphone']) {
    const label = kind === 'normal' ? 'Phone browser with share' : 'Facebook iPhone with share';
    const ctx = await ctxFor(b, kind, { share: true });
    const p = await ctx.newPage();
    await idCard(p);
    const btn = p.locator('#ic-share .fd-share');
    ok(await btn.isVisible(), `${label}: «مشاركة» button shown on the ID card`);
    await btn.click();
    await p.waitForTimeout(1500);
    let shared = await p.evaluate(() => window.__shared);
    ok(shared.length === 1 && shared[0].length === 1 && shared[0][0].type === 'application/pdf' && /\.pdf$/.test(shared[0][0].name), `${label}: shared the ID card PDF ${JSON.stringify(shared[0] || [])}`);
    if (kind === 'fbIphone') {
      await p.click('#ic-pdf');
      await sheetImages(p);
      const sb = p.locator('#fd-sheet .fd-share');
      ok(await sb.isVisible(), `${label}: the sheet offers «مشاركة» too`);
      await p.screenshot({ path: `${SHOTS}/fbIphone-sheet-with-share.png` });
      await sb.click();
      await p.waitForTimeout(800);
      shared = await p.evaluate(() => window.__shared);
      ok(shared.length === 2 && shared[1][0].type === 'application/pdf', `${label}: sheet share sends the PDF`);
      await closeSheet(p);
    }
    await go(p, `${BASE}/tools/merge/`);
    await p.setInputFiles('#file-input', [path.join(IN, 'a.pdf'), path.join(IN, 'b.pdf')]);
    await p.click('#start-process-btn');
    await p.waitForSelector('#download-btn', { state: 'visible', timeout: 30000 });
    const ms = p.locator('#share-slot .fd-share');
    ok(await ms.isVisible(), `${label}: «مشاركة» under the merge download button`);
    await ms.click();
    await p.waitForTimeout(800);
    shared = await p.evaluate(() => window.__shared);
    const last = shared[shared.length - 1] || [];
    ok(last.length === 1 && last[0].type === 'application/pdf' && last[0].size > 500, `${label}: merge share sends the PDF ${JSON.stringify(last)}`);
    const ev = await events(p);
    ok(ev.some((e) => e.name === 'tool_download' && e.method === 'share'), `${label}: tool_download method share counted`);
    await go(p, `${BASE}/tools/compress-image/`);
    await p.setInputFiles('#ci-file', [path.join(IN, 'card.jpg'), path.join(IN, 'card2.jpg')]);
    await p.click('#ci-go');
    for (let i = 0; i < 200; i++) { if (await p.evaluate(() => document.getElementById('ci-progress')?.classList.contains('hidden') && document.querySelectorAll('#ci-list li').length > 0)) break; await p.waitForTimeout(150); }
    await p.click('#ci-share .fd-share');
    await p.waitForTimeout(800);
    shared = await p.evaluate(() => window.__shared);
    const imgs = shared[shared.length - 1] || [];
    ok(imgs.length === 2 && imgs.every((f) => f.type === 'image/jpeg'), `${label}: compressed images shared together ${JSON.stringify(imgs.map((f) => f.name))}`);
    await ctx.close();
  }
  await b.close();
  const shown = drawer.filter((d) => d !== 'absent' && d !== 'none');
  ok(shown.length === 0, `Netlify drawer hidden by the site's CSS on every page (${[...new Set(drawer)].join(', ')})`);
  console.log(`== ${pass}/${pass + fail} passed`);
}
run().catch((e) => { console.error(e); process.exit(1); });
