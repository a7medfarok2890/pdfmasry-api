// End-to-end check for /tools/tafqeet/ on desktop and a 390px phone: live
// result while typing, currency switching and memory, the default currency
// from the visitor's time zone, Arabic digits, rounding, options, copy/share,
// opening shared links, and GA4 events (one per settled amount, no amount sent).
// Expected texts are the hand-written ones in src/lib/tafqeet.cases.ts.
//
// Usage (needs Playwright with Chromium):
//   node scripts/e2e/tafqeet.mjs http://localhost:4321
//   SHOTS=dir PW_CHANNEL=chromium node scripts/e2e/tafqeet.mjs <url>
import { chromium, devices } from 'playwright';

const base = (process.argv[2] ?? 'http://localhost:4321').replace(/\/$/, '');
const shots = process.env.SHOTS;
const URL = `${base}/tools/tafqeet/`;

const SAR_1250_25 = 'فقط ألف ومائتان وخمسون ريالاً سعودياً وخمس وعشرون هللة لا غير';
const EGP_1250_25 = 'فقط ألف ومائتان وخمسون جنيهاً مصرياً وخمسة وعشرون قرشاً لا غير';
const EN_SAR_1250_25 = 'One Thousand Two Hundred Fifty Saudi Riyals and Twenty-Five Halalas Only';

let failed = false;
const report = (ok, msg) => {
  if (!ok) failed = true;
  console.log(`${ok ? 'PASS' : 'FAIL'} ${msg}`);
};

const browser = await chromium.launch(process.env.PW_CHANNEL ? { channel: process.env.PW_CHANNEL } : {});

async function open(opts, { timezoneId = 'Asia/Riyadh', locale = 'ar', storage } = {}) {
  const ctx = await browser.newContext({ ...opts, locale, timezoneId });
  await ctx.grantPermissions(['clipboard-read', 'clipboard-write'], { origin: new globalThis.URL(base).origin }).catch(() => {});
  await ctx.addInitScript((saved) => {
    try {
      localStorage.setItem('pdfmasry_cookie_consent_v2', JSON.stringify({ analytics: false, ads: false, clarity: false, ts: Date.now() }));
      if (saved && !sessionStorage.getItem('seeded')) {
        localStorage.setItem('pdfmasry_tafqeet_v1', saved);
        sessionStorage.setItem('seeded', '1');
      }
    } catch {}
  }, storage ?? null);
  const page = await ctx.newPage();
  await page.route('**/*', (r) => (/googletagmanager|google-analytics|doubleclick|googlesyndication|facebook|clarity/.test(r.request().url()) ? r.abort() : r.continue()));
  return { ctx, page };
}

const text = (page, sel) => page.locator(sel).innerText().then((s) => s.replace(/\s+/g, ' ').trim());
const inView = (page, sel) => page.locator(sel).evaluate((el) => { const r = el.getBoundingClientRect(); return r.top >= 0 && r.bottom <= innerHeight; });
// Outside production events are in window.__toolEvents; on pdfmasry.com only in gtag's dataLayer
// (this script blocks Google's hosts, so nothing reaches GA4 either way).
const events = (page) => page.evaluate(() => {
  const local = (window.__toolEvents || []).map((e) => ({ name: e.name, ...e.params }));
  if (local.length) return local;
  return (window.dataLayer || []).filter((a) => a && a[0] === 'event' && /^tool_/.test(a[1])).map((a) => ({ name: a[1], ...(a[2] || {}) }));
});

for (const [vp, opts] of [
  ['desktop', { viewport: { width: 1280, height: 900 } }],
  ['phone 390px', { ...devices['iPhone 13'] }],
]) {
  const slug = vp.replace(/\W+/g, '-');

  // Default currency from the time zone (language just "ar", as on many phones).
  for (const [tz, code] of [['Africa/Cairo', 'EGP'], ['Asia/Riyadh', 'SAR'], ['Asia/Kuwait', 'KWD'], ['UTC', 'SAR']]) {
    const { ctx, page } = await open(opts, { timezoneId: tz });
    await page.goto(URL);
    await page.waitForTimeout(500);
    const sel = await page.inputValue('#tq-currency');
    report(sel === code, `[${vp}] time zone ${tz} → starts on ${sel} (expected ${code})`);
    await ctx.close();
  }

  const { ctx, page } = await open(opts);
  await page.goto(URL);
  await page.waitForTimeout(600);
  report(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `[${vp}] no horizontal scrolling`);
  const icon = await page.locator('main .fa-money-check-dollar').first().isVisible();
  report(vp === 'desktop' ? icon : !icon, `[${vp}] the big tool icon is ${icon ? 'shown' : 'hidden'} (hidden on phones to keep the form near the top)`);
  const fontSize = await page.locator('#tq-amount').evaluate((el) => parseFloat(getComputedStyle(el).fontSize));
  const inputMode = await page.getAttribute('#tq-amount', 'inputmode');
  report(fontSize >= 16 && inputMode === 'decimal', `[${vp}] amount box: ${fontSize}px text (no iOS zoom), number keypad (inputmode=${inputMode})`);
  report(/الجزء: هللة — 100 هللة = 1 ريال/.test(await text(page, '#tq-minor-note')), `[${vp}] note next to the list: "${await text(page, '#tq-minor-note')}"`);

  // Typing: the result follows each keystroke; GA4 gets one event once typing settles.
  await page.click('#tq-amount');
  await page.keyboard.type('1250.25', { delay: 120 });
  const live = await text(page, '#tq-ar');
  report(live === SAR_1250_25, `[${vp}] typing 1250.25 → «${live}»`);
  report((await text(page, '#tq-read')) === 'المبلغ: 1,250.25 ريال سعودي', `[${vp}] the amount as read: "${await text(page, '#tq-read')}"`);
  report(await inView(page, '#tq-ar'), `[${vp}] the result is on screen while typing`);
  const under = await page.evaluate(() => {
    const h = document.querySelector('nav.glass-header');
    const covered = h && /sticky|fixed/.test(getComputedStyle(h).position) ? h.getBoundingClientRect().bottom : 0;
    return { box: Math.round(document.querySelector('#tq-amount').getBoundingClientRect().top), header: Math.round(covered) };
  });
  report(under.box >= under.header, `[${vp}] the amount box is not hidden under the sticky site header (box top ${under.box}px, header bottom ${under.header}px)`);
  report(!(await page.locator('#tq-copy-en').isVisible()) && !(await page.locator('#tq-en').isVisible()), `[${vp}] English line and its copy button stay hidden until the option is on`);
  const before = (await events(page)).filter((e) => e.name === 'tool_success').length;
  await page.waitForTimeout(1400);
  const succ = (await events(page)).filter((e) => e.name === 'tool_success');
  report(before === 0 && succ.length === 1 && succ[0].tafqeet_currency === 'SAR' && !('currency' in succ[0]), `[${vp}] GA4: no event per keystroke (${before} while typing), one tool_success after 1 s with tafqeet_currency=${succ[0]?.tafqeet_currency} (no "currency" key: ${!('currency' in (succ[0] ?? {}))})`);
  report(new globalThis.URL(page.url()).search === '?n=1250.25&c=SAR', `[${vp}] the address becomes a share link (${new globalThis.URL(page.url()).search})`);
  if (shots) await page.screenshot({ path: `${shots}/tafqeet-${slug}-result.png`, fullPage: false });

  // Switching currency updates the same number at once.
  await page.selectOption('#tq-currency', 'EGP');
  report((await text(page, '#tq-ar')) === EGP_1250_25, `[${vp}] switch to جنيه مصري → «${await text(page, '#tq-ar')}»`);
  report(/الجزء: قرش — 100 قرش = 1 جنيه/.test(await text(page, '#tq-minor-note')), `[${vp}] note follows: "${await text(page, '#tq-minor-note')}"`);
  await page.selectOption('#tq-currency', 'KWD');
  await page.fill('#tq-amount', '1.001');
  report((await text(page, '#tq-ar')) === 'فقط دينار كويتي واحد وفلس واحد لا غير', `[${vp}] 1.001 دينار كويتي → «${await text(page, '#tq-ar')}» (${await text(page, '#tq-minor-note')})`);
  await page.selectOption('#tq-currency', 'SAR');

  // Arabic digits and separators.
  await page.fill('#tq-amount', '١٢٥٠٫٢٥');
  report((await text(page, '#tq-ar')) === SAR_1250_25, `[${vp}] Arabic digits ١٢٥٠٫٢٥ → same result`);
  await page.fill('#tq-amount', '25,750.50');
  report((await text(page, '#tq-ar')) === 'فقط خمسة وعشرون ألفاً وسبعمائة وخمسون ريالاً سعودياً وخمسون هللة لا غير', `[${vp}] 25,750.50 (thousands separator) → «${await text(page, '#tq-ar')}»`);

  // Rounding is shown.
  await page.fill('#tq-amount', '1250.255');
  const rounded = (await page.locator('#tq-rounded').isVisible()) ? await text(page, '#tq-rounded') : '';
  report(/فقرّبنا/.test(rounded) && /1250\.26/.test(rounded) && (await text(page, '#tq-read')) === 'المبلغ: 1,250.26 ريال سعودي', `[${vp}] 1250.255 ريال → rounded and said so: "${rounded}"`);

  // Bad input.
  await page.fill('#tq-amount', '12a');
  const err = (await page.locator('#tq-error').isVisible()) ? await text(page, '#tq-error') : '';
  report(/بالأرقام فقط/.test(err) && (await page.locator('#tq-copy').isDisabled()), `[${vp}] "12a" → message "${err}", copy disabled`);
  await page.fill('#tq-amount', '1000000000000');
  report(/999,999,999,999/.test(await text(page, '#tq-error')), `[${vp}] a trillion → "${await text(page, '#tq-error')}"`);

  // Example chips.
  for (const [chip, expected] of [
    ['1500', 'فقط ألف وخمسمائة ريال سعودي لا غير'],
    ['1,000,000', 'فقط مليون ريال سعودي لا غير'],
    ['25,750.50', 'فقط خمسة وعشرون ألفاً وسبعمائة وخمسون ريالاً سعودياً وخمسون هللة لا غير'],
  ]) {
    await page.click(`.tq-example[data-value="${chip}"]`);
    report((await text(page, '#tq-ar')) === expected && (await page.inputValue('#tq-amount')) === chip, `[${vp}] example ${chip} → «${await text(page, '#tq-ar')}»`);
  }

  // Options: English line, مئة spelling, without «فقط … لا غير».
  await page.fill('#tq-amount', '1250.25');
  await page.check('#tq-english');
  report((await page.locator('#tq-en').isVisible()) && (await text(page, '#tq-en')) === EN_SAR_1250_25, `[${vp}] English line: "${await text(page, '#tq-en')}"`);
  await page.selectOption('#tq-hundred', 'مئة');
  report((await text(page, '#tq-ar')) === SAR_1250_25.replace('مائتان', 'مئتان'), `[${vp}] spelling مئة → «${await text(page, '#tq-ar')}»`);
  await page.uncheck('#tq-only');
  report((await text(page, '#tq-ar')) === 'ألف ومئتان وخمسون ريالاً سعودياً وخمس وعشرون هللة' && (await text(page, '#tq-en')).endsWith('Halalas'), `[${vp}] without «فقط … لا غير» → «${await text(page, '#tq-ar')}»`);
  if (shots) await page.screenshot({ path: `${shots}/tafqeet-${slug}-options.png`, fullPage: false });
  await page.check('#tq-only');
  await page.selectOption('#tq-hundred', 'مائة');

  // Copy and share (no Web Share in headless Chromium: the link is copied).
  await page.click('#tq-copy');
  await page.waitForTimeout(300);
  const clip = await page.evaluate(() => navigator.clipboard.readText().catch(() => ''));
  report(clip === SAR_1250_25, `[${vp}] copy → clipboard «${clip}»`);
  await page.click('#tq-copy-en');
  await page.waitForTimeout(300);
  report((await page.evaluate(() => navigator.clipboard.readText().catch(() => ''))) === EN_SAR_1250_25, `[${vp}] copy English → clipboard has the English line`);
  await page.click('#tq-share');
  await page.waitForTimeout(300);
  const shared = await page.evaluate(() => navigator.clipboard.readText().catch(() => ''));
  report(shared.endsWith('/tools/tafqeet/?n=1250.25&c=SAR') && shared.startsWith(SAR_1250_25), `[${vp}] share → "${shared.split('\n').pop()}"`);

  // GA4 over the whole session: currency only, never the amount.
  await page.waitForTimeout(1200);
  const ev = await events(page);
  const downloads = ev.filter((e) => e.name === 'tool_download').map((e) => e.method).join(',');
  const clean = ev.every((e) => e.tool_name === 'tafqeet' && !/\d{2,}|١|٢/.test(JSON.stringify(Object.values(e))));
  const named = ev.every((e) => /^[A-Z]{3,4}$/.test(e.tafqeet_currency ?? '') && !('currency' in e));
  report(downloads === 'copy,copy,share' && clean && named, `[${vp}] GA4: ${ev.map((e) => `${e.name}(tafqeet_currency=${e.tafqeet_currency}${e.method ? ' ' + e.method : ''})`).join(', ')} — every event uses tafqeet_currency, none sends "currency", no amount`);

  // The browser remembers the last currency (and options).
  await page.selectOption('#tq-currency', 'AED');
  await page.goto(URL);
  await page.waitForTimeout(500);
  report((await page.inputValue('#tq-currency')) === 'AED' && (await page.isChecked('#tq-english')), `[${vp}] after reloading: currency ${await page.inputValue('#tq-currency')} and the English option are remembered`);
  await ctx.close();

  // Opening shared links (a visitor whose saved currency is different).
  const o = await open(opts, { timezoneId: 'Africa/Cairo', storage: JSON.stringify({ currency: 'KWD' }) });
  for (const [q, expected, code] of [
    ['?n=1250.25&c=SAR', SAR_1250_25, 'SAR'],
    ['?n=١٥٠٠&c=EGP', 'فقط ألف وخمسمائة جنيه مصري لا غير', 'EGP'],
    ['?n=0.50&c=SAR', 'فقط خمسون هللة لا غير', 'SAR'],
    ['?n=3.500&c=bhd', 'فقط ثلاثة دنانير بحرينية وخمسمائة فلس لا غير', 'BHD'],
  ]) {
    await o.page.goto(`${URL}${q}`);
    await o.page.waitForTimeout(700);
    const got = await text(o.page, '#tq-ar');
    report(got === expected && (await o.page.inputValue('#tq-currency')) === code && (await inView(o.page, '#tq-ar')), `[${vp}] opening ${q} → «${got}» (${code}), on screen`);
    if (shots && q.startsWith('?n=1250')) await o.page.screenshot({ path: `${shots}/tafqeet-${slug}-shared-link.png`, fullPage: false });
  }
  await o.page.goto(`${URL}?n=abc&c=SAR`);
  await o.page.waitForTimeout(700);
  const bad = (await o.page.locator('#tq-error').isVisible()) ? await text(o.page, '#tq-error') : '';
  report(/رابط المشاركة فيه مبلغ غير صحيح/.test(bad) && (await inView(o.page, '#tq-error')), `[${vp}] a link with a bad amount (?n=abc) → "${bad}"`);
  await o.page.goto(URL);
  await o.page.waitForTimeout(500);
  report((await o.page.inputValue('#tq-currency')) === 'KWD', `[${vp}] a shared link does not replace the visitor's saved currency (still ${await o.page.inputValue('#tq-currency')})`);

  // The examples table and FAQ on the page.
  const rows = await o.page.locator('#tq-table-title ~ div tbody tr').count();
  const faq = await o.page.evaluate(() => [...document.querySelectorAll('script[type="application/ld+json"]')].some((s) => s.textContent.includes('FAQPage') && s.textContent.includes('مائة') && s.textContent.includes('لا غير')));
  report(rows >= 10 && faq, `[${vp}] examples table (${rows} rows) and FAQPage schema on the page`);
  if (shots) {
    await o.page.screenshot({ path: `${shots}/tafqeet-${slug}-top.png`, fullPage: false });
    await o.page.screenshot({ path: `${shots}/tafqeet-${slug}-full.png`, fullPage: true });
  }
  await o.ctx.close();
}
await browser.close();
process.exit(failed ? 1 : 0);
