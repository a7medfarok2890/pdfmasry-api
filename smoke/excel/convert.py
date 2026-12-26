"""Convert the review PDFs to Excel on production and save the results."""
import os, sys, time, requests
API = "https://pdfmasry-api-production.up.railway.app"
phase = sys.argv[1]
here = os.path.dirname(__file__)
out_dir = os.path.join(here, "out", phase)
os.makedirs(out_dir, exist_ok=True)
lines = []
for name in sorted(os.listdir(os.path.join(here, "in"))):
    data = open(os.path.join(here, "in", name), "rb").read()
    t = time.perf_counter()
    r = requests.post(f"{API}/api/pdf-to-excel", headers={"X-Pdfmasry-Test": "1"}, files={"file": (name, data, "application/pdf")}, timeout=120)
    took = time.perf_counter() - t
    if r.status_code == 200:
        d = requests.get(API + r.json()["download_url"], timeout=60)
        open(os.path.join(out_dir, name[:-4] + ".xlsx"), "wb").write(d.content)
        lines.append(f"{name}: HTTP 200 in {took:.1f}s, {len(d.content)} bytes")
    else:
        lines.append(f"{name}: HTTP {r.status_code} in {took:.1f}s {r.text[:150]}")
print("\n".join(lines))
print(f"::notice title=Excel on production ({phase})::" + "%0A".join(lines))
