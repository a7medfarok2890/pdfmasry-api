// Loads the official Umm al-Qura site in a browser and records the API calls it makes.
const { chromium } = require('playwright');
const fs = require('fs');
(async () => {
  const b = await chromium.launch(); const p = await b.newPage({ viewport: { width: 1280, height: 1000 }, locale: 'ar-SA' });
  const calls = [];
  p.on('request', (r) => { if (['xhr', 'fetch'].includes(r.resourceType())) calls.push(`${r.method()} ${r.url()} ${r.postData() || ''}`); });
  p.on('response', async (r) => { if (['xhr', 'fetch'].includes(r.request().resourceType())) { try { const t = await r.text(); calls.push(`  <- ${r.status()} ${t.slice(0, 600).replace(/\s+/g, ' ')}`); } catch {} } });
  await p.goto('https://ummulqura.org.sa/', { waitUntil: 'networkidle', timeout: 60000 });
  await p.waitForTimeout(3000);
  fs.writeFileSync('out/home.html', await p.content());
  await p.screenshot({ path: 'out/home.png', fullPage: true });
  const links = await p.evaluate(() => [...document.querySelectorAll('a[href], [routerlink]')].map((a) => (a.getAttribute('href') || a.getAttribute('routerlink')) + ' | ' + a.textContent.trim().replace(/\s+/g, ' ').slice(0, 40)));
  console.log('== rendered links\n' + [...new Set(links)].join('\n'));
  console.log('== text\n' + (await p.evaluate(() => document.body.innerText)).slice(0, 2500));
  console.log('== api calls\n' + calls.join('\n'));
  await b.close();
})().catch((e) => { console.log('ERR', e.message); process.exit(1); });
