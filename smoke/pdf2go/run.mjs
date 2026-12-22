// Run the same files through PDF2Go (default settings + strong compression) and save outputs.
import { chromium } from 'playwright';
import { writeFileSync, mkdirSync, statSync } from 'node:fs';
mkdirSync('out/run', { recursive: true });
const b = await chromium.launch();
const results = [];
async function job(path, file, label, prep) {
  const ctx = await b.newContext({ viewport: { width: 1280, height: 1000 }, acceptDownloads: true });
  const page = await ctx.newPage();
  const t0 = Date.now();
  try {
    await page.goto(`https://www.pdf2go.com${path}`, { waitUntil: 'domcontentloaded', timeout: 60000 });
    await page.waitForTimeout(4000);
    for (const t of ['Accept all', 'Accept', 'Agree', 'I agree']) {
      const c = page.getByRole('button', { name: t, exact: true });
      if (await c.count()) { await c.first().click().catch(() => {}); break; }
    }
    await page.locator('input[type=file]').first().setInputFiles(`files/${file}`);
    await page.getByRole('button', { name: 'Start' }).first().waitFor({ timeout: 60000 });
    await page.waitForTimeout(3000);
    if (prep) await prep(page);
    const tStart = Date.now();
    await page.getByRole('button', { name: 'Start' }).first().click();
    const dl = page.locator('a, button').filter({ hasText: /^\s*Download\s*$/i }).first();
    await dl.waitFor({ timeout: 240000 });
    const tDone = Date.now();
    await page.screenshot({ path: `out/run/${label}.png` });
    const [d] = await Promise.all([page.waitForEvent('download', { timeout: 60000 }), dl.click()]);
    const out = `out/run/${label}-${d.suggestedFilename()}`;
    await d.saveAs(out);
    results.push({ label, file, in: statSync(`files/${file}`).size, out: statSync(out).size, outFile: out, processSec: (tDone - tStart) / 1000, totalSec: (Date.now() - t0) / 1000 });
  } catch (e) {
    await page.screenshot({ path: `out/run/${label}-error.png`, fullPage: true }).catch(() => {});
    results.push({ label, file, error: e.message.slice(0, 300) });
  }
  writeFileSync('out/run/results.json', JSON.stringify(results, null, 1));
  await ctx.close();
}
const strong = async (p) => { await p.getByText('Strong Compression', { exact: false }).first().click(); await p.waitForTimeout(1000); };
for (const f of ['scan5.pdf', 'slides6.pdf', 'text10.pdf']) {
  await job('/compress-pdf', f, `compress-basic-${f.replace('.pdf', '')}`);
  await job('/compress-pdf', f, `compress-strong-${f.replace('.pdf', '')}`, strong);
}
await job('/pdf-to-word', 'report-arial.pdf', 'word-report');
await job('/pdf-to-word', 'tashkeel.pdf', 'word-tashkeel');
await b.close();
