"""After switching the selective mode on for visitors: the visitor path (no mark, no variant
header) on Word and Excel, Arabic and English, a file with tables and a plain-text file,
compared with what visitors got before (the "full" outputs saved by compare.py)."""
import io, json, os, time
import requests, docx, openpyxl

API = "https://pdfmasry-api-production.up.railway.app"
HERE = os.path.dirname(os.path.abspath(__file__))
CASES = [("01-english-table.pdf", "pdf-to-excel", "Excel, English, table"),
         ("02-arabic-table.pdf", "pdf-to-excel", "Excel, Arabic, table"),
         ("04-english-word.pdf", "pdf-to-word", "Word, English, table + text"),
         ("09-arabic-report-4p.pdf", "pdf-to-word", "Word, Arabic, 2 table pages + 2 text pages"),
         ("07-arabic-tashkeel-text.pdf", "pdf-to-word", "Word, Arabic, text only"),
         ("06-numerals-text.pdf", "pdf-to-word", "Word, mixed numerals, text only")]
nonce = f"\n%after-on-{int(time.time())}\n".encode()

def usage():
    return requests.get(API + "/api/docai-usage", timeout=30).json()

def view(b, tool):
    if tool == "pdf-to-word":
        d = docx.Document(io.BytesIO(b))
        return [p.text.strip() for p in d.paragraphs if p.text.strip()], [[[c.text.strip() for c in r.cells] for r in t.rows] for t in d.tables]
    wb = openpyxl.load_workbook(io.BytesIO(b))
    return [[[c.value for c in r] for r in ws.iter_rows()] for ws in wb.worksheets]

u = usage()
lines = [f"CHECK | /api/docai-usage: selective_form={u['selective_form']} (must be True now)"]
ok_all = u["selective_form"] is True
rows = ["| الملف | الحالة | Form | OCR | المحرك | قبل (full) مقابل دلوقتي |", "|---|---|---|---|---|---|"]
for name, tool, label in CASES:
    d0 = usage()["days"][0]
    r = requests.post(f"{API}/api/{tool}", files={"file": (name, open(os.path.join(HERE, "files", name), "rb").read() + nonce, "application/pdf")}, timeout=180)
    j = r.json() if r.status_code == 200 else {}
    out = requests.get(API + j["download_url"], timeout=60).content if r.status_code == 200 else b""
    time.sleep(1.5)
    d1 = usage()["days"][0]
    ext = "docx" if tool == "pdf-to-word" else "xlsx"
    before = open(os.path.join(HERE, "out", f"{name[:-4]}.{tool}.full.{ext}"), "rb").read()
    same = bool(out) and view(out, tool) == view(before, tool)
    form, ocr = d1["form_pages"] - d0["form_pages"], d1["ocr_pages"] - d0["ocr_pages"]
    ok = r.status_code == 200 and j.get("engine") == "docai" and same
    ok_all &= ok
    lines.append(f"{'PASS' if ok else 'FAIL'} | {label} ({name}): HTTP {r.status_code}, engine {j.get('engine')}, Form {form}, OCR {ocr}, {'same result as before' if same else 'DIFFERENT from before'}")
    rows.append(f"| {name} | {label} | {form} | {ocr} | {j.get('engine')} | {'نفس النتيجة بالظبط' if same else 'مختلف'} |")
open(os.path.join(HERE, "after-on.md"), "w").write("\n".join(rows) + "\n")
print("\n".join(lines)); print("\n".join(rows))
