// Browser checks on pdfmasry.com for the unlock and pdf-info pages.
import { chromium } from 'playwright';
import { writeFileSync } from 'node:fs';
const what = process.argv[2];
const base = process.env.BASE ?? 'https://pdfmasry.com';
const b = await chromium.launch();
const ctx = await b.newContext({ locale: 'ar', viewport: { width: 1100, height: 900 } });
await ctx.addInitScript(() => { try { localStorage.setItem('pdfmasry_cookie_consent_v2', JSON.stringify({ analytics: false, ads: false, clarity: false, ts: Date.now() })); } catch {} });
await ctx.route('**/*', (r) => (/googletagmanager|google-analytics|doubleclick|googlesyndication|googleadservices|facebook|clarity|saashub|turbo0/.test(r.request().url()) ? r.abort() : r.continue()));
// Previews are not on the API's CORS list. With PROXY_API=1 the API calls go
// through Playwright to the same production API, and only a CORS header is added.
if (process.env.PROXY_API) {
  const cors = { 'access-control-allow-origin': '*', 'access-control-allow-methods': 'GET, POST, HEAD', 'access-control-allow-headers': '*', 'access-control-expose-headers': 'Content-Disposition' };
  await ctx.route('https://pdfmasry-api-production.up.railway.app/**', async (route) => {
    if (route.request().method() === 'OPTIONS') return route.fulfill({ status: 204, headers: cors });
    const req = route.request();
    const body = req.postDataBuffer();
    const resp = await route.fetch(body ? { postData: body, headers: req.headers() } : undefined);
    await route.fulfill({ response: resp, headers: { ...resp.headers(), ...cors } });
  });
}
const report = (ok, msg) => console.log(`${ok ? 'PASS' : 'FAIL'} | ${msg}`);
async function run(tool, file, password) {
  const page = await ctx.newPage();
  await page.goto(`${base}/tools/${tool}/`);
  await page.setInputFiles('#file-input', file);
  await page.waitForTimeout(800);
  if (password !== undefined) await page.fill('#pdf-password', password);
  await page.click('#start-process-btn');
  let r = {};
  for (let i = 0; i < 240; i++) {
    r = await page.evaluate(() => {
      const z = document.getElementById('result-zone');
      if (z && !z.classList.contains('hidden')) return { ok: true, text: z.innerText };
      const e = [...document.querySelectorAll('[role="alert"]')].find((x) => !x.classList.contains('hidden') && x.textContent.trim());
      const any = [...document.querySelectorAll('[role="alert"]')].find((x) => !x.classList.contains('hidden') && x.offsetParent !== null);
      return e ? { error: e.textContent.trim() } : any ? { error: '' , empty: true } : {};
    });
    if (r.ok || r.error) break;
    await page.waitForTimeout(250);
  }
  await page.screenshot({ path: `out/${tool}-${String(password ?? 'x').replace(/\W/g, '') || 'empty'}.png` });
  await page.close();
  return r;
}
if (what === 'unlock') {
  let r = await run('unlock', 'out/locked.pdf', 'wrong-pass');
  report(r.error && r.error.includes('كلمة المرور غير صحيحة'), `wrong password shows: «${(r.error ?? r.text ?? '').slice(0, 80)}»`);
  r = await run('unlock', 'out/owneronly.pdf', '');
  report(!!r.ok, `edit-limits-only file, empty password: ${r.ok ? 'unlocked' : r.error}`);
  r = await run('unlock', 'out/locked.pdf', 'Masry-2026');
  report(!!r.ok, `right password: ${r.ok ? 'unlocked' : r.error}`);
  r = await run('unlock', 'out/locked.pdf', '');
  report(r.error && r.error.includes('محتاج كلمة مرور'), `locked file, empty password shows: «${(r.error ?? '').slice(0, 80)}»`);
  r = await run('unlock', 'out/plain.pdf', '');
  report(r.error && r.error.includes('مش محمي أصلاً'), `file that is not protected shows: «${(r.error ?? r.text ?? '').slice(0, 80)}»`);
  r = await run('protect', 'out/plain.pdf', '');
  report(r.error && r.error.includes('يرجى إدخال كلمة المرور'), `protect still needs a password: «${(r.error ?? '').slice(0, 60)}»`);
}
if (what === 'revert32') {
  let r = await run('unlock', 'out/locked.pdf', 'Masry-2026');
  report(!!r.ok, `right password: ${r.ok ? 'unlocked' : r.error}`);
  r = await run('unlock', 'out/locked.pdf', 'wrong-pass');
  console.log(`INFO | wrong password now shows: «${(r.error ?? r.text ?? '').slice(0, 100)}»`);
  r = await run('protect', 'out/plain.pdf', 'Masry-2026');
  report(!!r.ok, `protect works: ${r.ok ? 'ok' : r.error}`);
}
if (what === 'pdfinfo') {
  const r = await run('pdf-info', 'files/pdfinfo-sample.pdf');
  const page = await ctx.newPage();
  await page.goto(`${base}/tools/pdf-info/`);
  await page.setInputFiles('#file-input', 'files/pdfinfo-sample.pdf');
  await page.waitForTimeout(800);
  await page.click('#start-process-btn');
  await page.waitForSelector('#info-box li', { timeout: 20000 });
  const t = await page.locator('#info-box').innerText();
  writeFileSync('out/pdfinfo.txt', t);
  await page.locator('#info-box').screenshot({ path: 'out/pdfinfo.png' });
  console.log('INFO | ' + t.replace(/\n/g, ' / '));
  report(/المؤلف:\s*openpyxl/.test(t), 'Author shows openpyxl (the Author field)');
  report(/البرنامج اللي اتعمل بيه:\s*Calc/.test(t), 'Creator shows Calc');
  report(/البرنامج اللي طلّع الـ PDF:\s*LibreOffice 24\.2/.test(t), 'Producer shows LibreOffice 24.2, not pdf-lib');
  report(/مقاس الصفحة الأولى:\s*A4/.test(t), 'first page size A4');
}
await b.close();
