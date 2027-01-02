import { chromium, devices } from 'playwright';
const [,, base, tag] = process.argv;
const F = process.env.LG_FILES;
const b = await chromium.launch();
const profiles = {
  computer: { viewport: { width: 1366, height: 800 } },
  android: devices['Pixel 7'],
  iphone: devices['iPhone 13'],
  ipad: { viewport: { width: 820, height: 1180 }, hasTouch: true, userAgent: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.2 Safari/605.1.15' },
};
for (const [who, prof] of Object.entries(profiles)) {
  for (const tool of ['compress', 'compress-pdf-to-size']) {
    const ctx = await b.newContext({ ...prof, bypassCSP: true });
    if (who === 'ipad') await ctx.addInitScript(() => { Object.defineProperty(navigator, 'platform', { get: () => 'MacIntel' }); Object.defineProperty(navigator, 'maxTouchPoints', { get: () => 5 }); });
    const page = await ctx.newPage();
    await page.goto(`${base}/tools/${tool}/`);
    const line = await page.evaluate(() => document.getElementById('upload-limit')?.textContent);
    const res = [];
    for (const f of ['scan-120mb.pdf', 'scan-180mb.pdf']) {
      await page.goto(`${base}/tools/${tool}/`);
      await page.setInputFiles('#file-input', F + f);
      await page.waitForTimeout(1200);
      const r = await page.evaluate(() => {
        const e = document.getElementById('tool-error');
        if (e && !e.classList.contains('hidden')) { const a = e.querySelector('a'); return a ? `«${a.textContent}» → ${a.getAttribute('href')}` : 'رسالة: أكبر من المتصفح (من غير زرار)'; }
        return document.querySelector('#preview-before-zone:not(.hidden)') ? 'اتقبل' : '?';
      });
      res.push(`${f.replace('scan-', '').replace('.pdf', '')}: ${r}`);
    }
    console.log(`${tag} | ${who} | ${tool} | «${line}» | ${res.join(' | ')}`);
    await ctx.close();
  }
}
// computer, after: the 123 MB file really compresses
if (tag === 'after') {
  const ctx = await b.newContext({ viewport: { width: 1366, height: 800 }, bypassCSP: true });
  const page = await ctx.newPage();
  await page.goto(`${base}/tools/compress/`);
  await page.setInputFiles('#file-input', F + 'scan-120mb.pdf');
  const t0 = Date.now();
  await page.click('#start-process-btn');
  await page.waitForSelector('#result-zone:not(.hidden), #tool-error:not(.hidden)', { timeout: 300000 });
  console.log(`${tag} | computer | compress 123 MB run | ${((Date.now() - t0) / 1000).toFixed(1)} s | ${await page.evaluate(() => document.getElementById('result-zone')?.innerText.replace(/\s+/g, ' ').slice(0, 110))}`);
  await ctx.close();
}
await b.close();
