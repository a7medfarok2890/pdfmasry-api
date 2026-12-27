// pdfmasry.com, first visit: the cookie banner doesn't move when Cairo arrives late, covers no main button, and lifts the vouchers bar.
const { chromium } = require('playwright');
const SITE = 'https://pdfmasry.com';
const pages = [['/', '.home-quick__item'], ['/tools/id-card-a4/', '.ic-btn-primary'], ['/tools/compress/', '#upload-zone'], ['/tools/pdf-to-word/', '#upload-zone'], ['/tools/hijri-date-converter/', '#hc-convert'], ['/tools/receipt-voucher/', '#vc-mobilebar']];
(async () => {
  const b = await chromium.launch();
  for (const [w, h] of [[412, 823], [360, 800]]) {
    for (const [p, sel] of pages) {
      const ctx = await b.newContext({ viewport: { width: w, height: h }, isMobile: true, hasTouch: true, serviceWorkers: 'block' });
      const page = await ctx.newPage();
      await page.addInitScript(() => { window.__cb = 0; new PerformanceObserver((l) => { for (const e of l.getEntries()) if (!e.hadRecentInput) for (const s of e.sources || []) if (s.node && s.node.id === 'cookie-banner') window.__cb += e.value; }).observe({ type: 'layout-shift', buffered: true }); });
      // Cairo arrives 2 s late (as on a slow phone): the banner must not move when it does.
      await page.route(/fonts\.gstatic\.com/, async (r) => { await new Promise((x) => setTimeout(x, 2000)); r.continue().catch(() => {}); });
      await page.goto(SITE + p, { waitUntil: 'load' });
      await page.waitForTimeout(3500);
      const m = await page.evaluate((sel) => {
        const banEl = document.getElementById('cookie-banner'); const ban = banEl.getBoundingClientRect();
        const el = [...document.querySelectorAll(sel)].find((e) => e.getBoundingClientRect().height > 0); const r = el && el.getBoundingClientRect();
        return { shown: !banEl.classList.contains('hidden'), h: Math.round(ban.height), top: Math.round(ban.top), covered: r ? Math.max(0, Math.min(r.bottom, innerHeight) - Math.max(r.top, ban.top)) : -1, cairo: [...document.fonts].some((f) => f.family.replace(/['"]/g, '') === 'Cairo' && f.status === 'loaded'), shift: window.__cb };
      }, sel);
      console.log(`${m.shown && m.shift < 0.001 ? 'PASS' : 'FAIL'} | ${w}x${h} ${p}: banner shown (${m.h}px), moved ${m.shift.toFixed(3)} (Cairo loaded late: ${m.cairo})`);
      console.log(`${m.covered === 0 ? 'PASS' : 'FAIL'} | ${w}x${h} ${p}: main button not under the banner (covered ${Math.round(m.covered)}px)`);
      if (p.includes('voucher')) {
        await page.click('#cookie-reject'); await page.waitForTimeout(300);
        const a = await page.evaluate(() => ({ pad: document.body.style.paddingBottom || '0', bar: Math.round(innerHeight - document.getElementById('vc-mobilebar').getBoundingClientRect().bottom), saved: !!localStorage.getItem('pdfmasry_cookie_consent_v2') }));
        console.log(`${a.pad === '0' && a.bar === 0 && a.saved ? 'PASS' : 'FAIL'} | ${w}x${h} vouchers after «الضروري فقط»: choice saved, page space ${a.pad}, bar back at the bottom (${a.bar}px)`);
      }
      await ctx.close();
    }
  }
  await b.close();
})();
