// Big PDFs on a phone (Pixel 7) and a laptop: node bigtest.cjs <base>
const { chromium, devices } = require('playwright');
const fs = require('fs'); const path = require('path');
const IN = path.join(__dirname, 'in');
const BASE = process.argv[2];
const CASES = [
  { tool: 'compress', file: 'big80.pdf', expect: 'ok' },
  { tool: 'compress-pdf-to-size', file: 'big80.pdf', expect: 'ok', size: '20' },
  { tool: 'split', file: 'big80.pdf', expect: 'ok' },
  { tool: 'split', file: 'big120.pdf', expect: 'ok' },
  { tool: 'compress', file: 'big120.pdf', expect: 'split-link' },
  { tool: 'merge', file: 'big60.pdf', expect: 'split-link' },
  { tool: 'compress', file: 'big40.pdf', expect: 'ok' },
];
(async () => {
  const b = await chromium.launch();
  const out = [];
  for (const dev of ['Pixel 7', 'Desktop Chrome']) {
    for (const c of CASES) {
      const ctx = await b.newContext({ ...devices[dev], locale: 'ar', acceptDownloads: true });
      await ctx.addInitScript(() => { try { localStorage.setItem('pdfmasry_cookie_consent_v2', JSON.stringify({ analytics: false, ads: false, clarity: false, ts: Date.now() })); } catch {} });
      await ctx.route(/googletagmanager|google-analytics|googlesyndication|clarity|facebook\.net|saashub|turbo0|railway\.app\/api\/hit/, (r) => r.abort());
      const p = await ctx.newPage();
      const errors = []; p.on('pageerror', (e) => errors.push(String(e).slice(0, 160))); p.on('crash', () => errors.push('PAGE CRASHED'));
      await p.goto(`${BASE}/tools/${c.tool}/`, { waitUntil: 'load' });
      await p.evaluate(() => { document.querySelectorAll('[data-netlify-deploy-id]').forEach((e) => e.remove()); });
      const t0 = Date.now(); let outcome = 'timeout', detail = '', heap = null, link = null, bucket = null;
      try {
        await p.setInputFiles('#file-input', path.join(IN, c.file));
        await p.waitForTimeout(800);
        const errBox = async () => (await p.locator('#tool-error').isVisible()) ? (await p.locator('#tool-error-message').innerText()).replace(/\s+/g, ' ') : null;
        let e = await errBox();
        if (!e) {
          if (c.tool === 'split') await p.fill('#split-ranges', '1-10').catch(() => {});
          if (c.size) {
            await p.check('input[name="compress-target"][value="custom"]', { force: true });
            await p.fill('#compress-target-custom', c.size);
            await p.selectOption('#compress-target-unit', 'MB');
          }
          await p.click('#start-process-btn');
          for (const end = Date.now() + 600000; Date.now() < end; ) {
            e = await errBox();
            if (e) break;
            if (await p.locator('#result-zone').isVisible()) { outcome = 'ok'; detail = (await p.locator('#result-zone').innerText()).replace(/\s+/g, ' ').slice(0, 140); break; }
            await p.waitForTimeout(1000);
          }
        }
        if (e) { outcome = 'error'; detail = e.slice(0, 220); link = await p.locator('#tool-error-message a').getAttribute('href').catch(() => null); }
        heap = await p.evaluate(() => performance.memory ? Math.round(performance.memory.usedJSHeapSize / 1048576) : null).catch(() => null);
        const ev = await p.evaluate(() => {
          // Preview/dev: window.__toolEvents. Production: the gtag call in dataLayer (['event', 'tool_error', {...}]).
          const dev = (window.__toolEvents ?? []).filter((x) => x.name === 'tool_error').map((x) => x.params.file_size_bucket);
          const live = (window.dataLayer ?? []).filter((x) => x && x[0] === 'event' && x[1] === 'tool_error').map((x) => x[2] && x[2].file_size_bucket);
          return [...dev, ...live].filter(Boolean);
        }).catch(() => []);
        bucket = ev[0] ?? null;
      } catch (err) { outcome = 'crash'; detail = String(err).split('\n')[0]; }
      const ok = c.expect === 'ok' ? outcome === 'ok' : outcome === 'error' && link === '/tools/split/';
      const r = { dev, tool: c.tool, file: c.file, mb: Math.round(fs.statSync(path.join(IN, c.file)).size / 1048576), outcome, seconds: Math.round((Date.now() - t0) / 1000), heapMB: heap, link, bucket, detail, errors, ok };
      console.log(JSON.stringify(r)); out.push(r);
      await ctx.close();
    }
  }
  await b.close();
  const lines = ['| الجهاز | الأداة | الملف | النتيجة | الوقت | ذاكرة JS | الرسالة / الناتج | فحص |', '|---|---|---|---|---|---|---|---|'];
  for (const r of out) lines.push(`| ${r.dev} | ${r.tool} | ${r.mb} MB | ${r.outcome}${r.bucket ? ' (' + r.bucket + ')' : ''} | ${r.seconds} ث | ${r.heapMB ?? '—'} MB | ${r.detail}${r.link ? ' [زرار → ' + r.link + ']' : ''}${r.errors.length ? ' ⚠ ' + r.errors.join(' ') : ''} | ${r.ok ? '✅' : '❌'} |`);
  fs.writeFileSync(path.join(__dirname, 'report.md'), lines.join('\n') + '\n');
  console.log(lines.join('\n'));
})();
