# Card size (mm), pixels, dpi and file size in each PDF the tool made; checks against 85.60 x 54.00 mm, >= 300 dpi, <= 3 MB.
import json, os, sys
import fitz
MM = 72 / 25.4
d = sys.argv[1]
runs = {r["name"]: r for r in json.load(open(os.path.join(d, "run.json")))}
for name, r in runs.items():
    doc = fitz.open(os.path.join(d, name + ".pdf"))
    cards = []
    for im in doc[0].get_image_info(xrefs=True):
        x0, y0, x1, y1 = im["bbox"]; w, h = (x1 - x0) / MM, (y1 - y0) / MM
        cards.append((round(w, 2), round(h, 2), im["width"], im["height"], round(im["width"] / (w / 25.4))))
    kb = round(os.path.getsize(os.path.join(d, name + ".pdf")) / 1024)
    warn = [r["notes"].get(s + "_warn") for s in ("front", "back") if r["notes"].get(s + "_warn")]
    ok = len(cards) == 2 and all(abs(c[0] - 85.6) < 0.05 and abs(c[1] - 54.0) < 0.05 for c in cards)
    print(("PASS" if ok else "FAIL") + f" | {name}: {len(cards)} cards, " + " / ".join(f"{c[0]}x{c[1]} mm {c[2]}x{c[3]} px {c[4]} dpi" for c in cards))
    print(("PASS" if cards and min(c[4] for c in cards) >= 300 else "FAIL") + f" | {name}: card print resolution >= 300 dpi")
    print(("PASS" if kb <= 3072 else "FAIL") + f" | {name}: PDF {kb} KB (<= 3 MB)")
    print(f"INFO | {name}: warning shown: {warn[0] if warn else 'none'} | events: {', '.join(e for e in r['events'] if 'idcard' in e)} | page errors {len(r['errors'])} | {r['ms']} ms")
