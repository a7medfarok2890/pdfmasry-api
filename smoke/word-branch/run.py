"""Same files to the API on main (before, :8001) and on the branch (after, :8002), one at a time,
then 3 long files at once with a small one behind them. Then: are the two docx files the same?"""
import concurrent.futures as cf, io, json, os, subprocess, time, zipfile
import fitz, requests

ROOT = '../..'
REAL = {
    'english table 1p': f'{ROOT}/smoke/docai-compare/files/01-english-table.pdf',
    'arabic table 1p': f'{ROOT}/smoke/docai-compare/files/02-arabic-table.pdf',
    'arabic report+tables 2p': f'{ROOT}/smoke/docai-compare/files/03-arabic-report-tables.pdf',
    'english word 1p': f'{ROOT}/smoke/docai-compare/files/04-english-word.pdf',
    'mixed ar/en': f'{ROOT}/smoke/docai-compare/files/05-mixed-word.pdf',
    'arabic tashkeel': f'{ROOT}/smoke/docai-compare/files/07-arabic-tashkeel-text.pdf',
    'arabic scan': f'{ROOT}/smoke/docai-compare/files/08-arabic-scanned-text.pdf',
    'arabic report 4p': f'{ROOT}/smoke/docai-compare/files/09-arabic-report-4p.pdf',
    'english scan table 6MB': f'{ROOT}/smoke/docai-compare/files/10-scanned-english-table.pdf',
    'scan 16p': f'{ROOT}/smoke/postmerge/files/16-page-scan.pdf',
    'photos 20p 6MB': 'files/photos-20p.pdf',
    'scan 20p 4MB': 'files/scan-20p.pdf',
}
def repeat(src, n, name):
    s = fitz.open(src); out = fitz.open()
    while len(out) < n: out.insert_pdf(s, to_page=min(len(s), n - len(out)) - 1)
    out.save(name, garbage=4, deflate=True); return name
for n in (32, 64, 100, 150):
    REAL[f'arabic report x{n}p'] = repeat(REAL['arabic report 4p'], n, f'rep-{n}p.pdf')
REAL['arabic report+tables x40p'] = repeat(REAL['arabic report+tables 2p'], 40, 'reptab-40p.pdf')
REAL['arabic report+tables x60p'] = repeat(REAL['arabic report+tables 2p'], 60, 'reptab-60p.pdf')
subprocess.run(['python3', 'merged.py', '40', 'merged-40p.pdf'], check=True)
REAL['tables with merged cells 40p'] = 'merged-40p.pdf'
REAL['arabic text 100p (unique pages)'] = 'files/text-100p.pdf'
REAL['arabic text 200p (unique pages)'] = 'files/text-200p.pdf'

API = {'before': 'http://localhost:8001', 'after': 'http://localhost:8002'}
def convert(side, path, timeout=90):
    t = time.time()
    try:
        r = requests.post(f'{API[side]}/api/pdf-to-word', files={'file': (os.path.basename(path), open(path, 'rb'), 'application/pdf')},
                          headers={'X-Pdfmasry-Test': '1'}, timeout=timeout)
        took = time.time() - t
        d = r.json() if r.headers.get('content-type', '').startswith('application/json') else {}
        docx = requests.get(API[side] + d['download_url'], timeout=60).content if r.status_code == 200 and d.get('download_url') else None
        return r.status_code, took, docx
    except Exception as e:
        return 'ERR ' + type(e).__name__, time.time() - t, None

def parts(docx):
    z = zipfile.ZipFile(io.BytesIO(docx))
    return {n: z.read(n) for n in z.namelist() if n.endswith('.xml') and 'core' not in n}

lines = []
def out(s=''):
    print(s, flush=True); lines.append(s)

out('one at a time (Document AI off on both: the free engine, the path files over 15 pages take)')
out(f"{'file':34} {'pages':>5} {'size':>7} | {'before':>14} | {'after':>14} | same docx")
ok = {'before': 0, 'after': 0}; n = 0
for name, path in REAL.items():
    pages = len(fitz.open(path)); size = os.path.getsize(path)
    b = convert('before', path); a = convert('after', path); n += 1
    same = '—'
    if b[2] and a[2]:
        same = 'yes' if parts(b[2]) == parts(a[2]) else 'NO'
    for side, r in (('before', b), ('after', a)):
        if r[0] == 200: ok[side] += 1
    fmt = lambda r: f"{r[0]} {r[1]:6.1f}s"
    out(f"{name:34} {pages:>5} {size/1e6:6.1f}M | {fmt(b):>14} | {fmt(a):>14} | {same}")
    # A timed-out conversion keeps running on the server: let it finish before the next file.
    if b[0] != 200 or b[1] > 50:
        for _ in range(400):
            time.sleep(2)
            if requests.get(API['before'] + '/', timeout=5).ok and convert('before', REAL['english word 1p'])[1] < 3: break
out(f"succeeded: before {ok['before']}/{n}, after {ok['after']}/{n}")

out()
out('3 long files at once (arabic report x100p), then a 1-page file 2 s later: the 1-page file waits for CPU')
for side in ('before', 'after'):
    with cf.ThreadPoolExecutor(4) as ex:
        longs = [ex.submit(convert, side, REAL['arabic report x100p'], 120) for _ in range(3)]
        time.sleep(2)
        small = ex.submit(convert, side, REAL['english word 1p'], 120)
        res = [f.result() for f in longs]; s = small.result()
    out(f"{side:7} long: " + ', '.join(f"{r[0]} {r[1]:.0f}s" for r in res) + f" | 1-page file: {s[0]} {s[1]:.1f}s")
    time.sleep(5)
open('report.txt', 'w').write('\n'.join(lines) + '\n')
