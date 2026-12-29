// PDF to Word through the page itself, like a visitor on a phone: production (before) vs a preview (after).
// Real files, one run each; a throttled upload; a Word file; a PDF with stray bytes before its header.
// Consent refused (no GA4); automated browsers send nothing to the private counter.
const { chromium } = require('playwright');
const fs = require('fs');
const [, , base, label, dir, shots] = process.argv;
const CASES = [
  ['English, 1 page', 'en-1p.pdf'],
  ['Arabic report, 4 pages', 'ar-4p.pdf'],
  ['Arabic, tables, 2 pages', 'ar-tables.pdf'],
  ['Scan, 1 page, 6.3 MB', 'scan-6mb.pdf'],
  ['Scan, 16 pages', 'scan-16p.pdf'],
  ['Text, 32 pages', 'text-32p.pdf'],
  ['Scan 6.3 MB on a slow line (600 kbit/s up)', 'scan-6mb-slow.pdf', { slow: true }],
  ['Word file (.docx)', 'report.docx'],
  ['PDF with 3 stray bytes before %PDF', 'junk-header.pdf'],
  ['Arabic report, 64 pages on a phone line (1.5 Mbit/s up)', 'text-64p.pdf', { slow: 'phone' }],
  ['Arabic report, 260 pages: note before the wait (not converted)', 'text-260p.pdf', { noteOnly: true }],
];
(async () => {
  const b = await chromium.launch();
  for (const [name, file, opt = {}] of CASES) {
    const ctx = await b.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, serviceWorkers: 'block' });
    await ctx.addInitScript(() => { try { localStorage.setItem('pdfmasry_cookie_consent_v2', JSON.stringify({ analytics: false, ads: false, clarity: false, ts: Date.now() })); } catch {} });
    const page = await ctx.newPage();
    let requests = 0;
    page.on('request', (r) => { if (r.url().includes('/api/pdf-to-word')) requests++; });
    await page.goto(base + '/tools/pdf-to-word/', { waitUntil: 'load' });
    await page.waitForTimeout(500);
    if (opt.slow) {
      const cdp = await ctx.newCDPSession(page);
      await cdp.send('Network.enable');
      const up = opt.slow === 'phone' ? 187500 : 75000;
      await cdp.send('Network.emulateNetworkConditions', { offline: false, latency: 150, downloadThroughput: 250000, uploadThroughput: up });
    }
    const t0 = Date.now();
    await page.setInputFiles('input[type=file]', `${dir}/${file}`);
    await page.waitForTimeout(700);
    await page.waitForTimeout(800);
    const note = (await page.locator('#long-file-note').isVisible().catch(() => false)) ? (await page.locator('#long-file-note').innerText()).replace(/\s+/g, ' ').trim() : '';
    if (opt.noteOnly) {
      await page.screenshot({ path: `${shots}/${label}-long-note.png` });
      console.log(`${label} | ${name} | note: ${note || '(none)'}`);
      await ctx.close();
      continue;
    }
    const early = await page.locator('#tool-error').isVisible().catch(() => false);
    if (!early) await page.click('#start-process-btn').catch(() => {});
    let outcome = 'none', labels = [];
    for (let i = 0; i < 360; i++) {
      if (await page.locator('#result-zone').isVisible().catch(() => false)) { outcome = 'SUCCESS'; break; }
      if (await page.locator('#tool-error').isVisible().catch(() => false)) { outcome = 'ERROR'; break; }
      if (i % 20 === 10) labels.push((await page.locator('#upload-progress-label').innerText().catch(() => '')).trim());
      if (i === 50 && opt.slow) await page.screenshot({ path: `${shots}/${label}-slow-progress.png` });
      await page.waitForTimeout(500);
    }
    const sec = ((Date.now() - t0) / 1000).toFixed(1);
    const msg = outcome === 'ERROR' ? (await page.locator('#tool-error-message').innerText().catch(() => '')).replace(/\s+/g, ' ').trim().slice(0, 120) : '';
    const link = outcome === 'ERROR' ? await page.locator('#tool-error a').first().getAttribute('href').catch(() => null) : null;
    if (outcome === 'ERROR') await page.screenshot({ path: `${shots}/${label}-${file}.png` });
    console.log(`${label} | ${name} | ${outcome} | ${sec}s | uploads=${requests}${msg ? ' | ' + msg : ''}${link ? ' | link=' + link : ''}`);
    const dts = await page.evaluate(() => (window.__toolEvents || []).filter((e) => e.params && e.params.server_detail).map((e) => e.name + ' ' + e.params.server_detail)).catch(() => []);
    if (dts.length) console.log(`${label} |   counter detail: ${dts.join(' ; ')}`);
    console.log(`${label} |   progress seen: ${[...new Set(labels.filter(Boolean))].slice(0, 4).join(' / ')}`);
    await ctx.close();
  }
  await b.close();
})();
