// OCR on a phone (Pixel 7, Chrome on Android): node ocrtest.cjs <base> [<base> …]
const { chromium, devices } = require('playwright');
const fs = require('fs');
const path = require('path');
const IN = path.join(__dirname, 'in');
const REF = fs.readFileSync(path.join(__dirname, 'text.txt'), 'utf8');
const norm = (s) => s.replace(/[\u064B-\u0652\u0640]/g, '').replace(/[أإآ]/g, 'ا').replace(/ى/g, 'ي').replace(/ة/g, 'ه').replace(/[^\u0621-\u064A\s]/g, ' ');
const words = (s) => norm(s).split(/\s+/).filter((w) => w.length > 1);
function recall(text) {
  const got = new Set(words(text));
  const ref = words(REF);
  return Math.round((100 * ref.filter((w) => got.has(w)).length) / ref.length);
}
const CASES = [
  { id: 'photo-rotated.jpg', file: 'photo-rotated.jpg', expect: 'text' },
  { id: 'photo.heic', file: 'photo.heic', expect: 'text' },
  { id: 'small.png', file: 'small.png', expect: 'text' },
  { id: 'form.pdf', file: 'form.pdf', expect: 'error' },
  { id: 'huge.png (30 MB)', file: 'huge.png', expect: 'error' },
  { id: 'slow network (1.5 Mbps, first visit)', file: 'photo-rotated.jpg', expect: 'text', net: { offline: false, latency: 150, downloadThroughput: (1.5 * 1024 * 1024) / 8, uploadThroughput: (750 * 1024) / 8 } },
  { id: 'connection drops while loading', file: 'small.png', expect: 'error', dropAfterStart: true },
  { id: 'dense page (357 words)', file: 'dense.png', expect: 'text' },
  { id: 'no text: tiled floor (HEIC)', file: 'iphone.heic', expect: 'notext' },
  { id: 'no text: food on a table', file: 'phone-large.jpg', expect: 'notext' },
  { id: 'no text: sky', file: 'portrait-rotated.jpg', expect: 'notext' },
];
(async () => {
  const b = await chromium.launch();
  const out = [];
  for (const base of process.argv.slice(2)) {
    for (const c of CASES) {
      const ctx = await b.newContext({ ...devices['Pixel 7'], locale: 'ar' });
      await ctx.addInitScript(() => { try { localStorage.setItem('pdfmasry_cookie_consent_v2', JSON.stringify({ analytics: false, ads: false, clarity: false, ts: Date.now() })); } catch {} });
      await ctx.route(/googletagmanager|google-analytics|googlesyndication|clarity|facebook\.net|saashub|turbo0|railway\.app\/api\/hit/, (r) => r.abort());
      const p = await ctx.newPage();
      const cdp = await ctx.newCDPSession(p);
      if (c.net) { await cdp.send('Network.enable'); await cdp.send('Network.emulateNetworkConditions', c.net); }
      const hosts = new Set();
      p.on('request', (r) => { try { const u = new URL(r.url()); if (/ocr|tesseract|tessdata|traineddata/.test(u.href)) hosts.add(u.host); } catch {} });
      await p.goto(`${base}/tools/ocr/?ga_debug=1`, { waitUntil: 'load', timeout: 120000 });
      await p.evaluate(() => document.querySelectorAll('[data-netlify-deploy-id]').forEach((e) => e.remove()));
      const t0 = Date.now();
      let outcome = '', text = '', err = '', events = [];
      try {
        await p.setInputFiles('#file-input', path.join(IN, c.file));
        await p.waitForTimeout(400);
        const errNow = await p.locator('#tool-error').isVisible().catch(() => false);
        if (!errNow) {
          if (c.dropAfterStart) { await cdp.send('Network.enable'); }
          await p.click('#start-process-btn', { timeout: 10000 });
          if (c.dropAfterStart) { await p.waitForTimeout(150); await cdp.send('Network.emulateNetworkConditions', { offline: true, latency: 0, downloadThroughput: 0, uploadThroughput: 0 }); }
        }
        for (const end = Date.now() + 240000; Date.now() < end; ) {
          const st = await p.evaluate(() => ({
            text: document.getElementById('ocr-output')?.value ?? null,
            err: !document.getElementById('tool-error')?.classList.contains('hidden') ? document.getElementById('tool-error-message')?.innerText : null,
          }));
          if (st.text !== null) { outcome = 'text'; text = st.text; break; }
          if (st.err) { outcome = 'error'; err = st.err; break; }
          await p.waitForTimeout(500);
        }
        if (!outcome) outcome = 'timeout';
        events = await p.evaluate(() => [
          // Preview/dev: window.__toolEvents. Production: the gtag calls in dataLayer (['event', name, params]).
          ...(window.__toolEvents ?? []).map((e) => `${e.name}${e.params.error_type ? ':' + e.params.error_type : ''}`),
          ...(window.dataLayer ?? []).filter((x) => x && x[0] === 'event' && /^tool_/.test(x[1])).map((x) => `${x[1]}${x[2] && x[2].error_type ? ':' + x[2].error_type : ''}`),
        ]);
      } catch (e) { outcome = 'crash'; err = String(e).split('\n')[0]; }
      const r = { base, id: c.id, expect: c.expect, outcome, seconds: Math.round((Date.now() - t0) / 100) / 10, recall: text ? recall(text) : null, err: err.replace(/\s+/g, ' ').slice(0, 220), hosts: [...hosts], events };
      r.ok = c.expect === 'text' ? outcome === 'text' && r.recall >= 60
        : c.expect === 'notext' ? outcome === 'error' && err.includes('ما لقيناش نص واضح') && r.seconds < 30
        : outcome === 'error' && err.length > 20;
      console.log(JSON.stringify(r));
      out.push(r);
      await ctx.close();
    }
  }
  await b.close();
  fs.writeFileSync(path.join(__dirname, 'report.json'), JSON.stringify(out, null, 1));
  const lines = ['| الموقع | الحالة | النتيجة | الوقت | النص المقروء | الرسالة | من فين اتحمّل | فحص |', '|---|---|---|---|---|---|---|---|'];
  for (const r of out) lines.push(`| ${r.base.includes('preview') ? 'الـ preview (الجديد)' : 'production (الحالي)'} | ${r.id} | ${r.outcome} | ${r.seconds} ث | ${r.recall === null ? '—' : r.recall + '%'} | ${r.err || '—'} | ${r.hosts.join(' ') || '—'} | ${r.ok ? '✅' : '❌'} |`);
  fs.writeFileSync(path.join(__dirname, 'report.md'), lines.join('\n') + '\n');
  console.log(lines.join('\n'));
})();
