"""Repair Arabic text direction after a pdf2docx conversion.

pdf2docx is deliberately kept as the layout engine because it preserves
tables and images well.  Some PDFs produced by browsers, however, store RTL
glyphs in logical order while positioning Arabic-Indic numbers right-to-left.
The resulting DOCX then contains reversed dates and amounts.  This module
uses the original glyph coordinates to restore those numeric tokens, applies
the OOXML RTL flags that Word expects, and recovers invoice total lines that
pdf2docx may discard as overlapping text.
"""
from __future__ import annotations

import os
import re
import unicodedata
import uuid
from collections import Counter
from collections.abc import Iterator

import fitz
import pdfplumber
from bidi.algorithm import get_display
from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.table import _Cell, Table
from docx.text.paragraph import Paragraph


ARABIC_RE = re.compile(r"[\u0600-\u06ff]")
ARABIC_LETTER = r"[\u0621-\u064a]"
ARABIC_MARK = r"[\u064b-\u065f\u0670]"
ARABIC_NUMBER_RE = re.compile(
    r"(?<![\u0660-\u0669])"
    r"[\u0660-\u0669](?:[\u0660-\u0669\u066b\u066c/.,:%+-]*[\u0660-\u0669])?"
    r"(?![\u0660-\u0669])"
)
TOTAL_WORDS = ("الإجمالي", "الاجمالي", "الإجمالى", "المجموع", "المستحق")


def _dedupe_and_order_marks(match: re.Match[str]) -> str:
    """Return one canonically ordered copy of every combining mark."""
    marks = sorted(set(match.group(0)), key=unicodedata.combining)
    return "".join(marks)


def repair_arabic_combining_marks(text: str) -> str:
    """Repair common zero-width glyph artefacts emitted by PyMuPDF.

    Browser-generated PDFs can expose a combining mark immediately before
    its base letter.  A duplicated zero-width glyph may also appear beside
    the visible glyph.  The transformations below are intentionally narrow:
    normal Arabic words with correctly placed marks are left unchanged.
    """
    # A mark at the start of a word belongs to the following base letter.
    text = re.sub(
        rf"(^|[^\u0600-\u06ff])({ARABIC_MARK}+)({ARABIC_LETTER})",
        lambda match: match.group(1) + match.group(3) + match.group(2),
        text,
    )

    # In browser PDFs, marks placed on the right edge of the next glyph may
    # be reported after a hamza carrier.  Move them onto that following glyph.
    text = re.sub(
        rf"([ؤئءأإ])({ARABIC_MARK}+)({ARABIC_LETTER})",
        lambda match: match.group(1) + match.group(3) + match.group(2),
        text,
    )

    text = re.sub(rf"{ARABIC_MARK}+", _dedupe_and_order_marks, text)

    # Collapse the precise pattern produced when a visible marked glyph is
    # accompanied by a duplicate zero-width copy of the same glyph.
    text = re.sub(
        rf"({ARABIC_LETTER})({ARABIC_MARK}+)\1\1",
        lambda match: match.group(1) + match.group(2) + match.group(1),
        text,
    )
    return unicodedata.normalize("NFC", text)


def extract_numeric_replacements(pdf_path: str) -> dict[str, str]:
    """Map stored Arabic-number tokens to their visual left-to-right value.

    This is safer than reversing every number: PDFs that already store a
    token correctly simply map it to itself.
    """
    replacements: dict[str, str] = {}
    with fitz.open(pdf_path) as document:
        for page in document:
            for block in page.get_text("rawdict").get("blocks", []):
                for line in block.get("lines", []):
                    chars = [
                        char
                        for span in line.get("spans", [])
                        for char in span.get("chars", [])
                    ]
                    stored = "".join(char.get("c", "") for char in chars)
                    for match in ARABIC_NUMBER_RE.finditer(stored):
                        token_chars = chars[match.start() : match.end()]
                        visual = "".join(
                            char.get("c", "")
                            for char in sorted(
                                token_chars,
                                key=lambda char: (
                                    float(char.get("bbox", (0, 0, 0, 0))[0]),
                                    float(char.get("bbox", (0, 0, 0, 0))[1]),
                                ),
                            )
                        )
                        replacements[match.group(0)] = visual
    return replacements


def repair_extracted_text(text: str, numeric_replacements: dict[str, str]) -> str:
    """Repair a DOCX text run without disturbing Latin text or styling."""
    text = ARABIC_NUMBER_RE.sub(
        lambda match: numeric_replacements.get(match.group(0), match.group(0)),
        text,
    )
    return repair_arabic_combining_marks(text)


def extract_logical_lines(pdf_path: str) -> list[str]:
    """Return source lines in logical reading order."""
    lines: list[str] = []
    with pdfplumber.open(pdf_path) as document:
        for page in document.pages:
            for visual_line in (page.extract_text() or "").splitlines():
                logical = repair_arabic_combining_marks(
                    get_display(visual_line, base_dir="L")
                ).strip()
                if logical:
                    lines.append(logical)
    return lines


def extract_missing_total_lines(pdf_path: str) -> list[str]:
    """Extract logical Arabic invoice totals from the source PDF.

    pdfplumber exposes the physical left-to-right line; applying the Unicode
    bidirectional algorithm reconstructs its logical reading order.  Only
    numeric total/amount-summary lines are considered, which avoids adding
    ordinary page text that pdf2docx intentionally grouped elsewhere.
    """
    totals: list[str] = []
    for logical in extract_logical_lines(pdf_path):
        if (
            ARABIC_NUMBER_RE.search(logical)
            and any(word in logical for word in TOTAL_WORDS)
            and logical not in totals
        ):
            totals.append(logical)
    return totals


def _iter_cell_paragraphs(cell: _Cell) -> Iterator[Paragraph]:
    for paragraph in cell.paragraphs:
        yield paragraph
    for table in cell.tables:
        yield from _iter_table_paragraphs(table)


def _iter_table_paragraphs(table: Table) -> Iterator[Paragraph]:
    seen_cells: set[object] = set()
    for row in table.rows:
        for cell in row.cells:
            # Keep the XML element itself.  ``cell._tc`` proxies are short
            # lived, so storing only ``id(cell._tc)`` lets Python reuse an id
            # and can incorrectly skip a different cell later in the table.
            cell_element = cell._tc
            if cell_element in seen_cells:
                continue
            seen_cells.add(cell_element)
            yield from _iter_cell_paragraphs(cell)


def _iter_all_paragraphs(document) -> Iterator[Paragraph]:
    yield from document.paragraphs
    for table in document.tables:
        yield from _iter_table_paragraphs(table)
    # pdf2docx makes one section per page, each header/footer "linked to previous".
    # python-docx resolves a linked one by walking back through every earlier section,
    # so asking each section in turn was quadratic (14 s of a 200-page repair). A linked
    # header is the same part as the last one resolved, so reuse that: the same
    # paragraphs, in the same order, as section.header.paragraphs would give.
    last: dict[str, list[Paragraph]] = {}
    for index, section in enumerate(document.sections):
        for kind in ("header", "footer"):
            part = getattr(section, kind)
            if index == 0 or kind not in last or not part.is_linked_to_previous:
                last[kind] = part.paragraphs
            yield from last[kind]


def _ensure_child(parent, tag: str):
    child = parent.find(qn(tag))
    if child is None:
        child = OxmlElement(tag)
        parent.append(child)
    return child


def _mark_paragraph_rtl(
    paragraph: Paragraph,
    *,
    force: bool = False,
    align_to_start: bool = False,
) -> None:
    """Write Word's RTL properties directly on a paragraph.

    ``align_to_start`` intentionally emits ``w:jc w:val=\"left\"`` together
    with ``w:bidi``.  That is the OOXML combination used by the iLovePDF
    reference: Word and LibreOffice interpret ``left`` as the logical start
    edge once bidi is active, so the paragraph is placed on the physical
    right.  A style-only setting is not enough for every renderer, therefore
    Document AI output also calls this helper with ``force=True``.
    """
    if not force and not ARABIC_RE.search(paragraph.text):
        return

    paragraph.alignment = (
        WD_ALIGN_PARAGRAPH.LEFT if align_to_start else WD_ALIGN_PARAGRAPH.RIGHT
    )
    paragraph_properties = paragraph._p.get_or_add_pPr()
    bidi = _ensure_child(paragraph_properties, "w:bidi")
    bidi.set(qn("w:val"), "1")

    for run in paragraph.runs:
        # Keep pure Latin/numeric fragments LTR inside the RTL paragraph.
        if not ARABIC_RE.search(run.text):
            continue
        run_properties = run._r.get_or_add_rPr()
        rtl = _ensure_child(run_properties, "w:rtl")
        rtl.set(qn("w:val"), "1")
        language = _ensure_child(run_properties, "w:lang")
        language.set(qn("w:bidi"), "ar-SA")


def _mark_table_rtl(table: Table, *, mirror_columns: bool = True) -> None:
    if any(ARABIC_RE.search(cell.text) for row in table.rows for cell in row.cells):
        bidi_visual = table._tbl.tblPr.find(qn("w:bidiVisual"))
        if mirror_columns:
            _ensure_child(table._tbl.tblPr, "w:bidiVisual")
        elif bidi_visual is not None:
            # Document AI already returns cells in the intended logical
            # order.  Mirroring that order again swaps the Arabic report's
            # first and last columns compared with the iLovePDF reference.
            table._tbl.tblPr.remove(bidi_visual)
    for row in table.rows:
        for cell in row.cells:
            for nested in cell.tables:
                _mark_table_rtl(nested, mirror_columns=mirror_columns)


def _normalized_for_compare(text: str) -> str:
    return re.sub(r"[\W_]+", "", text, flags=re.UNICODE)


def _character_signature(text: str) -> Counter[str]:
    return Counter(_normalized_for_compare(text))


class _SourceLines:
    """The PDF's logical lines with their character signatures worked out once.

    _align_paragraph_to_source_lines looks for the first run of 2-8 consecutive
    lines whose characters are exactly the paragraph's. Rebuilding every line's
    signature for every paragraph made that (paragraphs x lines x 8) Counter
    builds: 24 s for a 60-page Arabic report, 70 s for 100 pages, more than the
    whole 55 s budget. Equal multisets have equal sizes, so a group whose
    character count differs from the paragraph's can be skipped without
    building its Counter: same result, a few integer additions per line.
    """

    def __init__(self, lines: list[str]):
        self.lines = lines
        self.signatures = [_character_signature(line) for line in lines]
        self.prefix = [0]
        for signature in self.signatures:
            self.prefix.append(self.prefix[-1] + sum(signature.values()))

    def first_match(self, target: Counter[str]) -> list[str] | None:
        size = sum(target.values())
        prefix, count = self.prefix, len(self.lines)
        for start in range(count):
            base = prefix[start]
            if prefix[min(count, start + 8)] - base < size:
                continue  # even 8 lines from here hold fewer characters
            for end in range(start + 1, min(count, start + 8)):
                have = prefix[end + 1] - base
                if have > size:
                    break
                if have == size:
                    combined = Counter()
                    for signature in self.signatures[start : end + 1]:
                        combined.update(signature)
                    if combined == target:
                        return self.lines[start : end + 1]
        return None


def _align_paragraph_to_source_lines(
    paragraph: Paragraph,
    logical_lines: "list[str] | _SourceLines",
) -> bool:
    """Restore line boundaries and logical order without flattening styles.

    pdf2docx sometimes concatenates adjacent source lines and may keep two
    RTL spans in physical rather than logical order.  We match by character
    multiset, then place each source line in the first run of its matching
    group.  Requiring at least two matched lines keeps this conservative and
    prevents ordinary one-line paragraphs from being rewritten.
    """
    paragraph_signature = _character_signature(paragraph.text)
    if not paragraph_signature:
        return False

    source = logical_lines if isinstance(logical_lines, _SourceLines) else _SourceLines(logical_lines)
    matched_lines = source.first_match(paragraph_signature)

    if matched_lines is None:
        return False

    content_runs = [run for run in paragraph.runs if _normalized_for_compare(run.text)]
    groups: list[list] = []
    cursor = 0
    for source_line in matched_lines:
        target_signature = _character_signature(source_line)
        current_signature = Counter()
        group = []
        while cursor < len(content_runs):
            run = content_runs[cursor]
            cursor += 1
            group.append(run)
            current_signature.update(_character_signature(run.text))
            if current_signature == target_signature:
                break
        if current_signature != target_signature:
            return False
        groups.append(group)

    if cursor != len(content_runs):
        return False

    for run in paragraph.runs:
        run.text = ""
    for index, (source_line, group) in enumerate(zip(matched_lines, groups)):
        group[0].text = source_line + ("\n" if index < len(groups) - 1 else "")
    return True


def _replace_paragraph_text(paragraph: Paragraph, text: str) -> None:
    if paragraph.runs:
        paragraph.runs[0].text = text
        for run in paragraph.runs[1:]:
            run.text = ""
    else:
        paragraph.add_run(text)


def _restore_missing_totals(document, totals: list[str]) -> None:
    paragraphs = list(_iter_all_paragraphs(document))
    document_text = "\n".join(paragraph.text for paragraph in paragraphs)
    normalized_document = _normalized_for_compare(document_text)

    for total in totals:
        normalized_total = _normalized_for_compare(total)
        if normalized_total and normalized_total in normalized_document:
            continue

        # pdf2docx commonly retains only the trailing currency word when the
        # numeric total overlaps the table boundary.  Reuse that paragraph so
        # the recovered total stays in the correct place instead of moving to
        # the end of the document.
        replacement = None
        for paragraph in paragraphs:
            normalized_paragraph = _normalized_for_compare(paragraph.text)
            if (
                normalized_paragraph
                and len(normalized_paragraph) <= 12
                and normalized_total.endswith(normalized_paragraph)
            ):
                replacement = paragraph
                break

        if replacement is None:
            replacement = document.add_paragraph()
            paragraphs.append(replacement)

        _replace_paragraph_text(replacement, total)
        _mark_paragraph_rtl(replacement)
        normalized_document += normalized_total


def mark_paragraph_rtl(
    paragraph: Paragraph,
    *,
    force: bool = False,
    align_to_start: bool = False,
) -> None:
    """Public wrapper around ``_mark_paragraph_rtl`` for other conversion
    providers (e.g. docai.py) that build a docx paragraph from scratch and
    need the same RTL alignment/bidi flags applied."""
    _mark_paragraph_rtl(
        paragraph,
        force=force,
        align_to_start=align_to_start,
    )


def mark_table_rtl(table: Table, *, mirror_columns: bool = True) -> None:
    """Public wrapper around ``_mark_table_rtl`` — see ``mark_paragraph_rtl``."""
    _mark_table_rtl(table, mirror_columns=mirror_columns)


def ensure_rtl_paragraph_style(
    document: Document,
    style_id: str,
    font_name: str = "Arial",
    spacing_before_twips: int | None = None,
):
    """Get-or-create a paragraph style with RTL start alignment and bidi baked
    into the style definition itself, rather than decided per-paragraph
    from that paragraph's own text (which is what ``mark_paragraph_rtl``
    does, correctly, for the self-hosted repair path where a document can
    contain a real mix of Arabic and Latin paragraphs).

    Some documents are RTL by construction end to end — every paragraph
    in them should render right-aligned, including one whose entire text
    is a number or a percentage with no Arabic characters of its own,
    because it's a cell in an Arabic-oriented table, not because that
    specific string happens to contain Arabic letters. Baking the
    alignment into the style (as other Word-generation tools do) gets
    this right without a per-paragraph content check.

    Idempotent — a repeat call with the same style_id on the same
    document returns the existing style instead of erroring.
    """
    styles = document.styles
    try:
        return styles[style_id]
    except KeyError:
        pass

    style = styles.add_style(style_id, WD_STYLE_TYPE.PARAGRAPH)
    style.base_style = styles["Normal"]
    # The iLovePDF reference uses jc="left" + bidi="1".  In an RTL
    # paragraph this is the logical start edge, rendered on the right.
    style.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT
    style.font.name = font_name

    style_pPr = style.element.get_or_add_pPr()
    style_bidi = _ensure_child(style_pPr, "w:bidi")
    style_bidi.set(qn("w:val"), "1")
    if spacing_before_twips is not None:
        spacing = _ensure_child(style_pPr, "w:spacing")
        spacing.set(qn("w:before"), str(spacing_before_twips))

    style_rPr = style.element.get_or_add_rPr()
    fonts = _ensure_child(style_rPr, "w:rFonts")
    fonts.set(qn("w:ascii"), font_name)
    fonts.set(qn("w:hAnsi"), font_name)
    fonts.set(qn("w:cs"), font_name)
    language = _ensure_child(style_rPr, "w:lang")
    language.set(qn("w:bidi"), "ar-SA")

    return style


def repair_arabic_docx(pdf_path: str, docx_path: str) -> None:
    """Repair one converted DOCX in place using its source PDF."""
    numeric_replacements = extract_numeric_replacements(pdf_path)
    logical_lines = extract_logical_lines(pdf_path)
    totals = [
        line
        for line in logical_lines
        if ARABIC_NUMBER_RE.search(line) and any(word in line for word in TOTAL_WORDS)
    ]
    document = Document(docx_path)

    for paragraph in _iter_all_paragraphs(document):
        for run in paragraph.runs:
            run.text = repair_extracted_text(run.text, numeric_replacements)

    source_lines = _SourceLines(logical_lines)
    for paragraph in document.paragraphs:
        _align_paragraph_to_source_lines(paragraph, source_lines)

    for paragraph in _iter_all_paragraphs(document):
        _mark_paragraph_rtl(paragraph)

    for table in document.tables:
        _mark_table_rtl(table)

    _restore_missing_totals(document, totals)

    temporary_path = f"{docx_path}.{uuid.uuid4().hex}.tmp"
    try:
        document.save(temporary_path)
        os.replace(temporary_path, docx_path)
    finally:
        if os.path.exists(temporary_path):
            os.remove(temporary_path)
