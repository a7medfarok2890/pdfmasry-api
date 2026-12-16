// End-to-end check for /tools/hijri-date-converter/ on desktop and a 390px phone.
// Expected dates come from Intl's islamic-umalqura calendar, which matches the
// official Umm al-Qura table on every day of 1318–1500 AH (see src/scripts/hijri.test.ts).
//
// Usage (needs Playwright with Chromium):
//   node scripts/e2e/hijri-converter.mjs http://localhost:4321
//   SHOTS=dir PW_CHANNEL=chromium node scripts/e2e/hijri-converter.mjs <url>
import { chromium, devices } from 'playwright';

const base = (process.argv[2] ?? 'http://localhost:4321').replace(/\/$/, '');
const shots = process.env.SHOTS;
const URL = `${base}/tools/hijri-date-converter/`;
const HM = ['محرم', 'صفر', 'ربيع الأول', 'ربيع الآخر', 'جمادى الأولى', 'جمادى الآخرة', 'رجب', 'شعبان', 'رمضان', 'شوال', 'ذو القعدة', 'ذو الحجة'];
const GM = ['يناير', 'فبراير', 'مارس', 'أبريل', 'مايو', 'يونيو', 'يوليو', 'أغسطس', 'سبتمبر', 'أكتوبر', 'نوفمبر', 'ديسمبر'];
const WD = ['الأحد', 'الاثنين', 'الثلاثاء', 'الأربعاء', 'الخميس', 'الجمعة', 'السبت'];
const DAY = 86400000;
const icu = new Intl.DateTimeFormat('en-u-ca-islamic-umalqura-nu-latn', { timeZone: 'UTC', year: 'numeric', month: 'numeric', day: 'numeric' });
const hOf = (ms) => {
  const p = Object.fromEntries(icu.formatToParts(new Date(ms)).map((x) => [x.type, x.value]));
  return { y: parseInt(p.year, 10), m: +p.month, d: +p.day };
};
/** Gregorian date (UTC noon ms) of a Hijri date, by walking from a known nearby day. */
const gOfHijri = (y, m, d) => {
  let ms = Date.UTC(Math.round((y - 1447) * 0.970224 + 2026), 0, 1, 12);
  for (let i = 0; i < 800; i++) {
    const h = hOf(ms);
    const diff = (y - h.y) * 354 + (m - h.m) * 29.5 + (d - h.d);
    if (h.y === y && h.m === m && h.d === d) return ms;
    ms += Math.sign(diff) * Math.max(1, Math.floor(Math.abs(diff) * 0.9)) * DAY;
  }
  throw new Error('not found');
};
const fmtG = (ms) => { const t = new Date(ms); return `${WD[t.getUTCDay()]} ${t.getUTCDate()} ${GM[t.getUTCMonth()]} ${t.getUTCFullYear()} م`; };
const fmtH = (ms) => { const h = hOf(ms); return `${WD[new Date(ms).getUTCDay()]} ${h.d} ${HM[h.m - 1]} ${h.y} هـ`; };
const monthLen = (y, m) => { const a = gOfHijri(y, m, 1); const b = m === 12 ? gOfHijri(y + 1, 1, 1) : gOfHijri(y, m + 1, 1); return Math.round((b - a) / DAY); };

let failed = false;
const report = (ok, msg) => {
  if (!ok) failed = true;
  console.log(`${ok ? 'PASS' : 'FAIL'} ${msg}`);
};

const browser = await chromium.launch(process.env.PW_CHANNEL ? { channel: process.env.PW_CHANNEL } : {});
for (const [vp, opts] of [
  ['desktop', { viewport: { width: 1280, height: 900 } }],
  ['phone 390px', { ...devices['iPhone 13'] }],
]) {
  const ctx = await browser.newContext({ ...opts, locale: 'ar-SA' });
  await ctx.grantPermissions(['clipboard-read', 'clipboard-write'], { origin: new globalThis.URL(base).origin }).catch(() => {});
  await ctx.addInitScript(() => {
    try { localStorage.setItem('pdfmasry_cookie_consent_v2', JSON.stringify({ analytics: false, ads: false, clarity: false, ts: Date.now() })); } catch {}
  });
  const page = await ctx.newPage();
  await page.route('**/*', (r) => (/googletagmanager|google-analytics|doubleclick|googlesyndication|facebook|clarity/.test(r.request().url()) ? r.abort() : r.continue()));
  const slug = vp.replace(/\W+/g, '-');
  const text = (sel) => page.locator(sel).innerText().then((s) => s.replace(/\s+/g, ' ').trim());
  const events = () => page.evaluate(() => (window.__toolEvents || []).map((e) => e.params));
  const inView = (sel) => page.locator(sel).evaluate((el) => { const r = el.getBoundingClientRect(); return r.top >= 0 && r.bottom <= innerHeight; });
  const settle = () => page.waitForTimeout(700);

  await page.goto(URL);
  await page.waitForTimeout(800);

  // Today (Saudi time).
  const nowMs = Date.now() + 3 * 3600_000;
  const todayMs = Math.floor(nowMs / DAY) * DAY + DAY / 2;
  const th = hOf(todayMs);
  const todayH = await text('#hc-today-hijri');
  const todayG = await text('#hc-today-gregorian');
  report(todayH === `${th.d} ${HM[th.m - 1]} ${th.y} هـ` && todayG.startsWith(`${new Date(todayMs).getUTCDate()} ${GM[new Date(todayMs).getUTCMonth()]}`), `[${vp}] today shows both dates: ${todayH} | ${todayG}`);
  report((await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)), `[${vp}] no horizontal scrolling`);

  // Hijri → Gregorian: 15 Ramadan 1447.
  await page.selectOption('#hc-day', '15');
  await page.selectOption('#hc-month', '9');
  await page.fill('#hc-year', '1447');
  await page.click('#hc-convert');
  await settle();
  const ms = gOfHijri(1447, 9, 15);
  const r1 = await text('#hc-result-long');
  report(r1 === fmtG(ms), `[${vp}] 15 رمضان 1447 هـ → ${r1} (expected ${fmtG(ms)})`);
  report(await inView('#hc-result'), `[${vp}] the result is on screen after converting, without scrolling`);
  report((await text('#hc-result-numeric')) === `${new Date(ms).getUTCFullYear()}/${String(new Date(ms).getUTCMonth() + 1).padStart(2, '0')}/${String(new Date(ms).getUTCDate()).padStart(2, '0')} م`, `[${vp}] numeric result: ${await text('#hc-result-numeric')}`);
  report(new globalThis.URL(page.url()).search === '?h=1447-09-15', `[${vp}] the address becomes a share link (${new globalThis.URL(page.url()).search})`);
  if (shots) await page.screenshot({ path: `${shots}/hijri-${slug}-result.png`, fullPage: false });

  // Copy.
  await page.click('#hc-copy');
  await page.waitForTimeout(300);
  const clip = await page.evaluate(() => navigator.clipboard.readText().catch(() => ''));
  report(clip.includes('15 رمضان 1447 هـ') && clip.includes(fmtG(ms).split(' ').slice(1).join(' ')), `[${vp}] copy puts the result on the clipboard: "${clip}"`);

  // 29/30 validation on a 29-day month.
  const m29 = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12].find((m) => monthLen(1448, m) === 29);
  await page.selectOption('#hc-day', '30');
  await page.selectOption('#hc-month', String(m29));
  await page.fill('#hc-year', '1448');
  await page.click('#hc-convert');
  await settle();
  const err = await page.locator('#hc-error').isVisible() ? await text('#hc-error') : '';
  report(/29 يوماً فقط/.test(err) && !(await page.locator('#hc-result').isVisible()), `[${vp}] 30 ${HM[m29 - 1]} 1448 (a 29-day month) is refused: "${err}"`);

  // Swap to Gregorian → Hijri.
  await page.click('#hc-swap');
  await page.selectOption('#hc-day', '14');
  await page.selectOption('#hc-month', '12');
  await page.fill('#hc-year', '2026');
  await page.click('#hc-convert');
  await settle();
  const r2 = await text('#hc-result-long');
  const ms2 = Date.UTC(2026, 11, 14, 12);
  report(r2 === fmtH(ms2), `[${vp}] after swapping: 14 ديسمبر 2026 → ${r2} (expected ${fmtH(ms2)})`);
  await page.selectOption('#hc-day', '29');
  await page.selectOption('#hc-month', '2');
  await page.fill('#hc-year', '2025');
  await page.click('#hc-convert');
  await settle();
  report(/28 يوماً فقط/.test(await text('#hc-error')), `[${vp}] 29 فبراير 2025 is refused: "${await text('#hc-error')}"`);

  // Share (no Web Share in headless: the link is copied).
  await page.selectOption('#hc-day', '4');
  await page.selectOption('#hc-month', '3');
  await page.fill('#hc-year', '2026');
  await page.click('#hc-convert');
  await settle();
  await page.click('#hc-share');
  await page.waitForTimeout(300);
  const shared = await page.evaluate(() => navigator.clipboard.readText().catch(() => ''));
  report(shared.includes('/tools/hijri-date-converter/?g=2026-03-04'), `[${vp}] share gives a link to the result: "${shared.split('\n').pop()}"`);

  // GA4: conversions and copy/share, without the date.
  // Outside production the site records events in window.__toolEvents; on
  // production they only go to gtag's dataLayer (this script blocks the
  // network requests, so nothing reaches GA4).
  const ev = await page.evaluate(() => {
    const local = (window.__toolEvents || []).map((e) => ({ name: e.name, ...e.params }));
    if (local.length) return local;
    return (window.dataLayer || []).filter((a) => a && a[0] === 'event' && /^tool_/.test(a[1])).map((a) => ({ name: a[1], ...(a[2] || {}) }));
  });
  const ok =
    ev.filter((e) => e.name === 'tool_success').map((e) => e.direction).join(',') === 'h2g,g2h,g2h' &&
    ev.filter((e) => e.name === 'tool_download').map((e) => e.method).join(',') === 'copy,share' &&
    ev.every((e) => e.tool_name === 'hijri-date-converter' && !JSON.stringify(e).match(/14\d\d|20\d\d|-\d\d-/));
  report(ok, `[${vp}] GA4: ${ev.map((e) => `${e.name}(${e.direction ?? e.method ?? e.error_type ?? ''})`).join(', ')} — no date in any event`);

  // Opening shared links.
  await page.goto(`${URL}?h=1447-09-15`);
  await page.waitForTimeout(1000);
  report((await text('#hc-result-long')) === fmtG(ms) && (await inView('#hc-result')), `[${vp}] opening ?h=1447-09-15 shows ${await text('#hc-result-long')} on screen`);
  await page.goto(`${URL}?g=2026-03-04`);
  await page.waitForTimeout(1000);
  report((await text('#hc-result-long')) === fmtH(Date.UTC(2026, 2, 4, 12)), `[${vp}] opening ?g=2026-03-04 shows ${await text('#hc-result-long')}`);
  await page.goto(`${URL}?h=1200-01-01`);
  await page.waitForTimeout(1000);
  report(await page.locator('#hc-approx').isVisible(), `[${vp}] a date outside 1318–1500 is marked approximate: "${(await text('#hc-approx')).slice(0, 60)}…"`);

  // Shared links with a bad date: the message must be visible on screen, not below the fold.
  const ramadan1448 = monthLen(1448, 9);
  for (const [q, expect, fields] of [
    [`?h=1448-09-${ramadan1448 + 1}`, new RegExp(`${ramadan1448} يوماً فقط`), { day: String(ramadan1448 + 1), month: '9', year: '1448' }],
    ['?g=2025-02-29', /28 يوماً فقط/, { day: '29', month: '2', year: '2025' }],
    ['?h=1448-13-01', /رابط المشاركة يحتوي على تاريخ غير صحيح/, null],
    ['?h=abc', /رابط المشاركة يحتوي على تاريخ غير صحيح/, null],
  ]) {
    await page.goto(`${URL}${q}`);
    await page.waitForTimeout(1200);
    const shown = (await page.locator('#hc-error').isVisible()) ? await text('#hc-error') : '';
    const f = await page.evaluate(() => ({ day: document.querySelector('#hc-day').value, month: document.querySelector('#hc-month').value, year: document.querySelector('#hc-year').value }));
    const fieldsOk = fields ? JSON.stringify(f) === JSON.stringify(fields) : f.month !== '' && f.day !== '';
    report(expect.test(shown) && (await inView('#hc-error')) && !(await page.locator('#hc-result').isVisible()) && fieldsOk,
      `[${vp}] shared link ${q}: message on screen "${shown.slice(0, 70)}…", fields ${f.day}/${f.month}/${f.year}`);
    if (shots && q.startsWith('?h=1448-09')) await page.screenshot({ path: `${shots}/hijri-${slug}-bad-link.png`, fullPage: false });
  }

  // Month table for the current Hijri year.
  const rows = await page.locator('#hc-table-body tr').count();
  const firstRow = (await page.locator('#hc-table-body tr').first().locator('td').first().innerText()).trim();
  report(rows === 12 && firstRow === fmtG(gOfHijri(th.y, 1, 1)).replace(/ م$/, ''), `[${vp}] month table for ${th.y} هـ: 12 rows, 1 محرم = ${firstRow}`);

  if (shots) {
    await page.goto(URL);
    await page.waitForTimeout(800);
    await page.screenshot({ path: `${shots}/hijri-${slug}-top.png`, fullPage: false });
    await page.screenshot({ path: `${shots}/hijri-${slug}-full.png`, fullPage: true });
  }
  await ctx.close();
}
await browser.close();
process.exit(failed ? 1 : 0);
