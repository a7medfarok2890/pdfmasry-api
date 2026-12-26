"""After pdfmasry-api #19: one Word and one Excel conversion on production
must report engine (docai|fallback) and a valid fallback_reason."""
import datetime, os, sys, requests
API = "https://pdfmasry-api-production.up.railway.app"
FIX = os.path.join(os.path.dirname(__file__), "fixtures")
REASONS = {None, "pages_over_15", "timeout", "quota", "error", "not_configured", "test"}
results, failures = [], 0
for tool, name in (("pdf-to-word", "arabic_report.pdf"), ("pdf-to-excel", "english_table.pdf")):
    at = datetime.datetime.now(datetime.timezone.utc).strftime("%H:%M:%S UTC")
    r = requests.post(f"{API}/api/{tool}", headers={"X-Pdfmasry-Test": "1"}, files={"file": (name, open(os.path.join(FIX, name), "rb").read(), "application/pdf")}, timeout=120)
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    engine, reason = body.get("engine"), body.get("fallback_reason", "MISSING")
    ok = r.status_code == 200 and engine in ("docai", "fallback") and reason in REASONS and (engine == "fallback") == (reason is not None)
    failures += 0 if ok else 1
    results.append(f"{'PASS' if ok else 'FAIL'} | {tool} at {at}: HTTP {r.status_code} engine={engine} fallback_reason={reason}")
print("\n".join(results))
print(("::error" if failures else "::notice") + " title=Engine in the API response::" + "%0A".join(results))
sys.exit(1 if failures else 0)
