// Simulates a visitor whose network can't reach the API host (the site itself loads):
// the browser blocks the Railway host, and the tool must say the network can't reach
// the server and report tool_error server_unreachable.
import { chromium, devices } from 'playwright';
import { PDFDocument } from 'pdf-lib';
import { writeFileSync } from 'node:fs';
const base = process.argv[2].replace(/\/$/, '');
const doc = await PDFDocument.create(); doc.addPage([300, 300]);
writeFileSync('/tmp/one.pdf', await doc.save());
const b = await chromium.launch(process.env.PW_CHANNEL ? { channel: process.env.PW_CHANNEL } : {});
let failed = false;
const report = (ok, msg) => { if (!ok) failed = true; console.log(`${ok ? 'PASS' : 'FAIL'} ${msg}`); };
const ctx = await b.newContext({ ...devices['iPhone 13'] });
await ctx.addInitScript(() => { try { localStorage.setItem('pdfmasry_cookie_consent_v2', JSON.stringify({ analytics: false, ads: false, clarity: false, ts: Date.now() })); } catch {} });
const p = await ctx.newPage();
await p.route('**/*', (r) => {
  const u = r.request().url();
  if (/up\.railway\.app/.test(u)) return r.abort('connectionrefused'); // the visitor's network can't reach the API
  if (/googletagmanager|google-analytics|doubleclick|googlesyndication|facebook|clarity/.test(u)) return r.abort();
  return r.continue();
});
const health = await p.request.get(`${base}/api-health`);
report(health.status() === 200, `/api-health through the site answers ${health.status()} ${(await health.text()).slice(0, 60)}`);
await p.goto(`${base}/tools/pdf-to-word/?ga_debug=1`);
await p.setInputFiles('#file-input', '/tmp/one.pdf');
await p.waitForTimeout(500);
await p.click('#start-process-btn');
await p.waitForSelector('#tool-error:not(.hidden)', { timeout: 30000 }).catch(() => {});
const msg = (await p.locator('#tool-error-message').textContent().catch(() => '')) || '';
const ev = await p.evaluate(() => (window.__toolEvents || []).filter((e) => e.name === 'tool_error').map((e) => e.params.error_type));
report(/شبكتك لا تستطيع الوصول/.test(msg), `message: "${msg.slice(0, 90)}…"`);
report(ev.includes('server_unreachable'), `GA4 tool_error error_type: ${ev.join(',')}`);
await b.close();
process.exit(failed ? 1 : 0);
