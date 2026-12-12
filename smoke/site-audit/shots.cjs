const { chromium } = require('playwright');
(async () => {
  const [base, out] = process.argv.slice(2);
  const browser = await chromium.launch();
  for (const [name, path] of [['about', '/about/'], ['contact', '/contact/']]) {
    for (const [dev, vp] of [['mobile', { width: 390, height: 844 }], ['desktop', { width: 1280, height: 900 }]]) {
      const ctx = await browser.newContext({ viewport: vp, deviceScaleFactor: 2, locale: 'ar-EG' });
      await ctx.addInitScript(() => { try { localStorage.setItem('pdfmasry_cookie_consent_v2', JSON.stringify({ analytics: false, ads: false, clarity: false, ts: Date.now() })); } catch {} });
      const page = await ctx.newPage();
      await page.goto(base + path, { waitUntil: 'networkidle' });
      await page.waitForTimeout(1500);
      await page.screenshot({ path: `${out}/${name}-${dev}.png`, fullPage: true });
      await ctx.close();
    }
  }
  await browser.close();
})();
