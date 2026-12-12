"""Create a job on the server that is live right now and save its download
link. After a redeploy (fresh container) the link answers 404."""
import io, os, requests
from reportlab.pdfgen import canvas
API = os.environ.get("API_BASE", "https://pdfmasry-api-production.up.railway.app")
buf = io.BytesIO(); c = canvas.Canvas(buf); c.drawString(72, 720, "deploy marker"); c.showPage(); c.save()
r = requests.post(f"{API}/api/protect", files={"file": ("marker.pdf", buf.getvalue(), "application/pdf")},
                  data={"password": "marker1"}, timeout=60)
r.raise_for_status()
url = r.json()["download_url"]
assert requests.head(f"{API}{url}", timeout=20).status_code == 200
open(os.environ["MARKER_FILE"], "w").write(url)
print("marker created on the current deployment")
