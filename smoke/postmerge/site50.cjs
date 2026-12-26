// Production tool pages at 390x844: the tool's button on the first screen, folded content, one back-to-top button.
const { chromium } = require('playwright');
const SITE = 'https://pdfmasry.com';
const pages = [
  ['id-card-a4', '.ic-btn-primary'], ['compress-image', '#ci-drop'], ['compress', '#upload-zone'],
  ['pdf-to-word', '#upload-zone'], ['hijri-date-converter', '#hc-convert'],
];
(async () => {
  const b = await chromium.launch();
  for (const [id, sel] of pages) {
    const ctx = await b.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, deviceScaleFactor: 2, serviceWorkers: 'block' });
    const page = await ctx.newPage();
    const errs = []; page.on('pageerror', (e) => errs.push(e.message));
    await page.goto(`${SITE}/tools/${id}/`, { waitUntil: 'load' });
    await page.waitForTimeout(1500);
    const m = await page.evaluate((sel) => {
      const r = document.querySelector(sel)?.getBoundingClientRect();
      const ban = document.getElementById('cookie-banner'); const br = ban && getComputedStyle(ban).display !== 'none' && !ban.classList.contains('hidden') ? ban.getBoundingClientRect() : null;
      return { top: r ? Math.round(r.top) : null, bannerTop: br && br.height ? Math.round(br.top) : 844, details: document.querySelectorAll('details.lm').length, open: document.querySelectorAll('details.lm[open]').length };
    }, sel);
    await page.screenshot({ path: `out/site50-${id}.png` });
    const okTop = m.top !== null && m.top + 40 <= m.bannerTop;
    console.log(`${okTop ? 'PASS' : 'FAIL'} | ${id}: tool button top ${m.top}px, visible above the cookie banner (${m.bannerTop}px)`);
    console.log(`${m.details >= 6 && m.open === 1 ? 'PASS' : 'FAIL'} | ${id}: «اعرف أكتر» ${m.details} folded parts, ${m.open} open`);
    // Back-to-top: hidden while the tool's end is on screen, one 40px button in the content.
    await page.evaluate(() => { const a = document.querySelector('[data-tool-area]'); window.scrollTo({ top: a.getBoundingClientRect().bottom + scrollY - innerHeight + 40, behavior: 'instant' }); });
    await page.waitForTimeout(300);
    const nearTool = await page.locator('#scroll-top-btn').isVisible();
    await page.evaluate(() => window.scrollTo({ top: document.documentElement.scrollHeight, behavior: 'instant' })); await page.waitForTimeout(400);
    const atEnd = await page.evaluate(() => [...document.querySelectorAll('button')].filter((e) => getComputedStyle(e).position === 'fixed' && getComputedStyle(e).display !== 'none' && e.getBoundingClientRect().width > 0 && /للأعلى/.test(e.getAttribute('aria-label') || '')).map((e) => Math.round(e.getBoundingClientRect().width)));
    const dbg = await page.evaluate(() => { const a = document.querySelector('[data-tool-area]').getBoundingClientRect(); const e = document.getElementById('scroll-top-btn'); const r = e.getBoundingClientRect(); const ad = document.querySelector('ins.adsbygoogle[data-anchor-status], ins.adsbygoogle[data-anchor-shown]'); return `scrollY ${Math.round(scrollY)}/${document.documentElement.scrollHeight}, area bottom ${Math.round(a.bottom)}, btn ${e.classList.contains('hidden') ? 'hidden' : 'shown'} top ${Math.round(r.top)} style "${e.getAttribute('style')}", anchor ad ${ad ? ad.getAttribute('data-anchor-status') + ' h' + Math.round(ad.getBoundingClientRect().height) : 'none'}`; });
    console.log(`${!nearTool && atEnd.length === 1 && atEnd[0] === 40 ? 'PASS' : 'FAIL'} | ${id}: back-to-top hidden near the tool (${nearTool ? 'shown' : 'hidden'}), at the end ${atEnd.length} button(s) ${atEnd.join(',')}px | ${dbg}`);
    console.log(`${errs.length === 0 ? 'PASS' : 'FAIL'} | ${id}: no page errors (${errs.length})`);
    await ctx.close();
  }
  await b.close();
})();
