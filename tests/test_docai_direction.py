"""Paragraph direction in Document AI's PDF->Word output.

English text used to come out right-to-left: every paragraph and the page
section were forced RTL. The golden files are production's output from
before the fix (for the Arabic and mixed fixtures); the Arabic document must
stay byte-identical, and in the mixed one every Arabic paragraph must too.
"""
from __future__ import annotations

import os
import re
import zipfile

import pytest
from lxml import etree

import docai
import docai_fixture

FIXTURES = docai_fixture.FIXTURES
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS = {"w": W}
ARABIC = re.compile(r"[؀-ۿ]")


def _build(name: str, tmp_path) -> zipfile.ZipFile:
    ocr, form = docai_fixture.load(name)
    out = tmp_path / f"{name}.docx"
    docai._build_docx_from_ocr(ocr, form, str(out))
    return zipfile.ZipFile(out)


def _golden(filename: str) -> bytes:
    with open(os.path.join(FIXTURES, filename), "rb") as fh:
        return fh.read()


def _paragraphs(document_xml: bytes) -> list:
    return list(etree.fromstring(document_xml).iter(f"{{{W}}}p"))


def _text(p) -> str:
    return "".join(p.xpath(".//w:t/text()", namespaces=NS))


def _is_ltr(p) -> bool:
    jc = p.find("w:pPr/w:jc", NS)
    return (
        p.find("w:pPr/w:bidi", NS) is None
        and not p.findall(".//w:rPr/w:rtl", NS)
        and jc is not None
        and jc.get(f"{{{W}}}val") == "left"
    )


def _section_is_rtl(document_xml: bytes) -> bool:
    return etree.fromstring(document_xml).find(".//w:body/w:sectPr/w:bidi", NS) is not None


# ---------------------------------------------------------------------------
# Arabic: nothing may change.
# ---------------------------------------------------------------------------

def test_arabic_document_xml_is_byte_identical_to_production(tmp_path):
    built = _build("arabic", tmp_path)
    assert built.read("word/document.xml") == _golden("docai_arabic.document.xml")


def test_arabic_styles_xml_is_byte_identical_to_production(tmp_path):
    built = _build("arabic", tmp_path)
    assert built.read("word/styles.xml") == _golden("docai_arabic.styles.xml")


# ---------------------------------------------------------------------------
# English: left-to-right throughout.
# ---------------------------------------------------------------------------

def test_english_document_is_ltr_throughout(tmp_path):
    xml = _build("english", tmp_path).read("word/document.xml")
    texts = [p for p in _paragraphs(xml) if _text(p).strip()]

    assert texts, "fixture produced no paragraphs"
    assert all(_is_ltr(p) for p in texts), [_text(p) for p in texts if not _is_ltr(p)]
    assert not _section_is_rtl(xml)
    assert b"w:bidi" not in xml and b"w:rtl" not in xml


def test_english_numbers_in_tables_are_ltr_too(tmp_path):
    xml = _build("english", tmp_path).read("word/document.xml")
    numbers = [p for p in _paragraphs(xml) if re.fullmatch(r"[\d,.]+", _text(p).strip() or "x")]

    assert numbers
    assert all(_is_ltr(p) for p in numbers)


# ---------------------------------------------------------------------------
# Mixed: English becomes LTR, every Arabic paragraph is untouched.
# ---------------------------------------------------------------------------

def test_mixed_document_arabic_paragraphs_are_byte_identical(tmp_path):
    before = _paragraphs(_golden("docai_mixed.document.xml"))
    after = _paragraphs(_build("mixed", tmp_path).read("word/document.xml"))

    assert [_text(p) for p in before] == [_text(p) for p in after]
    arabic_pairs = [(b, a) for b, a in zip(before, after) if ARABIC.search(_text(b))]
    assert arabic_pairs
    for b, a in arabic_pairs:
        assert etree.tostring(a) == etree.tostring(b), _text(b)


def test_mixed_document_english_text_becomes_ltr(tmp_path):
    xml = _build("mixed", tmp_path).read("word/document.xml")
    english = [p for p in _paragraphs(xml) if re.search(r"[A-Za-z]", _text(p)) and not ARABIC.search(_text(p))]

    assert english
    assert all(_is_ltr(p) for p in english), [_text(p) for p in english if not _is_ltr(p)]


def test_mixed_document_keeps_bare_numbers_and_section_rtl(tmp_path):
    before = _paragraphs(_golden("docai_mixed.document.xml"))
    xml = _build("mixed", tmp_path).read("word/document.xml")
    after = _paragraphs(xml)
    number_pairs = [(b, a) for b, a in zip(before, after) if re.fullmatch(r"[\d,.%]+", _text(b).strip() or "x")]

    assert number_pairs
    for b, a in number_pairs:
        assert etree.tostring(a) == etree.tostring(b), _text(b)
    assert _section_is_rtl(xml)


# ---------------------------------------------------------------------------
# The rule itself.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "text, doc_has_arabic, expected",
    [
        ("المبيعات", True, False),
        ("Invoice INV-2001", True, True),
        ("Total: 55 USD", True, True),
        ("1,250,000", True, False),  # number inside an Arabic document keeps RTL
        ("", True, False),
        ("السعر (USD)", True, False),  # any Arabic letter keeps the paragraph RTL
        ("Invoice INV-2001", False, True),
        ("1,250,000", False, True),  # no Arabic anywhere: everything LTR
    ],
)
def test_is_ltr_text(text, doc_has_arabic, expected):
    assert docai._is_ltr_text(text, doc_has_arabic) is expected
