"""After PR #17: convert the three review PDFs on production and check
that every column sum matches the printed total and that the columns are
in the PDF's order (not mirrored). Any failure means roll back."""
import io, os, sys, requests
from openpyxl import load_workbook

API = "https://pdfmasry-api-production.up.railway.app"
IN = os.path.join(os.path.dirname(__file__), "excel", "in")
CASES = {
    "arabic": {"rtl": True, "first_col": "المنطقة",
               "sums": {"المبيعات (ج.م)": 2439751.25, "عدد العملاء": 730, "الهامش": 9549.75}},
    "mixed": {"rtl": True, "first_col": "البند",
              "sums": {"الكمية": 1260, "الإجمالي (ج.م)": 30120.75}},
    "english": {"rtl": False, "first_col": "Product",
                "sums": {"Units": 174612, "Revenue": 72084492.58}},
}
results, failures = [], 0


def report(ok, line):
    global failures
    failures += 0 if ok else 1
    results.append(("PASS | " if ok else "FAIL | ") + line)


for name, want in CASES.items():
    data = open(os.path.join(IN, name + ".pdf"), "rb").read()
    r = requests.post(f"{API}/api/pdf-to-excel", headers={"X-Pdfmasry-Test": "1"}, files={"file": (name + ".pdf", data, "application/pdf")}, timeout=120)
    if r.status_code != 200:
        report(False, f"{name}: HTTP {r.status_code} {r.text[:120]}")
        continue
    wb = load_workbook(io.BytesIO(requests.get(API + r.json()["download_url"], timeout=60).content))
    ws = wb.worksheets[0]
    rows = [[c.value for c in row] for row in ws.iter_rows()]
    start = next((i for i, row in enumerate(rows) if row and row[0] == want["first_col"]), None)
    report(start is not None and bool(ws.sheet_view.rightToLeft) == want["rtl"],
           f"{name}: sheets={wb.sheetnames} rtl={bool(ws.sheet_view.rightToLeft)} column A header={rows[start][0] if start is not None else [r[0] for r in rows[:4]]}")
    if start is None:
        continue
    table = rows[start:]
    header = table[0]
    for col, total in want["sums"].items():
        if col not in header:
            report(False, f"{name}: column '{col}' missing; header={header}")
            continue
        j = header.index(col)
        vals = [row[j] for row in table[1:] if j < len(row) and row[j] is not None]
        text = [v for v in vals if not isinstance(v, (int, float))]
        body = sum(v for v in vals[:-1] if isinstance(v, (int, float)))
        ok = not text and abs(body - total) < 0.01 and abs(vals[-1] - total) < 0.01
        report(ok, f"{name}: SUM {col} = {body:,.2f}, printed total {vals[-1]}, expected {total:,} (text cells {text[:3]})")

print("\n".join(results))
print(("::error" if failures else "::notice") + " title=Excel sums and column order::" + "%0A".join(results))
sys.exit(1 if failures else 0)
