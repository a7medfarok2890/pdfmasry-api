import { chromium } from 'playwright';
const [,, base, tag] = process.argv;
const F = process.env.MG_FILES || 'mg/files/';
const SHOTS = process.env.MG_SHOTS || 'out/mg/';
import fs from 'node:fs'; fs.mkdirSync(SHOTS, { recursive: true });
const cases = [
  { id: 'M1', files: ['doc1.pdf', 'doc2.pdf'] },
  { id: 'M2', files: ['doc1.pdf', 'photo.jpg', 'screenshot.png', 'doc2.pdf'] },
  { id: 'M3', files: ['doc1.pdf', 'report.docx', 'sheet.xlsx'] },
  { id: 'M4', files: ['doc1.pdf', 'protected.pdf'] },
  { id: 'M5', files: ['owner-only.pdf', 'doc2.pdf'] },
  { id: 'M6', files: ['doc1.pdf', 'slides.pptx'] },
];
const b = await chromium.launch();
for (const c of cases) {
  const page = await b.newPage({ viewport: { width: 390, height: 844 }, bypassCSP: true, acceptDownloads: true });
  await page.goto(`${base}/tools/merge/`);
  await page.setInputFiles('#file-input', c.files.map((f) => F + f));
  await page.waitForTimeout(1500);
  const row = { case: c.id, files: c.files.join(' + ') };
  const err = await page.evaluate(() => { const e = document.getElementById('tool-error'); return e && !e.classList.contains('hidden') ? { msg: document.getElementById('tool-error-message')?.innerText, link: [...e.querySelectorAll('a')].map((a) => `${a.textContent.trim()} → ${a.getAttribute('href')}`) } : null; });
  row.note = await page.evaluate(() => { const n = document.getElementById('long-file-note'); return n && !n.classList.contains('hidden') ? n.textContent : ''; });
  if (err) { row.atChoice = err; }
  else {
    await page.click('#start-process-btn');
    await page.waitForSelector('#result-zone:not(.hidden), #tool-error:not(.hidden)', { timeout: 180000 });
    Object.assign(row, await page.evaluate(() => {
      const e = document.getElementById('tool-error');
      const failed = e && !e.classList.contains('hidden');
      return failed ? { error: document.getElementById('tool-error-message')?.innerText, link: [...e.querySelectorAll('a')].map((a) => `${a.textContent.trim()} → ${a.getAttribute('href')}`) } : { merged: window.__merge || 'ok' };
    }));
    if (row.merged) {
      const [dl] = await Promise.all([page.waitForEvent('download'), page.click('#download-btn')]);
      await dl.saveAs(`${SHOTS}${tag}-${c.id}.pdf`);
    }
  }
  row.events = await page.evaluate(() => (window.__toolEvents || []).map((e) => `${e.name}${e.params.error_type ? ':' + e.params.error_type : ''}${e.params.engine ? ':' + e.params.engine : ''}`));
  await page.screenshot({ path: `${SHOTS}${tag}-${c.id}.png` });
  console.log('INFO | ' + JSON.stringify(row));
  await page.close();
}
await b.close();
