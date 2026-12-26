// Production PDF→Excel page with the real API; requests marked as tests (free engine), so a scan can't be read.
const { chromium } = require('playwright');
const SITE = 'https://pdfmasry.com';
const cases = [
  ['scan', 'files/08-arabic-scanned-text.pdf', 'error', 'مشغولة دلوقتي', '/tools/pdf-to-word/', 'scanned_busy'],
  ['scan16', 'files/16-page-scan.pdf', 'error', 'أقل من 15 صفحة', '/tools/split/', 'scanned_too_long'],
  ['text', 'files/01-english-table.pdf', 'success', null, null, null],
];
(async () => {
  const b = await chromium.launch();
  for (const [name, file, want, text, href, et] of cases) {
    const ctx = await b.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, serviceWorkers: 'block' });
    const page = await ctx.newPage();
    await page.route(/\/api\/pdf-to-excel(\?|$)/, (r) => r.continue({ headers: { ...r.request().headers(), 'x-pdfmasry-test': '1' } }));
    await page.goto(`${SITE}/tools/pdf-to-excel/`);
    await page.setInputFiles('input[type=file]', file);
    await page.locator('#start-process-btn').click({ timeout: 10000 });
    let got = 'none', msg = '', link = null;
    try {
      await Promise.race([
        page.locator('#tool-error:not(.hidden)').waitFor({ timeout: 90000 }).then(() => { got = 'error'; }),
        page.locator('#result-zone:not(.hidden)').waitFor({ timeout: 90000 }).then(() => { if (got === 'none') got = 'success'; }),
      ]);
    } catch {}
    if (got === 'error') {
      msg = (await page.locator('#tool-error-message').innerText()).trim().replace(/\s+/g, ' ');
      link = await page.locator('#tool-error a').first().getAttribute('href').catch(() => null);
    }
    const events = await page.evaluate(() => [...(window.__toolEvents || []), ...(window.dataLayer || [])].map((e) => { try { return JSON.stringify(e); } catch { return ''; } }).filter((s) => s.includes('tool_error')));
    const ok = got === want && (!text || msg.includes(text)) && (!href || link === href) && (!et || events.some((s) => s.includes(et)));
    await page.screenshot({ path: `out/site49-${name}.png` });
    console.log(`${ok ? 'PASS' : 'FAIL'} | production UI ${name}: ${got} | ${msg.slice(0, 70)} | link ${link} | event ${et ? events.some((s) => s.includes(et)) : '-'}`);
    await ctx.close();
  }
  await b.close();
})();
