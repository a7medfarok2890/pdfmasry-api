"""/api/excel-to-pdf: paper size and "Fit to page".

What production showed (December 2026): a sheet set to "Fit to 1 page
wide" came out on one page, but on US Letter (792 x 612) instead of A4. In
an .xlsx, a <pageSetup> without paperSize means Letter, and that is what
openpyxl, Google Sheets exports and US-locale Excel write.
"""
from __future__ import annotations

import asyncio
import io
import shutil
import zipfile

import fitz
import httpx
import openpyxl
import pytest

import main

pytestmark = pytest.mark.skipif(shutil.which("libreoffice") is None, reason="LibreOffice not installed")

A4 = (595, 842)
_ip = iter(range(10, 250))


@pytest.fixture(autouse=True)
def _no_cleanup_wait(monkeypatch):
    async def no_op(*a, **k):
        return None

    monkeypatch.setattr(main, "_delete_job_after_delay", no_op)


def _wide_sheet(fit: bool, paper: int | None = None, orientation: str | None = "landscape") -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.sheet_view.rightToLeft = True
    ws.append(["الفرع"] + [f"شهر {m}" for m in range(1, 13)] + ["الإجمالي"])
    for i, name in enumerate(["القاهرة", "الجيزة", "الإسكندرية", "المنصورة", "أسيوط", "طنطا"]):
        ws.append([name] + [10000 + 37 * i * m for m in range(1, 13)] + [999999])
    if orientation:
        ws.page_setup.orientation = orientation
    if fit:
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
    if paper is not None:
        ws.page_setup.paperSize = paper
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _convert(xlsx: bytes) -> fitz.Document:
    async def go():
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=120) as client:
            r = await client.post(
                "/api/excel-to-pdf",
                files={"file": ("sheet.xlsx", xlsx, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                headers={"X-Real-IP": f"203.0.113.{next(_ip)}"},
            )
            assert r.status_code == 200, r.text
            return (await client.get(r.json()["download_url"])).content

    return fitz.open(stream=asyncio.run(go()), filetype="pdf")


def _size(page) -> tuple[int, int]:
    w, h = round(page.rect.width), round(page.rect.height)
    return (min(w, h), max(w, h))


def test_fit_to_one_page_wide_comes_out_on_one_a4_page():
    pdf = _convert(_wide_sheet(fit=True))
    assert pdf.page_count == 1
    assert _size(pdf[0]) == A4
    assert pdf[0].rect.width > pdf[0].rect.height  # landscape kept


def test_explicit_letter_is_printed_on_a4_too():
    pdf = _convert(_wide_sheet(fit=True, paper=1))
    assert _size(pdf[0]) == A4


def test_other_paper_sizes_are_kept():
    pdf = _convert(_wide_sheet(fit=True, paper=8))  # A3
    assert _size(pdf[0]) == (842, 1191)


def test_landscape_without_a_paper_size_is_a4():
    pdf = _convert(_wide_sheet(fit=False))
    assert all(_size(p) == A4 for p in pdf)


def test_a_sheet_without_any_print_settings_is_a4():
    xlsx = _wide_sheet(fit=False, orientation=None)
    assert b"<pageSetup" not in zipfile.ZipFile(io.BytesIO(xlsx)).read("xl/worksheets/sheet1.xml")
    pdf = _convert(xlsx)
    assert all(_size(p) == A4 for p in pdf)


def test_the_workbook_is_otherwise_untouched():
    """Only paperSize changes: the rest of the sheet XML is byte for byte the same."""
    src = _wide_sheet(fit=True)
    out = main._a4_instead_of_letter(src)
    a, b = zipfile.ZipFile(io.BytesIO(src)), zipfile.ZipFile(io.BytesIO(out))
    assert a.namelist() == b.namelist()
    for name in a.namelist():
        x, y = a.read(name), b.read(name)
        if name == "xl/worksheets/sheet1.xml":
            assert y.replace(b' paperSize="9"', b"") == x
        else:
            assert x == y, name
