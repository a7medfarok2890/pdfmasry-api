"""Word to PDF: Arabic fonts the server does not have.

What production showed (December 2026): Arial became Liberation Sans with the
Arabic letters in DejaVu Sans, and Simplified Arabic and Traditional Arabic
both became DejaVu Sans. The Dockerfile now installs Noto Naskh Arabic, Noto
Sans Arabic, Amiri and Cairo, and fonts/99-pdfmasry-arabic.conf maps each
Windows font to the closest of them. Installing the fonts alone is not
enough: without the mapping LibreOffice still picks DejaVu Sans.

The conversion tests run where those fonts and the mapping are installed (the
Docker image, or a machine set up the same way) and are skipped elsewhere.
"""
from __future__ import annotations

import asyncio
import io
import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET

import fitz
import httpx
import pytest

import main

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONF = os.path.join(ROOT, "fonts", "99-pdfmasry-arabic.conf")
_ip = iter(range(10, 250))


def _installed(family: str) -> bool:
    if shutil.which("fc-list") is None:
        return False
    out = subprocess.run(["fc-list", ":", "family"], capture_output=True, text=True).stdout
    return any(family in line.split(",") for line in out.splitlines())


needs_fonts = pytest.mark.skipif(
    shutil.which("libreoffice") is None
    or not all(_installed(f) for f in ("Noto Naskh Arabic", "Noto Sans Arabic", "Amiri", "Cairo")),
    reason="the Arabic fonts the Dockerfile installs are not installed here",
)


@pytest.fixture(autouse=True)
def _no_cleanup_wait(monkeypatch):
    async def no_op(*a, **k):
        return None

    monkeypatch.setattr(main, "_delete_job_after_delay", no_op)


def _docx(font: str) -> bytes:
    import docx  # noqa: PLC0415
    from docx.oxml.ns import qn  # noqa: PLC0415

    d = docx.Document()
    for text, bold in [("تقرير المبيعات الشهري", True), ("يعرض هذا التقرير مبيعات الفروع خلال شهر نوفمبر، وارتفع الإجمالي.", False)]:
        p = d.add_paragraph()
        p._p.get_or_add_pPr().append(p._p.makeelement(qn("w:bidi"), {}))
        r = p.add_run(text)
        r.bold = bold
        rpr = r._r.get_or_add_rPr()
        fonts = rpr.get_or_add_rFonts()
        for attr in ("w:ascii", "w:hAnsi", "w:cs"):
            fonts.set(qn(attr), font)
        rpr.append(rpr.makeelement(qn("w:rtl"), {}))
        if bold:
            rpr.append(rpr.makeelement(qn("w:bCs"), {}))
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def _pdf_fonts(docx_bytes: bytes) -> set[str]:
    async def go():
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=120) as client:
            r = await client.post(
                "/api/word-to-pdf",
                files={"file": ("doc.docx", docx_bytes, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
                headers={"X-Real-IP": f"192.0.2.{next(_ip)}"},
            )
            assert r.status_code == 200, r.text
            return (await client.get(r.json()["download_url"])).content

    pdf = fitz.open(stream=asyncio.run(go()), filetype="pdf")
    names = {re.sub(r"^[A-Z]{6}\+", "", f[3]) for page in pdf for f in page.get_fonts()}
    assert all(f[1] != "Type3" for page in pdf for f in page.get_fonts()), "a font was turned into Type 3 shapes"
    return names


@needs_fonts
@pytest.mark.parametrize(
    "word_font, expected",
    [
        ("Simplified Arabic", {"NotoNaskhArabic-Regular", "NotoNaskhArabic-Bold"}),
        ("Traditional Arabic", {"Amiri-Regular", "Amiri-Bold"}),
        ("Arial", {"NotoSansArabic-Regular", "NotoSansArabic-Bold"}),
        ("Cairo", {"Cairo-Regular", "Cairo-Bold"}),
    ],
)
def test_arabic_text_is_drawn_in_the_mapped_font_not_dejavu(word_font, expected):
    fonts = _pdf_fonts(_docx(word_font))
    assert expected <= fonts, fonts
    assert not any(f.startswith("DejaVu") for f in fonts), fonts


def test_the_mapping_file_is_valid_and_names_only_fonts_the_image_installs():
    root = ET.parse(CONF).getroot()
    preferred = {f.text for alias in root.iter("alias") for f in alias.find("prefer").iter("family")}
    preferred |= {s.text for edit in root.iter("edit") for s in edit.iter("string")}
    dockerfile = open(os.path.join(ROOT, "Dockerfile"), encoding="utf-8").read()
    provided_by = {
        "Noto Naskh Arabic": "fonts-noto-core",
        "Noto Sans Arabic": "fonts-noto-core",
        "Amiri": "fonts-hosny-amiri",
        "Liberation Sans": "libreoffice",  # fonts-liberation comes with it
        "Liberation Serif": "libreoffice",
        "DejaVu Sans": "libreoffice",
        "Carlito": "libreoffice",
    }
    for family in preferred:
        assert family in provided_by and provided_by[family] in dockerfile, family
    assert "99-pdfmasry-arabic.conf" in dockerfile
    assert "Cairo-Regular.ttf" in dockerfile and "Cairo-Bold.ttf" in dockerfile
