// Word to PDF page on a real site build, real conversion through the API: what is stopped at choice,
// what converts. Prints one PASS/FAIL line per file.
import { chromium } from 'playwright';
const [,, base] = process.argv;
const F = process.env.W_FILES;
const expect = {
  '01-arabic.docx': 'ok', '05-legacy.doc': 'ok', '06-real.rtf': 'ok', '07-real.odt': 'ok', '09-html-named.doc': 'ok',
  '11-password.docx': 'protected', '13-wrong.pdf': 'already_pdf', '14-photo.jpg': 'photo',
};
const b = await chromium.launch();
for (const [name, want] of Object.entries(expect)) {
  const page = await b.newPage({ viewport: { width: 390, height: 844 } });
  await page.goto(`${base}/tools/word-to-pdf/`);
  await page.setInputFiles('#file-input', F + name);
  await page.waitForTimeout(1500);
  const errNow = await page.evaluate(() => { const e = document.getElementById('tool-error'); return e && !e.classList.contains('hidden') ? document.getElementById('tool-error-message')?.innerText.replace(/\n/g, ' ⏎ ') : ''; });
  let got = '', detail = errNow;
  if (errNow) got = /محمي بكلمة سر/.test(errNow) ? 'protected' : /ملف PDF أصلاً/.test(errNow) ? 'already_pdf' : /صورة/.test(errNow) ? 'photo' : 'other-error';
  else {
    await page.click('#start-process-btn');
    await page.waitForSelector('#success-box:not(.hidden), #tool-error:not(.hidden)', { timeout: 90000 }).catch(() => {});
    const ok = await page.evaluate(() => !document.getElementById('success-box')?.classList.contains('hidden'));
    got = ok ? 'ok' : 'server-error';
    detail = ok ? await page.evaluate(() => document.getElementById('download-btn')?.getAttribute('href') || '') : await page.evaluate(() => document.getElementById('tool-error-message')?.innerText.slice(0, 120));
  }
  console.log(`${got === want ? 'PASS' : 'FAIL'} | word-to-pdf page | ${name} → ${got} (want ${want}) | ${String(detail).slice(0, 140)}`);
  await page.close();
  await new Promise((r) => setTimeout(r, 4000));
}
await b.close();
