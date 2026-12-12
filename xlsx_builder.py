"""Shared PDF→Excel table/text structuring and formatting.

Used by both the self-hosted pdfplumber provider (main.py) and the
Document AI provider (docai.py) so a user gets the same quality output
— real numbers, styled headers, one sheet per logical table, reassembled
paragraphs — no matter which extraction backend actually ran.

Design split:
  - Numeric cell classification (classify_numeric_cell) and worksheet
    styling (style_table, write_text_sheet) are pure/provider-agnostic.
  - extract_structured_content() is the pdfplumber-specific reader that
    turns a PDF into an ordered stream of TableBlock/paragraph content,
    using each table's bounding box to figure out reading order against
    surrounding text and to catch a table that continues onto the next
    page.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from arabic_docx import ARABIC_RE

# ---------------------------------------------------------------------------
# Numeric cell classification
# ---------------------------------------------------------------------------
# Conservative by design: a value only converts to a real number when its
# formatting unambiguously signals "this is a number for humans to read"
# (thousands separators, a percent sign, a currency label, parenthesized-
# negative accounting style, or a plain decimal). A bare run of 6+ digits
# with no separator, or anything with a leading zero beyond a single "0",
# reads exactly like a phone number or an internal code, so it is left as
# text here (write_table_block may still convert it when the rest of its
# column is amounts). Any other letter (invoice codes like "INV-1001", unit
# labels) means text.
#
# Arabic documents add three wrinkles, all handled before matching:
#   - Arabic-Indic / Persian digits and separators (١٢٥٬٠٠٠ ، ٨٫٥٪).
#   - A currency label on either side: "EGP 13,950", "1,500 ج.م". It stays
#     visible as part of the cell's number format, not as text.
#   - Text read from a right-to-left cell arrives mirrored: "(15,000)" as
#     ")15,000(", "-3.2%" as "3.2%-", "15 %" as "% 15".

_DIGIT_MAP = str.maketrans(
    "٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹٫٬٪−",
    "01234567890123456789.,%-",
)
_INVISIBLE_RE = re.compile("[\u200e\u200f\u061c\u202a-\u202e\u2066-\u2069]")
# Longest first, so "L.E." wins over "LE" and "ج.م" over "جم".
_CURRENCIES = sorted(
    ["ج.م", "ج. م", "جم", "جنيه", "جنيها", "جنيهًا", "EGP", "L.E.", "L.E", "LE", "USD", "US$", "$", "€", "£", "SAR", "ر.س"],
    key=len,
    reverse=True,
)
_LETTER_RE = re.compile(r"[A-Za-z\u0600-\u06ff]")
_NUMBER_RE = re.compile(r"^(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?$")


def _strip_currency(s: str) -> tuple[str, str | None, str | None]:
    """Returns (rest, label, side) where side is "pre" or "suf"."""
    for label in _CURRENCIES:
        if s.upper().startswith(label.upper()):
            return s[len(label):].strip(), label, "pre"
        if s.upper().endswith(label.upper()):
            return s[: -len(label)].strip(), label, "suf"
    return s, None, None


def _with_currency(fmt: str, label: str | None, side: str | None) -> str:
    if not label:
        return fmt
    quoted = '"' + label.replace('"', "") + '"'
    return f"{quoted} {fmt}" if side == "pre" else f"{fmt} {quoted}"


def classify_numeric_cell(raw: str | None) -> tuple[int | float, str] | None:
    """Returns (value, excel_number_format) if `raw` is unambiguously a
    formatted number, else None (caller keeps the original string as-is).
    """
    if raw is None:
        return None
    s = _INVISIBLE_RE.sub("", str(raw)).replace("\u00a0", " ").translate(_DIGIT_MAP).strip()
    if not s or not re.search(r"\d", s):
        return None

    s, currency, side = _strip_currency(s)

    negative = False
    paren = False
    # Accounting negative, in reading order or mirrored by RTL extraction.
    if len(s) >= 2 and ((s[0], s[-1]) in {("(", ")"), (")", "(")}):
        negative, paren = True, True
        s = s[1:-1].strip()
        if not currency:
            s, currency, side = _strip_currency(s)
    if _LETTER_RE.search(s):
        return None

    def take_sign(text: str) -> tuple[str, bool]:
        if text[:1] in "+-":
            return text[1:].strip(), text[0] == "-"
        if text[-1:] in "+-":  # "3.2%-": a minus mirrored to the end
            return text[:-1].strip(), text[-1] == "-"
        return text, False

    s, minus = take_sign(s)
    percent = False
    if s.endswith("%"):
        percent, s = True, s[:-1].strip()
    elif s.startswith("%"):
        percent, s = True, s[1:].strip()
    if not minus:
        s, minus = take_sign(s)
    negative = negative != minus if not paren else (negative or minus)

    m = _NUMBER_RE.match(s)
    if not m:
        return None
    whole, frac = m.group(1), m.group(2)
    grouped = "," in whole
    digits = whole.replace(",", "")
    if not grouped and not percent and not currency and frac is None:
        # Bare integer: only small values without a leading zero; longer
        # runs read like phone numbers and codes.
        if not re.fullmatch(r"[1-9]\d{0,4}|0", digits):
            return None
    elif digits != "0" and digits.startswith("0") and frac is None:
        return None  # "0123 ج.م" is not a normal way to write an amount

    decimals = len(frac) if frac else 0
    from decimal import Decimal

    number = Decimal(digits + ("." + frac if frac else ""))
    if negative:
        number = -number

    if percent:
        value = float(number / 100)
        fmt = _with_currency("0" + ("." + "0" * decimals if decimals else "") + "%", currency, side)
        return value, f"{fmt};({fmt})" if paren else fmt

    value = float(number) if decimals else int(number)
    # A 4+ digit integer written without separators ("2026", "125000")
    # keeps that look; grouping it would show a year as "2,026".
    group = grouped or decimals or len(digits) < 4
    fmt = _with_currency(("#,##0" if group else "0") + ("." + "0" * decimals if decimals else ""), currency, side)
    return value, f"{fmt};({fmt})" if paren else fmt


def is_arabic_heavy(text: str) -> bool:
    """True if Arabic letters make up a meaningful share of the text —
    decides sheet-name language and sheet RTL layout for the whole file."""
    if not text:
        return False
    arabic_count = len(ARABIC_RE.findall(text))
    return arabic_count >= 10 or (len(text) > 0 and arabic_count / max(len(text), 1) > 0.15)


# ---------------------------------------------------------------------------
# Structured content model
# ---------------------------------------------------------------------------

@dataclass
class TableBlock:
    rows: list[list[str]]
    # Every paragraph that immediately preceded the table in the source
    # (its title plus any intro text) — the user's own report: "the title
    # and the paragraph before the table weren't carried into the file".
    # Each becomes its own merged row above the header; the first is styled
    # as the title.
    preceding_paragraphs: list[str] = field(default_factory=list)
    # True when each row lists its cells left to right as drawn on the page
    # (pdfplumber). A right-to-left sheet shows column A on the RIGHT, so
    # such rows are reversed before writing: the sheet then looks exactly
    # like the PDF. Document AI already returns cells in reading order.
    physical_order: bool = False


@dataclass
class DocumentContent:
    tables: list[TableBlock] = field(default_factory=list)
    text_blocks: list[str] = field(default_factory=list)  # paragraphs with no table of their own


# ---------------------------------------------------------------------------
# Worksheet styling (shared by every provider)
# ---------------------------------------------------------------------------

HEADER_FILL_COLOR = "0F4C81"
BAND_FILL_COLOR = "F1F6FA"
MIN_COL_WIDTH = 10
MAX_COL_WIDTH = 50
WRAP_THRESHOLD = 25
ZEBRA_MIN_ROWS = 8


def _column_letter(idx: int) -> str:
    from openpyxl.utils import get_column_letter

    return get_column_letter(idx)


def write_table_block(ws, block: TableBlock, *, rtl: bool) -> None:
    """Writes one TableBlock (optional title + header row + data rows) onto
    a fresh worksheet with number formatting, header styling, borders,
    zebra banding, auto column width, wrapped long cells, and frozen header.
    """
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    num_cols = max((len(r) for r in block.rows), default=1)
    rows = [list(r) + [""] * (num_cols - len(r)) for r in block.rows]
    if rtl and block.physical_order:
        rows = [list(reversed(r)) for r in rows]
    classified_cells = _classify_table(rows)
    current_row = 1

    for i, paragraph in enumerate(block.preceding_paragraphs):
        ws.cell(row=current_row, column=1, value=paragraph)
        para_cell = ws.cell(row=current_row, column=1)
        # The first preceding paragraph is treated as the table's title;
        # any further ones are its intro text, in regular weight.
        para_cell.font = Font(bold=True, size=12) if i == 0 else Font(size=11)
        para_cell.alignment = Alignment(horizontal="right" if rtl else "left", wrap_text=True)
        if num_cols > 1:
            ws.merge_cells(start_row=current_row, start_column=1, end_row=current_row, end_column=num_cols)
        current_row += 1

    header_row_idx = current_row
    header_fill = PatternFill(start_color=HEADER_FILL_COLOR, end_color=HEADER_FILL_COLOR, fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)
    thin = Side(style="thin", color="B9C4CE")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    band_fill = PatternFill(start_color=BAND_FILL_COLOR, end_color=BAND_FILL_COLOR, fill_type="solid")

    col_max_len = [0] * num_cols

    for r_offset, row in enumerate(rows):
        excel_row = current_row + r_offset
        is_header = r_offset == 0
        is_banded = (not is_header) and ZEBRA_MIN_ROWS <= len(rows) and (r_offset % 2 == 0)
        for c_idx in range(num_cols):
            raw = row[c_idx] if c_idx < len(row) else ""
            raw = raw if raw is not None else ""
            cell = ws.cell(row=excel_row, column=c_idx + 1)
            classified = None if is_header else classified_cells[r_offset][c_idx]
            if classified is not None:
                value, number_format = classified
                cell.value = value
                cell.number_format = number_format
                display_len = len(raw)
            else:
                cell.value = raw
                display_len = len(raw)
            col_max_len[c_idx] = max(col_max_len[c_idx], display_len)

            cell.border = border
            if is_header:
                cell.fill = header_fill
                cell.font = header_font
                cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            else:
                if is_banded:
                    cell.fill = band_fill
                wrap = display_len > WRAP_THRESHOLD
                cell.alignment = Alignment(
                    horizontal="right" if rtl else "left",
                    vertical="center",
                    wrap_text=wrap,
                )

    for c_idx in range(num_cols):
        width = max(MIN_COL_WIDTH, min(MAX_COL_WIDTH, col_max_len[c_idx] + 2))
        ws.column_dimensions[_column_letter(c_idx + 1)].width = width

    ws.freeze_panes = ws.cell(row=header_row_idx + 1, column=1).coordinate
    ws.sheet_view.rightToLeft = rtl


_LONG_INT_RE = re.compile(r"^[1-9]\d{5,14}$")


def _classify_table(rows: list[list[str]]) -> list[list[tuple[int | float, str] | None]]:
    """classify_numeric_cell for every body cell, plus one column-aware rule:
    an integer written with no separators and 6+ digits ("125000") stays
    text on its own (it could be a phone number or a code), but becomes a
    number when most other filled cells in its column are already numbers.
    Phone and code columns (leading zeros, no amounts) are never touched."""
    result = [[None if r == 0 else classify_numeric_cell(c) for c in row] for r, row in enumerate(rows)]
    num_cols = max((len(r) for r in rows), default=0)
    for c in range(num_cols):
        body = [(r, (rows[r][c] or "").strip()) for r in range(1, len(rows)) if c < len(rows[r])]
        filled = [(r, v) for r, v in body if v]
        numeric = sum(1 for r, _ in filled if result[r][c] is not None)
        for r, v in filled:
            digits = v.translate(_DIGIT_MAP)
            if result[r][c] is None and _LONG_INT_RE.match(digits):
                others = len(filled) - 1
                if others and numeric / others >= 0.5:
                    result[r][c] = (int(digits), "0")
    return result


def write_text_sheet(ws, paragraphs: list[str], *, rtl: bool) -> None:
    from openpyxl.styles import Alignment

    ws.column_dimensions["A"].width = MAX_COL_WIDTH
    for i, para in enumerate(paragraphs, start=1):
        cell = ws.cell(row=i, column=1, value=para)
        cell.alignment = Alignment(horizontal="right" if rtl else "left", vertical="top", wrap_text=True)
    ws.sheet_view.rightToLeft = rtl


def _unique_sheet_title(wb, base: str) -> str:
    base = base[:31]
    if base not in wb.sheetnames:
        return base
    n = 2
    while True:
        candidate = f"{base[:28]} {n}"[:31]
        if candidate not in wb.sheetnames:
            return candidate
        n += 1


def build_workbook(content: DocumentContent):
    """Builds the final Workbook: one sheet per table (titled "جدول N" /
    "Table N"), plus one "نص" / "Text" sheet for any leftover paragraphs.
    Language (and therefore RTL layout) is decided from all extracted text.
    """
    from openpyxl import Workbook

    full_text = "\n".join(
        [" ".join(cell or "" for row in t.rows for cell in row) for t in content.tables]
        + [" ".join(t.preceding_paragraphs) for t in content.tables]
        + content.text_blocks
    )
    rtl = is_arabic_heavy(full_text)
    table_label = "جدول" if rtl else "Table"
    text_label = "نص" if rtl else "Text"

    wb = Workbook()
    wb.remove(wb.active)

    for i, block in enumerate(content.tables, start=1):
        ws = wb.create_sheet(title=_unique_sheet_title(wb, f"{table_label} {i}"))
        # Direction per table: an English table inside an Arabic report
        # stays left-to-right, and the reverse.
        table_text = " ".join(cell or "" for row in block.rows for cell in row)
        write_table_block(ws, block, rtl=is_arabic_heavy(table_text + " " + " ".join(block.preceding_paragraphs)))

    if content.text_blocks:
        ws = wb.create_sheet(title=_unique_sheet_title(wb, text_label))
        write_text_sheet(ws, content.text_blocks, rtl=rtl)

    if not wb.sheetnames:
        wb.create_sheet(title="Empty" if not rtl else "فارغ")

    return wb


# ---------------------------------------------------------------------------
# pdfplumber-based extraction (self-hosted provider)
# ---------------------------------------------------------------------------
# pdfplumber (like most naive PDF text extractors) reads glyphs in physical
# left-to-right position, which for Arabic is the REVERSE of logical
# reading order — both word order and the letters within each word. This
# project already has a tested fix for that at the whole-line level
# (arabic_docx.extract_logical_lines, via a double bidi pass); the same
# technique is reused here down at the table-cell level.

_SENTENCE_END_RE = re.compile(r"[.!؟:،]\s*$")
_HEADING_MAX_WORDS = 6
_PARAGRAPH_END_RE = re.compile(r"[.!؟?]\s*$")
_LIST_ITEM_RE = re.compile(r"^(\d{1,3}|[٠-٩]{1,3})\s*[.)\-–]\s+|^[-•●▪]\s+")
# One glyph, two letters: pdfplumber reports a lam-alef ligature with its
# letters already in reading order, inside a line that is otherwise in
# visual (reversed) order. Turning the line back around then flips the pair
# ("ملاحظات" -> "مالحظات", "العملاء" -> "العمالء"). Pre-reversing these
# glyphs makes the whole line flip back correctly.
_LIGATURE_GLYPHS = {"لا", "لأ", "لإ", "لآ", "ﻻ", "ﻷ", "ﻹ", "ﻵ"}
_NUMBERISH_RE = re.compile(r"^[\d٠-٩۰-۹,.٫٬%٪()+\-−]+$")
_MIRRORED = {"(": ")", ")": "(", "[": "]", "]": "[", "{": "}", "}": "{"}
_LATIN_RE = re.compile(r"[A-Za-z]")


def _swap_ligature_glyphs(page) -> None:
    for ch in page.chars:
        if ch.get("text") in _LIGATURE_GLYPHS and len(ch["text"]) == 2:
            ch["text"] = ch["text"][::-1]


def _mirror_brackets(text: str) -> str:
    """Brackets read from a right-to-left run come out facing the wrong
    way (")ج.م(" for "(ج.م)"). Flip every bracket except one sitting
    between Latin letters on both sides, which was in a left-to-right run."""
    out = list(text)
    for i, ch in enumerate(text):
        if ch not in _MIRRORED:
            continue
        left = next((c for c in reversed(text[:i]) if c.isalpha()), "")
        right = next((c for c in text[i + 1:] if c.isalpha()), "")
        if _LATIN_RE.match(left or "-") and _LATIN_RE.match(right or "-"):
            continue
        out[i] = _MIRRORED[ch]
    return "".join(out)


def _fix_rtl_line(line: str, base_dir: str) -> str:
    if not ARABIC_RE.search(line):
        return line
    from bidi.algorithm import get_display

    from arabic_docx import repair_arabic_combining_marks

    fixed = repair_arabic_combining_marks(get_display(line, base_dir=base_dir))
    return _mirror_brackets(fixed) if base_dir == "R" else fixed


def _fix_rtl_text(raw: str | None, base_dir: str = "R") -> str:
    """Restores logical reading order for one cell/line of pdfplumber
    output. Non-Arabic text (numbers, English, invoice codes) is returned
    untouched. A cell that wrapped onto several lines inside a narrow
    column is rejoined: with no separator when the pieces form one number
    ("2,439,751." + "25", "010123456" + "78"), otherwise line by line in
    top-to-bottom order, each line turned around on its own.

    base_dir is the paragraph direction: "R" in an Arabic document (where
    "2026" belongs at the end of "تقرير ... 2026"), "L" in an English one.
    """
    if not raw:
        return raw or ""
    if "\n" in raw:
        parts = [p.strip() for p in raw.split("\n") if p.strip()]
        tight = "".join(parts)
        if _NUMBERISH_RE.match(tight):
            return tight
        return " ".join(_fix_rtl_line(p, base_dir) for p in parts)
    return _fix_rtl_line(raw, base_dir)


_END_PUNCT = ".،:!؟"


def _document_base_dir(raw_lines: list[str], arabic: int, latin: int) -> str:
    """Paragraph direction of the document. The clue is where a line's
    closing punctuation landed: a right-to-left paragraph puts it on the
    left, so pdfplumber's visual line STARTS with it (".لصاوتلا ...");
    a left-to-right paragraph holding Arabic text leaves it at the END
    ("تاجتنملا تائف."). Without such clues, the share of Arabic letters
    decides."""
    rtl = ltr = 0
    for line in raw_lines:
        line = line.strip()
        if len(line) < 2 or not ARABIC_RE.search(line):
            continue
        if line[0] in _END_PUNCT and ARABIC_RE.match(line[1:].lstrip()):
            rtl += 1
        elif line[-1] in _END_PUNCT and ARABIC_RE.match(line[-2]):
            ltr += 1
    if rtl != ltr:
        return "R" if rtl > ltr else "L"
    return "R" if arabic and arabic >= 0.3 * (arabic + latin) else "L"


def _group_into_paragraphs(lines: list[str]) -> list[str]:
    """Joins wrapped PDF lines back into whole paragraphs instead of one
    row per visual line. A short line with no sentence-ending punctuation
    is treated as its own heading rather than merged into the surrounding
    paragraph, which is what keeps a table's own heading distinct from the
    narrative paragraph before it.

    A paragraph also ends at a line that closes a sentence and stops short
    of the full width (the last line of a paragraph), and a numbered or
    bulleted line ("1. ...", "- ...") always starts a new one, so list items
    each keep their own cell.

    Known limitation: two consecutive full body paragraphs with no blank
    line and no short heading between them in the source, where the first
    one's last line happens to be full width, are merged into one cell.
    """
    paragraphs: list[str] = []
    buffer: list[str] = []
    widest = max((len(line.strip()) for line in lines), default=0)

    def flush() -> None:
        if buffer:
            paragraphs.append(" ".join(buffer))
            buffer.clear()

    for line in lines:
        stripped = line.strip()
        if not stripped:
            flush()
            continue
        words = stripped.split()
        is_heading_like = len(words) <= _HEADING_MAX_WORDS and not _SENTENCE_END_RE.search(stripped)
        if is_heading_like:
            flush()
            paragraphs.append(stripped)
            continue
        if _LIST_ITEM_RE.match(stripped):
            flush()
        buffer.append(stripped)
        if _PARAGRAPH_END_RE.search(stripped) and len(stripped) < 0.85 * widest:
            flush()
    flush()
    return paragraphs


@dataclass
class _RawTable:
    rows: list[list[str]]
    is_first_on_page: bool
    is_last_on_page: bool


def _extract_page_segments(page) -> list[tuple[str, list[str] | _RawTable]]:
    """Returns one page's content in reading order as a list of
    ("text", raw lines) / ("table", _RawTable with raw cells) tuples, using
    each table's bounding box to crop out the text before/between/after it.
    Text is still in pdfplumber's visual order here; extract_structured_
    content turns it around once the document's direction is known.
    """
    _swap_ligature_glyphs(page)
    tables = sorted(page.find_tables(), key=lambda t: t.bbox[1])
    segments: list[tuple[str, list[str] | _RawTable]] = []

    def crop_paragraphs(top: float, bottom: float) -> list[str]:
        top = max(0.0, top)
        bottom = min(page.height, bottom)
        if bottom <= top:
            return []
        cropped = page.within_bbox((0, top, page.width, bottom))
        text = cropped.extract_text() or ""
        return [line for line in text.splitlines() if line.strip()]

    cursor = 0.0
    for i, table in enumerate(tables):
        top = table.bbox[1]
        paragraphs = crop_paragraphs(cursor, top)
        if paragraphs:
            segments.append(("text", paragraphs))
        raw_rows = [[cell or "" for cell in row] for row in table.extract()]
        segments.append((
            "table",
            _RawTable(rows=raw_rows, is_first_on_page=(not paragraphs and i == 0), is_last_on_page=False),
        ))
        cursor = table.bbox[3]

    trailing = crop_paragraphs(cursor, page.height)
    if trailing:
        segments.append(("text", trailing))
    elif segments and segments[-1][0] == "table":
        segments[-1][1].is_last_on_page = True  # type: ignore[union-attr]

    # A table immediately followed by another table (no text segment
    # between them) also counts as "last on page" for the first one.
    for i in range(len(segments) - 1):
        kind, item = segments[i]
        if kind == "table" and segments[i + 1][0] == "table":
            item.is_last_on_page = True  # type: ignore[union-attr]

    return segments


def looks_like_header(row: list[str], prev_header: list[str]) -> bool:
    """A different, all-text first row is a new table's header, not the next
    page of the previous table: a continuation repeats the old header or
    starts straight into data rows, which carry numbers."""
    cells = [(c or "").strip() for c in row]
    if not any(cells) or cells == [(c or "").strip() for c in prev_header]:
        return False
    return all(classify_numeric_cell(c) is None for c in cells if c)


def _tables_are_continuation(prev: _RawTable, nxt: _RawTable) -> bool:
    if not prev.is_last_on_page or not nxt.is_first_on_page:
        return False
    if not prev.rows or not nxt.rows:
        return False
    if len(prev.rows[0]) != len(nxt.rows[0]):
        return False
    return not looks_like_header(nxt.rows[0], prev.rows[0])


def extract_structured_content(pdf_path: str) -> DocumentContent:
    """Reads a PDF into an ordered DocumentContent: one TableBlock per
    logical table (continuation pages merged, repeated header row
    dropped), each carrying the paragraph(s) that immediately preceded it
    on the same page, plus a flat list of any other paragraphs in reading
    order for the "نص"/"Text" sheet.
    """
    import pdfplumber

    flat: list[tuple[int, str, list[str] | _RawTable]] = []
    with pdfplumber.open(pdf_path) as pdf:
        if not pdf.pages:
            return DocumentContent()
        arabic = latin = 0
        for page_idx, page in enumerate(pdf.pages):
            for ch in page.chars:
                t = ch.get("text", "")
                if ARABIC_RE.search(t):
                    arabic += 1
                elif _LATIN_RE.search(t):
                    latin += 1
            for kind, data in _extract_page_segments(page):
                flat.append((page_idx, kind, data))

    raw_lines = [line for _p, kind, data in flat if kind == "text" for line in data]  # type: ignore[union-attr]
    base_dir = _document_base_dir(raw_lines, arabic, latin)
    for n, (page_idx, kind, data) in enumerate(flat):
        if kind == "text":
            lines = [_fix_rtl_text(line, base_dir) for line in data]  # type: ignore[union-attr]
            flat[n] = (page_idx, kind, _group_into_paragraphs(lines))
        else:
            data.rows = [[_fix_rtl_text(c, base_dir) for c in row] for row in data.rows]  # type: ignore[union-attr]

    tables: list[TableBlock] = []
    text_blocks: list[str] = []
    active: TableBlock | None = None
    active_raw: _RawTable | None = None

    def flush_active() -> None:
        nonlocal active, active_raw
        if active is not None:
            tables.append(active)
        active = None
        active_raw = None

    i = 0
    n = len(flat)
    while i < n:
        page_idx, kind, data = flat[i]

        if kind == "table":
            raw_table = data  # type: ignore[assignment]
            if active_raw is not None and _tables_are_continuation(active_raw, raw_table):
                body = raw_table.rows
                if body and active_raw.rows and body[0] == active_raw.rows[0]:
                    body = body[1:]
                active_raw.rows.extend(body)
                active.rows = active_raw.rows  # type: ignore[union-attr]
                active_raw.is_last_on_page = raw_table.is_last_on_page
            else:
                flush_active()
                active_raw = raw_table
                active = TableBlock(rows=raw_table.rows, preceding_paragraphs=[], physical_order=True)
            i += 1
            continue

        # kind == "text"
        paragraphs = data  # type: ignore[assignment]
        next_is_table_same_page = i + 1 < n and flat[i + 1][1] == "table" and flat[i + 1][0] == page_idx
        if next_is_table_same_page:
            flush_active()  # a text segment always breaks any continuation
            next_raw_table = flat[i + 1][2]
            active_raw = next_raw_table  # type: ignore[assignment]
            active = TableBlock(rows=next_raw_table.rows, preceding_paragraphs=list(paragraphs), physical_order=True)  # type: ignore[arg-type]
            i += 2
            continue

        flush_active()
        text_blocks.extend(paragraphs)  # type: ignore[arg-type]
        i += 1

    flush_active()
    return DocumentContent(tables=tables, text_blocks=text_blocks)

    return wb
