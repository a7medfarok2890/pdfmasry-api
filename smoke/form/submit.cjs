// Submits the contact form once, the way a visitor does, and reports where
// Netlify sends the browser. One clearly marked test message, no honeypot.
const { chromium } = require('playwright');
(async () => {
  const BASE = process.argv[2].replace(/\/$/, '');
  const out = []; let failures = 0;
  const say = (ok, msg) => { if (!ok) failures++; out.push(`${ok ? 'PASS' : 'FAIL'} | ${msg}`); };
  const html = await (await fetch(BASE + '/contact/')).text();
  const formTag = (html.match(/<form[^>]*name="contact"[^>]*>/) || [''])[0];
  out.push(`INFO | served form tag: ${formTag.replace(/\s+/g, ' ').slice(0, 300)}`);
  out.push(`INFO | data-netlify left in served HTML: ${/data-netlify/.test(formTag)}`);
  const browser = await chromium.launch();
  const page = await browser.newPage();
  await page.route('**/*', (r) => (/google|facebook|clarity|doubleclick/.test(r.request().url()) ? r.abort() : r.continue()));
  await page.goto(BASE + '/contact/', { waitUntil: 'domcontentloaded' });
  const stamp = new Date().toISOString();
  await page.fill('input[name="name"]', 'اختبار تلقائي');
  await page.fill('input[name="email"]', 'form-check@example.com');
  const topic = page.locator('select[name="topic"]');
  if (await topic.count()) await topic.selectOption({ index: 1 }).catch(() => {});
  await page.fill('textarea[name="message"]', `رسالة اختبار لنموذج التواصل بعد تفعيل Form detection. ${stamp}`);
  const [resp] = await Promise.all([
    page.waitForResponse((r) => r.request().method() === 'POST', { timeout: 30000 }),
    page.click('form[name="contact"] button[type="submit"]'),
  ]);
  await page.waitForLoadState('domcontentloaded');
  const finalUrl = page.url();
  const h1 = (await page.locator('h1').first().textContent().catch(() => '')) || '';
  out.push(`INFO | POST ${resp.url().replace(BASE, '')} -> HTTP ${resp.status()} ${resp.headers()['location'] || ''}`);
  say(/\/contact\/thanks\/$/.test(finalUrl), `browser landed on ${finalUrl.replace(BASE, '')} (h1: ${h1.trim()})`);
  out.push(`INFO | test message timestamp: ${stamp}`);
  await browser.close();
  console.log(out.join('\n'));
  console.log((failures ? '::error' : '::notice') + ' title=Contact form::' + out.join('%0A'));
  process.exit(failures ? 1 : 0);
})().catch((e) => { console.log('::error title=Contact form crashed::' + String(e.stack || e).replace(/\n/g, '%0A')); process.exit(1); });
