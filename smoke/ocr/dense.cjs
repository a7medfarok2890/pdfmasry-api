const { chromium } = require('playwright'); const fs = require('fs');
(async () => {
  const lines = fs.readFileSync(__dirname + '/text.txt', 'utf8').trim().split('\n').slice(1).join(' ');
  const para = Array.from({ length: 7 }, () => lines).join(' ');
  const b = await chromium.launch(); const p = await b.newPage({ viewport: { width: 1000, height: 1414 }, deviceScaleFactor: 2.4 });
  await p.setContent(`<html dir="rtl"><body style="margin:0;background:#fff;font:22px/1.7 'Noto Naskh Arabic';padding:50px 60px;text-align:justify">${para}</body></html>`);
  await p.screenshot({ path: __dirname + '/in/dense.png' }); await b.close();
  console.log('words', para.split(/\s+/).length);
})();
