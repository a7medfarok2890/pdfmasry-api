// The site as an app, checked in Chromium.
//   node scripts/e2e/pwa.mjs <base-url> [shots-dir]
// With DIST=<path to dist> and a localhost base, also checks updates (it edits dist/sw.js, then puts it back).
//
// 1. Installable (Chrome's own check, through the DevTools protocol), manifest, icons, shortcuts, screenshots.
// 2. Offline: one visit to the ID card and image compression tools, then airplane mode: both open and work.
//    A server tool says it needs internet; a page never visited shows the offline page.
// 3. The install card: Android (the browser's install event), iPhone Safari (the steps), never in
//    Facebook's browser or in the installed app, gone for 30 days once closed, offered after a tool worked.
// 4. Updates: a new sw.js → "فيه تحديث جديد" → one tap → the new version runs the page.
import { chromium, devices } from 'playwright';
import { readFileSync, writeFileSync, existsSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const BASE = (process.argv[2] || 'http://localhost:4399').replace(/\/$/, '');
const SHOTS = process.argv[3] || '';
const DIST = process.env.DIST || '';
const HERE = dirname(fileURLToPath(import.meta.url));
const FX = join(HERE, 'fixtures');
let failures = 0;
const report = (ok, line) => { if (!ok) failures++; console.log(`${ok ? 'PASS' : 'FAIL'} | ${line}`); };
const shot = async (page, name) => { if (SHOTS) await page.screenshot({ path: join(SHOTS, name) }); };

const browser = await chromium.launch();
const ANDROID = devices['Pixel 7'];
const blockAds = async (ctx) => {
  await ctx.route(/googletagmanager|googlesyndication|google-analytics|doubleclick|clarity\.ms|facebook\.net/, (r) => r.abort());
  await ctx.addInitScript(() => {
    try { localStorage.setItem('pdfmasry_cookie_consent_v2', JSON.stringify({ analytics: false, ads: false, ts: Date.now() })); } catch {}
  });
};
const hideDrawer = (page) => page.addStyleTag({ content: '[data-netlify-deploy-id]{display:none!important}' }).catch(() => {});

/** Until the service worker controls the page and has saved this page and its files. */
async function waitSaved(page, path) {
  for (let i = 0; i < 120; i++) {
    const s = await page.evaluate(async (p) => {
      if (!navigator.serviceWorker?.controller) return { ctl: false };
      const pages = await caches.open('pdfmasry-pages');
      const assets = await caches.open('pdfmasry-assets');
      return { ctl: true, page: !!(await pages.match(p)), assets: (await assets.keys()).length };
    }, path).catch(() => ({ ctl: false }));
    if (s.ctl && s.page && s.assets > 0) {
      await page.waitForTimeout(2500); // the rest of this page's files
      return s;
    }
    await page.waitForTimeout(500);
  }
  return null;
}

// ── 1. installable ───────────────────────────────────────────────────
{
  const ctx = await browser.newContext({ ...ANDROID });
  await blockAds(ctx);
  const page = await ctx.newPage();
  await page.goto(BASE + '/', { waitUntil: 'load' });
  await waitSaved(page, '/');
  const cdp = await ctx.newCDPSession(page);
  const { installabilityErrors: errors = [] } = await cdp.send('Page.getInstallabilityErrors');
  report(errors.length === 0, `Chrome: installable (installability errors: ${errors.map((e) => e.errorId).join(', ') || 'none'})`);
  const app = await cdp.send('Page.getAppManifest');
  report(app.errors.length === 0, `manifest parses with no errors (${app.errors.map((e) => e.message).join('; ') || 'none'})`);
  const m = JSON.parse(app.data);
  report(m.name === 'PDF مصري' && m.short_name === 'PDF مصري', `name / short_name: ${m.name} / ${m.short_name}`);
  report(m.lang === 'ar' && m.dir === 'rtl' && m.display === 'standalone' && m.start_url === '/?source=pwa' && m.scope === '/' && m.id === '/',
    `lang=${m.lang} dir=${m.dir} display=${m.display} start_url=${m.start_url} scope=${m.scope} id=${m.id}`);
  report(m.theme_color === '#1E3A8A' && !!m.background_color, `theme_color ${m.theme_color}, background_color ${m.background_color}`);
  const sizes = async (src) => page.evaluate(async (u) => {
    const img = new Image(); img.src = u; await img.decode(); return `${img.naturalWidth}x${img.naturalHeight}`;
  }, src);
  for (const icon of m.icons) {
    const got = await sizes(icon.src);
    report(got === icon.sizes, `icon ${icon.src} (${icon.purpose}) is really ${got}`);
  }
  report(m.icons.some((i) => i.purpose === 'maskable' && i.sizes === '512x512') && m.icons.some((i) => i.purpose === 'any' && i.sizes === '192x192'),
    'icons: 192 and 512 "any", plus maskable');
  report(m.shortcuts.length === 4, `shortcuts: ${m.shortcuts.map((s) => s.name).join(' · ')}`);
  for (const s of m.shortcuts) {
    const res = await page.request.get(BASE + s.url);
    report(res.status() === 200 && (await sizes(s.icons[0].src)) === '96x96', `shortcut «${s.name}» → ${s.url} answers ${res.status()}, icon 96x96`);
  }
  for (const s of m.screenshots) {
    const got = await sizes(s.src);
    report(got === s.sizes && s.form_factor === 'narrow', `screenshot ${s.src}: ${got} (${s.form_factor})`);
  }
  const touch = await page.evaluate(() => document.querySelector('link[rel="apple-touch-icon"]')?.getAttribute('href'));
  report(touch === '/apple-touch-icon.png' && (await sizes(touch)) === '180x180', 'apple-touch-icon 180x180');
  const swHdr = await page.request.get(BASE + '/sw.js');
  report(swHdr.status() === 200, `sw.js served (${swHdr.status()}), cache-control: ${swHdr.headers()['cache-control'] || '(local server)'}`);
  await ctx.close();
}

// ── 2. offline after one visit ───────────────────────────────────────
{
  const ctx = await browser.newContext({ ...ANDROID, acceptDownloads: true });
  await blockAds(ctx);
  const page = await ctx.newPage();
  for (const p of ['/tools/id-card-a4/', '/tools/compress-image/', '/tools/pdf-to-word/']) {
    await page.goto(BASE + p, { waitUntil: 'load' });
    const s = await waitSaved(page, p);
    report(!!s, `online visit to ${p}: saved for offline (${s ? s.assets + ' files in the cache' : 'not saved'})`);
  }
  const userFiles = await page.evaluate(async () => {
    const out = [];
    for (const name of await caches.keys()) for (const r of await (await caches.open(name)).keys()) out.push(new URL(r.url).pathname);
    return out;
  });
  report(userFiles.every((u) => /^\/(_astro|fonts|pdfjs|icons|ocr)\/|^\/(tools\/[\w-]+\/|offline\/|)$|\.(webmanifest|png|svg)$/.test(u)),
    `the caches hold site files only (${userFiles.length}): no blob:, no API, no user file`);

  await ctx.setOffline(true);
  // ID card, offline
  await page.goto(BASE + '/tools/id-card-a4/', { waitUntil: 'load' });
  await hideDrawer(page);
  report(await page.locator('#ic-root').isVisible(), 'offline: the ID card tool opens');
  const waitCrop = async () => { for (let i = 0; i < 200; i++) { if (await page.locator('#ic-crop').isVisible()) return true; await page.waitForTimeout(150); } return false; };
  await page.setInputFiles('.ic-file[data-side="front"]', join(FX, 'idcard', 'card-front-flat.png'));
  const c1 = await waitCrop(); if (c1) { await page.click('#ic-apply'); await page.waitForTimeout(500); }
  await page.setInputFiles('.ic-file[data-side="back"]', join(FX, 'idcard', 'back-upside-down.jpg'));
  const c2 = await waitCrop(); if (c2) { await page.click('#ic-apply'); await page.waitForTimeout(500); }
  let pdfBytes = 0;
  try {
    const [dl] = await Promise.all([page.waitForEvent('download', { timeout: 30000 }), page.click('#ic-pdf')]);
    pdfBytes = readFileSync(await dl.path()).length;
  } catch (e) { /* reported below */ }
  report(c1 && c2 && pdfBytes > 10000, `offline: ID card front + back → A4 PDF downloaded (${Math.round(pdfBytes / 1024)} KB)`);
  await shot(page, 'offline-idcard.png');

  // Image compression, offline
  await page.goto(BASE + '/tools/compress-image/', { waitUntil: 'load' });
  await hideDrawer(page);
  await page.setInputFiles('#ci-file', join(FX, 'idcard', 'front-tilted.jpg'));
  await page.waitForTimeout(500);
  await page.click('#ci-go');
  let done = false;
  for (let i = 0; i < 120 && !done; i++) { done = await page.locator('#ci-results').isVisible(); if (!done) await page.waitForTimeout(250); }
  report(done, 'offline: image compression works (results shown)');
  await shot(page, 'offline-compress-image.png');
  const afterSuccess = await page.locator('#pwa-float .pwa-card, #result-zone .pwa-card').count();
  report(afterSuccess === 0, `no install card offered in this run (no install event in this browser): ${afterSuccess}`);

  // Server tool, offline
  await page.goto(BASE + '/tools/pdf-to-word/', { waitUntil: 'load' });
  await hideDrawer(page);
  report(await page.locator('#pwa-offline-note').isVisible(), 'offline: PDF to Word opens with «الأداة دي محتاجة إنترنت»');
  await page.setInputFiles('#file-input', join(HERE, '..', '..', 'tests', 'fixtures', 'real-world', 'arabic-scanned.pdf'));
  await page.waitForTimeout(500);
  if (await page.locator('#start-process-btn').isVisible()) await page.click('#start-process-btn');
  await page.waitForTimeout(800);
  const msg = await page.locator('#tool-error').innerText().catch(() => '');
  report(/محتاجة إنترنت/.test(msg), `offline: converting says so right away: «${msg.replace(/\s+/g, ' ').slice(0, 80)}»`);
  await shot(page, 'offline-server-tool.png');

  // Never visited → offline page
  await page.goto(BASE + '/tools/protect/', { waitUntil: 'load' }).catch(() => {});
  const h1 = await page.locator('h1').first().innerText().catch(() => '');
  report(/مفيش اتصال/.test(h1), `offline: a page never visited shows the offline page («${h1}»)`);
  await shot(page, 'offline-page.png');
  await ctx.setOffline(false);
  await ctx.close();
}

// ── 3. the install card ──────────────────────────────────────────────
const fakePrompt = () => {
  const e = new Event('beforeinstallprompt', { cancelable: true });
  e.prompt = async () => { window.__prompted = (window.__prompted || 0) + 1; };
  e.userChoice = Promise.resolve({ outcome: 'accepted' });
  window.dispatchEvent(e);
};
{
  const ctx = await browser.newContext({ ...ANDROID });
  await blockAds(ctx);
  const page = await ctx.newPage();
  await page.goto(BASE + '/?ga_debug=1', { waitUntil: 'load' });
  await hideDrawer(page);
  report(!(await page.locator('#pwa-install-btn').isVisible()), 'Android, before the browser offers it: no install button');
  await page.evaluate(fakePrompt);
  await page.waitForTimeout(300);
  report(await page.locator('#pwa-install-btn').isVisible(), 'Android: «ثبّت التطبيق» in the header once the browser can install');
  report(await page.locator('[data-install-slot] .pwa-card').isVisible(), 'Android: install card on the home page');
  await page.locator('[data-install-slot]').scrollIntoViewIfNeeded();
  await shot(page, 'install-card-home.png');
  await page.evaluate(() => window.scrollTo(0, 0));
  await shot(page, 'install-button-header.png');
  await page.click('[data-install-slot] [data-install-trigger]');
  await page.waitForTimeout(300);
  // Preview / local: window.__appEvents. pdfmasry.com: the gtag calls in dataLayer (['event', name, params]).
  const appEvents = () => page.evaluate(() => [
    ...(window.__appEvents || []).map((e) => [e.name, e.params]),
    ...(window.dataLayer || []).filter((x) => x && x[0] === 'event' && /^app_/.test(x[1])).map((x) => [x[1], x[2] || {}]),
  ].map(([n, p]) => `${n}:${p.placement || ''}:${p.outcome || ''}`));
  const ev = { prompted: await page.evaluate(() => window.__prompted || 0), events: await appEvents() };
  report(ev.prompted === 1, `tap → the browser's install window opens (prompt() called ${ev.prompted}×)`);
  report(ev.events.includes('app_install_prompt_shown:home:') && ev.events.includes('app_install_click:home:accepted'), `events: ${ev.events.join(', ')}`);
  await page.evaluate(() => window.dispatchEvent(new Event('appinstalled')));
  const ev2 = (await appEvents()).map((e) => e.split(':')[0]);
  report(ev2.includes('app_installed') && !(await page.locator('#pwa-install-btn').isVisible()), 'appinstalled → app_installed counted, button gone');

  // Close the card: not again for 30 days
  await page.goto(BASE + '/', { waitUntil: 'load' });
  await page.evaluate(fakePrompt);
  await page.waitForTimeout(200);
  await page.click('[data-install-slot] [data-install-close]');
  await page.reload({ waitUntil: 'load' });
  await page.evaluate(fakePrompt);
  await page.waitForTimeout(200);
  const stored = await page.evaluate(() => Number(localStorage.getItem('pdfmasry_install_dismissed_at')));
  report((await page.locator('[data-install-slot] .pwa-card').count()) === 0 && stored > 0, 'closed card stays away (30 days, localStorage)');
  await page.evaluate(() => localStorage.removeItem('pdfmasry_install_dismissed_at'));

  // After the first tool that worked
  await page.goto(BASE + '/tools/compress-image/?ga_debug=1', { waitUntil: 'load' });
  await hideDrawer(page);
  await page.evaluate(fakePrompt);
  await page.setInputFiles('#ci-file', join(FX, 'idcard', 'front-tilted.jpg'));
  await page.waitForTimeout(400);
  await page.click('#ci-go');
  let card = false;
  for (let i = 0; i < 120 && !card; i++) { card = await page.locator('#pwa-float .pwa-card, #result-zone .pwa-card').first().isVisible().catch(() => false); if (!card) await page.waitForTimeout(250); }
  report(card, 'after the first image compressed: the install card is offered');
  await shot(page, 'install-card-after-success.png');
  await ctx.close();
}
{
  // iPhone Safari: the steps
  const ctx = await browser.newContext({ ...devices['iPhone 13'] });
  await blockAds(ctx);
  const page = await ctx.newPage();
  await page.goto(BASE + '/', { waitUntil: 'load' });
  await hideDrawer(page);
  await page.waitForTimeout(300);
  report(await page.locator('#pwa-install-btn').isVisible() && await page.locator('[data-install-slot] .pwa-card').isVisible(), 'iPhone Safari: header button + card shown');
  await page.click('#pwa-install-btn');
  report(await page.locator('#pwa-ios-sheet').isVisible(), 'iPhone: tap → the steps (Share → «إضافة إلى الشاشة الرئيسية»)');
  await shot(page, 'install-ios-steps.png');
  await ctx.close();
}
{
  // Facebook's browser on Android: nothing (the «open in Chrome» message comes first)
  const ctx = await browser.newContext({ ...ANDROID, userAgent: ANDROID.userAgent + ' [FB_IAB/FB4A;FBAV/450.0.0.0;]' });
  await blockAds(ctx);
  const page = await ctx.newPage();
  await page.goto(BASE + '/tools/merge/', { waitUntil: 'load' });
  await page.evaluate(fakePrompt);
  await page.waitForTimeout(300);
  report(!(await page.locator('#pwa-install-btn').isVisible()) && (await page.locator('.pwa-card').count()) === 0, 'inside Facebook\'s browser: no install offer');
  await ctx.close();
}
{
  // Already installed (opened from the icon): nothing
  const ctx = await browser.newContext({ ...ANDROID });
  await blockAds(ctx);
  await ctx.addInitScript(() => {
    const real = window.matchMedia.bind(window);
    window.matchMedia = (q) => (q.includes('display-mode: standalone') ? { matches: true, media: q, addEventListener() {}, removeEventListener() {} } : real(q));
  });
  const page = await ctx.newPage();
  await page.goto(BASE + '/?source=pwa', { waitUntil: 'load' });
  await page.evaluate(fakePrompt);
  await page.waitForTimeout(300);
  report(!(await page.locator('#pwa-install-btn').isVisible()) && (await page.locator('.pwa-card').count()) === 0, 'opened as the installed app: no install offer');
  report((await page.evaluate(() => document.documentElement.dataset.launchedFrom)) === 'app', 'start_url ?source=pwa is recognised');
  await ctx.close();
}
{
  // The /app/ page
  const ctx = await browser.newContext({ ...ANDROID });
  await blockAds(ctx);
  const page = await ctx.newPage();
  await page.goto(BASE + '/app/', { waitUntil: 'load' });
  await hideDrawer(page);
  await page.evaluate(fakePrompt);
  await page.waitForTimeout(300);
  report(await page.locator('button[data-install-when="prompt"]').isVisible(), '/app/: «ثبّت التطبيق دلوقتي» shown when the browser can install');
  await shot(page, 'app-page.png');
  const footer = await page.locator('footer a[href="/app/"]').count();
  report(footer === 1, 'footer links to /app/');
  await ctx.close();
}

// ── 4. updates (local build only) ────────────────────────────────────
if (DIST && /localhost|127\.0\.0\.1/.test(BASE) && existsSync(join(DIST, 'sw.js'))) {
  const swPath = join(DIST, 'sw.js');
  const original = readFileSync(swPath, 'utf8');
  const ctx = await browser.newContext({ ...ANDROID });
  await blockAds(ctx);
  const page = await ctx.newPage();
  try {
    await page.goto(BASE + '/tools/merge/', { waitUntil: 'load' });
    await waitSaved(page, '/tools/merge/');
    const v1 = await page.evaluate(() => new Promise((res) => { const ch = new MessageChannel(); ch.port1.onmessage = (e) => res(e.data); navigator.serviceWorker.controller.postMessage({ type: 'version' }, [ch.port2]); }));
    writeFileSync(swPath, original.replace(/const VERSION = '([^']+)'/, "const VERSION = 'test-update-$1'"));
    await page.reload({ waitUntil: 'load' });
    let bar = false;
    for (let i = 0; i < 60 && !bar; i++) { bar = await page.locator('#pwa-update-bar').isVisible(); if (!bar) await page.waitForTimeout(500); }
    report(bar, 'new version deployed → «فيه تحديث جديد للموقع» bar shows');
    await shot(page, 'update-bar.png');
    await Promise.all([page.waitForEvent('load', { timeout: 15000 }).catch(() => {}), page.click('#pwa-update-btn')]);
    await page.waitForTimeout(1000);
    const v2 = await page.evaluate(() => new Promise((res) => { const ch = new MessageChannel(); ch.port1.onmessage = (e) => res(e.data); navigator.serviceWorker.controller.postMessage({ type: 'version' }, [ch.port2]); }));
    report(v2 === `test-update-${v1}`, `one tap → the page reloads on the new version (${v1} → ${v2})`);
  } finally {
    writeFileSync(swPath, original);
    await ctx.close();
  }
}

await browser.close();
console.log(failures ? `\n${failures} FAILED` : '\nall passed');
process.exit(failures ? 1 : 0);
