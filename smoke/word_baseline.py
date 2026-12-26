"""Convert the three direction-test PDFs on production and save the DOCX."""
import io, os, re, zipfile, requests

API = "https://pdfmasry-api-production.up.railway.app"
HERE = os.path.dirname(__file__)
OUT = os.path.join(HERE, "baseline-prod")
os.makedirs(OUT, exist_ok=True)
lines = []
for name in ("arabic", "english", "mixed"):
    with open(os.path.join(HERE, "fixtures", f"word_{name}.pdf"), "rb") as fh:
        r = requests.post(f"{API}/api/pdf-to-word", headers={"X-Pdfmasry-Test": "1"}, files={"file": (f"{name}.pdf", fh.read(), "application/pdf")}, timeout=120)
    url = r.json().get("download_url")
    data = requests.get(f"{API}{url}", timeout=60).content
    open(os.path.join(OUT, f"{name}.docx"), "wb").write(data)
    z = zipfile.ZipFile(io.BytesIO(data))
    styles = z.read("word/styles.xml").decode("utf8")
    doc = z.read("word/document.xml").decode("utf8")
    engine = "docai" if "DocAI" in styles else "selfhosted/other"
    lines.append(f"{name}: HTTP {r.status_code}, {len(data)} bytes, engine={engine}, "
                 f"paragraphs={doc.count('<w:p>') + doc.count('<w:p ')}, bidi={doc.count('<w:bidi')}, "
                 f"sectPr-bidi={'<w:bidi/></w:sectPr>' in doc or bool(re.search(r'<w:sectPr[^>]*>.*<w:bidi', doc, re.S))}")
print("::notice title=Word baseline::" + "%0A".join(lines))
