"""After deploy: convert the 3 direction-test PDFs on production and compare with the baseline."""
import io, os, re, zipfile, requests
from lxml import etree

API = "https://pdfmasry-api-production.up.railway.app"
HERE = os.path.dirname(__file__)
OUT = os.path.join(HERE, "after-prod")
os.makedirs(OUT, exist_ok=True)
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS = {"w": W}
AR = re.compile(r"[؀-ۿ]")
lines, failures = [], 0


def check(ok, msg):
    global failures
    failures += 0 if ok else 1
    lines.append(f"{'PASS' if ok else 'FAIL'} | {msg}")


def paragraphs(xml):
    return list(etree.fromstring(xml).iter(f"{{{W}}}p"))


def text(p):
    return "".join(p.xpath(".//w:t/text()", namespaces=NS))


def is_ltr(p):
    jc = p.find("w:pPr/w:jc", NS)
    return p.find("w:pPr/w:bidi", NS) is None and not p.findall(".//w:rPr/w:rtl", NS) and jc is not None and jc.get(f"{{{W}}}val") == "left"


def convert(name):
    with open(os.path.join(HERE, "fixtures", f"word_{name}.pdf"), "rb") as fh:
        r = requests.post(f"{API}/api/pdf-to-word", headers={"X-Pdfmasry-Test": "1"}, files={"file": (f"{name}.pdf", fh.read(), "application/pdf")}, timeout=120)
    data = requests.get(f"{API}{r.json()['download_url']}", timeout=60).content
    open(os.path.join(OUT, f"{name}.docx"), "wb").write(data)
    return r.status_code, zipfile.ZipFile(io.BytesIO(data)), zipfile.ZipFile(os.path.join(HERE, "baseline-prod", f"{name}.docx"))


# Arabic: must be byte-identical to the pre-deploy production baseline.
code, after, before = convert("arabic")
engine = "docai" if b"DocAI" in after.read("word/styles.xml") else "NOT docai"
check(code == 200 and engine == "docai", f"arabic: HTTP {code}, engine={engine}")
check(after.read("word/document.xml") == before.read("word/document.xml"),
      f"arabic document.xml byte-identical to baseline ({len(after.read('word/document.xml'))} vs {len(before.read('word/document.xml'))} bytes)")
check(after.read("word/styles.xml") == before.read("word/styles.xml"), "arabic styles.xml byte-identical to baseline")

# English: LTR throughout, new code is live.
code, after, before = convert("english")
xml = after.read("word/document.xml")
ps = [p for p in paragraphs(xml) if text(p).strip()]
ltr = sum(is_ltr(p) for p in ps)
check(code == 200 and ltr == len(ps) and b"w:bidi" not in xml and b"w:rtl" not in xml,
      f"english: HTTP {code}, LTR paragraphs {ltr}/{len(ps)}, w:bidi count={xml.count(b'w:bidi')}, w:rtl count={xml.count(b'w:rtl')}")

# Mixed: Arabic paragraphs byte-identical, English ones LTR, section still RTL.
code, after, before = convert("mixed")
xml = after.read("word/document.xml")
b_ps, a_ps = paragraphs(before.read("word/document.xml")), paragraphs(xml)
same_texts = [text(p) for p in b_ps] == [text(p) for p in a_ps]
arabic_pairs = [(b, a) for b, a in zip(b_ps, a_ps) if AR.search(text(b))]
arabic_same = sum(etree.tostring(a) == etree.tostring(b) for b, a in arabic_pairs)
english = [p for p in a_ps if re.search(r"[A-Za-z]", text(p)) and not AR.search(text(p))]
section_rtl = etree.fromstring(xml).find(".//w:body/w:sectPr/w:bidi", NS) is not None
check(code == 200 and same_texts, f"mixed: HTTP {code}, same text as baseline={same_texts}")
check(arabic_same == len(arabic_pairs) > 0, f"mixed: Arabic paragraphs byte-identical {arabic_same}/{len(arabic_pairs)}")
check(all(is_ltr(p) for p in english) and english, f"mixed: English paragraphs LTR {sum(is_ltr(p) for p in english)}/{len(english)}; section still RTL={section_rtl}")

lines.append(f"{failures} failure(s)")
print("\n".join(lines))
print("::notice title=Word after deploy::" + "%0A".join(lines))
