"""Smoke test of the fix/gemini-review-hardening image: runs as non-root,
boots, converts with every server tool, and rejects a ZIP bomb."""
import io, json, subprocess, sys, time, zipfile
import requests
from docx import Document
from openpyxl import Workbook
import fitz

BASE = "http://127.0.0.1:8000"
results = []
def check(name, ok, extra=""):
    results.append(f"{'PASS' if ok else 'FAIL'} {name} {extra}".strip())

def sh(*a):
    return subprocess.run(a, capture_output=True, text=True).stdout.strip()

check("container user is not root", sh("docker", "exec", "api", "id", "-u") != "0", "uid=" + sh("docker", "exec", "api", "id", "-u"))
check("gs version", True, sh("docker", "exec", "api", "gs", "--version"))

def pdf(pages=2, text="Hello"):
    d = fitz.open()
    for i in range(pages):
        p = d.new_page(); p.insert_text((72, 72), f"{text} {i}")
    return d.tobytes()

def docx():
    b = io.BytesIO(); d = Document(); d.add_paragraph("مرحبا بك " * 200); d.save(b); return b.getvalue()

def xlsx():
    b = io.BytesIO(); wb = Workbook(); wb.active.append(["الاسم", "القيمة"]); wb.active.append(["أ", 1]); wb.save(b); return b.getvalue()

def post(path, name, data, form=None):
    r = requests.post(BASE + path, files={"file": (name, data)}, data=form or {}, timeout=90)
    if r.status_code != 200:
        return r, None
    d = requests.get(BASE + r.json()["download_url"], timeout=30)
    return r, d

for path, name, data, magic, form in [
    ("/api/compress", "a.pdf", pdf(), b"%PDF", None),
    ("/api/protect", "a.pdf", pdf(), b"%PDF", {"password": "x1"}),
    ("/api/pdf-to-image", "a.pdf", pdf(), b"PK", None),
    ("/api/pdf-to-word", "a.pdf", pdf(), b"PK", None),
    ("/api/pdf-to-excel", "a.pdf", pdf(), b"PK", None),
    ("/api/word-to-pdf", "a.docx", docx(), b"%PDF", None),
    ("/api/excel-to-pdf", "a.xlsx", xlsx(), b"%PDF", None),
]:
    r, d = post(path, name, data, form)
    ok = r.status_code == 200 and d is not None and d.status_code == 200 and d.content.startswith(magic)
    check(path, ok, f"{r.status_code} {r.text[:120] if r.status_code != 200 else len(d.content)}")

# 4 Word files at once (LibreOffice profiles)
import concurrent.futures as cf
with cf.ThreadPoolExecutor(4) as ex:
    outs = list(ex.map(lambda i: post("/api/word-to-pdf", f"d{i}.docx", docx()), range(4)))
check("4 simultaneous word-to-pdf", all(r.status_code == 200 and d.content.startswith(b"%PDF") for r, d in outs),
      str([r.status_code for r, _ in outs]))

# ZIP bomb: 100 MB of zeros declared as a docx is fine (under 300 MB); 400 MB is not
def bomb(mb):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "<Types/>"); zf.writestr("word/document.xml", "<w:document/>")
        with zf.open("word/media/z.bin", "w") as m:
            for _ in range(mb): m.write(b"\0" * 1048576)
    return b.getvalue()
t = time.time(); r = requests.post(BASE + "/api/word-to-pdf", files={"file": ("bomb.docx", bomb(400))}, timeout=90)
check("400 MB zip bomb rejected", r.status_code == 413, f"{r.status_code} in {time.time()-t:.1f}s {r.json().get('detail','')}")

for p in ("/docs", "/openapi.json"):
    check(p + " closed", requests.get(BASE + p, timeout=10).status_code == 404)
r = requests.get(BASE + "/health", headers={"Origin": "https://pdfmasry.com"}, timeout=10)
check("CORS pdfmasry.com", r.headers.get("access-control-allow-origin") == "https://pdfmasry.com")

logs = subprocess.run(["docker", "logs", "api"], capture_output=True, text=True)
tail = (logs.stdout + logs.stderr)[-1500:]
print("\n".join(results)); print("---- container log tail ----"); print(tail)
fails = [x for x in results if x.startswith("FAIL")]
msg = "%0A".join(results)
print(("::error" if fails else "::notice") + " title=Hardening image smoke::" + msg)
sys.exit(1 if fails else 0)
