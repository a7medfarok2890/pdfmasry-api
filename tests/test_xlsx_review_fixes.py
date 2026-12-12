"""PDF -> Excel review fixes.

Fixtures (made with LibreOffice from Word documents, like real users' files):
  xlsx_rtl_arabic.pdf          Arabic report, right-to-left table: amounts,
                               percentages, accounting negatives, Arabic-Indic
                               digits, phones, a total row.
  xlsx_rtl_arabic_wrapped.pdf  the same in portrait: long cells wrap.
  xlsx_rtl_mixed.pdf           Arabic/English invoice with currency labels.
  xlsx_multipage_english.pdf   a 90-row English table over three pages.
"""
from __future__ import annotations

import os

import openpyxl
import pytest
from google.cloud import documentai

import docai
import xlsx_builder as xb

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")
Doc = documentai.Document


def _workbook(name, tmp_path):
    content = xb.extract_structured_content(os.path.join(FIXTURES, name))
    out = tmp_path / "out.xlsx"
    xb.build_workbook(content).save(out)
    return openpyxl.load_workbook(out)


def _table_rows(ws):
    """Rows from the header down (title/intro rows above it skipped)."""
    rows = [[c.value for c in r] for r in ws.iter_rows()]
    start = next(i for i, r in enumerate(rows) if sum(1 for v in r if v not in (None, "")) >= 3)
    return rows[start:]


def _column(rows, header):
    j = rows[0].index(header)
    return [r[j] for r in rows[1:]]


# ── 1. Document AI: different tables are never merged into one sheet ────

def test_docai_two_different_tables_on_consecutive_pages_stay_separate(tmp_path):
    from docai_fixture import load

    _ocr, form = load("arabic")
    out = tmp_path / "out.xlsx"
    docai._build_xlsx_from_form(form, out)
    wb = openpyxl.load_workbook(out)

    assert wb.sheetnames == ["جدول 1", "جدول 2"]
    regions, months = (_table_rows(wb[n]) for n in wb.sheetnames)
    assert regions[0][0] == "المنطقة" and len(regions) == 6
    assert months[0][0] == "الشهر" and len(months) == 10
    assert all(r[0] != "الشهر" for r in regions)  # the 2nd header is not a data row


_BAND = 0.03


def _layout(parts, text, y0, y1):
    start = sum(len(p) for p in parts)
    parts.append(text + "\n")
    return Doc.Page.Layout(
        text_anchor=Doc.TextAnchor(text_segments=[Doc.TextAnchor.TextSegment(start_index=start, end_index=start + len(text))]),
        bounding_poly=documentai.BoundingPoly(
            normalized_vertices=[documentai.NormalizedVertex(x=0.1, y=y0), documentai.NormalizedVertex(x=0.9, y=y1)]
        ),
    )


def _form_document(pages):
    """pages: list of lists of ("para", text) / ("table", rows), top to bottom."""
    parts, out_pages = [], []
    for blocks in pages:
        y, paragraphs, tables = 0.05, [], []
        for kind, data in blocks:
            if kind == "para":
                paragraphs.append(Doc.Page.Paragraph(layout=_layout(parts, data, y, y + _BAND)))
                y += _BAND * 1.5
            else:
                top = y
                rows = []
                for row in data:
                    cells = [Doc.Page.Table.TableCell(layout=_layout(parts, c, y, y + _BAND)) for c in row]
                    rows.append(Doc.Page.Table.TableRow(cells=cells))
                    y += _BAND
                tables.append(
                    Doc.Page.Table(
                        layout=_layout(parts, "", top, y), header_rows=rows[:1], body_rows=rows[1:]
                    )
                )
                y += _BAND
        out_pages.append(Doc.Page(paragraphs=paragraphs, tables=tables))
    return Doc(text="".join(parts), pages=out_pages)


HEAD = ["Item", "Qty", "Price"]
PAGE1 = [HEAD, ["Pens", "10", "1,500"], ["Paper", "20", "2,250"]]
PAGE2_DATA = [["Ink", "5", "900"], ["Clips", "40", "120"]]


def _sheets(document, tmp_path):
    out = tmp_path / "out.xlsx"
    docai._build_xlsx_from_form(document, out)
    wb = openpyxl.load_workbook(out)
    return {name: _table_rows(wb[name]) for name in wb.sheetnames}


def test_docai_table_continuing_on_the_next_page_is_merged(tmp_path):
    doc = _form_document([[("table", PAGE1)], [("table", PAGE2_DATA)]])
    sheets = _sheets(doc, tmp_path)
    assert list(sheets) == ["Table 1"]
    assert [r[0] for r in sheets["Table 1"]] == ["Item", "Pens", "Paper", "Ink", "Clips"]


def test_docai_repeated_header_is_merged_once(tmp_path):
    doc = _form_document([[("table", PAGE1)], [("table", [HEAD] + PAGE2_DATA)]])
    sheets = _sheets(doc, tmp_path)
    assert [r[0] for r in sheets["Table 1"]] == ["Item", "Pens", "Paper", "Ink", "Clips"]


def test_docai_heading_above_the_next_table_starts_a_new_sheet(tmp_path):
    doc = _form_document([[("table", PAGE1)], [("para", "Second quarter"), ("table", PAGE2_DATA)]])
    assert list(_sheets(doc, tmp_path)) == ["Table 1", "Table 2"]


def test_docai_total_line_under_the_first_table_starts_a_new_sheet(tmp_path):
    doc = _form_document([[("table", PAGE1), ("para", "Total: 3,750")], [("table", PAGE2_DATA)]])
    assert list(_sheets(doc, tmp_path)) == ["Table 1", "Table 2"]


def test_docai_running_page_header_does_not_block_a_real_continuation(tmp_path):
    doc = _form_document(
        [[("para", "Nile Co. - Annual report"), ("table", PAGE1)], [("para", "Nile Co. - Annual report"), ("table", PAGE2_DATA)]]
    )
    assert list(_sheets(doc, tmp_path)) == ["Table 1"]


# ── 2. Numbers: currency, percent, Arabic-Indic digits, negatives ────────

@pytest.mark.parametrize(
    "raw,value,fmt",
    [
        ("EGP 13,950", 13950, '"EGP" #,##0'),
        ("1,500 ج.م", 1500, '#,##0 "ج.م"'),
        ("$1,200.50", 1200.5, '"$" #,##0.00'),
        ("12.5%", 0.125, "0.0%"),
        ("7.25%", 0.0725, "0.00%"),
        ("15 %", 0.15, "0%"),
        ("% 15", 0.15, "0%"),  # mirrored by right-to-left extraction
        ("١٢٥٬٠٠٠", 125000, "#,##0"),
        ("٩٨", 98, "#,##0"),
        ("٨٫٥٪", 0.085, "0.0%"),
        ("(15,000)", -15000, "#,##0;(#,##0)"),
        (")15,000(", -15000, "#,##0;(#,##0)"),  # mirrored
        ("-3.2%", -0.032, "0.0%"),
        ("3.2%-", -0.032, "0.0%"),  # mirrored
        ("(5%)", -0.05, "0%;(0%)"),
        ("(EGP 1,000)", -1000, '"EGP" #,##0;("EGP" #,##0)'),
        ("2026", 2026, "0"),  # a year keeps its look, no "2,026"
    ],
)
def test_amounts_become_real_numbers_with_their_label_as_format(raw, value, fmt):
    got = xb.classify_numeric_cell(raw)
    assert got is not None
    assert got[0] == pytest.approx(value)
    assert got[1] == fmt


@pytest.mark.parametrize("raw", ["01012345678", "٠١٠١٢٣٤٥٦٧٨", "INV-1001", "2026-12-01", "125000", "0123 ج.م"])
def test_phones_codes_and_dates_stay_text(raw):
    assert xb.classify_numeric_cell(raw) is None


def test_long_plain_integer_converts_only_inside_an_amount_column(tmp_path):
    block = xb.TableBlock(rows=[["Branch", "Sales", "Phone"], ["A", "1,250,000", "01012345678"], ["B", "125000", "01198765432"], ["C", "875,500", "01234567890"]])
    wb = openpyxl.Workbook()
    xb.write_table_block(wb.active, block, rtl=False)
    ws = wb.active
    assert ws["B3"].value == 125000
    assert ws["C3"].value == "01198765432"


# ── 3. Right-to-left sheets look like the PDF (never mirrored) ───────────

def test_arabic_rtl_table_reads_like_the_pdf(tmp_path):
    ws = _workbook("xlsx_rtl_arabic.pdf", tmp_path)["جدول 1"]
    rows = _table_rows(ws)
    assert ws.sheet_view.rightToLeft is True
    # Column A is shown on the right: it must be the PDF's first column.
    assert rows[0] == ["المنطقة", "المبيعات (ج.م)", "عدد العملاء", "نسبة النمو", "الهامش", "الهاتف", "ملاحظات"]
    assert rows[1][0] == "القاهرة"


def test_english_table_stays_left_to_right_and_complete(tmp_path):
    wb = _workbook("xlsx_multipage_english.pdf", tmp_path)
    ws = wb["Table 1"]
    rows = _table_rows(ws)
    assert ws.sheet_view.rightToLeft is False
    assert rows[0][:3] == ["Product", "SKU", "Units"]
    assert len(rows) == 92  # header + 90 products + total, over 3 pages
    units = _column(rows, "Units")
    assert sum(units[:-1]) == units[-1]


def test_english_table_inside_an_arabic_document_stays_left_to_right():
    wb = xb.build_workbook(
        xb.DocumentContent(
            tables=[
                xb.TableBlock(rows=[["المنطقة", "المبيعات", "الهامش"], ["القاهرة", "1,000", "5%"]], physical_order=True),
                xb.TableBlock(rows=[["Item", "Qty"], ["Pens", "3"]], physical_order=True),
            ]
        )
    )
    ar, en = wb.worksheets
    assert ar.sheet_view.rightToLeft is True and ar["A1"].value == "الهامش"
    assert en.sheet_view.rightToLeft is False and en["A1"].value == "Item"


# ── 4. Sums add up, and nothing is lost or scrambled ─────────────────────

def test_arabic_columns_add_up_to_the_printed_total(tmp_path):
    rows = _table_rows(_workbook("xlsx_rtl_arabic.pdf", tmp_path)["جدول 1"])
    for header, total in [("المبيعات (ج.م)", 2439751.25), ("عدد العملاء", 730), ("الهامش", 9549.75)]:
        col = _column(rows, header)
        assert all(isinstance(v, (int, float)) for v in col), (header, col)
        assert sum(col[:-1]) == pytest.approx(total), header
        assert col[-1] == pytest.approx(total)


def test_arabic_text_has_no_swapped_lam_alef_or_mirrored_brackets(tmp_path):
    wb = _workbook("xlsx_rtl_arabic.pdf", tmp_path)
    text = " ".join(str(c.value) for ws in wb for r in ws.iter_rows() for c in r if isinstance(c.value, str))
    for good in ["ملاحظات", "العملاء", "المبيعات (ج.م)", "الإسكندرية", "تقرير المبيعات حسب المنطقة 2026", "كود INV-1001"]:
        assert good in text, good
    for bad in ["مالحظات", "العمالء", ")ج.م", "2026 تقرير"]:
        assert bad not in text, bad


def test_mixed_invoice_currency_column_adds_up(tmp_path):
    rows = _table_rows(_workbook("xlsx_rtl_mixed.pdf", tmp_path)["جدول 1"])
    assert rows[0][0] == "البند"
    col = _column(rows, "الإجمالي (ج.م)")
    assert sum(col[:-1]) == pytest.approx(30120.75)
    discount = _column(rows, "الخصم")
    assert discount[:4] == [pytest.approx(0.10), pytest.approx(0.15), pytest.approx(-0.05), 0]
    assert "كابلات" in [r[0] for r in rows]


def test_wrapped_cells_keep_word_order_and_numbers(tmp_path):
    rows = _table_rows(_workbook("xlsx_rtl_arabic_wrapped.pdf", tmp_path)["جدول 1"])
    notes = _column(rows, "ملاحظات")
    assert "رقم بدون فواصل" in notes
    sales = _column(rows, "المبيعات (ج.م)")
    assert sales[-1] == pytest.approx(2439751.25)
    assert _column(rows, "الهاتف")[0] == "01012345678"


def test_paragraphs_and_list_items_each_get_their_own_cell():
    lines = [
        "هذه فقرة طويلة تشرح نتائج الربع الأول بالتفصيل وتستمر على أكثر من سطر واحد في",
        "الملف الأصلي حتى تنتهي هنا.",
        "هذه فقرة ثانية طويلة تشرح نتائج الربع الثاني بالتفصيل وتستمر على أكثر من سطر في",
        "الملف حتى نهايتها.",
        "التوصيات",
        "1. زيادة الاستثمار في قناة البيع الإلكتروني.",
        "2. مراجعة تكاليف الشحن للفروع الإقليمية.",
    ]
    paragraphs = xb._group_into_paragraphs(lines)
    assert len(paragraphs) == 5
    assert paragraphs[0].endswith("حتى تنتهي هنا.")
    assert paragraphs[3].startswith("1.") and paragraphs[4].startswith("2.")
