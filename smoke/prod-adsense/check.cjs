// Production checks after merging the AdSense readiness PR.
const { chromium } = require('playwright');
const BASE = 'https://pdfmasry.com';
const out = []; let failures = 0;
const say = (ok, msg) => { if (!ok) failures++; out.push(`${ok ? 'PASS' : 'FAIL'} | ${msg}`); };
const get = async (p) => { const r = await fetch(BASE + p, { redirect: 'follow' }); return { status: r.status, text: await r.text(), r }; };
(async () => {
  // 1. Wait until the new build is live (the thanks page only exists in it).
  let live = false;
  for (let i = 0; i < 60 && !live; i++) {
    const r = await fetch(BASE + '/contact/thanks/?v=' + Date.now());
    live = r.status === 200;
    if (!live) await new Promise((s) => setTimeout(s, 20000));
  }
  say(live, 'new build is live (/contact/thanks/ answers 200)');
  if (!live) return finish();

  // 2. Sitemap
  const idx = await get('/sitemap-index.xml');
  const maps = [...idx.text.matchAll(/<loc>([^<]+)<\/loc>/g)].map((m) => m[1]);
  let locs = [];
  for (const m of maps) locs.push(...[...(await (await fetch(m)).text()).matchAll(/<loc>([^<]+)<\/loc>/g)].map((x) => x[1]));
  const bad = locs.filter((u) => /\/blog\/tag\/|\/search\/?$|\/contact\/thanks\/|\/404\/?$|\/admin/.test(u));
  say(locs.length === 70 && bad.length === 0, `sitemap URLs: ${locs.length} (expected 70), tag/search/thanks/404/admin: ${bad.length}`);
  let mismatch = [];
  for (const u of locs.filter((x) => /\/blog\/category\//.test(x))) {
    const h = await (await fetch(u)).text();
    const c = (h.match(/<link rel="canonical" href="([^"]+)"/) || [])[1];
    if (c !== u) mismatch.push(`${u} vs ${c}`);
  }
  say(mismatch.length === 0, `category canonical == sitemap URL (${locs.filter((x) => /\/blog\/category\//.test(x)).length} pages)${mismatch.length ? ': ' + mismatch.join(' ; ') : ''}`);

  // 3. Pages
  const about = await get('/about/');
  say(about.status === 200 && about.text.includes('أحمد فاروق') && !about.text.includes('عند تفعيل Google AdSense') && /"@type":"AboutPage"/.test(about.text),
    `about: HTTP ${about.status}, identity ${about.text.includes('أحمد فاروق')}, AdSense sentence gone ${!about.text.includes('عند تفعيل Google AdSense')}, AboutPage schema ${/"@type":"AboutPage"/.test(about.text)}`);
  const privacy = await get('/privacy/');
  const pv = ['Document AI', 'Railway', 'Clarity', 'Meta Pixel', 'Google Ads', 'AdSense'].filter((w) => !privacy.text.includes(w));
  say(privacy.status === 200 && pv.length === 0 && !/Adobe/i.test(privacy.text), `privacy: HTTP ${privacy.status}, missing terms: ${pv.join(',') || 'none'}, mentions Adobe: ${/Adobe/i.test(privacy.text)}`);
  const contact = await get('/contact/');
  say(contact.status === 200 && /<form[\s\S]*?name="contact"/.test(contact.text) && /"@type":"ContactPage"/.test(contact.text),
    `contact: HTTP ${contact.status}, form ${/<form[\s\S]*?name="contact"/.test(contact.text)}, ContactPage schema ${/"@type":"ContactPage"/.test(contact.text)}, data-netlify left in HTML ${/data-netlify/.test(contact.text)}`);

  // 4. gtag once, no cdnjs, skip link, error box
  for (const p of ['/', '/tools/merge/', '/blog/arabic-reversed-text-fix/', '/about/', '/contact/', '/privacy/']) {
    const { status, text } = await get(p);
    const tags = (text.match(/<script[^>]+googletagmanager\.com\/gtag\/js/g) || []).length;
    const cdn = (text.match(/cdnjs\.cloudflare\.com\/ajax\/libs\/font-awesome/g) || []).length;
    const consent = /gtag\(['"]consent['"],\s*['"]default['"]/.test(text);
    const configs = ['G-XFTXB61F2C', 'AW-10892413752', 'AW-18378087640'].filter((id) => new RegExp(`gtag\\(['"]config['"],\\s*['"]${id}`).test(text)).length;
    const skip = text.includes('href="#main-content"') && text.includes('id="main-content"');
    say(status === 200 && tags === 1 && cdn === 0 && consent && configs === 3 && skip,
      `${p}: HTTP ${status}, gtag.js tags ${tags}, config ids ${configs}/3, consent default ${consent}, cdnjs FA ${cdn}, skip link ${skip}${p.startsWith('/tools/') ? ', error box ' + /id="tool-error"[^>]*role="alert"|role="alert"[^>]*id="tool-error"/.test(text) : ''}`);
  }

  // 5. Browser: gtag/js requests and FA fonts on the home page, then the contact form
  const browser = await chromium.launch();
  const page = await browser.newPage();
  const reqs = [];
  page.on('request', (r) => reqs.push(r.url()));
  await page.goto(BASE + '/', { waitUntil: 'networkidle' });
  const gtagReqs = reqs.filter((u) => /googletagmanager\.com\/gtag\/js/.test(u));
  out.push(`INFO | home in a browser: gtag/js requests ${gtagReqs.length} (${gtagReqs.map((u) => new URL(u).searchParams.get('id')).join(', ')}), FA font files ${reqs.filter((u) => /\/fonts\/fa\//.test(u)).length}, cdnjs ${reqs.filter((u) => /cdnjs/.test(u)).length}`);
  await page.close();

  const form = await browser.newPage();
  await form.route('**/*', (r) => (/google|facebook|clarity|doubleclick/.test(r.request().url()) ? r.abort() : r.continue()));
  await form.goto(BASE + '/contact/', { waitUntil: 'domcontentloaded' });
  const stamp = new Date().toISOString();
  await form.fill('input[name="name"]', 'اختبار تلقائي - production');
  await form.fill('input[name="email"]', 'form-check@example.com');
  await form.locator('select[name="topic"]').selectOption({ index: 1 }).catch(() => {});
  await form.fill('textarea[name="message"]', `رسالة اختبار لنموذج التواصل على pdfmasry.com بعد دمج PR #16. ${stamp}`);
  const [resp] = await Promise.all([
    form.waitForResponse((r) => r.request().method() === 'POST', { timeout: 30000 }),
    form.click('form[name="contact"] button[type="submit"]'),
  ]);
  await form.waitForLoadState('domcontentloaded');
  const h1 = ((await form.locator('h1').first().textContent().catch(() => '')) || '').trim();
  say(resp.status() === 200 && /\/contact\/thanks\/$/.test(form.url()), `contact form on production: POST -> HTTP ${resp.status()}, landed on ${form.url().replace(BASE, '')} (h1: ${h1})`);
  out.push(`INFO | test message timestamp (UTC): ${stamp}`);
  await browser.close();
  finish();
})().catch((e) => { console.log('::error title=Prod AdSense crashed::' + String(e.stack || e).replace(/\n/g, '%0A')); process.exit(1); });
function finish() {
  console.log(out.join('\n'));
  console.log((failures ? '::error' : '::notice') + ' title=Prod AdSense checks::' + out.join('%0A'));
  process.exit(failures ? 1 : 0);
}
