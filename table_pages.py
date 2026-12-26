"""Which pages of a PDF have a table, so only those go to Form Parser.

Form Parser costs $30 per 1,000 pages and Enterprise Document OCR $1.50.
PDF→Word used to send every page to both (Form Parser only to find tables);
PDF→Excel every page to Form Parser. A page is sent to Form Parser when it
might hold a table; a page that is plainly running text is not.

The test leans to "yes": a page goes to Form Parser on any one of
  * ruling lines that cross like a grid (drawn in the PDF, or dark lines in a
    scan's picture),
  * PyMuPDF's own table finder seeing a table,
  * words laid out in columns: several lines split into 3+ pieces by wide
    gaps, the gaps falling at the same places from line to line, or a page
    that is mostly a column of figures,
  * a page we can't read at all (no words from the PDF and none from OCR).
A miss would drop a table from the result, so anything doubtful counts as
a table: the saving comes from plain text pages, which are most pages.
"""
from __future__ import annotations

import re
from typing import Iterable, Optional, Sequence

_NUMBER = re.compile(r"^[-+(]?[\d\u0660-\u0669\u06F0-\u06F9][\d\u0660-\u0669\u06F0-\u06F9.,٫٬/:%-]*\)?$")

# A word: (x0, y0, x1, y1, text) in page points (PDF) or 0..1 page units (OCR).
Word = tuple[float, float, float, float, str]


def _rows(words: Sequence[Word], line_tol: float) -> list[list[Word]]:
    """Words grouped into visual lines by their vertical middle."""
    rows: list[list[Word]] = []
    for w in sorted(words, key=lambda w: ((w[1] + w[3]) / 2, w[0])):
        mid = (w[1] + w[3]) / 2
        if rows:
            last = rows[-1]
            last_mid = sum((x[1] + x[3]) / 2 for x in last) / len(last)
            if abs(mid - last_mid) <= line_tol:
                last.append(w)
                continue
        rows.append([w])
    return [sorted(r, key=lambda w: w[0]) for r in rows]


def _segments(row: list[Word], gap: float) -> list[tuple[float, float]]:
    """Horizontal pieces of a line separated by gaps wider than `gap`."""
    segs: list[list[float]] = []
    for w in row:
        if segs and w[0] - segs[-1][1] <= gap:
            segs[-1][1] = max(segs[-1][1], w[2])
        else:
            segs.append([w[0], w[2]])
    return [(a, b) for a, b in segs]


def columns_in_words(words: Sequence[Word], page_width: float) -> bool:
    """Words laid out like a table: 3+ lines that break into 3+ pieces (or
    2 pieces holding numbers) at gaps that line up from line to line."""
    words = [w for w in words if w[4].strip()]
    if len(words) < 6:
        return False
    heights = sorted(w[3] - w[1] for w in words)
    h = heights[len(heights) // 2] or page_width * 0.012
    rows = _rows(words, line_tol=h * 0.5)
    gap = max(h * 1.6, page_width * 0.025)
    # A column of figures (a table's last column carried onto the next page,
    # a list of amounts): most lines are nothing but numbers.
    numeric_only = sum(all(_NUMBER.match(w[4]) for w in row) for row in rows)
    if numeric_only >= 6 and numeric_only >= 0.5 * len(rows):
        return True
    split_rows = []
    for row in rows:
        segs = _segments(row, gap)
        numeric = sum(any(c.isdigit() for c in w[4]) for w in row)
        if len(segs) >= 3 or (len(segs) == 2 and numeric >= 1 and len(row) <= 8):
            split_rows.append(segs)
    if len(split_rows) < 3:
        return False
    # Do the gaps repeat? A column edge seen in 3+ split lines.
    edges: list[float] = []
    for segs in split_rows:
        edges += [b for _, b in segs[:-1]] + [a for a, _ in segs[1:]]
    tol = page_width * 0.03
    edges.sort()
    best = run = 1
    for a, b in zip(edges, edges[1:]):
        run = run + 1 if b - a <= tol else 1
        best = max(best, run)
    return best >= 3


def grid_in_segments(h_lines: Iterable[float], v_lines: Iterable[float]) -> bool:
    """Ruling lines that make a grid: 2+ horizontal and 2+ vertical, or 3+
    horizontal rules alone (tables drawn with row lines only)."""
    h, v = list(h_lines), list(v_lines)
    return (len(h) >= 2 and len(v) >= 2) or len(h) >= 3


def _pdf_page_lines(page) -> tuple[list[float], list[float]]:
    """Long horizontal / vertical strokes and rectangle edges drawn on the page."""
    w, ht = page.rect.width, page.rect.height
    hs, vs = [], []
    try:
        drawings = page.get_drawings()
    except Exception:
        return hs, vs
    for d in drawings:
        for item in d.get("items", []):
            kind = item[0]
            if kind == "l":
                p, q = item[1], item[2]
                if abs(p.y - q.y) < 1.5 and abs(p.x - q.x) > w * 0.15:
                    hs.append(round(p.y))
                elif abs(p.x - q.x) < 1.5 and abs(p.y - q.y) > ht * 0.03:
                    vs.append(round(p.x))
            elif kind == "re":
                r = item[1]
                if r.width > w * 0.15 and r.height < 3:
                    hs.append(round(r.y0))
                elif r.height > ht * 0.03 and r.width < 3:
                    vs.append(round(r.x0))
                elif r.width > w * 0.05 and r.height > 8:  # a cell box: four edges
                    hs += [round(r.y0), round(r.y1)]
                    vs += [round(r.x0), round(r.x1)]
    return sorted(set(hs)), sorted(set(vs))


def _raster_lines(page) -> tuple[list[float], list[float]]:
    """Dark ruling lines in the page picture (scans), at low resolution."""
    try:
        import numpy as np
        import fitz

        pix = page.get_pixmap(matrix=fitz.Matrix(0.7, 0.7), colorspace=fitz.csGRAY, alpha=False)
        img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
    except Exception:
        return [], []
    dark = img < 110
    hs = [y for y in range(dark.shape[0]) if _longest_run(dark[y]) > dark.shape[1] * 0.35]
    vs = [x for x in range(dark.shape[1]) if _longest_run(dark[:, x]) > dark.shape[0] * 0.06]
    return _merge_close(hs), _merge_close(vs)


def _longest_run(line) -> int:
    best = cur = 0
    for v in line:
        cur = cur + 1 if v else 0
        if cur > best:
            best = cur
    return best


def _merge_close(xs: list[int], tol: int = 3) -> list[int]:
    out: list[int] = []
    for x in xs:
        if not out or x - out[-1] > tol:
            out.append(x)
    return out


def _find_tables(page) -> bool:
    try:
        found = page.find_tables()
        return any(t.row_count >= 2 and t.col_count >= 2 for t in found.tables)
    except Exception:
        return False


def page_has_table(page, ocr_words: Optional[Sequence[Word]] = None) -> bool:
    """True when this PyMuPDF page might hold a table (see the module notes).
    `ocr_words`, in 0..1 page units, stand in for a scan's missing text."""
    width = page.rect.width
    words = [(w[0], w[1], w[2], w[3], w[4]) for w in page.get_text("words")]
    if len("".join(w[4] for w in words)) >= 20:
        if columns_in_words(words, width):
            return True
        if grid_in_segments(*_pdf_page_lines(page)):
            return True
        return _find_tables(page)
    # A scan (or a page drawn as a picture): its lines, and OCR's words.
    if grid_in_segments(*_pdf_page_lines(page)) or grid_in_segments(*_raster_lines(page)):
        return True
    if ocr_words is None:
        return True  # nothing to go by: let Form Parser look
    if len(ocr_words) < 3:
        return False  # a blank or near-blank page
    return columns_in_words(ocr_words, 1.0)


def ocr_words_by_page(ocr_document) -> list[list[Word]]:
    """Document OCR's tokens as words in 0..1 page units, page by page."""
    text = ocr_document.text or ""
    out: list[list[Word]] = []
    for page in ocr_document.pages:
        words: list[Word] = []
        for tok in page.tokens or []:
            layout = tok.layout
            verts = list(layout.bounding_poly.normalized_vertices or [])
            if not verts:
                continue
            xs, ys = [v.x for v in verts], [v.y for v in verts]
            t = "".join(text[int(s.start_index or 0): int(s.end_index)] for s in layout.text_anchor.text_segments)
            words.append((min(xs), min(ys), max(xs), max(ys), t))
        out.append(words)
    return out


def table_pages(pdf_path: str, ocr_document=None) -> list[int]:
    """0-based indexes of the pages that should go to Form Parser. On any
    problem reading the file: every page (as before this module)."""
    try:
        import fitz

        ocr_words = ocr_words_by_page(ocr_document) if ocr_document is not None else None
        with fitz.open(pdf_path) as doc:
            return [i for i, page in enumerate(doc)
                    if page_has_table(page, ocr_words[i] if ocr_words and i < len(ocr_words) else None)]
    except Exception:
        try:
            import fitz

            with fitz.open(pdf_path) as doc:
                return list(range(doc.page_count))
        except Exception:
            return []
