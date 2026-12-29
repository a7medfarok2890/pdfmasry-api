// On pdfmasry.com: a 260-page PDF shows the split note before the wait (nothing converted); a 4-page one doesn't.
const { chromium } = require('playwright');
const { execSync } = require('child_process');
execSync(`python3 -c "
import pymupdf
s=pymupdf.open('files/09-arabic-report-4p.pdf'); d=pymupdf.open()
while len(d)<260: d.insert_pdf(s)
d.save('out/long-260p.pdf', garbage=4, deflate=True)"`);
(async () => {
  const b = await chromium.launch();
  for (const [file, want] of [['out/long-260p.pdf', true], ['files/09-arabic-report-4p.pdf', false]]) {
    const ctx = await b.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, serviceWorkers: 'block' });
    await ctx.addInitScript(() => { try { localStorage.setItem('pdfmasry_cookie_consent_v2', JSON.stringify({ analytics: false, ads: false, clarity: false, ts: Date.now() })); } catch {} });
    const page = await ctx.newPage();
    await page.goto('https://pdfmasry.com/tools/pdf-to-word/?v=56', { waitUntil: 'load' });
    await page.setInputFiles('input[type=file]', file);
    await page.waitForTimeout(2500);
    const vis = await page.locator('#long-file-note').isVisible();
    const txt = vis ? (await page.locator('#long-file-note').innerText()).replace(/\s+/g, ' ') : '';
    const href = vis ? await page.locator('#long-file-note a').getAttribute('href') : null;
    const ok = want ? vis && txt.includes('260 صفحة') && href === '/tools/split/' : !vis;
    console.log(`${ok ? 'PASS' : 'FAIL'} | ${file.split('/').pop()}: note ${vis ? 'shown: ' + txt.slice(0, 70) + '… link=' + href : 'not shown'}`);
    await ctx.close();
  }
  await b.close();
})();
