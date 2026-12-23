// A real phone screenshot of pdfmasry.com (PNG), for the screenshot case.
const { chromium, devices } = require('playwright');
(async () => {
  const b = await chromium.launch();
  const ctx = await b.newContext({ ...devices['iPhone 13'] });
  await ctx.addInitScript(() => { try { localStorage.setItem('pdfmasry_cookie_consent_v2', JSON.stringify({ analytics: false, ads: false, clarity: false, ts: Date.now() })); } catch {} });
  const p = await ctx.newPage();
  await p.goto('https://pdfmasry.com/tools/', { waitUntil: 'networkidle' });
  await p.screenshot({ path: 'in/screenshot.png' });
  await b.close();
})();
