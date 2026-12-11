"""Convert the same files on the Python 3.10 image (main) and the 3.11 image
(chore/python-311-pillow-13) and compare the Word/Excel XML they produce."""
import glob, io, os, sys, zipfile
import requests

OLD, NEW = "http://127.0.0.1:8001", "http://127.0.0.1:8002"
FIX = os.path.join(os.path.dirname(__file__), "..", "fixtures")
results, fails = [], 0

def report(ok, line):
    global fails
    fails += 0 if ok else 1
    results.append(("PASS " if ok else "FAIL ") + line)

def convert(base, endpoint, name, data):
    r = requests.post(f"{base}/api/{endpoint}", files={"file": (name, data)}, timeout=120)
    if r.status_code != 200:
        return r.status_code, None
    d = requests.get(base + r.json()["download_url"], timeout=60)
    return r.status_code, d.content

def parts(blob):
    z = zipfile.ZipFile(io.BytesIO(blob))
    return {n: z.read(n) for n in z.namelist() if not n.startswith("docProps/")}

for path in sorted(glob.glob(os.path.join(FIX, "*.pdf"))):
    name = os.path.basename(path)
    data = open(path, "rb").read()
    for endpoint in ("pdf-to-word", "pdf-to-excel"):
        c_old, old = convert(OLD, endpoint, name, data)
        c_new, new = convert(NEW, endpoint, name, data)
        if not (old and new):
            report(False, f"{endpoint} {name}: HTTP old={c_old} new={c_new}")
            continue
        po, pn = parts(old), parts(new)
        diff = sorted(n for n in set(po) | set(pn) if po.get(n) != pn.get(n))
        report(not diff, f"{endpoint} {name}: {len(po)} parts, differing={diff[:5]}")
    for endpoint, magic in (("compress", b"%PDF"), ("pdf-to-image", b"PK")):
        c_new, new = convert(NEW, endpoint, name, data)
        report(bool(new and new.startswith(magic)), f"{endpoint} {name} on 3.11: HTTP {c_new}")

from docx import Document
from openpyxl import Workbook
b = io.BytesIO(); d = Document(); d.add_paragraph("مرحبا " * 100); d.save(b)
c, out = convert(NEW, "word-to-pdf", "a.docx", b.getvalue())
report(bool(out and out.startswith(b"%PDF")), f"word-to-pdf on 3.11: HTTP {c}")
b = io.BytesIO(); wb = Workbook(); wb.active.append(["أ", 1]); wb.save(b)
c, out = convert(NEW, "excel-to-pdf", "a.xlsx", b.getvalue())
report(bool(out and out.startswith(b"%PDF")), f"excel-to-pdf on 3.11: HTTP {c}")

print("\n".join(results))
print(("::error" if fails else "::notice") + " title=Python 3.11 comparison::" + "%0A".join(results))
sys.exit(1 if fails else 0)
