"""PDF -> Excel for bank statements: columns rebuilt from the PDF's own text
layer (text_table.py), so debit and credit stay two columns.

The statement PDFs in fixtures/text_tables are real LibreOffice exports
(see make_fixtures.py); each has a .json with the cells it should give.
"""
from __future__ import annotations

import glob
import json
import os

import openpyxl
import pytest

import text_table
from xlsx_builder import classify_numeric_cell

HERE = os.path.dirname(os.path.abspath(__file__))
FIX = os.path.join(HERE, "fixtures", "text_tables")


def _truth(name):
    if name.startswith("statement"):
        d = json.load(open(os.path.join(FIX, "statement-truth.json"), encoding="utf-8"))
    else:
        d = json.load(open(os.path.join(FIX, name + ".json"), encoding="utf-8"))
    return d["header"], d["rows"]


def _norm(v):
    if v is None or v == "":
        return ""
    if isinstance(v, (int, float)):
        return round(float(v), 2)
    if "/" in v or v.count("-") > 1:  # a date stays text
        return v.strip()
    k = classify_numeric_cell(v)
    return round(float(k[0]), 2) if k else v.strip()


STATEMENTS = ["statement", "statement-borders", "stmt_rtl_full", "stmt_ltr_english", "stmt_hindi_digits"]


@pytest.mark.parametrize("name", STATEMENTS)
def test_every_cell_of_the_statement_lands_in_its_own_column(name):
    header, truth = _truth(name)
    content = text_table.extract_tables(os.path.join(FIX, name + ".pdf"))
    assert content is not None
    table = max(content.tables, key=lambda t: len(set(t.rows[0]) & set(header)))
    if name.startswith("statement"):
        # Built from a wide sheet without "fit to page": the balance column
        # is printed on pages 3-4, so it comes out as its own table.
        header, truth = header[:4], [r[:4] for r in truth]
        balance = next(t for t in content.tables if t.rows[0] == ["الرصيد"])
        assert [_norm(r[0]) for r in balance.rows[1:]] == [_norm(r[4]) for r in _truth(name)[1]]
    assert table.rows[0] == header
    assert len(table.rows) - 1 == len(truth)
    for got, want in zip(table.rows[1:], truth):
        assert [_norm(v) for v in got] == [_norm(v) for v in want]


def test_bordered_statement_headers_are_read_cleanly():
    # LibreOffice wrote "التارييخ", "الب يان", "مديين" into the text layer.
    content = text_table.extract_tables(os.path.join(FIX, "statement-borders.pdf"))
    assert content.tables[0].rows[0] == ["التاريخ", "البيان", "مدين", "دائن"]


def test_title_account_line_and_note_are_kept_outside_the_table():
    content = text_table.extract_tables(os.path.join(FIX, "stmt_rtl_full.pdf"))
    assert content.tables[0].preceding_paragraphs == [
        "كشف حساب جاري",
        "رقم الحساب: 1002003004 - الفترة من 2026-09-01 إلى 2026-10-30",
    ]
    assert any("هذا الكشف صادر آليًا" in t for t in content.text_blocks)
    # The running header is kept once as text; "صفحة 1 من 2" is dropped and
    # doesn't stop page 2 (no repeated header) carrying on the same table.
    assert content.text_blocks.count("بنك النيل - فرع المعادي") == 1
    assert len(content.tables) == 1
    assert not any("صفحة" in c for r in content.tables[0].rows for c in r)
    assert not any("صفحة" in t for t in content.text_blocks)


def test_workbook_has_real_numbers_and_separate_debit_credit(tmp_path):
    out = tmp_path / "out.xlsx"
    assert text_table.process_pdf_to_xlsx(os.path.join(FIX, "stmt_rtl_full.pdf"), str(out)) is True
    wb = openpyxl.load_workbook(out)
    ws = wb.worksheets[0]
    assert ws.sheet_view.rightToLeft
    rows = list(ws.iter_rows(values_only=True))
    hi = next(i for i, r in enumerate(rows) if r and "مدين" in r)
    header = list(rows[hi])
    assert header == ["تاريخ العملية", "البيان", "رقم المرجع", "مدين", "دائن", "الرصيد"]
    body = rows[hi + 1:]
    dr, cr, bal = header.index("مدين"), header.index("دائن"), header.index("الرصيد")
    num = (int, float)
    assert all(isinstance(r[bal], num) for r in body)
    assert sum(1 for r in body if isinstance(r[dr], num)) > 10
    assert sum(1 for r in body if isinstance(r[cr], num)) > 10
    assert not any(isinstance(r[dr], num) and isinstance(r[cr], num) for r in body)


@pytest.mark.parametrize("path", sorted(glob.glob(os.path.join(HERE, "fixtures", "*.pdf"))))
def test_other_tables_are_left_to_the_usual_engines(path):
    """Reports, invoices and price lists have no debit/credit pair; they go
    to Document AI exactly as before."""
    assert text_table.extract_tables(path) is None


def test_scanned_page_is_left_to_ocr(tmp_path):
    import fitz

    doc = fitz.open()
    page = doc.new_page()
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 200, 100), False)
    pix.clear_with(200)
    page.insert_image(fitz.Rect(50, 50, 450, 250), pixmap=pix)
    path = tmp_path / "scan.pdf"
    doc.save(path)
    assert text_table.extract_tables(str(path)) is None
    assert text_table.process_pdf_to_xlsx(str(path), str(tmp_path / "x.xlsx")) is False
    assert not (tmp_path / "x.xlsx").exists()


def test_broken_or_locked_files_are_left_alone(tmp_path):
    import fitz

    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n")
    assert text_table.process_pdf_to_xlsx(str(bad), str(tmp_path / "a.xlsx")) is False

    doc = fitz.open(os.path.join(FIX, "statement.pdf"))
    locked = tmp_path / "locked.pdf"
    doc.save(locked, encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="x", owner_pw="y")
    assert text_table.extract_tables(str(locked)) is None


# ── text-layer repairs, on the exact glyph data seen in real exports ──────

def _c(ch, x0, x1, y0=0.0, y1=12.0):
    return {"c": ch, "bbox": (x0, y0, x1, y1)}


def _text(chars):
    return "".join(c["c"] for c in text_table._clean_chars(chars))


def test_two_letter_glyph_stored_second_letter_first():
    # "الإيرادات": lam-alef glyph stored as zero-wide alef, then lam
    lam_alef = [_c("ا", 364.4, 367.4), _c("إ", 364.4, 364.4), _c("ل", 358.1, 364.4), _c("ي", 355.0, 358.1)]
    assert _text(lam_alef) == "الإي"
    # "سبتمبر": zero-wide "ر" on the edge of the "ب" glyph
    assert _text([_c("م", 376.4, 380.8), _c("ر", 376.42, 376.42), _c("ب", 369.5, 376.42)]) == "مبر"


def test_space_standing_in_for_a_letter_and_its_mark():
    # "البيان" written "الب" + space + zero-wide "ي"
    assert _text([_c("ب", 431.1, 434.9), _c(" ", 426.5, 431.1), _c("ي", 426.5, 426.5), _c("ا", 424.6, 427.4)]) == "بيا"
    # "آليًا": the tanween goes after its letter
    chars = [_c("ل", 475.7, 478.2), _c(" ", 472.0, 475.7), _c("ً", 472.0, 472.0), _c("ي", 472.0, 472.0), _c("ا", 470.0, 472.5)]
    assert _text(chars) == "ليًا"


def test_stray_duplicate_and_misplaced_letters():
    # "التاريخ" written with a zero-wide second "ي"
    assert _text([_c("ر", 524.0, 528.2), _c("ي", 520.4, 524.0), _c("ي", 519.3, 519.3), _c("خ", 513.4, 520.4)]) == "ريخ"
    # "جاري": the final "ي" stored at the start of the line
    assert _text([_c("ي", 459.24, 459.24), _c("ج", 472.2, 479.9), _c("ا", 469.0, 472.3), _c("ر", 464.1, 469.0)]) == "جاري"


def _w(text, x0, x1):
    return text_table.Word(x0, 0, x1, 12, text)


def test_cell_reading_order():
    cell = text_table._cell_text
    # drawn: ")" "15,000" "(" left to right, in a right-to-left table
    assert cell([_w(")", 287.8, 292.1), _w("15,000", 291.9, 330.4), _w("(", 330.6, 334.9)], True) == "(15,000)"
    assert cell([_w("3.2%", 403.8, 431.7), _w("-", 431.9, 435.8)], True) == "-3.2%"
    # an Arabic-Indic date with "/" is one left-to-right run
    date = [_w("٢٠٢٦", 465, 487), _w("/", 487, 491), _w("٠٩", 491, 503), _w("/", 503, 507), _w("٠١", 507, 519)]
    assert cell(date, True) == "٢٠٢٦/٠٩/٠١"
    # English stays left to right; Arabic words read from the right
    assert cell([_w("HP", 10, 22), _w("LaserJet", 25, 60), _w("1020", 63, 85)], True) == "HP LaserJet 1020"
    assert cell([_w("آلي", 100, 115), _w("صراف", 118, 140), _w("سحب", 143, 160)], True) == "سحب صراف آلي"


def test_arabic_indic_numbers_inside_words():
    word = text_table._word_text
    # stored from the last digit: "٠٠٠٬٥٢١" is drawn as "١٢٥٬٠٠٠"
    digits = [_c("٠", 631.7, 637.6), _c("٠", 625.8, 631.7), _c("٠", 619.9, 625.8), _c("٬", 616.4, 619.9),
              _c("٥", 610.5, 616.4), _c("٢", 604.6, 610.5), _c("١", 598.7, 604.6)]
    assert word(digits) == "١٢٥٬٠٠٠"
    pct = [_c("٥", 429.7, 433), _c("٫", 426.2, 429.7), _c("٨", 420.2, 426.2), _c("٪", 414.5, 420.2)]
    assert word(pct) == "٨٫٥٪"
