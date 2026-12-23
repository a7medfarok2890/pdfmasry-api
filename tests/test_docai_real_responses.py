"""PDF -> Excel through Document AI, tested on REAL Form Parser responses.

tests/fixtures/docai_raw/*.json are Google's responses for the test PDFs in
tests/fixtures (captured with the manual "Capture raw Document AI
responses" workflow, trimmed to text, tables, paragraphs and tokens). What
they showed, and what these tests pin down:
  - cells come left to right as drawn, so an Arabic table came out mirrored;
  - the header and the first data row of a right-to-left table came fused
    into one 13-cell row;
  - a duplicated cell shifted a row of the English table by one column;
  - a 6-column table came back with rows of 4/8/11/13 cells and the
    sentence under it pulled in as one more row.
Known reading errors in Google's own text: "٨٫٥٪" read as "۸۵" (not fixable
here: the number lost a character), and "كود INV-1001" read as
"INV-1001کود" (the Persian letters and digits are now replaced, see
test_arabic_script_cleanup.py).
"""
from __future__ import annotations

import os

import openpyxl
import pytest
from google.cloud import documentai

import docai

RAW = os.path.join(os.path.dirname(__file__), "fixtures", "docai_raw")


def _workbook(name, tmp_path):
    with open(os.path.join(RAW, f"{name}.json"), encoding="utf-8") as fh:
        doc = documentai.Document.from_json(fh.read(), ignore_unknown_fields=True)
    out = tmp_path / f"{name}.xlsx"
    docai._build_xlsx_from_form(doc, out)
    return openpyxl.load_workbook(out)


def _rows(ws):
    return [[c.value for c in r] for r in ws.iter_rows()]


def _column(rows, header):
    j = rows[0].index(header)
    return [r[j] for r in rows[1:]]


AR_HEADER = ["المنطقة", "المبيعات (ج.م)", "عدد العملاء", "نسبة النمو", "الهامش", "الهاتف", "ملاحظات"]


@pytest.mark.parametrize("name", ["xlsx_rtl_arabic", "xlsx_rtl_arabic_wrapped"])
def test_arabic_table_is_rebuilt_in_reading_order_with_totals_that_add_up(name, tmp_path):
    wb = _workbook(name, tmp_path)
    assert wb.sheetnames == ["جدول 1"]
    ws = wb["جدول 1"]
    rows = _rows(ws)
    assert ws.sheet_view.rightToLeft is True
    # The fused header/first row is split back, and column A (shown on the
    # right) is the PDF's first column, so the sheet is not mirrored.
    assert rows[0][:5] == AR_HEADER[:5]
    assert rows[1][0] == "القاهرة"
    assert len(rows) == 7  # header + 5 regions + total, no stray rows
    for header, total in [("المبيعات (ج.م)", 2439751.25), ("عدد العملاء", 730), ("الهامش", 9549.75)]:
        col = _column(rows, header)
        assert all(isinstance(v, (int, float)) for v in col), (header, col)
        assert sum(col[:-1]) == pytest.approx(total), header
        assert col[-1] == pytest.approx(total), header
    margins = _column(rows, "الهامش")
    assert margins[0] == -15000  # "(15,000)" is a real negative number


def test_arabic_phone_numbers_stay_text(tmp_path):
    rows = _rows(_workbook("xlsx_rtl_arabic", tmp_path)["جدول 1"])
    assert _column(rows, "الهاتف")[:5] == ["01012345678", "01198765432", "01234567890", "01555555555", "01066666666"]


def test_mixed_invoice_is_in_reading_order_and_currency_adds_up(tmp_path):
    ws = _workbook("xlsx_rtl_mixed", tmp_path)["جدول 1"]
    rows = _rows(ws)
    assert ws.sheet_view.rightToLeft is True
    assert rows[0] == ["البند", "Item", "الكمية", "Price (USD)", "الخصم", "الإجمالي (ج.م)"]
    total = _column(rows, "الإجمالي (ج.م)")
    assert sum(total[:-1]) == pytest.approx(30120.75)
    assert ws["F2"].number_format == '"EGP" #,##0'
    assert _column(rows, "الخصم")[:4] == [pytest.approx(0.10), pytest.approx(0.15), pytest.approx(-0.05), 0]


def test_english_three_page_table_is_one_complete_sheet(tmp_path):
    wb = _workbook("xlsx_multipage_english", tmp_path)
    assert wb.sheetnames == ["Table 1"]
    ws = wb["Table 1"]
    rows = _rows(ws)
    assert ws.sheet_view.rightToLeft is False
    assert rows[0] == ["Product", "SKU", "Units", "Unit Price", "Revenue", "Share", "Change", "Date"]
    assert len(rows) == 92
    assert all(len([v for v in r if v is not None]) >= 7 for r in rows[1:-1])  # no shifted rows
    units = _column(rows, "Units")
    assert sum(units[:-1]) == units[-1] == 174612
    assert sum(_column(rows, "Revenue")[:-1]) == pytest.approx(72084492.58)


def test_arabic_report_monthly_table_joins_across_pages_without_its_footer(tmp_path):
    wb = _workbook("sales_report_ar", tmp_path)
    assert wb.sheetnames == ["جدول 1", "جدول 2", "نص"]
    rows = _rows(wb["جدول 2"])
    assert len(rows) == 62  # header + 60 months/products + total
    assert rows.count(rows[0]) == 1
    totals = _column(rows, "الإجمالي")
    assert sum(totals[:-1]) == totals[-1] == 1050000
    footer = [c.value for c in wb["نص"]["A"] if c.value]
    assert footer == ["تم إعداد هذا التقرير بواسطة إدارة المالية ، وأي استفسار يُرجى التواصل عبر البريد الإلكتروني"]


@pytest.mark.parametrize("name,header", [("english_table", ["Region", "Revenue", "Growth"]), ("from_excel", ["Category", "Amount", "Change"])])
def test_small_english_tables_unchanged(name, header, tmp_path):
    rows = _rows(_workbook(name, tmp_path)["Table 1"])
    assert rows[0] == header
    assert isinstance(rows[1][1], (int, float))


# ── The glitches seen in real responses, rebuilt with real positions ─────

Doc = documentai.Document


def _geo_document(rows, col_x):
    """rows: list of Document AI rows, each a list of (text, column, line)
    where line 0/1 is the visual line the cell sits on (to fuse two rows,
    as Document AI did). col_x: left edge of each column."""
    parts = []

    def layout(text, x0, x1, y0, y1):
        start = sum(len(p) for p in parts)
        parts.append(text + "\n")
        return Doc.Page.Layout(
            text_anchor=Doc.TextAnchor(text_segments=[Doc.TextAnchor.TextSegment(start_index=start, end_index=start + len(text))]),
            bounding_poly=documentai.BoundingPoly(normalized_vertices=[
                documentai.NormalizedVertex(x=x0, y=y0), documentai.NormalizedVertex(x=x1, y=y1)]),
        )

    out_rows, y = [], 0.2
    for row in rows:
        cells = []
        for text, col, line in row:
            lines = text.count("\n") + 1
            top = y + line * 0.02
            cells.append(Doc.Page.Table.TableCell(layout=layout(text, col_x[col], col_x[col] + 0.08, top, top + 0.012 * lines)))
        out_rows.append(Doc.Page.Table.TableRow(cells=cells))
        y += 0.02 * (1 + max(line for _t, _c, line in row))
    table = Doc.Page.Table(layout=layout("", 0.05, 0.95, 0.2, y), header_rows=out_rows[:1], body_rows=out_rows[1:])
    return Doc(text="".join(parts), pages=[Doc.Page(tables=[table])])


def test_fused_header_duplicate_cell_and_split_percent_are_repaired(tmp_path):
    x = [0.1, 0.3, 0.5, 0.7]  # left to right as drawn; the table is Arabic, so read from the right
    rows = [
        # header fused with the first data row (two visual lines in one row)
        [("ملاحظات", 0, 0), ("ممتاز", 0, 1), ("النسبة\n12.5%", 1, 0), ("المبلغ", 2, 0), ("1,250", 2, 1), ("المنطقة", 3, 0), ("القاهرة", 3, 1)],
        # a duplicated cell
        [("جيد", 0, 0), ("3.2\n%", 1, 0), ("3.2\n%", 1, 0), ("750", 2, 0), ("الجيزة", 3, 0)],
        # "%" split into its own cell
        [("مقبول", 0, 0), ("-1.5\n%", 1, 0), ("%", 1, 0), ("500", 2, 0), ("أسوان", 3, 0)],
    ]
    out = tmp_path / "out.xlsx"
    docai._build_xlsx_from_form(_geo_document(rows, x), out)
    got = _rows(openpyxl.load_workbook(out)["جدول 1"])
    assert got[0] == ["المنطقة", "المبلغ", "النسبة", "ملاحظات"]
    assert got[1] == ["القاهرة", 1250, pytest.approx(0.125), "ممتاز"]
    assert got[2] == ["الجيزة", 750, pytest.approx(0.032), "جيد"]
    assert got[3] == ["أسوان", 500, pytest.approx(-0.015), "مقبول"]
