// Open the preview's PDF→Excel page; its /api/* requests are answered by the local API image.
const { chromium } = require('playwright');
const fs = require('fs');
const site = process.argv[2];
const cases = [
  ['scan-busy', '08-arabic-scanned-text.pdf', 'error', 'مشغولة دلوقتي', '/tools/pdf-to-word/', 'scanned_busy'],
  ['scan-too-long', '16-page-scan.pdf', 'error', 'أقل من 15 صفحة', '/tools/split/', 'scanned_too_long'],
  ['text-table', '01-english-table.pdf', 'success', null, null, null],
];
(async () => {
  const b = await chromium.launch();
  const out = []; let fail = 0;
  for (const [name, file, want, text, href, et] of cases) {
    const ctx = await b.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, serviceWorkers: 'block' });
    const page = await ctx.newPage();
    // Chromium doesn't hand the uploaded file's bytes to the interceptor, so send the same file from disk.
    await page.route(/\/api\/pdf-to-excel(\?|$)/, async (r) => {
      const fd = new FormData();
      fd.append('file', new Blob([fs.readFileSync(`files/${file}`)], { type: 'application/pdf' }), file);
      const res = await fetch('http://127.0.0.1:8000/api/pdf-to-excel', { method: 'POST', body: fd });
      await r.fulfill({ status: res.status, contentType: 'application/json', headers: { 'access-control-allow-origin': '*' }, body: await res.text() });
    });
    await page.goto(`${site}/tools/pdf-to-excel/`);
    await page.setInputFiles('input[type=file]', `files/${file}`);
    await page.locator('#start-process-btn').click({ timeout: 10000 });
    let got = 'none', msg = '', link = null;
    try {
      await Promise.race([
        page.locator('#tool-error:not(.hidden)').waitFor({ timeout: 90000 }).then(() => { got = 'error'; }),
        page.locator('#download-btn:visible, #success-zone:not(.hidden), #result-zone:not(.hidden)').first().waitFor({ timeout: 90000 }).then(() => { if (got === 'none') got = 'success'; }),
      ]);
    } catch {}
    if (got === 'error') {
      msg = (await page.locator('#tool-error-message').innerText()).trim();
      link = await page.locator('#tool-error a').first().getAttribute('href').catch(() => null);
    }
    const events = await page.evaluate(() => [...(window.__toolEvents || []), ...(window.dataLayer || [])].map((e) => JSON.stringify(e)).filter((s) => s.includes('tool_error')));
    const ok = got === want && (!text || msg.includes(text)) && (!href || link === href) && (!et || events.some((s) => s.includes(et)));
    if (!ok) fail = 1;
    await page.screenshot({ path: `out/${name}.png` });
    out.push({ ok: ok ? 'PASS' : 'FAIL', name, got, msg, link, events });
    await ctx.close();
  }
  fs.writeFileSync('out/ui.json', JSON.stringify(out, null, 1));
  console.log(JSON.stringify(out, null, 1));
  await b.close();
  process.exit(fail);
})();
