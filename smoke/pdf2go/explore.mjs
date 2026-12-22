// Look at PDF2Go's tool pages (structure only) before scripting the comparison.
import { chromium } from 'playwright';
import { writeFileSync, mkdirSync } from 'node:fs';
mkdirSync('out', { recursive: true });
const b = await chromium.launch();
const ctx = await b.newContext({ locale: 'ar', viewport: { width: 1280, height: 1000 } });
const page = await ctx.newPage();
const lines = [];
for (const path of ['/compress-pdf', '/pdf-to-word']) {
  try {
    await page.goto(`https://www.pdf2go.com${path}`, { waitUntil: 'domcontentloaded', timeout: 60000 });
    await page.waitForTimeout(5000);
    const info = await page.evaluate(() => ({
      title: document.title,
      inputs: [...document.querySelectorAll('input[type=file]')].map((i) => ({ name: i.name, id: i.id, accept: i.accept, multiple: i.multiple })),
      buttons: [...document.querySelectorAll('button, a.btn, [role=button]')].map((x) => x.innerText.trim()).filter(Boolean).slice(0, 40),
      selects: [...document.querySelectorAll('select')].map((s) => ({ name: s.name, opts: [...s.options].map((o) => o.value + ':' + o.text).slice(0, 10) })),
      radios: [...document.querySelectorAll('input[type=radio]')].map((r) => r.name + '=' + r.value).slice(0, 20),
    }));
    lines.push(`== ${path}\n${JSON.stringify(info, null, 1)}`);
    await page.screenshot({ path: `out/explore${path.replace(/\//g, '-')}.png`, fullPage: true });
    // try uploading and see what happens
    const input = page.locator('input[type=file]').first();
    await input.setInputFiles('files/scan5.pdf');
    await page.waitForTimeout(15000);
    await page.screenshot({ path: `out/explore${path.replace(/\//g, '-')}-after.png`, fullPage: true });
    const after = await page.evaluate(() => ({ url: location.href, buttons: [...document.querySelectorAll('button, a.btn, [role=button], a[href*=download]')].map((x) => (x.innerText.trim() || x.getAttribute('href') || '').slice(0, 80)).filter(Boolean).slice(0, 40) }));
    lines.push(`-- after upload ${JSON.stringify(after, null, 1)}`);
  } catch (e) { lines.push(`== ${path} ERROR ${e.message}`); }
}
writeFileSync('out/explore.txt', lines.join('\n'));
await b.close();
