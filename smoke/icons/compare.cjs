// 1) Every icon the site uses: full Font Awesome 6.4.0 (cdnjs, what the live
//    site loads) vs the subset served by the preview. Pixel-for-pixel.
// 2) Netlify registered the contact form; preview response headers.
const { chromium } = require('playwright');
const fs = require('fs');
const PREVIEW = process.argv[2];
const FULL = 'https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css';
const out = []; let failures = 0;
const say = (ok, l) => { failures += ok ? 0 : 1; out.push((ok ? 'PASS | ' : 'FAIL | ') + l); };
(async () => {
  const css = fs.readFileSync('subset.css', 'utf8').replace(/url\("\/fonts\/fa\//g, `url("${PREVIEW}/fonts/fa/`);
  const icons = [...new Set([...css.matchAll(/\.(fa-[a-z0-9-]+)::?before/g)].map((m) => m[1]))];
  const BRANDS = new Set(['fa-github', 'fa-google', 'fa-facebook-f']);
  const cells = icons.map((i) => (BRANDS.has(i) ? `fa-brands ${i}` : `fa-solid ${i}`)).concat(['fa-regular fa-copy']);
  const body = cells.map((c, n) => `<span id="i${n}" style="display:inline-block;width:64px;height:64px;font-size:48px;line-height:64px;text-align:center"><i class="${c}"></i></span>`).join('');
  const browser = await chromium.launch();
  const shots = {};
  for (const [label, head] of [['full', `<link rel="stylesheet" href="${FULL}">`], ['subset', `<style>${css}</style>`]]) {
    const page = await browser.newPage({ viewport: { width: 1200, height: 900 } });
    await page.setContent(`<!doctype html><html><head>${head}</head><body style="margin:0;background:#fff;color:#000">${body}</body></html>`);
    await page.evaluate(() => document.fonts.ready);
    await page.waitForTimeout(1500);
    shots[label] = [];
    for (let n = 0; n < cells.length; n++) shots[label].push(await page.locator(`#i${n}`).screenshot());
    await page.close();
  }
  const differ = cells.filter((c, n) => !shots.full[n].equals(shots.subset[n]));
  const blank = cells.filter((c, n) => shots.full[n].equals(shots.full[cells.length]) && false);
  say(differ.length === 0, `icons compared: ${cells.length}, pixel-identical: ${cells.length - differ.length}${differ.length ? ' | different: ' + differ.join(', ') : ''}`);
  const r = await fetch(PREVIEW + '/contact/');
  const html = await r.text();
  say(/<form[^>]*name="contact"/.test(html) && !/data-netlify="true"/.test(html), `contact form registered by Netlify (data-netlify stripped from served HTML): ${!/data-netlify="true"/.test(html)}`);
  out.push(`INFO | preview x-robots-tag: ${r.headers.get('x-robots-tag') || '(none)'}`);
  await browser.close();
  console.log(out.join('\n'));
  console.log((failures ? '::error' : '::notice') + ' title=Icons and form::' + out.join('%0A'));
  process.exit(failures ? 1 : 0);
})().catch((e) => { console.log('::error title=Icon compare crashed::' + String(e.stack || e).replace(/\n/g, '%0A')); process.exit(1); });
