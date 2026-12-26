"""Same file, two ways, on the live API: Form Parser for every page ("full", what visitors get
today) vs only for the pages with a table ("selective"). Unmarked requests (they must reach
Document AI), each run with a fresh tail on the PDF so the one-hour cache can't answer."""
import difflib, io, json, os, sys, time, zipfile
import requests, docx, openpyxl

API = "https://pdfmasry-api-production.up.railway.app"
HERE = os.path.dirname(os.path.abspath(__file__))
CASES = [("01-english-table.pdf", "pdf-to-excel"), ("02-arabic-table.pdf", "pdf-to-excel"),
         ("10-scanned-english-table.pdf", "pdf-to-excel"), ("09-arabic-report-4p.pdf", "pdf-to-excel"),
         ("03-arabic-report-tables.pdf", "pdf-to-word"), ("04-english-word.pdf", "pdf-to-word"),
         ("05-mixed-word.pdf", "pdf-to-word"), ("06-numerals-text.pdf", "pdf-to-word"),
         ("07-arabic-tashkeel-text.pdf", "pdf-to-word"), ("08-arabic-scanned-text.pdf", "pdf-to-word"),
         ("09-arabic-report-4p.pdf", "pdf-to-word")]
os.makedirs(os.path.join(HERE, "out"), exist_ok=True)
nonce = f"\n%compare-{int(time.time())}\n".encode()

def usage():
    d = requests.get(API + "/api/docai-usage", timeout=30).json()["days"][0]
    return d["form_pages"], d["ocr_pages"]

def word_view(b):
    d = docx.Document(io.BytesIO(b))
    paras = [p.text.strip() for p in d.paragraphs if p.text.strip()]
    tables = [[[c.text.strip() for c in row.cells] for row in t.rows] for t in d.tables]
    return paras, tables

def excel_view(b):
    wb = openpyxl.load_workbook(io.BytesIO(b))
    return [[[c.value for c in row] for row in ws.iter_rows()] for ws in wb.worksheets]

info = requests.get(API + "/api/docai-usage", timeout=30).json()
h = requests.get(API + "/health", timeout=30).json()
print(f"CHECK | /health {h} | /api/docai-usage answers, selective_form={info['selective_form']} (visitors: must be False), daily cap={info['daily_form_page_cap']}")
if info["selective_form"]:
    sys.exit("selective mode is on for visitors: stop")
rows = []
for name, tool in CASES:
    data = open(os.path.join(HERE, "files", name), "rb").read() + nonce
    res = {}
    for variant in ("full", "selective"):
        f0, o0 = usage()
        t0 = time.time()
        r = requests.post(f"{API}/api/{tool}", files={"file": (name, data, "application/pdf")},
                          headers={"X-Pdfmasry-Variant": variant}, timeout=180)
        sec = time.time() - t0
        j = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        out = requests.get(API + j["download_url"], timeout=60).content if r.status_code == 200 else b""
        ext = "docx" if tool == "pdf-to-word" else "xlsx"
        open(os.path.join(HERE, "out", f"{name[:-4]}.{tool}.{variant}.{ext}"), "wb").write(out)
        time.sleep(1.5)
        f1, o1 = usage()
        res[variant] = dict(code=r.status_code, engine=j.get("engine"), reason=j.get("fallback_reason"), sec=sec,
                            form=f1 - f0, ocr=o1 - o0, out=out)
    a, b = res["full"], res["selective"]
    if a["out"] and b["out"]:
        if tool == "pdf-to-word":
            (pa, ta), (pb, tb) = word_view(a["out"]), word_view(b["out"])
            same = pa == pb and ta == tb
            sim = difflib.SequenceMatcher(None, "\n".join(pa), "\n".join(pb)).ratio()
            detail = f"paragraphs {len(pa)}/{len(pb)}, tables {len(ta)}/{len(tb)}"
            if ta != tb:
                detail += f", table cells equal: {sum(x == y for x, y in zip(ta, tb))}/{max(len(ta), len(tb))} tables"
        else:
            va, vb = excel_view(a["out"]), excel_view(b["out"])
            same = va == vb
            sim = difflib.SequenceMatcher(None, json.dumps(va, ensure_ascii=False, default=str), json.dumps(vb, ensure_ascii=False, default=str)).ratio()
            detail = f"sheets {len(va)}/{len(vb)}, rows {sum(map(len, va))}/{sum(map(len, vb))}"
    else:
        same, sim, detail = False, 0, "missing output"
    cost = lambda x: x["form"] * 0.03 + x["ocr"] * 0.0015
    row = dict(file=name, tool=tool, full=dict((k, v) for k, v in a.items() if k != "out"), selective=dict((k, v) for k, v in b.items() if k != "out"),
               same=same, similarity=round(sim, 4), detail=detail, cost_full=round(cost(a), 4), cost_sel=round(cost(b), 4))
    rows.append(row)
    print(json.dumps(row, ensure_ascii=False), flush=True)
json.dump(rows, open(os.path.join(HERE, "report.json"), "w"), ensure_ascii=False, indent=1)
L = ["| الملف | الأداة | Form قبل | OCR قبل | Form بعد | OCR بعد | التكلفة قبل | بعد | المحرك | الناتج |", "|---|---|---|---|---|---|---|---|---|---|"]
for r in rows:
    L.append(f"| {r['file']} | {r['tool']} | {r['full']['form']} | {r['full']['ocr']} | {r['selective']['form']} | {r['selective']['ocr']} | ${r['cost_full']:.3f} | ${r['cost_sel']:.3f} | {r['full']['engine']}/{r['selective']['engine']} | {'نفس النتيجة بالظبط' if r['same'] else 'مختلف (تشابه ' + str(round(100 * r['similarity'], 1)) + '%)'}: {r['detail']} |")
tf, ts = sum(r["cost_full"] for r in rows), sum(r["cost_sel"] for r in rows)
L.append(f"\n**المجموع: قبل ${tf:.3f}، بعد ${ts:.3f} (توفير {100 * (1 - ts / tf):.0f}%)، تكلفة المقارنة كلها ${tf + ts:.3f}**")
open(os.path.join(HERE, "report.md"), "w").write("\n".join(L) + "\n")
print("\n".join(L))
