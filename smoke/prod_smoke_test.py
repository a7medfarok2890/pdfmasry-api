"""Production smoke test for pdfmasry-api, run from a GitHub runner.

Each result is printed and also emitted as a ::notice annotation so it can be
read back through the check-runs API.
"""
from __future__ import annotations

import io
import os
import sys
import threading
import time

import requests
from docx import Document
from openpyxl import load_workbook
from reportlab.pdfgen import canvas

API = os.environ.get("API_BASE", "https://pdfmasry-api-production.up.railway.app")
FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")
failures = 0
results: list[str] = [f"deploy under test: {os.environ.get('DEPLOY_UNDER_TEST', 'unspecified')}"]


def report(name: str, ok: bool, detail: str) -> None:
    global failures
    if not ok:
        failures += 1
    line = f"{'PASS' if ok else 'FAIL'} | {name} | {detail}"
    print(line, flush=True)
    results.append(line)


def heavy_pdf(pages: int) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(595, 842))
    for p in range(pages):
        for i in range(45):
            c.drawString(40, 800 - i * 17, f"Page {p + 1} line {i + 1}: Lorem ipsum dolor sit amet, consectetur.")
        c.showPage()
    c.save()
    return buf.getvalue()


def convert(endpoint: str, filename: str, data: bytes, extra: dict | None = None, timeout: int = 90):
    started = time.perf_counter()
    r = requests.post(f"{API}/api/{endpoint}", files={"file": (filename, data, "application/pdf")},
                      data=extra or {}, timeout=timeout)
    took = time.perf_counter() - started
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    content = None
    if r.status_code == 200 and body.get("download_url"):
        d = requests.get(f"{API}{body['download_url']}", timeout=60)
        content = d.content if d.status_code == 200 else None
    return r.status_code, took, content, body


def fixture(name: str) -> bytes:
    with open(os.path.join(FIXTURES, name), "rb") as fh:
        return fh.read()


# 0. Wait until Railway serves the new deploy (PR #15): /docs is closed and the
#    staging site no longer gets CORS access. The old code answers 200 / echoes it.
def new_code_live() -> tuple[bool, str]:
    try:
        docs = requests.get(f"{API}/docs", timeout=20).status_code
        cors = requests.get(f"{API}/health", headers={"Origin": "https://pdfmasry-staging.netlify.app"}, timeout=20)
        staging_allowed = cors.headers.get("access-control-allow-origin") == "https://pdfmasry-staging.netlify.app"
        return docs == 404 and not staging_allowed, f"/docs={docs} staging_cors={staging_allowed}"
    except requests.RequestException as e:
        return False, f"error {e!r}"[:120]


waited = time.perf_counter()
live, state = new_code_live()
while not live and time.perf_counter() - waited < 20 * 60:
    time.sleep(20)
    live, state = new_code_live()
report("new deploy live (PR #15)", live, f"{state} after {time.perf_counter() - waited:.0f}s")
if not live:
    print("::error title=Production smoke test::" + "%0A".join(results), flush=True)
    sys.exit(1)
time.sleep(30)  # let Railway finish draining the old deployment

# 1. /health on an idle server.
for i in range(3):
    s = time.perf_counter()
    r = requests.get(f"{API}/health", timeout=30)
    t = time.perf_counter() - s
    report(f"health idle #{i + 1}", r.status_code == 200 and t < 1.0, f"HTTP {r.status_code} in {t:.2f}s body={r.text[:40]}")

# 2. /health while a heavy conversion is running on the same server.
heavy = {}


def run_heavy():
    heavy["result"] = convert("pdf-to-word", "heavy.pdf", heavy_pdf(40), timeout=120)


worker = threading.Thread(target=run_heavy)
worker.start()
time.sleep(3)
for i in range(5):
    still_running = worker.is_alive()
    s = time.perf_counter()
    r = requests.get(f"{API}/health", timeout=60)
    t = time.perf_counter() - s
    report(f"health during conversion #{i + 1}", r.status_code == 200 and t < 1.0,
           f"HTTP {r.status_code} in {t:.2f}s (heavy conversion still running: {still_running})")
    time.sleep(1)
worker.join()
code, took, _, body = heavy["result"]
report("heavy 40-page conversion (load generator)", code in (200, 504),
       f"HTTP {code} in {took:.1f}s {body.get('detail', '')[:80]}")

# 3. English PDF with a table -> Word.
code, took, content, body = convert("pdf-to-word", "english_table.pdf", fixture("english_table.pdf"))
detail = f"HTTP {code} in {took:.2f}s"
ok = False
if content:
    doc = Document(io.BytesIO(content))
    header = [c.text for c in doc.tables[0].rows[0].cells] if doc.tables else []
    ok = header == ["Item", "Qty", "Price"]
    detail += f", {len(content)} bytes, opens, tables={len(doc.tables)}, header={header}"
report("English PDF with table -> Word", ok, detail or str(body)[:120])

# 4. Arabic PDF -> Word.
code, took, content, body = convert("pdf-to-word", "arabic_report.pdf", fixture("arabic_report.pdf"))
detail = f"HTTP {code} in {took:.2f}s"
ok = False
if content:
    doc = Document(io.BytesIO(content))
    paras = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    ok = len(doc.tables) == 2 and any("تقرير المبيعات" in p for p in paras)
    detail += f", {len(content)} bytes, opens, paragraphs={len(paras)}, tables={len(doc.tables)}, title={paras[0][:40] if paras else ''}"
report("Arabic PDF -> Word", ok, detail)

# 5. PDF -> Excel.
code, took, content, body = convert("pdf-to-excel", "english_table.pdf", fixture("english_table.pdf"))
detail = f"HTTP {code} in {took:.2f}s"
ok = False
if content:
    wb = load_workbook(io.BytesIO(content))
    first = next(wb[wb.sheetnames[0]].iter_rows(values_only=True), ())
    ok = list(first[:3]) == ["Item", "Qty", "Price"]
    detail += f", {len(content)} bytes, opens, sheets={wb.sheetnames}, first row={list(first)}"
report("PDF -> Excel", ok, detail)

# 6. Compress.
code, took, content, _ = convert("compress", "arabic_report.pdf", fixture("arabic_report.pdf"))
report("Compress PDF", bool(content and content.startswith(b"%PDF")),
       f"HTTP {code} in {took:.2f}s, output {len(content or b'')} bytes (input {len(fixture('arabic_report.pdf'))})")

# 7. Protect, then unlock the protected output.
code, took, protected, _ = convert("protect", "english_table.pdf", fixture("english_table.pdf"), {"password": "smoke123"})
encrypted = bool(protected and b"/Encrypt" in protected)
report("Protect PDF", bool(protected) and encrypted,
       f"HTTP {code} in {took:.2f}s, {len(protected or b'')} bytes, encrypted={encrypted}")
if protected:
    code, took, unlocked, _ = convert("unlock", "protected.pdf", protected, {"password": "smoke123"})
    still_encrypted = bool(unlocked and b"/Encrypt" in unlocked)
    report("Unlock PDF", bool(unlocked) and not still_encrypted,
           f"HTTP {code} in {took:.2f}s, {len(unlocked or b'')} bytes, still encrypted={still_encrypted}")

# 8. The other server tools.
def docx_bytes(text: str) -> bytes:
    buf = io.BytesIO()
    d = Document()
    d.add_paragraph(text)
    d.save(buf)
    return buf.getvalue()


def xlsx_bytes() -> bytes:
    from openpyxl import Workbook
    buf = io.BytesIO()
    wb = Workbook()
    wb.active.append(["الصنف", "الكمية"])
    wb.active.append(["قلم", 3])
    wb.save(buf)
    return buf.getvalue()


code, took, content, body = convert("pdf-to-image", "english_table.pdf", fixture("english_table.pdf"))
report("PDF -> images (zip)", bool(content and content.startswith(b"PK")),
       f"HTTP {code} in {took:.2f}s, {len(content or b'')} bytes {body.get('detail', '')[:80]}")
code, took, content, body = convert("word-to-pdf", "doc.docx", docx_bytes("مرحبا بكم في بي دي اف مصري " * 50))
report("Word -> PDF", bool(content and content.startswith(b"%PDF")),
       f"HTTP {code} in {took:.2f}s, {len(content or b'')} bytes {body.get('detail', '')[:80]}")
code, took, content, body = convert("excel-to-pdf", "sheet.xlsx", xlsx_bytes())
report("Excel -> PDF", bool(content and content.startswith(b"%PDF")),
       f"HTTP {code} in {took:.2f}s, {len(content or b'')} bytes {body.get('detail', '')[:80]}")

# 9. Four conversions at once (each LibreOffice run now has its own profile).
from concurrent.futures import ThreadPoolExecutor

with ThreadPoolExecutor(4) as pool:
    started = time.perf_counter()
    outs = list(pool.map(lambda i: convert("word-to-pdf", f"d{i}.docx", docx_bytes(f"مستند رقم {i} " * 200)), range(4)))
    took = time.perf_counter() - started
ok = all(c == 200 and content and content.startswith(b"%PDF") for c, _, content, _ in outs)
report("4 simultaneous Word -> PDF", ok, f"codes={[o[0] for o in outs]} in {took:.1f}s")

# 10. Docs closed, CORS only for the real site, no internal error text.
for path in ("/docs", "/redoc", "/openapi.json"):
    code = requests.get(f"{API}{path}", timeout=20).status_code
    report(f"{path} closed", code == 404, f"HTTP {code}")
r = requests.get(f"{API}/health", headers={"Origin": "https://pdfmasry.com"}, timeout=20)
report("CORS allows pdfmasry.com", r.headers.get("access-control-allow-origin") == "https://pdfmasry.com",
       f"ACAO={r.headers.get('access-control-allow-origin')}")
code, took, _, body = convert("pdf-to-word", "broken.pdf", b"%PDF-1.4\n" + os.urandom(4000))
detail = str(body.get("detail", ""))
report("broken PDF: Arabic message only", code >= 400 and "(" not in detail and "Error" not in detail,
       f"HTTP {code} in {took:.2f}s detail={detail[:100]}")

# 11. Frontend: is the 60s-timeout / "service unavailable" build (pdfmasry #13) live?
page = requests.get("https://pdfmasry.com/tools/pdf-to-word/", timeout=30)
has_new_message = "خدمة التحويل غير متاحة مؤقتاً" in page.text
report("pdfmasry.com serves the new error messages (#13)", page.status_code == 200 and has_new_message,
       f"HTTP {page.status_code}, new 'service unavailable' message present={has_new_message}")

results.append(f"{failures} failure(s)")
# GitHub keeps only 10 annotations per step, so emit all results as one.
print("::notice title=Production smoke test::" + "%0A".join(results), flush=True)
print(f"\n{failures} failure(s)")
sys.exit(1 if failures else 0)
