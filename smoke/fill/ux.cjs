// Behaviour checks for issues 4, 5, 6 and the export error path.
const { chromium, devices } = require('playwright');
const path = require('path'); const fs = require('fs');
const R = require('./fixtures/rects.json');
const base = process.argv[2]; const out = process.argv[3] || __dirname;
const results = []; const ok = (c, m) => results.push(`${c ? 'PASS' : 'FAIL'} | ${m}`);
(async () => {
  const b = await chromium.launch(process.env.PW_CHANNEL ? { channel: process.env.PW_CHANNEL } : {});
  for (const vp of ['desktop', 'mobile']) {
    // serviceWorkers: 'block': the export error check makes a font fail with page.route, which the
    // site's service worker would otherwise answer from its cache (routes don't see its requests).
    const ctx = await b.newContext(vp === 'mobile' ? { ...devices['iPhone 13'], acceptDownloads: true, serviceWorkers: 'block' } : { viewport: { width: 1280, height: 900 }, acceptDownloads: true, serviceWorkers: 'block' }); await ctx.addInitScript(() => { try { localStorage.setItem('pdfmasry_cookie_consent_v2', JSON.stringify({ analytics: false, ads: false, clarity: false, ts: Date.now() })); } catch {} });
    const p = await ctx.newPage();
    await p.route('**/*', (r) => (/google|facebook|clarity|doubleclick|saashub|turbo0/.test(r.request().url()) ? r.abort() : r.continue()));
    const tap = async (x, y) => (vp === 'mobile' ? p.touchscreen.tap(x, y) : p.mouse.click(x, y));
    const settle = async () => { await p.waitForTimeout(350); };
    const at = async ([xPt, yPt]) => { await p.locator('#pf-canvas').evaluate((c, y) => { const r = c.getBoundingClientRect(); const target = r.top + y * (r.width / 594.96); if (target < 120 || target > innerHeight - 80) scrollBy(0, target - innerHeight / 2); }, yPt); await p.waitForTimeout(700); const bb = await p.locator('#pf-canvas').boundingBox(); const s = bb.width / 594.96; return [bb.x + xPt * s, bb.y + yPt * s]; };
    const boxes = () => p.evaluate(() => document.querySelectorAll('.pf-box').length);
    const load = async (file) => {
      await p.goto(base + '/tools/fill-pdf/');
      await p.getByRole('button', { name: 'الضروري فقط' }).click({ timeout: 3000 }).catch(() => {});
      await p.setInputFiles('#pf-file-input', path.join(__dirname, 'fixtures', file));
      await p.waitForSelector('#pf-editor:not(.hidden)'); await p.waitForTimeout(1200);
    };
    const tag = (m) => `[${vp}] ${m}`;

    // 6: scroll + hint
    await load('09-form-no-fields.pdf');
    const view = await p.evaluate(() => { const r = document.querySelector('#pf-editor').getBoundingClientRect(); return { top: Math.round(r.top), vh: innerHeight }; });
    ok(view.top >= 0 && view.top < view.vh / 3, tag(`editor scrolled into view after upload (editor top at ${view.top}px of ${view.vh}px)`));
    const hint = await p.evaluate(() => { const h = document.querySelector('#pf-hint'); const cs = getComputedStyle(h); return { shown: !h.classList.contains('hidden'), text: h.textContent.trim(), bg: cs.backgroundColor, size: cs.fontSize }; });
    ok(hint.shown && /اضغط/.test(hint.text), tag(`hint shown before first edit: "${hint.text}" (${hint.bg}, ${hint.size})`));

    // 5: empty box removed by Escape and on blur
    let pt = await at([R.cells[0][0] + R.cells[0][2] * 0.6, R.cells[0][1] + R.cells[0][3] / 2]);
    await tap(...pt); await settle();
    ok((await boxes()) === 1, tag('tap creates one box'));
    await p.keyboard.press('Escape'); await settle();
    ok((await boxes()) === 0, tag('Escape removes the empty box'));
    await tap(...pt); await settle();
    pt = await at([R.cells[1][0] + R.cells[1][2] * 0.6, R.cells[1][1] + R.cells[1][3] / 2]);
    await tap(...pt); await settle();
    ok((await boxes()) === 1, tag('tapping elsewhere removes the previous empty box (1 box left, not 2)'));
    await p.locator('h1').first().click({ force: true }).catch(() => {}); await settle();
    ok((await boxes()) === 0, tag('clicking outside the page removes an empty box'));
    ok(await p.evaluate(() => !document.querySelector('#pf-hint').classList.contains('hidden')), tag('hint stays until something is actually added'));
    pt = await at([R.cells[1][0] + R.cells[1][2] * 0.6, R.cells[1][1] + R.cells[1][3] / 2]);
    await tap(...pt); await settle(); await p.keyboard.insertText('01012345678'); await settle();
    ok(await p.evaluate(() => document.querySelector('#pf-hint').classList.contains('hidden')), tag('hint hides after the first entry'));

    // 4: check/cross are tools; marks land in the tapped square
    await p.locator('[data-tool="check"]').click(); await settle();
    ok(await p.evaluate(() => document.querySelector('[data-tool="check"]').getAttribute('aria-pressed') === 'true'), tag('✓ button toggles into an active tool'));
    const tapInfo = [];
    for (const i of [0, 2]) { const c = R.checks[i]; pt = await at([c[0] + c[2] / 2 + 2, c[1] + c[3] / 2 - 2]); tapInfo.push(await p.evaluate(([x, y]) => { const e = document.elementFromPoint(x, y); return `${Math.round(x)},${Math.round(y)}→${e ? (e.id || String(e.className).slice(0, 20)) : 'none'} sy=${Math.round(scrollY)}`; }, pt)); await tap(...pt); await settle(); }
    const marks = await p.evaluate(() => { const ov = document.querySelector('#pf-overlay').getBoundingClientRect(); const k = ov.width / 594.96; return [...document.querySelectorAll('.pf-box .pf-mark')].map((m) => { const r = m.getBoundingClientRect(); return [(r.left + r.width / 2 - ov.left) / k, (r.top + r.height / 2 - ov.top) / k, r.width / k]; }); });
    const centres = [0, 2].map((i) => [R.checks[i][0] + R.checks[i][2] / 2, R.checks[i][1] + R.checks[i][3] / 2]);
    const err = marks.map((m, j) => Math.hypot(m[0] - centres[j][0], m[1] - centres[j][1]));
    ok(marks.length === 2 && err.every((e) => e < 1.5), tag(`two ✓ marks centred in the tapped squares [${tapInfo.join(' ; ')}] (off by ${err.map((e) => e.toFixed(2)).join(', ')} pt; size ${marks.map((m) => m[2].toFixed(1)).join(', ')} pt)`));
    ok(await p.evaluate(() => document.querySelector('[data-tool="check"]').getAttribute('aria-pressed') === 'true'), tag('✓ tool stays active for the next square'));
    await p.keyboard.press('Escape'); await settle();
    ok(await p.evaluate(() => document.querySelector('[data-tool="check"]').getAttribute('aria-pressed') === 'false'), tag('Escape leaves the ✓ tool'));

    // date tool
    await p.locator('[data-tool="date"]').click();
    const ln = R.lines[1]; pt = await at([ln[0] + ln[2] * 0.6, ln[1] + ln[3] / 2]); await tap(...pt); await settle();
    if (vp === 'mobile') await p.screenshot({ path: path.join(out, 'ux-mobile-after-date.png') });
    const dateText = await p.evaluate(() => [...document.querySelectorAll('.pf-box-text')].map((e) => e.textContent).find((t) => /٢٠|20/.test(t)) || '');
    ok(!!dateText, tag(`date tool writes today's date where tapped: "${dateText}"`));

    // download twice (export must not consume the document)
    let n = 0;
    for (let i = 0; i < 2; i++) { const dl = p.waitForEvent('download', { timeout: 15000 }).catch(() => null); await p.locator('#pf-download-btn').click(); if (await dl) n++; await settle(); }
    ok(n === 2, tag(`two downloads in a row both succeed (${n}/2)`));

    // error path: font cannot be loaded
    await p.route('**/fonts/cairo-fill.ttf', (r) => r.abort());
    await load('10-form-with-fields.pdf');
    await p.evaluate(() => { window.__toolEvents = []; });
    await p.locator('#pf-fields-list input[type=text]').nth(2).fill('القاهرة');
    const dl = p.waitForEvent('download', { timeout: 6000 }).catch(() => null);
    await p.locator('#pf-download-btn').click(); await dl;
    const e = await p.evaluate(() => ({ msg: document.querySelector('#pf-error-box').textContent.trim(), role: document.querySelector('#pf-error-box').getAttribute('role'), ev: (window.__toolEvents || []).map((x) => x.name + ':' + (x.params.error_type || '')).concat((window.dataLayer || []).filter((a) => a && a[0] === 'event' && /^tool_/.test(a[1])).map((a) => a[1] + ':' + ((a[2] && a[2].error_type) || '') + ' (gtag)')) }));
    ok(/الخط/.test(e.msg) && e.ev.some((x) => x.startsWith('tool_error:export_font')) && e.role === 'alert', tag(`font failure → "${e.msg.slice(0, 60)}…", event ${e.ev.join(',')}`));
    await p.unroute('**/fonts/cairo-fill.ttf');

    // 6: field labels + highlight
    await load('10-form-with-fields.pdf');
    const labels = await p.evaluate(() => [...document.querySelectorAll('#pf-fields-list label')].map((l) => l.innerText.replace(/\s+/g, ' ').trim()));
    ok(labels[3]?.startsWith('البريد الإلكتروني') && labels[0]?.startsWith('حقل 1'), tag(`field labels: ${labels.join(' | ')}`));
    await p.locator('#pf-fields-list input[type=text]').nth(2).focus(); await settle();
    const hl = await p.evaluate(() => { const el = document.querySelector('.pf-field-focus'); if (!el) return null; const ov = document.querySelector('#pf-overlay').getBoundingClientRect(); const k = ov.width / 594.96; const r = el.getBoundingClientRect(); return [(r.left - ov.left) / k, (r.top - ov.top) / k, r.width / k, r.height / k].map((v) => +v.toFixed(1)); });
    ok(!!hl && Math.abs(hl[1] - (R.cells[2][1] + 2)) < 2, tag(`focusing field 3 highlights it on the page at ${JSON.stringify(hl)} (cell ${JSON.stringify(R.cells[2])})`));
    await p.screenshot({ path: path.join(out, `ux-${vp}-fields.png`) });
    await ctx.close();
  }
  await b.close();
  console.log(results.join('\n'));
})();
