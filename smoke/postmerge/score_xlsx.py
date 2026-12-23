"""score_xlsx.py out.xlsx truth.json [cols] -> JSON: columns found, rows, cells right."""
import json, sys, openpyxl
sys.path.insert(0, "/tmp/api")
from xlsx_builder import classify_numeric_cell
d = json.load(open(sys.argv[2])); H, T = d['header'], d['rows']
if len(sys.argv) > 3:
    n = int(sys.argv[3]); H, T = H[:n], [r[:n] for r in T]
def norm(v):
    if v is None or v == '': return ''
    if isinstance(v, (int, float)): return round(float(v), 2)
    v = str(v).strip()
    if '/' in v or v.count('-') > 1: return v
    k = classify_numeric_cell(v)
    return round(float(k[0]), 2) if k else v
wb = openpyxl.load_workbook(sys.argv[1])
best = None
for ws in wb:
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    for hi, r in enumerate(rows[:6]):
        cols = {str(v).strip(): j for j, v in enumerate(r) if v is not None}
        found = [h for h in H if h in cols]
        if best is None or len(found) > len(best[0]):
            best = (found, cols, rows[hi + 1:], ws.title)
found, cols, body, title = best
key = H[0]
ok = 0
if key in cols:
    by = {}
    for r in body:
        if cols[key] < len(r): by.setdefault(norm(r[cols[key]]), r)
    for t in T:
        r = by.get(norm(t[0]))
        if r is None: continue
        for h, tv in zip(H, t):
            if h in cols and cols[h] < len(r) and norm(r[cols[h]]) == norm(tv): ok += 1
print(json.dumps({'sheet': title, 'sheets': len(wb.sheetnames), 'columns': f"{len(found)}/{len(H)}",
                  'separate_debit_credit': all(h in cols for h in H if h in ('مدين','دائن','Withdrawals','Deposits')),
                  'cells': f"{ok}/{len(T)*len(H)}"}, ensure_ascii=False))
