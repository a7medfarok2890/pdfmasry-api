"""No-secret probe: is the usage-stats endpoint configured, and is the /admin gate deployed?"""
import requests
API = "https://pdfmasry-api-production.up.railway.app"
lines = []
r = requests.get(f"{API}/api/admin/cache-stats", timeout=30)  # deliberately no token
lines.append(f"/api/admin/cache-stats without token -> HTTP {r.status_code}, detail={r.json().get('detail')!r}")
a = requests.get("https://pdfmasry.com/admin/", timeout=30)
lines.append(f"pdfmasry.com/admin/ -> HTTP {a.status_code}, password gate present={'auth-form' in a.text}, "
             f"visitors/messages cards still placeholders={a.text.count('>—<') >= 2}")
print("\n".join(lines)); print("::notice title=Admin probe::" + "%0A".join(lines))
