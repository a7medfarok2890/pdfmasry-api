# Copies of the real files, made unique per run (a different title in the metadata), so the API's
# one-hour cache of Document AI results doesn't make the second site look faster.
import sys, pymupdf, os
src, out, tag = sys.argv[1], sys.argv[2], sys.argv[3]
os.makedirs(out, exist_ok=True)
def save(doc, name):
    doc.set_metadata({**(doc.metadata or {}), "title": f"word-ui {tag} {name}"})
    doc.save(os.path.join(out, name))
for name, f in [("en-1p.pdf", "04-english-word.pdf"), ("ar-4p.pdf", "09-arabic-report-4p.pdf"), ("ar-tables.pdf", "03-arabic-report-tables.pdf"),
                ("scan-6mb.pdf", "10-scanned-english-table.pdf"), ("scan-6mb-slow.pdf", "10-scanned-english-table.pdf"), ("scan-16p.pdf", "16-page-scan.pdf")]:
    save(pymupdf.open(os.path.join(src, f)), name)
d = pymupdf.open(); s = pymupdf.open(os.path.join(src, "09-arabic-report-4p.pdf"))
while len(d) < 32: d.insert_pdf(s)
save(d, "text-32p.pdf")
while len(d) < 64: d.insert_pdf(s)
save(d, "text-64p.pdf")
while len(d) < 260: d.insert_pdf(s)
save(d, "text-260p.pdf")
d = pymupdf.open(os.path.join(src, "04-english-word.pdf")); save(d, "junk-base.pdf")
open(os.path.join(out, "junk-header.pdf"), "wb").write(b"\r\n\n" + open(os.path.join(out, "junk-base.pdf"), "rb").read())
os.remove(os.path.join(out, "junk-base.pdf"))
for n in sorted(os.listdir(out)): print(n, os.path.getsize(os.path.join(out, n)))
