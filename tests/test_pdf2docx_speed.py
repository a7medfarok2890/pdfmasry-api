"""pdf2docx_speed: the same docx as plain pdf2docx, including tables with merged cells."""
from __future__ import annotations

import hashlib
import subprocess
import sys
import textwrap
import zipfile
from pathlib import Path

import pymupdf
import pytest

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures"


def _merged_cells_pdf(path: Path, pages: int = 2) -> None:
    """Tables with a header over 3 columns and a cell over 3 rows: pdf2docx merges both."""
    doc = pymupdf.open()
    rows, cols, x0, y0, w, h = 8, 5, 60, 80, 95, 40
    for p in range(pages):
        page = doc.new_page()
        for t in range(2):
            oy = y0 + t * (rows * h + 40)
            xs = [x0 + i * w for i in range(cols + 1)]
            ys = [oy + j * h for j in range(rows + 1)]
            for j, y in enumerate(ys):
                page.draw_line((xs[1] if j in (3, 4) else xs[0], y), (xs[-1], y), width=0.8)
            for i, x in enumerate(xs):
                page.draw_line((x, ys[1] if i in (1, 2) else ys[0]), (x, ys[-1]), width=0.8)
            page.insert_text((xs[0] + 6, ys[0] + 25), f"Header {p}-{t} over three columns", fontsize=10)
            page.insert_text((xs[0] + 6, ys[3] + 25), "Merged rows", fontsize=10)
            for j in range(rows):
                for i in range(cols):
                    if (j == 0 and i < 3) or (2 <= j <= 4 and i == 0):
                        continue
                    page.insert_text((xs[i] + 6, ys[j] + 25), f"{p}.{t}.{j}.{i}", fontsize=10)
    doc.save(path)


def _convert(pdf: Path, out: Path, fast: bool) -> bytes:
    # A separate process each time: install() changes pdf2docx for the whole process.
    code = textwrap.dedent(f"""
        import logging, sys
        logging.disable(logging.CRITICAL)
        sys.path.insert(0, {str(ROOT)!r})
        if {fast!r}:
            import pdf2docx_speed; pdf2docx_speed.install(); pdf2docx_speed.install()
        from pdf2docx import Converter
        cv = Converter({str(pdf)!r}); cv.convert({str(out)!r}); cv.close()
    """)
    subprocess.run([sys.executable, "-c", code], check=True, capture_output=True, timeout=240)
    with zipfile.ZipFile(out) as z:
        return b"".join(z.read(n) for n in sorted(z.namelist()) if n != "docProps/core.xml")


@pytest.mark.parametrize("name", ["merged", "sales_report_ar.pdf", "xlsx_rtl_arabic_wrapped.pdf", "english_table.pdf"])
def test_same_docx_as_plain_pdf2docx(tmp_path, name):
    if name == "merged":
        pdf = tmp_path / "merged.pdf"
        _merged_cells_pdf(pdf)
    else:
        pdf = FIXTURES / name
    plain = _convert(pdf, tmp_path / "plain.docx", fast=False)
    fast = _convert(pdf, tmp_path / "fast.docx", fast=True)
    assert hashlib.sha256(fast).hexdigest() == hashlib.sha256(plain).hexdigest()
    if name == "merged":
        xml = zipfile.ZipFile(tmp_path / "fast.docx").read("word/document.xml")
        assert xml.count(b"<w:gridSpan") >= 2 and xml.count(b"<w:vMerge") >= 6


def test_other_tables_are_untouched():
    """Outside pdf2docx's table step a python-docx table is never cached."""
    import pdf2docx_speed
    from docx import Document
    from docx.table import Table

    pdf2docx_speed.install()
    table = Document().add_table(rows=3, cols=3)
    assert type(table) is Table
    first = table.cell(0, 0)
    table.cell(0, 0).merge(table.cell(0, 2))
    assert table.cell(0, 2)._tc is table.cell(0, 0)._tc and first._tc is table.cell(0, 0)._tc
    assert "_pdfmasry_cells" not in table.__dict__
