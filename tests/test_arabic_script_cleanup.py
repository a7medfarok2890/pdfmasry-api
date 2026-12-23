"""Persian look-alikes and misread digits in Document AI output.

What production showed (December 2026):
  - PDF -> Word: "٢٠٢٦" in the PDF came back as "۲۰۲٦" — three Persian digits
    and one Arabic one. Same on screen, but search and comparison fail.
  - PDF -> Word / Excel: Arabic words came back with the Persian yeh "ی" and
    keheh "ک": "مدین", "تحویل", "آلی", "تکالیف", "کود".
  - PDF -> Excel: in a table of Arabic-Indic numbers, "٥" came back as 0.

The real Form Parser responses in fixtures/docai_raw show the same thing
("١٢٥٬٠٠٠" read as "۱۲۵٬۰۰۰", "كود" as "کود"), so those tests run on them.
"""
from __future__ import annotations

import os

import fitz
import openpyxl
import pytest
from docx import Document as DocxDocument
from google.cloud import documentai

import docai
from tests import docai_fixture

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")
RAW = os.path.join(FIXTURES, "docai_raw")
PERSIAN = set("۰۱۲۳۴۵۶۷۸۹یک")


def _raw(name: str) -> documentai.Document:
    with open(os.path.join(RAW, f"{name}.json"), encoding="utf-8") as fh:
        return documentai.Document.from_json(fh.read(), ignore_unknown_fields=True)


def _cells(path) -> list:
    wb = openpyxl.load_workbook(path)
    return [c.value for ws in wb for row in ws.iter_rows() for c in row if c.value is not None]


def _fake_pdf(tmp_path):
    path = tmp_path / "in.pdf"
    doc = fitz.open()
    doc.new_page()
    doc.save(path)
    return str(path)


# ── the normaliser itself ────────────────────────────────────────────────

@pytest.mark.parametrize(
    "seen, expected",
    [
        ("فاتورة رقم ۲۰۲٦", "فاتورة رقم ٢٠٢٦"),
        ("مدین", "مدين"),
        ("تحویل صادر", "تحويل صادر"),
        ("سحب صراف آلی", "سحب صراف آلي"),
        ("تکالیف", "تكاليف"),
        ("INV-1001کود", "INV-1001كود"),
        ("۱۲۵٬۰۰۰", "١٢٥٬٠٠٠"),
    ],
)
def test_persian_lookalikes_become_arabic_in_an_arabic_document(seen, expected):
    text = "هذا تقرير عربي. " + seen
    out = docai._arabic_script(text)
    assert out == "هذا تقرير عربي. " + expected
    assert len(out) == len(text)  # one for one: Document AI's text offsets stay valid


def test_alef_maksura_is_left_alone():
    assert docai._arabic_script("على مستوى") == "على مستوى"


def test_a_persian_document_is_left_alone():
    persian = "این گزارش پرداخت چک ماهانه است. تاریخ ۱۴۰۵/۰۱/۰۱"
    assert docai._arabic_script(persian) == persian


def test_english_text_is_left_alone():
    assert docai._arabic_script("Invoice 2026, total 1,500") == "Invoice 2026, total 1,500"


# ── PDF -> Excel on Google's real responses ───────────────────────────────

def test_real_form_parser_response_has_no_persian_letters_in_excel(tmp_path, monkeypatch):
    """Google's real response, with "يحتاج" spelt with the Persian yeh the way
    production returned "مدین" and "تحویل" in a bank statement."""
    doc = _raw("xlsx_rtl_arabic")
    assert "يحتاج" in doc.text and "۱۲۵٬۰۰۰" in doc.text and "کود" in doc.text
    doc.text = doc.text.replace("يحتاج", "یحتاج")
    monkeypatch.setattr(docai, "_guard_page_count", lambda p: None)
    monkeypatch.setattr(docai, "_process_document", lambda p, pid: doc)
    out = tmp_path / "out.xlsx"
    docai.process_pdf_to_xlsx(os.path.join(FIXTURES, "xlsx_rtl_arabic.pdf"), str(out))
    text = " ".join(str(v) for v in _cells(out))
    assert not PERSIAN & set(text), sorted(PERSIAN & set(text))
    assert "كود" in text and "يحتاج متابعة" in text


def test_indic_five_read_as_zero_is_taken_from_the_pdf_text(tmp_path, monkeypatch):
    """hindi_digits_table.pdf: الكمية = ٥ / ٢ / ١٠. Production returned 0 for ٥.
    The fake response puts the misread "0" where Google put it: on the ٥."""
    pdf = os.path.join(FIXTURES, "hindi_digits_table.pdf")
    page = fitz.open(pdf)[0]
    w, h = page.rect.width, page.rect.height
    words = {wd[4]: (wd[0] / w, wd[1] / h, wd[2] / w, wd[3] / h) for wd in page.get_text("words")}
    cells = [["الكمية", words["الكم"]], ["0", words["٥"]], ["٢", words["٢"]], ["١٠", words["٠١"]]]
    monkeypatch.setattr(docai, "_guard_page_count", lambda p: None)
    monkeypatch.setattr(docai, "_process_document", lambda p, pid: _one_column_table(cells))
    out = tmp_path / "out.xlsx"
    docai.process_pdf_to_xlsx(pdf, str(out))
    assert _cells(out) == ["الكمية", 5, 2, 10]


def test_numbers_that_agree_with_the_pdf_are_not_touched(tmp_path, monkeypatch):
    """numerals_mixed.pdf stores "2026" but shows ٢٠٢٦; Google returns what it sees."""
    pdf = os.path.join(FIXTURES, "numerals_mixed.pdf")
    page = fitz.open(pdf)[0]
    w, h = page.rect.width, page.rect.height
    box = next((wd[0] / w, wd[1] / h, wd[2] / w, wd[3] / h) for wd in page.get_text("words") if wd[4] == "2026")
    doc = _one_column_table([["السنة", (0.1, 0.0, 0.2, 0.01)], ["٢٠٢٦", box]])
    docai._digits_from_pdf_text(doc, pdf)
    assert "٢٠٢٦" in doc.text


def test_a_scanned_pdf_without_text_changes_nothing(tmp_path):
    doc = _one_column_table([["الكمية", (0.1, 0.1, 0.2, 0.12)], ["0", (0.1, 0.2, 0.2, 0.22)]])
    before = doc.text
    docai._digits_from_pdf_text(doc, _fake_pdf(tmp_path))
    assert doc.text == before


# ── PDF -> Word ──────────────────────────────────────────────────────────

def test_word_output_has_arabic_digits_and_letters(tmp_path, monkeypatch):
    ocr, form = docai_fixture.load("arabic")
    ocr.text = ocr.text.replace("تكاليف", "تکالیف") + "\nفاتورة رقم ۲۰۲٦\n"
    monkeypatch.setattr(docai, "_guard_page_count", lambda p: None)
    monkeypatch.setattr(docai, "_process_document", lambda p, pid: ocr if pid == "ocr" else form)
    monkeypatch.setattr(docai, "_env", lambda n: "ocr" if n == "GOOGLE_DOCAI_OCR_PROCESSOR_ID" else "form")
    out = tmp_path / "out.docx"
    docai.process_pdf_to_docx(_fake_pdf(tmp_path), str(out))
    text = "\n".join(p.text for p in DocxDocument(out).paragraphs)
    assert not PERSIAN & set(text), sorted(PERSIAN & set(text))


# ── helpers ──────────────────────────────────────────────────────────────

def _one_column_table(cells) -> documentai.Document:
    """A Form Parser response with one table, one cell per row, each cell one
    token, at the given normalized boxes."""
    Doc = documentai.Document
    text, rows, tokens = "", [], []
    for value, (x0, y0, x1, y1) in cells:
        start = len(text)
        text += value + "\n"
        anchor = Doc.TextAnchor(text_segments=[Doc.TextAnchor.TextSegment(start_index=start, end_index=start + len(value))])
        poly = documentai.BoundingPoly(normalized_vertices=[
            documentai.NormalizedVertex(x=x0, y=y0), documentai.NormalizedVertex(x=x1, y=y0),
            documentai.NormalizedVertex(x=x1, y=y1), documentai.NormalizedVertex(x=x0, y=y1),
        ])
        layout = Doc.Page.Layout(text_anchor=anchor, bounding_poly=poly)
        tokens.append(Doc.Page.Token(layout=layout))
        rows.append(Doc.Page.Table.TableRow(cells=[Doc.Page.Table.TableCell(layout=layout)]))
    table = Doc.Page.Table(header_rows=rows[:1], body_rows=rows[1:])
    page = Doc.Page(tables=[table], tokens=tokens, dimension=Doc.Page.Dimension(width=595.3, height=841.9))
    return Doc(text=text, pages=[page])
