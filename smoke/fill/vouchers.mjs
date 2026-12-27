// End-to-end check for the voucher tool (/tools/receipt-voucher/,
// /tools/payment-voucher/, /tools/cash-receipt/) on desktop and a 390px
// phone, with the test letterhead in scripts/e2e/fixtures/vouchers:
// the three branding modes, downloads identical to the on-screen preview,
// letterhead margins (typed and dragged), numbering per company and type,
// several companies, reload, export → import on a fresh browser, A4 / A5 /
// half-A4 PDFs and printing, Hijri date, bilingual wording, GA4 events
// without voucher data, and connected Arabic in the downloaded PDF.
//
//   node scripts/e2e/vouchers.mjs http://localhost:4321
//   SHOTS=dir PW_CHANNEL=chromium node scripts/e2e/vouchers.mjs <url>
import { chromium, devices } from 'playwright';
import { createHash } from 'node:crypto';
import { readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { PDFDocument } from 'pdf-lib';

const base = (process.argv[2] ?? 'http://localhost:4321').replace(/\/$/, '');
const shots = process.env.SHOTS;
if (shots) mkdirSync(shots, { recursive: true });
const here = dirname(fileURLToPath(import.meta.url));
const FX = process.env.VOUCHER_FIXTURES ?? join(here, 'fixtures', 'vouchers');
const MM = 72 / 25.4;
const SAR_WORDS = 'فقط ألف ومائتان وخمسون ريالاً سعودياً وخمس وعشرون هللة لا غير';
const SAR_EN = 'One Thousand Two Hundred Fifty Saudi Riyals and Twenty-Five Halalas Only';

let failed = false;
const report = (ok, msg) => {
  if (!ok) failed = true;
  console.log(`${ok ? 'PASS' : 'FAIL'} ${msg}`);
};
const sha = (b) => createHash('sha256').update(b).digest('hex');
const plain = (s) => s.normalize('NFKC').replace(/[\u064B-\u0652]/g, '');

async function pdfText(bytes) {
  const pdfjs = await import('pdfjs-dist/legacy/build/pdf.mjs');
  const doc = await pdfjs.getDocument({ data: new Uint8Array(bytes), disableFontFace: true }).promise;
  const page = await doc.getPage(1);
  const c = await page.getTextContent();
  const s = c.items.map((i) => i.str ?? '').join('\n');
  await doc.destroy();
  return s;
}

const browser = await chromium.launch(process.env.PW_CHANNEL ? { channel: process.env.PW_CHANNEL } : {});

async function open(opts) {
  const ctx = await browser.newContext({ ...opts, locale: 'ar', timezoneId: 'Asia/Riyadh', acceptDownloads: true });
  await ctx.addInitScript(() => {
    try { localStorage.setItem('pdfmasry_cookie_consent_v2', JSON.stringify({ analytics: false, ads: false, clarity: false, ts: Date.now() })); } catch {}
    window.__printCalls = 0;
    window.print = () => { window.__printCalls++; };
    window.confirm = () => true;
  });
  const page = await ctx.newPage();
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  // app.netlify.com: Netlify's own deploy-preview toolbar (previews only), refused by the site's frame-src.
  page.on('console', (m) => { if (m.type() === 'error' && !/favicon|ERR_FAILED|Failed to load resource|app\.netlify\.com/.test(m.text())) errors.push(m.text()); });
  await page.route('**/*', (r) => (/googletagmanager|google-analytics|doubleclick|googlesyndication|facebook|clarity/.test(r.request().url()) ? r.abort() : r.continue()));
  return { ctx, page, errors };
}

const state = (page) => page.evaluate(() => window.__voucher ?? null);
/** Waits for the preview to reflect the form (a new PDF hash after an edit). */
async function settled(page, prev) {
  for (let i = 0; i < 80; i++) {
    await page.waitForTimeout(150);
    const s = await state(page);
    const busy = await page.locator('#vc-status').innerText().catch(() => '');
    if (s && s.sha256 !== prev && !busy) return s;
  }
  return state(page);
}
/**
 * Waits until the preview shows what a step added (`pred`), with a PDF different from `prev`, nothing
 * rendering, and the same PDF on three reads in a row. Images are read and drawn asynchronously, so a
 * fixed wait, or the first new PDF, can catch the preview half-way (the header without the footer).
 */
async function settledUntil(page, prev, pred, tries = 120) {
  let last = null;
  let same = 0;
  for (let i = 0; i < tries; i++) {
    await page.waitForTimeout(150);
    const s = await state(page);
    const busy = await page.locator('#vc-status').innerText().catch(() => '');
    if (s && !busy && s.sha256 !== prev && pred(s)) {
      if (last === s.sha256) {
        if (++same >= 2) return s;
      } else {
        last = s.sha256;
        same = 0;
      }
    } else {
      last = null;
      same = 0;
    }
  }
  return state(page);
}
async function edit(page, fn) {
  const before = (await state(page))?.sha256;
  await fn();
  return settled(page, before);
}
const texts = (s, role) => (s?.texts ?? []).filter((t) => t.role === role).map((t) => t.text);
async function download(page, buttonId = '#vc-download') {
  const [dl] = await Promise.all([page.waitForEvent('download'), page.click(buttonId)]);
  const path = await dl.path();
  return { bytes: readFileSync(path), name: dl.suggestedFilename() };
}
async function events(page) {
  return page.evaluate(() => {
    const local = (window.__toolEvents || []).map((e) => ({ name: e.name, ...e.params }));
    if (local.length) return local;
    return (window.dataLayer || []).filter((a) => a && a[0] === 'event' && /^tool_/.test(a[1])).map((a) => ({ name: a[1], ...(a[2] || {}) }));
  });
}

for (const [vp, opts] of [
  ['desktop', { viewport: { width: 1366, height: 900 } }],
  ['phone 390px', { ...devices['iPhone 13'] }],
]) {
  const slug = vp.replace(/\W+/g, '-');
  const { ctx, page, errors } = await open(opts);

  // Each page starts on its own voucher type.
  for (const [path, type, title] of [['payment-voucher', 'payment', 'سند صرف'], ['cash-receipt', 'cash', 'إيصال استلام نقدية'], ['receipt-voucher', 'receipt', 'سند قبض']]) {
    await page.goto(`${base}/tools/${path}/`);
    const s = await settled(page, null);
    report((await page.inputValue('#vc-type')) === type && texts(s, 'title')[0] === title, `[${vp}] /tools/${path}/ opens on «${title}» and the preview shows it`);
  }
  report(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `[${vp}] no horizontal scrolling`);
  report(await page.locator('#vc-brand').evaluate((d) => d.open), `[${vp}] first visit: the company identity panel is open`);
  report((await page.inputValue('#vc-number')) === 'RV-0001', `[${vp}] automatic number RV-0001`);
  if (vp !== 'desktop') {
    report(await page.locator('#vc-mobilebar').isVisible(), `[${vp}] phone action bar (preview + download) is shown`);
    await page.evaluate(() => window.scrollTo(0, 1500));
    await page.waitForTimeout(600);
    const [top, bar] = await Promise.all([page.locator('#scroll-top-btn').boundingBox(), page.locator('#vc-mobilebar').boundingBox()]);
    report(!top || top.y + top.height <= bar.y, `[${vp}] the back-to-top button stays above the action bar (button bottom ${top ? Math.round(top.y + top.height) : '-'}px, bar top ${Math.round(bar.y)}px)`);
    await page.evaluate(() => window.scrollTo(0, 0));
  }

  // Voucher fields.
  let s = await edit(page, async () => {
    await page.fill('#vc-date', '2026-12-19');
    await page.check('#vc-hijri');
    await page.fill('#vc-party', 'مؤسسة الأفق للخدمات');
    await page.fill('#vc-amount', '1250.25');
    await page.fill('#vc-purpose', 'دفعة مقدمة من عقد توريد');
  });
  report((await page.locator('#vc-words').innerText()).trim() === SAR_WORDS, `[${vp}] amount in words under the field: «${(await page.locator('#vc-words').innerText()).trim()}»`);
  report(texts(s, 'amountWords').join(' ') === SAR_WORDS, `[${vp}] the voucher has the same words as the tafqeet tool`);
  report(texts(s, 'hijri')[0] === '1448/07/10 هـ' && texts(s, 'date')[0] === '2026/12/19 م', `[${vp}] date ${texts(s, 'date')[0]} with Hijri ${texts(s, 'hijri')[0]} (Umm al-Qura)`);

  // ── Template mode with logo, stamp (white removed) and a drawn signature.
  s = await edit(page, async () => {
    await page.check('input[name="vc-mode"][value="template"]', { force: true });
    await page.fill('[data-t="nameAr"]', 'شركة النخبة للتجارة');
    await page.fill('[data-t="nameEn"]', 'Al Nukhba Trading');
    await page.fill('[data-t="phone"]', '0555 123 456');
    await page.fill('[data-t="email"]', 'info@alnukhba.sa');
    await page.fill('[data-t="address"]', 'الرياض، طريق الملك فهد');
    await page.fill('[data-t="vatNumber"]', '300012345600003');
    await page.setInputFiles('#vc-logo-file', join(FX, 'logo.png'));
    await settledUntil(page, null, (x) => x.images.includes('logo'));
    await page.setInputFiles('#vc-stamp-file', join(FX, 'stamp-white.jpg'));
    await settledUntil(page, null, (x) => x.images.includes('stamp'));
  });
  report(/حذف الخلفية البيضاء/.test(await page.locator('#vc-stamp-note').innerText()), `[${vp}] stamp on white paper: "${await page.locator('#vc-stamp-note').innerText()}"`);
  await page.click('#vc-sig-draw');
  const pad = await page.locator('#vc-sig-canvas').boundingBox();
  await page.mouse.move(pad.x + 40, pad.y + 120);
  await page.mouse.down();
  for (let i = 0; i <= 30; i++) await page.mouse.move(pad.x + 40 + i * 9, pad.y + 120 - Math.sin(i / 3) * 40);
  await page.mouse.up();
  s = await edit(page, () => page.click('#vc-sig-use'));
  report(texts(s, 'brand').includes('شركة النخبة للتجارة') && ['logo', 'stamp', 'signature'].every((r) => s.images.includes(r)), `[${vp}] template identity: name, logo, stamp and drawn signature on the voucher (${s.images.join(', ')})`);
  // Footer: each label right next to its own value, items right to left (was "0555 123 456 | info@… :هاتف").
  {
    const foot = s.texts.filter((t) => t.role === 'brand' && t.y > s.page.height * 0.85);
    const leftOf = (label) => {
      const l = foot.find((t) => t.text === label);
      if (!l) return null;
      return foot.filter((t) => Math.abs(t.y - l.y) < 0.5 && t.x + t.width <= l.x + 0.5).sort((a, b) => b.x + b.width - (a.x + a.width))[0]?.text ?? null;
    };
    const order = ['الرياض، طريق الملك فهد', 'هاتف:', 'البريد:', 'الرقم الضريبي:'].map((t) => foot.find((f) => f.text === t)).filter(Boolean);
    const rtl = order.every((o, i) => i === 0 || Math.abs(o.y - order[i - 1].y) > 0.5 || o.x < order[i - 1].x);
    const mixed = foot.some((t) => /\d{3}.*info@|info@.*\d{3}/.test(t.text));
    report(leftOf('هاتف:') === '0555 123 456' && leftOf('البريد:') === 'info@alnukhba.sa' && leftOf('الرقم الضريبي:') === '300012345600003' && rtl && !mixed && order.length === 4,
      `[${vp}] footer: «هاتف: ${leftOf('هاتف:')}», «البريد: ${leftOf('البريد:')}», «الرقم الضريبي: ${leftOf('الرقم الضريبي:')}», right to left, no item mixed with another`);
  }
  for (const style of ['modern', 'simple', 'formal']) {
    const st = await edit(page, () => page.check(`input[name="vc-style"][value="${style}"]`, { force: true }));
    report(texts(st, 'brand').includes('شركة النخبة للتجارة'), `[${vp}] template «${style}» draws the company name`);
    if (shots && vp === 'desktop' && style !== 'formal') await page.locator('#vc-preview-wrap').screenshot({ path: `${shots}/vouchers-template-${style}.png` });
  }
  if (shots) await page.screenshot({ path: `${shots}/vouchers-${slug}-identity.png`, fullPage: false });

  // Download = the preview, byte for byte.
  s = await state(page);
  let d = await download(page);
  report(sha(d.bytes) === s.sha256, `[${vp}] template: the downloaded PDF is the previewed PDF (sha256 ${sha(d.bytes).slice(0, 12)}…), file «${d.name}»`);
  report(d.name === 'receipt-voucher-RV-0001.pdf', `[${vp}] file name: ${d.name}`);
  if (shots && vp === 'desktop') writeFileSync(`${shots}/voucher-template-a4.pdf`, d.bytes);
  const text = await pdfText(d.bytes);
  const joined = [...text].filter((c) => c.codePointAt(0) >= 0xfe70 && c.codePointAt(0) <= 0xfeff).length;
  // Base Arabic letters left unjoined (tatweel U+0640, as in «هـ», is not a letter).
  const loose = [...text].filter((c) => c.codePointAt(0) >= 0x0621 && c.codePointAt(0) <= 0x064a && c !== 'ـ').length;
  report(plain(text).includes(plain(SAR_WORDS)) && plain(text).includes(plain('مؤسسة الأفق للخدمات')) && joined > 100 && loose === 0, `[${vp}] the PDF's Arabic is connected (${joined} joined letter forms, ${loose} loose letters) and contains the amount in words`);
  report(/الرقم التالي لهذا النوع: RV-0002/.test(await page.locator('#vc-feedback').innerText()), `[${vp}] after downloading: "${(await page.locator('#vc-feedback').innerText()).slice(0, 70)}…"`);
  await page.click('#vc-new');
  report((await page.inputValue('#vc-number')) === 'RV-0002' && (await page.inputValue('#vc-party')) === '', `[${vp}] «سند جديد»: number RV-0002, fields cleared`);
  await page.fill('#vc-party', 'مؤسسة الأفق للخدمات');
  await page.fill('#vc-amount', '1250.25');
  await page.selectOption('#vc-type', 'payment');
  report((await page.inputValue('#vc-number')) === 'PV-0001', `[${vp}] payment vouchers have their own numbering (PV-0001)`);
  s = await settled(page, s.sha256);
  report(texts(s, 'label').includes('صرفنا إلى السيد/السادة:') && texts(s, 'title')[0] === 'سند صرف', `[${vp}] switching to «سند صرف» changes the wording (صرفنا إلى)`);
  await page.selectOption('#vc-type', 'receipt');

  // ── Images mode.
  await page.check('input[name="vc-mode"][value="images"]', { force: true });
  await page.setInputFiles('#vc-hdr-file', join(FX, 'header.png'));
  await settledUntil(page, null, (x) => x.images.includes('header'));
  await page.setInputFiles('#vc-ftr-file', join(FX, 'footer.png'));
  s = await settledUntil(page, null, (x) => x.images.includes('header') && x.images.includes('footer'));
  report(s.images.includes('header') && s.images.includes('footer') && s.contentBoxes[0].y > 60, `[${vp}] header and footer images at full width; content starts below the header (y=${s.contentBoxes[0].y.toFixed(0)}pt)`);
  d = await download(page);
  report(sha(d.bytes) === s.sha256, `[${vp}] images: the downloaded PDF is the previewed PDF`);
  if (shots && vp === 'desktop') writeFileSync(`${shots}/voucher-images-a4.pdf`, d.bytes);

  // ── Letterhead mode (PDF), margins typed then dragged.
  s = await edit(page, async () => {
    await page.check('input[name="vc-mode"][value="letterhead"]', { force: true });
    await page.setInputFiles('#vc-lh-file', join(FX, 'letterhead.pdf'));
    await settledUntil(page, null, (x) => x.letterhead === 1);
  });
  report(s.letterhead === 1, `[${vp}] letterhead PDF drawn under the voucher`);
  s = await edit(page, async () => {
    await page.fill('#vc-lh-top', '36');
    await page.fill('#vc-lh-bottom', '22');
  });
  report(Math.abs(s.contentBoxes[0].y - 38 * MM) < 1 && Math.abs(s.contentBoxes[0].y + s.contentBoxes[0].h - (841.89 - 24 * MM)) < 1, `[${vp}] typed margins 36/22 mm: content from ${(s.contentBoxes[0].y / MM).toFixed(1)} mm to ${((s.contentBoxes[0].y + s.contentBoxes[0].h) / MM).toFixed(1)} mm`);
  const contentTexts = s.texts.filter((t) => t.role !== 'brand');
  const inside = contentTexts.every((t) => t.y - t.size * 0.95 >= s.contentBoxes[0].y - 0.5 && t.y <= s.contentBoxes[0].y + s.contentBoxes[0].h + 1);
  report(inside, `[${vp}] no voucher line overlaps the letterhead's header or footer (${contentTexts.length} lines checked)`);
  if (vp === 'desktop') {
    await page.locator('#vc-preview-wrap').scrollIntoViewIfNeeded();
    const g = await page.locator('#vc-guide-top').boundingBox();
    const topBefore = Number(await page.inputValue('#vc-lh-top'));
    s = await edit(page, async () => {
      await page.mouse.move(g.x + g.width / 2, g.y + 1);
      await page.mouse.down();
      await page.mouse.move(g.x + g.width / 2, g.y + 31, { steps: 6 });
      await page.mouse.up();
    });
    const topAfter = Number(await page.inputValue('#vc-lh-top'));
    report(topAfter > topBefore + 5 && Math.abs(s.contentBoxes[0].y - (topAfter + 2) * MM) < 1, `[${vp}] dragging the header guide down: ${topBefore} → ${topAfter} mm, content follows`);
    if (shots) await page.locator('#vc-preview-wrap').screenshot({ path: `${shots}/vouchers-letterhead-guides.png` });
    s = await edit(page, () => page.fill('#vc-lh-top', '36'));
  }
  d = await download(page);
  report(sha(d.bytes) === s.sha256, `[${vp}] letterhead: the downloaded PDF is the previewed PDF`);
  if (shots && vp === 'desktop') writeFileSync(`${shots}/voucher-letterhead-a4.pdf`, d.bytes);
  if (shots) await page.screenshot({ path: `${shots}/vouchers-${slug}-letterhead.png`, fullPage: false });

  // Letterhead as an image works too.
  const beforePng = (await state(page))?.sha256;
  await page.setInputFiles('#vc-lh-file', join(FX, 'letterhead.png'));
  s = await settledUntil(page, beforePng, (x) => x.letterhead === 1);
  report(s.letterhead === 1, `[${vp}] letterhead as a PNG image is drawn too`);

  // ── Sizes, print, bilingual.
  for (const [size, w, h, copies] of [['a5', 420, 595, 1], ['half', 595, 842, 2], ['a4', 595, 842, 1]]) {
    s = await edit(page, () => page.check(`input[name="vc-size"][value="${size}"]`, { force: true }));
    d = await download(page);
    const doc = await PDFDocument.load(d.bytes);
    const pg = doc.getPage(0).getSize();
    const copyLabels = texts(s, 'copyLabel');
    report(sha(d.bytes) === s.sha256 && Math.round(pg.width) === w && Math.round(pg.height) === h && s.contentBoxes.length === copies && (size !== 'half' || copyLabels.join(',') === 'أصل,صورة'), `[${vp}] size ${size}: PDF ${Math.round(pg.width)}×${Math.round(pg.height)} pt, ${copies} cop${copies > 1 ? 'ies (أصل + صورة, same number ' + texts(s, 'number').join('/') + ')' : 'y'}, identical to the preview`);
    if (shots && vp === 'desktop' && size !== 'a4') writeFileSync(`${shots}/voucher-letterhead-${size}.pdf`, d.bytes);
    // Print: the page itself at print resolution, on the right paper size.
    await page.click('#vc-print');
    // A polling loop, not waitForFunction: the site's CSP forbids the eval that waitForFunction uses.
    for (let i = 0; i < 100 && !(await page.evaluate(() => window.__printCalls > 0)); i++) await page.waitForTimeout(150);
    const pr = await page.evaluate(() => ({ calls: window.__printCalls, img: document.querySelectorAll('#vc-print-area img').length, style: document.getElementById('vc-page-style')?.textContent ?? '' }));
    await page.evaluate(() => document.body.classList.add('vc-printing'));
    const printed = await page.pdf({ preferCSSPageSize: true, printBackground: true });
    await page.evaluate(() => document.body.classList.remove('vc-printing'));
    const pdoc = await PDFDocument.load(printed);
    const ps = pdoc.getPage(0).getSize();
    const paper = size === 'a5' ? [420, 595] : [595, 842];
    report(pr.img === 1 && pdoc.getPageCount() === 1 && Math.abs(ps.width - paper[0]) < 2 && Math.abs(ps.height - paper[1]) < 2, `[${vp}] print ${size}: one ${size === 'a5' ? 'A5' : 'A4'} page (${Math.round(ps.width)}×${Math.round(ps.height)} pt), ${pr.style.match(/size: [^;]+/)?.[0]}`);
    await page.evaluate(() => { window.__printCalls = 0; });
  }
  s = await edit(page, () => page.check('input[name="vc-lang"][value="ar-en"]', { force: true }));
  report(texts(s, 'amountWordsEn').join(' ') === SAR_EN && texts(s, 'subtitle')[0] === 'RECEIPT VOUCHER', `[${vp}] Arabic + English: «${texts(s, 'amountWordsEn').join(' ')}»`);
  s = await edit(page, () => page.fill('.vc-siglabel >> nth=2', ''));
  report(texts(s, 'signatureLabel').join(',') === 'المستلم,المحاسب', `[${vp}] clearing a signature box removes it (${texts(s, 'signatureLabel').join(', ')})`);
  s = await edit(page, () => page.uncheck('#vc-credit'));
  report(texts(s, 'credit').length === 0, `[${vp}] the small pdfmasry.com line can be turned off`);
  if (shots) {
    await page.locator('#vc-preview-col').scrollIntoViewIfNeeded();
    await page.screenshot({ path: `${shots}/vouchers-${slug}-preview.png`, fullPage: false });
  }

  // ── Several companies, numbering per company.
  // RV-0002 was downloaded (several sizes), so this company's next number is RV-0003.
  const firstNumber = await page.inputValue('#vc-number');
  const nextNumber = `RV-${String(Number(firstNumber.slice(3)) + 1).padStart(4, '0')}`;
  await page.click('#vc-profile-new');
  await page.waitForTimeout(500);
  await page.fill('#vc-profile-name', 'فرع جدة');
  await page.waitForTimeout(600);
  report((await page.inputValue('#vc-number')) === 'RV-0001', `[${vp}] a second company starts its own numbering at RV-0001 (first company is at ${firstNumber})`);
  const opts2 = await page.locator('#vc-profile option').allInnerTexts();
  report(opts2.length === 2 && opts2.includes('فرع جدة'), `[${vp}] company list: ${opts2.join(' / ')}`);
  const firstId = await page.locator('#vc-profile option').first().getAttribute('value');
  const secondName = 'فرع جدة';
  await page.selectOption('#vc-profile', { label: opts2.find((o) => o !== secondName) });
  await page.waitForTimeout(500);
  report((await page.inputValue('#vc-number')) === nextNumber, `[${vp}] back on the first company: its next number ${await page.inputValue('#vc-number')} (expected ${nextNumber})`);

  // GA4: kind, branding and size only.
  const ev = await events(page);
  const succ = ev.filter((e) => e.name === 'tool_success');
  const dls = ev.filter((e) => e.name === 'tool_download');
  const leaked = JSON.stringify(ev).match(/1250|الأفق|النخبة|RV-|300012345600003/);
  report(succ.length >= 6 && succ.every((e) => e.tool_name === 'receipt-voucher' && ['letterhead', 'images', 'template', 'none'].includes(e.branding_mode) && ['a4', 'a5', 'half'].includes(e.voucher_size)) && dls.some((e) => e.method === 'pdf') && dls.some((e) => e.method === 'print') && !leaked,
    `[${vp}] GA4: ${succ.length} tool_success (${[...new Set(succ.map((e) => `${e.branding_mode}/${e.voucher_size}`))].join(', ')}), tool_download methods ${[...new Set(dls.map((e) => e.method))].join('/')} — no voucher or company data`);

  // Reload: everything is still on this device.
  await page.reload();
  s = await settled(page, null);
  report((await page.locator('#vc-profile option').count()) === 2 && s.letterhead === 1 && (await page.inputValue('#vc-number')) === nextNumber, `[${vp}] after reloading: 2 companies, letterhead and numbering (${await page.inputValue('#vc-number')}) kept on the device`);
  report(!(await page.locator('#vc-brand').evaluate((d) => d.open)), `[${vp}] once a company is set up, the identity panel starts closed (the voucher form comes first)`);
  await page.locator('#vc-brand summary').click();

  // Export → import on a fresh browser.
  const [exp] = await Promise.all([page.waitForEvent('download'), page.click('#vc-export')]);
  const json = readFileSync(await exp.path(), 'utf8');
  const data = JSON.parse(json);
  report(data.format === 'pdfmasry-vouchers' && data.profiles.length === 2 && data.profiles.some((p) => p.letterhead?.base64 && p.stamp?.base64 && p.signature?.base64), `[${vp}] export: ${data.profiles.length} companies with letterhead, stamp and signature (${Math.round(json.length / 1024)} KB)`);
  const exportPath = join(dirname(await exp.path()), 'export.json');
  writeFileSync(exportPath, json);
  if (errors.length) report(false, `[${vp}] console errors: ${errors.slice(0, 3).join(' | ')}`);
  else report(true, `[${vp}] no errors in the console`);
  await ctx.close();

  const fresh = await open(opts);
  await fresh.page.goto(`${base}/tools/receipt-voucher/`);
  await settled(fresh.page, null);
  report((await fresh.page.locator('#vc-profile option').count()) === 1, `[${vp}] a fresh browser has only the default company`);
  await fresh.page.setInputFiles('#vc-import', exportPath);
  await fresh.page.waitForTimeout(1500);
  const after = await state(fresh.page);
  const names = await fresh.page.locator('#vc-profile option').allInnerTexts();
  report(names.includes('فرع جدة') && names.length === 3 && /تم استيراد 2/.test(await fresh.page.locator('#vc-brand-msg').innerText()), `[${vp}] import on the fresh browser: ${names.join(' / ')} — "${await fresh.page.locator('#vc-brand-msg').innerText()}"`);
  await fresh.page.selectOption('#vc-profile', firstId);
  const restored = await settled(fresh.page, after?.sha256);
  report(restored.letterhead === 1 && restored.images.includes('stamp') && restored.images.includes('signature'), `[${vp}] imported company has its letterhead, stamp and signature`);
  await fresh.page.setInputFiles('#vc-import', join(FX, 'logo.png'));
  await fresh.page.waitForTimeout(600);
  report(/ليس ملف إعدادات/.test(await fresh.page.locator('#vc-brand-msg').innerText()), `[${vp}] importing a wrong file: "${await fresh.page.locator('#vc-brand-msg').innerText()}"`);

  // Phone screenshots of the form.
  if (shots) {
    await fresh.page.goto(`${base}/tools/receipt-voucher/`);
    await settled(fresh.page, null);
    await fresh.page.screenshot({ path: `${shots}/vouchers-${slug}-top.png`, fullPage: false });
    await fresh.page.screenshot({ path: `${shots}/vouchers-${slug}-full.png`, fullPage: true });
  }
  await fresh.ctx.close();
}
await browser.close();
process.exit(failed ? 1 : 0);
