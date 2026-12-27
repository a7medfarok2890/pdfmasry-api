// pdfmasry.com home: the right picture per size, full width, landmarks under the icons, no layout shift, icon clicks recorded.
const { chromium } = require('playwright');
const SITE = 'https://pdfmasry.com';
const sizes = [[1920, 1080, 'desktop'], [1366, 768, 'desktop'], [1024, 768, 'tablet'], [768, 1024, 'tablet'], [390, 844, 'mobile'], [360, 800, 'mobile']];
(async () => {
  const b = await chromium.launch();
  for (const [w, h, want] of sizes) {
    const ctx = await b.newContext({ viewport: { width: w, height: h }, isMobile: w <= 640, hasTouch: w <= 768, deviceScaleFactor: w <= 768 ? 2 : 1, serviceWorkers: 'block' });
    const page = await ctx.newPage();
    const errs = []; page.on('pageerror', (e) => errs.push(e.message));
    const heroReqs = []; page.on('request', (r) => { if (r.url().includes('/images/hero/')) heroReqs.push(r.url().split('/').pop()); });
    await page.addInitScript(() => { window.__cls = 0; new PerformanceObserver((l) => { for (const e of l.getEntries()) if (!e.hadRecentInput) for (const s of e.sources || []) if (s.node && s.node.classList && s.node.classList.contains('home-hero__img')) window.__cls += e.value; }).observe({ type: 'layout-shift', buffered: true }); });
    await page.goto(`${SITE}/`, { waitUntil: 'networkidle' }).catch(() => {});
    await page.waitForTimeout(1500);
    const m = await page.evaluate(() => {
      const hero = document.querySelector('header.home-hero'); const img = hero.querySelector('.home-hero__img').getBoundingClientRect();
      const strip = hero.querySelector('.home-quick').getBoundingClientRect();
      const pills = Math.max(...[...hero.querySelectorAll('.trust-pill')].map((p) => p.getBoundingClientRect().bottom));
      const band = img.top + img.height * (innerWidth <= 640 ? 0.66 : 0.65);
      return { src: hero.querySelector('.home-hero__img').currentSrc.split('/').pop(), imgW: Math.round(img.width), vw: document.documentElement.clientWidth, imgBottom: Math.round(img.bottom), heroBottom: Math.round(hero.getBoundingClientRect().bottom), gap: Math.round(band - Math.max(strip.bottom, pills)), cls: window.__cls };
    });
    await page.screenshot({ path: `out/site51-${w}x${h}.png` });
    const okImg = m.src === `${want}-plain.webp` && heroReqs.every((u) => u.startsWith(want));
    console.log(`${okImg ? 'PASS' : 'FAIL'} | ${w}x${h}: picture ${m.src}, downloaded only [${[...new Set(heroReqs)].join(', ')}]`);
    console.log(`${m.imgW === m.vw && Math.abs(m.imgBottom - m.heroBottom) <= 1 ? 'PASS' : 'FAIL'} | ${w}x${h}: full width (${m.imgW}/${m.vw}) and pinned to the hero's bottom`);
    console.log(`${m.gap > 0 ? 'PASS' : 'FAIL'} | ${w}x${h}: landmarks below the icons and badges (gap ${m.gap}px)`);
    console.log(`${m.cls < 0.01 ? 'PASS' : 'FAIL'} | ${w}x${h}: the picture doesn't move while loading (shift ${m.cls.toFixed(3)})`);
    console.log(`${errs.length === 0 ? 'PASS' : 'FAIL'} | ${w}x${h}: no page errors (${errs.length})`);
    if (w === 390 || w === 1366) {
      // Click every icon with navigation stopped after the site's own listener: GA4 gets home_quick_tool_click with the tool.
      await page.evaluate(() => document.addEventListener('click', (e) => { if (e.target.closest('[data-quick-tool]')) e.preventDefault(); }));
      const ids = await page.$$eval('[data-quick-tool]', (as) => as.map((a) => a.dataset.quickTool));
      for (const id of ids) await page.locator(`[data-quick-tool="${id}"]`).click();
      const got = await page.evaluate(() => (window.dataLayer || []).map((e) => { try { return Array.from(e); } catch { return []; } }).filter((a) => a[0] === 'event' && a[1] === 'home_quick_tool_click').map((a) => a[2] && a[2].tool_name));
      const ok = ids.length === 8 && ids.every((id) => got.includes(id));
      console.log(`${ok ? 'PASS' : 'FAIL'} | ${w}x${h}: 8 icon clicks → GA4 home_quick_tool_click with the tool (${got.length} events)`);
    }
    await ctx.close();
  }
  await b.close();
})();
