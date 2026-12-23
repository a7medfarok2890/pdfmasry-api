"""PDF -> Excel tables rebuilt from the PDF's own text layer.

Document AI splits a table into columns from how the page looks. On a bank
statement every row has an amount in either the debit or the credit column,
never both, so the two columns look like one and come out merged (the same
happens to a date printed next to its description). A PDF exported from a
program (bank portals, Excel, accounting software) already holds every
word and its exact position, so the columns can be rebuilt from those
positions instead, with the header labels ("مدين", "دائن", ...) telling
where each column is.

``extract_tables`` returns a DocumentContent only when it is confident: the
file has a real text layer, at least one table with two or more labelled
columns was found, and its rows fit those columns. Anything else returns
None and the caller uses Document AI / the self-hosted engine as before.
Scanned pages, tables without a header line, and tables whose header words
can't be told apart from data are all left to those engines.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Optional

from xlsx_builder import DocumentContent, TableBlock, classify_numeric_cell, is_arabic_heavy

MAX_PAGES = 60  # bigger files go to the other engines (they have their own limits)
MIN_ROWS = 3

_ARABIC_LETTER_RE = re.compile(r"[\u0621-\u064A]")
_DIGIT_RE = re.compile(r"[0-9\u0660-\u0669\u06F0-\u06F9]")
_DATE_RE = re.compile(r"^[0-9\u0660-\u0669]{1,4}[-/.][0-9\u0660-\u0669]{1,2}[-/.][0-9\u0660-\u0669]{1,4}$")


@dataclass
class Word:
    x0: float
    y0: float
    x1: float
    y1: float
    text: str

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2

    @property
    def h(self) -> float:
        return max(self.y1 - self.y0, 1.0)

    @property
    def has_digit(self) -> bool:
        return bool(_DIGIT_RE.search(self.text))


@dataclass
class Line:
    words: list[Word]

    @property
    def y0(self) -> float:
        return min(w.y0 for w in self.words)

    @property
    def y1(self) -> float:
        return max(w.y1 for w in self.words)

    @property
    def h(self) -> float:
        return sorted(w.h for w in self.words)[len(self.words) // 2]

    @property
    def has_digit(self) -> bool:
        return any(w.has_digit for w in self.words)

    def text(self) -> str:
        return _cell_text(self.words, False)


@dataclass
class Label:
    words: list[Word]

    @property
    def x0(self) -> float:
        return min(w.x0 for w in self.words)

    @property
    def x1(self) -> float:
        return max(w.x1 for w in self.words)

    def text(self) -> str:
        return _cell_text(self.words, False)


def _join(words: list[Word]) -> str:
    """Words of one line or cell in reading order: right to left when the
    text is Arabic, left to right otherwise."""
    text = " ".join(w.text for w in words)
    rtl = len(_ARABIC_LETTER_RE.findall(text)) > len(re.findall(r"[A-Za-z]", text))
    ordered = sorted(words, key=lambda w: -w.x1 if rtl else w.x0)
    return " ".join(w.text for w in ordered)


# ---------------------------------------------------------------------------
# Words from the text layer
# ---------------------------------------------------------------------------

def _clean_chars(chars: list[dict]) -> list[dict]:
    """Repairs what some exporters (LibreOffice with Arabic fonts, mostly
    bold ones) write into the text layer. A letter with zero width is:
    - the second letter of a two-letter glyph (lam-alef, and "تر", "بر" in
      some fonts) when it sits exactly on the next glyph's edge, stored
      before it ("اإليرادات", "سبتمرب"): it goes after that glyph;
    - the real letter when a space stands in its place ("الب يان"): it
      takes the space's place, with any mark (tanween, shadda) after it;
    - a stray copy of the letter before it ("التارييخ", "مديين"): dropped;
    - stored away from its word ("يكشف حساب جار"): moved after the letter
      it touches."""
    def zero(c):
        return c["bbox"][2] - c["bbox"][0] < 0.05 and bool(c["c"].strip())

    out: list[dict] = []
    k = 0
    while k < len(chars):
        c = chars[k]
        nxt = chars[k + 1] if k + 1 < len(chars) else None
        if (zero(c) and nxt is not None and not zero(nxt) and _ARABIC_LETTER_RE.match(c["c"])
                and _ARABIC_LETTER_RE.match(nxt["c"]) and abs(c["bbox"][0] - nxt["bbox"][2]) <= 0.15):
            out.extend([nxt, {**c, "bbox": nxt["bbox"]}])
            k += 2
            continue
        if zero(c) and out and out[-1]["c"] == " ":
            run = []
            while k < len(chars) and zero(chars[k]):
                run.append(chars[k])
                k += 1
            run.sort(key=lambda r: bool(unicodedata.combining(r["c"])))
            space = out.pop()
            out.extend({**r, "bbox": space["bbox"]} for r in run)
            continue
        if zero(c) and out and out[-1]["c"] == c["c"]:
            k += 1
            continue
        out.append(c)
        k += 1
    for c in [c for c in out if zero(c) and _ARABIC_LETTER_RE.match(c["c"])]:
        i = out.index(c)
        size = max(c["bbox"][3] - c["bbox"][1], 1.0)
        near = [o for o in out if o is not c and not zero(o) and o["c"].strip()]
        if not near:
            continue
        b = min(near, key=lambda o: abs(o["bbox"][0] - c["bbox"][0]))
        if abs(b["bbox"][0] - c["bbox"][0]) < 0.5 * size and abs(i - out.index(b)) > 1:
            out.pop(i)
            out.insert(out.index(b) + 1, {**c, "bbox": b["bbox"]})
    return out


def _word_text(chars: list[dict]) -> str:
    """Arabic words keep the order the file stores (reading order). Other
    words are read left to right by position: an Arabic-Indic number inside
    right-to-left text is stored from its last digit ("٠٠٠٬٥٢١")."""
    text = "".join(c["c"] for c in chars)
    if not _ARABIC_LETTER_RE.search(text):
        text = "".join(c["c"] for c in sorted(chars, key=lambda c: c["bbox"][0]))
        if text.startswith("٪"):  # drawn left of the number, read after it
            text = text[1:] + "٪"
        if re.search(r"[\u0660-\u0669]-[\u0660-\u0669]", text):
            # Arabic-Indic numbers joined by "-" are laid out one by one from
            # the right: "٠١-٠٩-٢٠٢٦" on the page is "٢٠٢٦-٠٩-٠١".
            text = "-".join(reversed(text.split("-")))
    return unicodedata.normalize("NFKC", text).strip()


def _page_words(page) -> list[Word]:
    words: list[Word] = []
    raw = page.get_text("rawdict")
    for block in raw.get("blocks", []):
        for line in block.get("lines", []):
            if line.get("dir", (1, 0))[1] != 0:
                continue  # rotated text (stamps, side notes) is not table text
            chars = _clean_chars([c for s in line["spans"] for c in s["chars"]])
            current: list[dict] = []

            def flush():
                if not current:
                    return
                text = _word_text(current)
                if text:
                    words.append(Word(
                        min(c["bbox"][0] for c in current), min(c["bbox"][1] for c in current),
                        max(c["bbox"][2] for c in current), max(c["bbox"][3] for c in current), text,
                    ))
                current.clear()

            for c in chars:
                if not c["c"].strip():
                    flush()
                    continue
                if current:
                    p = current[-1]
                    size = max(p["bbox"][3] - p["bbox"][1], 1.0)
                    gap = max(0.0, c["bbox"][0] - p["bbox"][2], p["bbox"][0] - c["bbox"][2])
                    if gap > 0.25 * size:
                        flush()  # e.g. a description and its amount with no space between
                current.append(c)
            flush()
    return words


def _lines(words: list[Word]) -> list[Line]:
    lines: list[Line] = []
    for w in sorted(words, key=lambda w: w.cy):
        if lines:
            last = lines[-1]
            mid = (last.y0 + last.y1) / 2
            if abs(w.cy - mid) <= 0.5 * min(w.h, last.h):
                last.words.append(w)
                continue
        lines.append(Line([w]))
    for ln in lines:
        ln.words.sort(key=lambda w: w.x0)
    return lines


def _looks_reversed(words: list[Word]) -> bool:
    """A few PDFs store Arabic in visual order, so every word reads
    backwards ("ناي ب"). The article "ال" then ends words instead of
    starting them."""
    starts = sum(1 for w in words if w.text.startswith("ال"))
    ends = sum(1 for w in words if w.text.endswith("لا"))
    return ends > 3 and ends > 2 * starts


# ---------------------------------------------------------------------------
# Columns
# ---------------------------------------------------------------------------

def _labels(line: Line) -> list[Label]:
    labels: list[Label] = []
    for w in line.words:  # left to right
        if labels and w.x0 - labels[-1].x1 < 0.6 * w.h:
            labels[-1].words.append(w)
        else:
            labels.append(Label([w]))
    return labels


def _cuts(labels: list[Label], data: list[Line]) -> list[float]:
    """Where one column ends and the next starts, for each pair of
    neighbouring labels. The cut goes in the blank strip between the two
    labels that no data word crosses. When there are several such strips
    (a date column printed far from its own header, a long description
    reaching towards the amounts), the one that keeps each column to one
    kind of content (see _purity) wins, then the one leaving the most rows
    with something in both columns."""
    words = [w for ln in data for w in ln.words]
    cuts: list[float] = []
    for i in range(len(labels) - 1):
        left, right = labels[i], labels[i + 1]
        lo, hi = left.x1, right.x0
        if hi <= lo:
            cuts.append((lo + hi) / 2)
            continue
        edges = sorted({lo, hi} | {e for w in words for e in (w.x0, w.x1) if lo < e < hi})
        candidates = []
        for a, b in zip(edges, edges[1:]):
            m = (a + b) / 2
            crossing = sum(1 for w in words if w.x0 < m < w.x1)
            candidates.append((crossing, a, b))
        best_crossing = min(c[0] for c in candidates)
        strips = [(a, b) for c, a, b in candidates if c == best_crossing]
        prev_cut = cuts[-1] if cuts else float("-inf")
        next_edge = labels[i + 2].x0 if i + 2 < len(labels) else float("inf")

        def score(strip):
            m = (strip[0] + strip[1]) / 2
            r_edge = min(next_edge, right.x1 + (right.x1 - right.x0) + 200)
            l_cells = [[w for w in ln.words if prev_cut < w.cx < m] for ln in data]
            r_cells = [[w for w in ln.words if m < w.cx < r_edge] for ln in data]
            both = sum(1 for c in l_cells if c) + sum(1 for c in r_cells if c)
            return (_purity(l_cells) + _purity(r_cells), both, strip[1] - strip[0])

        a, b = max(strips, key=score)
        cuts.append((a + b) / 2)
    return cuts


def _kind(w: Word) -> str:
    if _DATE_RE.match(w.text):
        return "date"
    if classify_numeric_cell(w.text) is not None:
        return "number"
    return "text"


def _purity(cells: list[list[Word]]) -> float:
    """How much a column holds one kind of thing: the share of its filled
    cells that are all numbers, all dates or all text (whichever is most
    common). A cut that puts a description's last word in the amount
    column, or a date in the description column, scores lower."""
    kinds = []
    for c in cells:
        if c:
            ks = {_kind(w) for w in c}
            kinds.append(ks.pop() if len(ks) == 1 else "mixed")
    if not kinds:
        return 0.0
    best = max((k for k in set(kinds) if k != "mixed"), key=kinds.count, default=None)
    return kinds.count(best) / len(kinds) if best else 0.0


def _column_of(w: Word, cuts: list[float]) -> int:
    for i, c in enumerate(cuts):
        if w.x1 <= c:
            return i
        if w.x0 < c < w.x1:  # straddles the cut: the side holding more of it
            return i if c - w.x0 >= w.x1 - c else i + 1
    return len(cuts)


def _cells(line: Line, cuts: list[float]) -> list[list[Word]]:
    cells: list[list[Word]] = [[] for _ in range(len(cuts) + 1)]
    for w in line.words:
        cells[_column_of(w, cuts)].append(w)
    return cells


def _is_header(line: Line, following: list[Line]) -> bool:
    if line.has_digit or not following:
        return False
    return sum(1 for ln in following[:3] if ln.has_digit) >= min(3, len(following))


# ---------------------------------------------------------------------------
# Tables
# ---------------------------------------------------------------------------

_NUMBERISH_RE = re.compile(r"^[0-9\u0660-\u0669\u06F0-\u06F9][0-9\u0660-\u0669\u06F0-\u06F9,.\u066B\u066C%\u066A]*$")
# Separators that keep a number run together inside right-to-left text
# ("2026/09/01", "٢٠٢٦/٠٩/٠١"). A "-" doesn't: there each number is laid
# out on its own, so "2026-09-01" is drawn as "01-09-2026".
_NUMBER_SEPARATORS = {"/", ",", ".", ":", "\u066B", "\u066C"}


def _cell_text(words: list[Word], rtl_table: bool) -> str:
    """A cell's words in reading order. English reads from the left.
    Arabic, and numbers inside a right-to-left table, read from the right,
    except that a number (or a date: number, "/", number...) is itself
    written left to right. So "(15,000)" and "-3.2%" are drawn with the
    "(" and the "-" on the right, and "٢٠٢٦/٠٩/٠١" keeps its order.
    Pieces drawn touching are joined without a space."""
    if not words:
        return ""
    text = " ".join(w.text for w in words)
    rtl = bool(_ARABIC_LETTER_RE.search(text)) or (rtl_table and not re.search(r"[A-Za-z]", text))
    if not rtl:
        ordered = sorted(words, key=lambda w: w.x0)
    else:
        visual = sorted(words, key=lambda w: -w.x1)  # right to left
        ordered, i = [], 0
        while i < len(visual):
            j = i
            if _NUMBERISH_RE.match(visual[i].text):
                # extend over "separator, number" pairs drawn to the left
                while (j + 2 < len(visual) and visual[j + 1].text in _NUMBER_SEPARATORS
                       and _NUMBERISH_RE.match(visual[j + 2].text)):
                    j += 2
            ordered.extend(reversed(visual[i:j + 1]))
            i = j + 1
    out = ordered[0].text
    for a, b in zip(ordered, ordered[1:]):
        gap = max(0.0, b.x0 - a.x1, a.x0 - b.x1)
        out += ("" if gap < 0.15 * min(a.h, b.h) else " ") + b.text
    return out


def _data_lines(lines: list[Line]) -> list[Line]:
    """The lines under a header that belong to the table: until a big
    vertical gap. Trailing lines with no numbers (a note, a footer) are
    left out."""
    taken: list[Line] = []
    pitches: list[float] = []
    for ln in lines:
        if taken:
            gap = ln.y0 - taken[-1].y1
            typical = sorted(pitches)[len(pitches) // 2] if pitches else 2.5 * ln.h
            if gap > max(2.0 * typical, 1.5 * ln.h):
                break
            pitches.append(ln.y0 - taken[-1].y0)
        taken.append(ln)
    while taken and not taken[-1].has_digit:
        taken.pop()
    return taken


def _rows(n_cols: int, taken: list[Line], cuts: list[float], rtl_table: bool) -> list[list[str]]:
    raw = [_cells(ln, cuts) for ln in taken]
    filled = [sum(1 for r in raw if r[c]) for c in range(n_cols)]
    key_col = max(range(n_cols), key=lambda c: filled[c])
    numeric_cols = set()
    for c in range(n_cols):
        vals = [_cell_text(r[c], rtl_table) for r in raw if r[c]]
        if vals and sum(1 for v in vals if classify_numeric_cell(v) is not None) >= 0.8 * len(vals):
            numeric_cols.add(c)

    def is_fragment(cells):
        """A wrapped piece of a description: no amount and no date. (A
        number inside the text, "فاتورة رقم 4471", doesn't make it a row.)"""
        if any(cells[c] for c in numeric_cols):
            return False
        if any(_DATE_RE.match(w.text) for cell in cells for w in cell):
            return False
        return bool(numeric_cols) or not cells[key_col]

    groups: list[list[int]] = []  # line indexes making up each row
    for k, cells in enumerate(raw):
        if not is_fragment(cells) or not groups:
            groups.append([k])
            continue
        # Glue it to the row it sits closer to: the one above (text that
        # wraps downwards) or the one below (cells aligned to the bottom).
        above = taken[k].y0 - taken[k - 1].y1
        nxt = next((m for m in range(k + 1, len(raw)) if not is_fragment(raw[m])), None)
        below = taken[nxt].y0 - taken[k].y1 if nxt is not None else float("inf")
        if below < above - 0.5 and nxt == k + 1:
            groups.append([k])  # opens the next row; the row line joins it below
            groups[-1].append(-1)  # marker: waiting for its row line
        else:
            groups[-1].append(k)
    rows: list[list[str]] = []
    pending_prefix: list[int] = []
    merged: list[list[int]] = []
    for g in groups:
        if g[-1] == -1:
            pending_prefix = g[:-1]
            continue
        merged.append(pending_prefix + g)
        pending_prefix = []
    if pending_prefix:
        merged.append(pending_prefix)
    for g in merged:
        texts = []
        for c in range(n_cols):
            parts = [_cell_text(raw[k][c], rtl_table) for k in g if raw[k][c]]
            texts.append(" ".join(parts))
        rows.append(texts)
    return rows


def _single_column_rows(label: Label, taken: list[Line]) -> Optional[list[list[str]]]:
    """A one-column table (a balance column printed on its own page): only
    when every line is one number under the label."""
    rows = []
    for ln in taken:
        if len(ln.words) != 1 or classify_numeric_cell(ln.words[0].text) is None:
            return None
        w = ln.words[0]
        if w.x1 < label.x0 - 3 * w.h or w.x0 > label.x1 + 3 * w.h:
            return None
        rows.append([w.text])
    return rows


def _table_ok(n_cols: int, rows: list[list[str]], every_column: bool = True) -> bool:
    if len(rows) < MIN_ROWS:
        return False
    if n_cols == 1:
        return True
    if every_column and any(not any(r[c] for r in rows) for c in range(n_cols)):
        return False  # a header label with nothing under it: columns not understood
    busy = sum(1 for r in rows if sum(1 for v in r if v) >= 2)
    return busy >= 0.6 * len(rows)


def _has_debit_credit(rows: list[list[str]]) -> bool:
    """Two number columns that are almost never filled on the same row,
    each used on a fair share of rows: debit/credit, in/out, withdrawals/
    deposits. That's the table Document AI merges, so it's the one this
    module takes over."""
    n = len(rows)
    if n < MIN_ROWS or not rows or len(rows[0]) < 3:
        return False
    numeric = []
    for c in range(len(rows[0])):
        vals = [r[c] for r in rows if r[c]]
        nums = sum(1 for v in vals if classify_numeric_cell(v) is not None)
        if len(vals) >= max(2, 0.15 * n) and nums >= 0.8 * len(vals):
            numeric.append(c)
    for i, a in enumerate(numeric):
        for b in numeric[i + 1:]:
            either = sum(1 for r in rows if r[a] or r[b])
            both = sum(1 for r in rows if r[a] and r[b])
            if either >= 0.6 * n and both <= 0.1 * either:
                return True
    return False


# ---------------------------------------------------------------------------
# Tables
# ---------------------------------------------------------------------------

@dataclass
class _Table:
    labels: list[Label]  # left to right as drawn
    cuts: list[float]
    rtl: bool
    rows: list[list[str]] = field(default_factory=list)  # left to right as drawn
    before: list[str] = field(default_factory=list)
    ended_page: bool = False


def _table_at(lines: list[Line], i: int) -> Optional[tuple[_Table, int]]:
    """A table whose header is lines[i], and how many data lines it used."""
    if not _is_header(lines[i], lines[i + 1:]):
        return None
    labels = _labels(lines[i])
    taken = _data_lines(lines[i + 1:])
    if not taken:
        return None
    words = [w for ln in [lines[i]] + taken for w in ln.words]
    rtl = is_arabic_heavy(" ".join(w.text for w in words))
    if len(labels) == 1:
        rows = _single_column_rows(labels[0], taken)
        cuts: list[float] = []
    else:
        cuts = _cuts(labels, taken)
        rows = _rows(len(labels), taken, cuts, rtl)
    if rows is None or not _table_ok(len(labels), rows):
        return None
    return _Table(labels=labels, cuts=cuts, rtl=rtl, rows=rows), len(taken)


def _continued_at(prev: _Table, lines: list[Line], i: int) -> Optional[tuple[list[list[str]], int]]:
    """Rows of `prev` carried on to a new page that doesn't repeat the
    header: same columns as on the last page."""
    if len(prev.labels) < 2 or not lines[i].has_digit:
        return None
    taken = _data_lines(lines[i:])
    rows = _rows(len(prev.labels), taken, prev.cuts, prev.rtl) if taken else []
    if not _table_ok(len(prev.labels), rows, every_column=False):
        return None
    return rows, len(taken)


_PAGE_NUMBER_RE = re.compile(r"(صفحة|صفحه|page)\s*\d|\d+\s*(من|of|/)\s*\d+", re.IGNORECASE)


def _drop_page_furniture(lines: list[Line], height: float, keep: list[str]) -> list[Line]:
    """Running headers and "page N of M" footers sit in the top and bottom
    margins of every page. They'd stop a table from carrying on to the next
    page (or be read as one more row), so they're taken out; each distinct
    one is kept once, as text, except page numbers."""
    body = []
    for ln in lines:
        if ln.y1 < 0.07 * height or ln.y0 > 0.92 * height:
            text = ln.text()
            norm = re.sub(r"[\d\u0660-\u0669]+", "#", text)
            if not _PAGE_NUMBER_RE.search(text) and norm not in {re.sub(r"[\d\u0660-\u0669]+", "#", k) for k in keep}:
                keep.append(text)
            continue
        body.append(ln)
    return body


def extract_tables(pdf_path: str) -> Optional[DocumentContent]:
    import fitz

    try:
        doc = fitz.open(pdf_path)
    except Exception:
        return None
    try:
        if doc.needs_pass or doc.page_count == 0 or doc.page_count > MAX_PAGES:
            return None
        pages: list[list[Line]] = []
        furniture: list[str] = []
        all_words: list[Word] = []
        for page in doc:
            words = _page_words(page)
            if sum(len(w.text) for w in words) < 20:
                return None  # a scanned (or empty) page: needs OCR
            all_words.extend(words)
            pages.append(_drop_page_furniture(_lines(words), page.rect.height, furniture))
    finally:
        doc.close()
    if _looks_reversed(all_words):
        return None

    tables: list[_Table] = []
    text_blocks: list[str] = []
    for lines in pages:
        i = 0
        pending: list[str] = []  # lines since the last table on this page
        first_on_page = True
        while i < len(lines):
            found = _table_at(lines, i)
            prev = tables[-1] if tables else None
            carry_on = prev is not None and prev.ended_page and first_on_page
            if found:
                table, used = found
                if carry_on and [l.text() for l in prev.labels] == [l.text() for l in table.labels]:
                    prev.rows.extend(table.rows)  # header repeated on the new page
                    prev.cuts = table.cuts
                    # lines above a repeated header are running headers: dropped
                else:
                    table.before = pending[-3:]
                    text_blocks.extend(pending[:-3])
                    tables.append(table)
                pending = []
                i += 1 + used
                first_on_page = False
                tables[-1].ended_page = i >= len(lines)
                continue
            if carry_on:
                cont = _continued_at(prev, lines, i)
                if cont:
                    rows, used = cont
                    prev.rows.extend(rows)
                    pending = []
                    i += used
                    first_on_page = False
                    prev.ended_page = i >= len(lines)
                    continue
            pending.append(lines[i].text())
            i += 1
        text_blocks.extend(pending)
        if tables and pending:
            tables[-1].ended_page = False

    if not any(_has_debit_credit(t.rows) for t in tables):
        return None
    text_blocks.extend(furniture)

    blocks: list[TableBlock] = []
    for t in tables:
        rows = [[l.text() for l in t.labels]] + t.rows
        if t.rtl:  # reading order: the right-most column first
            rows = [list(reversed(r)) for r in rows]
        blocks.append(TableBlock(rows=rows, preceding_paragraphs=t.before))
    return DocumentContent(tables=blocks, text_blocks=text_blocks)


def process_pdf_to_xlsx(input_path: str, output_path: str) -> bool:
    """Writes the workbook and returns True when the text layer gave a
    confident debit/credit table; returns False (writing nothing)
    otherwise, and the caller uses the usual engines."""
    from xlsx_builder import build_workbook

    try:
        content = extract_tables(input_path)
    except Exception:
        return False
    if content is None:
        return False
    build_workbook(content).save(output_path)
    return True
