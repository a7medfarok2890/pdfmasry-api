// Renders the Arabic form text (text.txt) as a page, the way a phone would photograph it.
const { chromium } = require('playwright');
const fs = require('fs');
(async () => {
  const lines = fs.readFileSync(__dirname + '/text.txt', 'utf8').trim().split('\n');
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: 1000, height: 1300 }, deviceScaleFactor: 3 });
  await p.setContent(`<!doctype html><html dir="rtl"><body style="margin:0;background:#f4f1ea;font-family:'Noto Naskh Arabic','Noto Sans Arabic',serif;color:#1f2933">
    <div style="padding:90px 80px;font-size:34px;line-height:2.1">${lines.map((l, i) => i === 0 ? `<h1 style="font-size:46px;text-align:center;margin:0 0 40px">${l}</h1>` : `<p style="margin:0 0 18px">${l}</p>`).join('')}</div></body></html>`);
  await p.screenshot({ path: __dirname + '/in/page.png' });
  await b.close();
})();
