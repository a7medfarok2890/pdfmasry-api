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
  // Each set is drawn on a page from the origin that serves its fonts: the
  // subset on the preview itself (fonts are same-origin there), the full
  // library from cdnjs (which allows cross-origin font loads).
  const doc = (head) => `<!doctype html><html><head><meta charset="utf-8">${head}</head><body style="margin:0;background:#fff;color:#000">${body}</body></html>`;
  for (const [label, origin, head] of [
    ['full', PREVIEW + '/404/', `<link rel="stylesheet" href="${FULL}">`],
    ['subset', PREVIEW + '/404/', `<style>${css.replace(new RegExp(PREVIEW.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'g'), '')}</style>`],
  ]) {
    const page = await browser.newPage({ viewport: { width: 1200, height: 900 } });
    await page.route('**/*', (r) => (/google|facebook|clarity|doubleclick/.test(r.request().url()) ? r.abort() : r.continue()));
    await page.goto(origin, { waitUntil: 'domcontentloaded' });
    await page.evaluate((html) => { document.open(); document.write(html); document.close(); }, doc(head));
    await page.waitForLoadState('networkidle');
    await page.evaluate(() => document.fonts.ready);
    await page.waitForTimeout(1500);
    const loaded = await page.evaluate(() => [...document.fonts].filter((f) => f.status === 'loaded').map((f) => f.family + ' ' + f.weight));
    out.push(`INFO | ${label}: fonts loaded ${JSON.stringify(loaded)}`);
    shots[label] = [];
    for (let n = 0; n < cells.length; n++) shots[label].push(await page.locator(`#i${n}`).screenshot());
    await page.close();
  }
  const blankCell = cells.length; // not drawn; kept for clarity
  const differ = cells.filter((c, n) => !shots.full[n].equals(shots.subset[n]));
  say(differ.length === 0, `icons compared: ${cells.length}, pixel-identical: ${cells.length - differ.length}${differ.length ? ' | different: ' + differ.join(', ') : ''}`);
  // Registration check without creating a real message: the honeypot is
  // filled, so Netlify treats it as spam. A registered form answers with a
  // redirect to /contact/thanks/; an unknown form gets 404/405.
  const form = new URLSearchParams({ 'form-name': 'contact', 'bot-field': 'automated check', name: 'check', email: 'check@example.com', topic: 'أخرى', message: 'automated registration check' });
  const post = await fetch(PREVIEW + '/contact/', { method: 'POST', body: form, redirect: 'manual', headers: { 'content-type': 'application/x-www-form-urlencoded' } });
  const r = await fetch(PREVIEW + '/contact/');
  say([200, 301, 302, 303].includes(post.status), `contact form accepted by Netlify Forms: HTTP ${post.status} ${post.headers.get('location') || ''}`);
  const live = await (await fetch('https://pdfmasry.com/blog/')).text();
  out.push(`INFO | live newsletter form still has data-netlify in served HTML: ${/data-netlify="true"/.test(live)} (so that attribute is not a registration signal)`);
  out.push(`INFO | preview x-robots-tag: ${r.headers.get('x-robots-tag') || '(none)'}`);
  await browser.close();
  console.log(out.join('\n'));
  console.log((failures ? '::error' : '::notice') + ' title=Icons and form::' + out.join('%0A'));
  process.exit(failures ? 1 : 0);
})().catch((e) => { console.log('::error title=Icon compare crashed::' + String(e.stack || e).replace(/\n/g, '%0A')); process.exit(1); });
