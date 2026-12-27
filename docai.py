"""Google Cloud Document AI integration — optional quality upgrade for the
Arabic PDF→Word and PDF→Excel converters.

This module is fully opt-in and fails soft: every entry point raises
``DocAIUnavailable`` on *any* problem (missing/invalid credentials, network
error, quota exhausted, malformed response, unsupported page count, ...).
Callers (main.py) catch that and fall back to the existing self-hosted /
Adobe pipeline — a user must never see a Document AI-specific error, and
the tool must keep working exactly as before if the env vars below are
never set.

Required environment variables (all five must be set, or ``is_configured()``
returns False and callers skip this module entirely):

  GOOGLE_APPLICATION_CREDENTIALS_JSON  — the full service-account JSON as a
                                          string (NOT a file path). Parsed
                                          straight into memory since
                                          serverless/container filesystems
                                          aren't guaranteed persistent.
  GOOGLE_CLOUD_PROJECT_ID
  GOOGLE_CLOUD_LOCATION                — e.g. "us"
  GOOGLE_DOCAI_OCR_PROCESSOR_ID        — "Document OCR" processor, used by
                                          PDF→Word for text
  GOOGLE_DOCAI_FORM_PROCESSOR_ID       — "Form Parser" processor, used by
                                          PDF→Excel for everything, and by
                                          PDF→Word for table detection
                                          (Document OCR alone frequently
                                          reports no tables on tabular
                                          documents)

Optional:
  GOOGLE_DOCAI_TIMEOUT_SECONDS         — per-request timeout (default 60)
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from typing import Callable, Optional

import docai_usage

# Bump this whenever the DOCX/XLSX-building logic below changes format —
# main.py's cache keys on (provider_name, provider_version), so an
# unbumped version means a cached result from before the change gets
# served forever instead of a freshly regenerated one.
DOCAI_PROVIDER_VERSION = "docai-v8-2026-12"

_LATIN_LETTER_RE = re.compile(r"[A-Za-z]")
DOCAI_TIMEOUT_SECONDS = int(os.environ.get("GOOGLE_DOCAI_TIMEOUT_SECONDS", "60"))

log = logging.getLogger("pdfmasry")

# Seconds left in the whole request's budget (main.py sets it to its _remaining_seconds; None in
# tests or scripts). Each Document AI call gets at most that, minus a reserve, instead of its own
# fixed timeout: two calls in a row (OCR, then Form Parser) could otherwise outlast the request
# and end in a 504 before anything else could run.
remaining_seconds: Optional[Callable[[], float]] = None
FALLBACK_RESERVE_SECONDS = 15  # kept for the self-hosted engine if Document AI fails
DOCX_BUILD_RESERVE_SECONDS = 6  # kept for building the .docx after the last call
MIN_CALL_SECONDS = 5


def _call_timeout(reserve: float) -> float:
    """The timeout for the next call, or DocAIUnavailable(timeout) when too little time is left."""
    timeout = float(DOCAI_TIMEOUT_SECONDS)
    if remaining_seconds is not None:
        timeout = min(timeout, remaining_seconds() - reserve)
    if timeout < MIN_CALL_SECONDS:
        raise DocAIUnavailable("ما فيش وقت كفاية لطلب Document AI ده", reason="timeout")
    return timeout

# Document AI's synchronous processDocument call is capped at 15 pages for
# these processor types. Larger files would need the async batch API (GCS
# input/output buckets), which isn't provisioned here — so we bail out to
# the fallback engine instead of trying and failing mid-request.
MAX_SYNC_PAGES = 15

# Form Parser only for the pages that may hold a table (table_pages.py); the
# rest of a Word file is Document OCR alone, the rest of an Excel file is read
# by Document OCR. On since the live comparison (10 files, same result, 40% less);
# DOCAI_SELECTIVE_FORM=off turns it off without a deploy of new code, and a
# request can still ask for either way (main.py, X-Pdfmasry-Variant).
SELECTIVE_FORM = os.environ.get("DOCAI_SELECTIVE_FORM", "on").lower() in ("1", "on", "true", "yes")

# Optional safety cap on Form Parser pages per Cairo day (0 = no cap). Over
# it, files go to the self-hosted engine (counted as limit_hit:daily_cap).
DAILY_FORM_PAGE_CAP = int(os.environ.get("DOCAI_DAILY_FORM_PAGE_CAP", "0"))


class DocAIUnavailable(Exception):
    """Any condition that should trigger fallback to the existing engine.

    ``reason`` says why, for the response and the logs:
    "pages_over_15" (too many pages for the synchronous API), "quota",
    "timeout", or "error" (anything else)."""

    def __init__(self, message: str = "", reason: str = "error"):
        super().__init__(message)
        self.reason = reason


def _env(name: str) -> Optional[str]:
    val = os.environ.get(name)
    return val if val else None


def is_configured() -> bool:
    """True only if every required env var is present. Cheap — safe to call
    on every request; this is what lets the tools keep working unmodified
    when the credentials haven't been added yet."""
    return all([
        _env("GOOGLE_APPLICATION_CREDENTIALS_JSON"),
        _env("GOOGLE_CLOUD_PROJECT_ID"),
        _env("GOOGLE_CLOUD_LOCATION"),
        _env("GOOGLE_DOCAI_OCR_PROCESSOR_ID"),
        _env("GOOGLE_DOCAI_FORM_PROCESSOR_ID"),
    ])


_client_lock = threading.Lock()
_client_cache: dict[str, object] = {}


def _get_client():
    """Lazily build (and cache for the process lifetime) a
    DocumentProcessorServiceClient from the JSON in
    GOOGLE_APPLICATION_CREDENTIALS_JSON. Never touches disk."""
    with _client_lock:
        cached = _client_cache.get("client")
        if cached is not None:
            return cached

        try:
            from google.cloud import documentai
            from google.oauth2 import service_account
        except ImportError as exc:
            raise DocAIUnavailable(f"مكتبة Document AI غير مثبتة: {exc}")

        raw = _env("GOOGLE_APPLICATION_CREDENTIALS_JSON")
        try:
            info = json.loads(raw)
        except (json.JSONDecodeError, TypeError) as exc:
            raise DocAIUnavailable(f"GOOGLE_APPLICATION_CREDENTIALS_JSON غير صالح: {exc}")

        try:
            credentials = service_account.Credentials.from_service_account_info(
                info, scopes=["https://www.googleapis.com/auth/cloud-platform"],
            )
            location = _env("GOOGLE_CLOUD_LOCATION")
            client = documentai.DocumentProcessorServiceClient(
                credentials=credentials,
                client_options={"api_endpoint": f"{location}-documentai.googleapis.com"},
            )
        except Exception as exc:
            raise DocAIUnavailable(f"فشل تهيئة عميل Document AI: {exc}")

        _client_cache["client"] = client
        return client


def _processor_name(processor_id: str) -> str:
    project = _env("GOOGLE_CLOUD_PROJECT_ID")
    location = _env("GOOGLE_CLOUD_LOCATION")
    return f"projects/{project}/locations/{location}/processors/{processor_id}"


def _guard_page_count(pdf_path: str) -> None:
    try:
        import fitz
        with fitz.open(pdf_path) as doc:
            if doc.page_count > MAX_SYNC_PAGES:
                raise DocAIUnavailable(
                    f"الملف {doc.page_count} صفحة — يتجاوز حد المعالجة الفورية "
                    f"لـ Document AI ({MAX_SYNC_PAGES} صفحة)",
                    reason=f"pages_over_{MAX_SYNC_PAGES}",
                )
    except DocAIUnavailable:
        raise
    except Exception:
        # Can't even open it to count pages — let the real API call fail
        # naturally below and surface as DocAIUnavailable there.
        pass


def _process_document(pdf_path: str, processor_id: str, reserve: float = FALLBACK_RESERVE_SECONDS):
    from google.api_core import exceptions as google_exceptions
    from google.cloud import documentai

    client = _get_client()
    name = _processor_name(processor_id)

    with open(pdf_path, "rb") as f:
        content = f.read()

    request = documentai.ProcessRequest(
        name=name,
        raw_document=documentai.RawDocument(content=content, mime_type="application/pdf"),
    )

    kind = "ocr" if processor_id == _env("GOOGLE_DOCAI_OCR_PROCESSOR_ID") else (
        "form" if processor_id == _env("GOOGLE_DOCAI_FORM_PROCESSOR_ID") else "other")
    timeout = _call_timeout(reserve)
    try:
        result = client.process_document(request=request, timeout=timeout)
    except google_exceptions.ResourceExhausted as exc:
        raise DocAIUnavailable(f"تجاوز الحصة المجانية لـ Document AI: {exc}", reason="quota")
    except google_exceptions.DeadlineExceeded as exc:
        raise DocAIUnavailable(f"انتهت مهلة Document AI: {exc}", reason="timeout")
    except google_exceptions.GoogleAPICallError as exc:
        raise DocAIUnavailable(f"خطأ Document AI: {exc}")
    except Exception as exc:
        timed_out = isinstance(exc, TimeoutError) or "deadline" in str(exc).lower() or "timed out" in str(exc).lower()
        raise DocAIUnavailable(f"فشل استدعاء Document AI: {exc}", reason="timeout" if timed_out else "error")

    # Billed pages (a failed call is not billed): the daily counter.
    docai_usage.add(f"{kind}_pages", len(result.document.pages))
    docai_usage.add(f"{kind}_calls")
    return result.document


# Document AI reads Arabic with Persian look-alikes: "٢٠٢٦" as "۲۰۲٦", "مدين"
# as "مدین", "كود" as "کود". One character for one, so every text offset in
# the response still points at the same place.
_PERSIAN_TO_ARABIC = str.maketrans("۰۱۲۳۴۵۶۷۸۹یک", "٠١٢٣٤٥٦٧٨٩يك")
_PERSIAN_ONLY_LETTERS = re.compile("[پچژگ]")
_ARABIC_LETTER = re.compile("[\u0621-\u064A]")


def _arabic_script(text: str) -> str:
    """Persian digits, yeh and keheh -> Arabic, when the text is Arabic.
    A Persian document (پ چ ژ گ appear) and text with no Arabic letters are
    returned as they are."""
    if not text or not _ARABIC_LETTER.search(text):
        return text
    if len(_PERSIAN_ONLY_LETTERS.findall(text)) >= 3:
        return text
    return text.translate(_PERSIAN_TO_ARABIC)


_NUM_CHARS = set("0123456789٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹,.٫٬")
_TO_ASCII = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹٫", "01234567890123456789.", "٬,")


def _number_value(s: str) -> Optional[str]:
    if not s or not set(s) <= _NUM_CHARS or not any(c not in ",.٫٬" for c in s):
        return None
    return s.translate(_TO_ASCII)


def _digits_from_pdf_text(document, pdf_path: str) -> int:
    """Where the PDF has a real text layer, a number Google read differently
    from the number printed in the same place (an Arabic-Indic ٥ read as 0)
    is taken from the PDF. Only same-length numbers are replaced, so the
    response's text offsets stay valid. Returns how many were replaced.

    The PDF's digits are read left to right by position: that is how numbers
    are shown, while the text layer of a right-to-left line can store them
    reversed."""
    try:
        import fitz  # PyMuPDF
        pdf = fitz.open(pdf_path)
    except Exception:
        return 0
    text = list(document.text or "")
    replaced = 0
    try:
        for page_no, page in enumerate(document.pages):
            if page_no >= len(pdf):
                break
            pdf_page = pdf[page_no]
            if pdf_page.rotation:
                continue
            width, height = pdf_page.rect.width, pdf_page.rect.height
            chars = []
            for block in pdf_page.get_text("rawdict").get("blocks", []):
                for line in block.get("lines", []):
                    for span in line.get("spans", []):
                        for ch in span.get("chars", []):
                            if ch["c"] in _NUM_CHARS:
                                x0, y0, x1, y1 = ch["bbox"]
                                chars.append(((x0 + x1) / 2 / width, (y0 + y1) / 2 / height, x0, ch["c"]))
            if not chars:
                continue
            for token in page.tokens:
                segs = token.layout.text_anchor.text_segments
                if len(segs) != 1:
                    continue
                start, end = int(segs[0].start_index or 0), int(segs[0].end_index)
                raw = "".join(text[start:end])
                seen = raw.strip()
                seen_value = _number_value(seen)
                box = _bbox_from_layout(token.layout)
                if seen_value is None or box is None:
                    continue
                x_min, y_min, x_max, y_max = box
                inside = sorted((x, c) for cx, cy, x, c in chars if x_min <= cx <= x_max and y_min <= cy <= y_max)
                printed = "".join(c for _, c in inside)
                printed_value = _number_value(printed)
                if printed_value is None or printed_value == seen_value or len(printed) != len(seen):
                    continue
                offset = start + raw.index(seen)
                text[offset:offset + len(printed)] = list(printed)
                replaced += 1
    finally:
        pdf.close()
    if replaced:
        document.text = "".join(text)
    return replaced


def _clean_response(document, pdf_path: str):
    """Fix what Google's reading gets wrong in Arabic before anything is built."""
    document.text = _arabic_script(document.text or "")
    _digits_from_pdf_text(document, pdf_path)
    return document


def _layout_text(document_text: str, layout) -> str:
    """Resolve a Document AI Layout's text_anchor into the substring of the
    document's full text it refers to. Document AI already returns this in
    correct logical reading order (including for Arabic), which is the
    whole reason this module exists — no bidi post-processing needed here,
    unlike the self-hosted pdf2docx/pdfplumber path."""
    if layout is None or not layout.text_anchor.text_segments:
        return ""
    parts = []
    for seg in layout.text_anchor.text_segments:
        start = int(seg.start_index) if seg.start_index else 0
        end = int(seg.end_index)
        parts.append(document_text[start:end])
    return "".join(parts).strip()


def _bbox_from_layout(layout) -> Optional[tuple[float, float, float, float]]:
    """Return (x_min, y_min, x_max, y_max) in normalized [0,1] page
    coordinates for a Layout's bounding_poly, or None if unavailable.

    Normalized coordinates are page-geometry-based, not tied to either
    processor's own text numbering — which is what makes them usable to
    compare layout elements that came from two *different* Document AI
    responses (Document OCR's paragraphs vs. Form Parser's tables) run
    against the same PDF pages.
    """
    if layout is None:
        return None
    poly = layout.bounding_poly
    verts = list(poly.normalized_vertices) if poly and poly.normalized_vertices else []
    if not verts:
        return None
    xs = [v.x for v in verts]
    ys = [v.y for v in verts]
    return (min(xs), min(ys), max(xs), max(ys))


def _bbox_overlaps(a, b, threshold: float = 0.5) -> bool:
    """True if bbox `a` has at least `threshold` fraction of its own area
    covered by bbox `b`. Used to decide whether an OCR paragraph's region
    is already covered by a detected table (so its text is skipped rather
    than duplicated). Missing bounding boxes never count as overlapping —
    better to risk a rare duplicate line than silently drop text."""
    if a is None or b is None:
        return False
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    iw = max(0.0, min(ax1, bx1) - max(ax0, bx0))
    ih = max(0.0, min(ay1, by1) - max(ay0, by0))
    a_area = max(1e-9, (ax1 - ax0) * (ay1 - ay0))
    return (iw * ih / a_area) >= threshold


def _set_explicit_table_borders(docx_table) -> None:
    """Set visible single-line borders directly in the table's own XML,
    rather than relying solely on the "Table Grid" style name resolving
    correctly in every Word/LibreOffice version that opens the file —
    belt-and-suspenders so the table is never rendered borderless.

    Border weight (sz=6, i.e. 0.75pt) and zeroed cell margins match a
    reference iLovePDF-generated docx byte-for-byte, compared directly
    via its raw XML."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tbl_pr = docx_table._tbl.tblPr

    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        edge_el = OxmlElement(f"w:{edge}")
        edge_el.set(qn("w:val"), "single")
        edge_el.set(qn("w:sz"), "6")
        edge_el.set(qn("w:space"), "0")
        edge_el.set(qn("w:color"), "000000")
        borders.append(edge_el)
    tbl_pr.append(borders)

    cell_margins = OxmlElement("w:tblCellMar")
    for edge in ("top", "left", "bottom", "right"):
        margin_el = OxmlElement(f"w:{edge}")
        margin_el.set(qn("w:w"), "0")
        margin_el.set(qn("w:type"), "dxa")
        cell_margins.append(margin_el)
    tbl_pr.append(cell_margins)


def _is_ltr_text(text: str, doc_has_arabic: bool) -> bool:
    """Whether a paragraph or cell should be written left-to-right.

    Anything containing an Arabic character keeps the RTL treatment below,
    unchanged. A document with no Arabic at all is LTR throughout. Inside a
    document that does contain Arabic, only text with Latin letters flips:
    a bare number in an Arabic table ("1,250,000") keeps following the
    table's RTL direction, which is what the RTL styles were built for.
    """
    import arabic_docx

    if arabic_docx.ARABIC_RE.search(text):
        return False
    return not doc_has_arabic or bool(_LATIN_LETTER_RE.search(text))


def _ltr_paragraph_style(docx_doc, style_id: str, spacing_before_twips: Optional[int] = None):
    """LTR twin of arabic_docx.ensure_rtl_paragraph_style (same font and
    spacing, no bidi). Created only when an LTR paragraph is actually
    written, so an all-Arabic document's styles.xml stays byte-identical."""
    from docx.enum.style import WD_STYLE_TYPE
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    styles = docx_doc.styles
    try:
        return styles[style_id]
    except KeyError:
        pass

    style = styles.add_style(style_id, WD_STYLE_TYPE.PARAGRAPH)
    style.base_style = styles["Normal"]
    style.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT
    if spacing_before_twips is not None:
        spacing = OxmlElement("w:spacing")
        spacing.set(qn("w:before"), str(spacing_before_twips))
        style.element.get_or_add_pPr().append(spacing)
    fonts = OxmlElement("w:rFonts")
    for attr in ("w:ascii", "w:hAnsi", "w:cs"):
        fonts.set(qn(attr), "Arial")
    style.element.get_or_add_rPr().append(fonts)
    return style


def _write_ltr(paragraph, style) -> None:
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    paragraph.style = style
    paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT


def _add_docx_table(docx_doc, full_text: str, table, table_style, doc_has_arabic: bool = True) -> None:
    """Append a real Word table (w:tbl) built from a Document AI table,
    with the same RTL style used everywhere else in the document and
    explicit visible borders. Cells that _is_ltr_text picks are written
    LTR instead."""
    import arabic_docx

    rows = list(table.header_rows) + list(table.body_rows)
    col_count = max((len(row.cells) for row in rows), default=0)
    if not rows or col_count == 0:
        return

    docx_table = docx_doc.add_table(rows=0, cols=col_count)
    docx_table.style = "Table Grid"
    _set_explicit_table_borders(docx_table)
    for row in rows:
        row_cells = docx_table.add_row().cells
        for i, cell in enumerate(row.cells):
            if i >= col_count:
                break
            row_cells[i].text = _layout_text(full_text, cell.layout) if cell.layout else ""
            for paragraph in row_cells[i].paragraphs:
                if _is_ltr_text(paragraph.text, doc_has_arabic):
                    _write_ltr(paragraph, _ltr_paragraph_style(docx_doc, "DocAI Table Paragraph LTR", 14))
                    continue
                paragraph.style = table_style
                arabic_docx.mark_paragraph_rtl(
                    paragraph,
                    force=True,
                    align_to_start=True,
                )
    arabic_docx.mark_table_rtl(docx_table, mirror_columns=False)


def _set_section_rtl(docx_doc) -> None:
    """Mark the document's section itself as right-to-left, in addition
    to each paragraph's own style. Every paragraph in this document
    already carries bidi + right alignment via its style, which is the
    correct per-paragraph setting — this adds the document-level flag on
    top, matching how a fully-RTL document is described end to end
    rather than relying solely on per-paragraph settings applying before
    any first render."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    sect_pr = docx_doc.sections[0]._sectPr
    bidi_el = sect_pr.find(qn("w:bidi"))
    if bidi_el is None:
        sect_pr.append(OxmlElement("w:bidi"))


def _build_docx_from_ocr(ocr_document, form_document, output_path: str) -> None:
    """Build a DOCX from Document OCR's text merged with Form Parser's
    tables, preserving both running text and real table structure.

    Document OCR gives excellent Arabic text quality but frequently
    reports no page.tables at all for documents that are visually
    tabular (e.g. financial reports) — it's a text processor first.
    Form Parser is the processor actually built for table detection, so
    its tables are used here instead, keyed onto the OCR text by page
    position (bounding boxes) rather than text offset, since the two
    responses are independent documents with unrelated text numbering.

    ``form_document`` may be None (its call failed or was skipped) — the
    conversion still proceeds as OCR-text-only in that case rather than
    losing the whole result over a table-detection hiccup.
    """
    from docx import Document as DocxDocument

    import arabic_docx

    ocr_text = ocr_document.text or ""
    form_text = form_document.text if form_document is not None else ""
    doc_has_arabic = bool(arabic_docx.ARABIC_RE.search(ocr_text) or arabic_docx.ARABIC_RE.search(form_text))

    docx_doc = DocxDocument()
    if doc_has_arabic:
        _set_section_rtl(docx_doc)

    # RTL alignment is baked into these styles (jc="left" + bidi in the
    # style definition itself) and repeated as direct paragraph formatting,
    # not decided per-paragraph from that paragraph's own text — in an
    # Arabic document a cell whose whole content is "100%" or "6,993,250"
    # must still render right-aligned, matching how other Word-generation
    # tools (e.g. iLovePDF) structure this. Text _is_ltr_text picks (an
    # English document, or English sentences inside an Arabic one) is
    # written LTR instead.
    body_style = arabic_docx.ensure_rtl_paragraph_style(docx_doc, "DocAI Body Text", font_name="Arial")
    table_style = arabic_docx.ensure_rtl_paragraph_style(
        docx_doc, "DocAI Table Paragraph", font_name="Arial", spacing_before_twips=14,
    )

    def add_body_paragraph(text: str) -> None:
        if _is_ltr_text(text, doc_has_arabic):
            _write_ltr(docx_doc.add_paragraph(text), _ltr_paragraph_style(docx_doc, "DocAI Body Text LTR"))
            return
        paragraph = docx_doc.add_paragraph(text, style=body_style)
        arabic_docx.mark_paragraph_rtl(
            paragraph,
            force=True,
            align_to_start=True,
        )

    wrote_any = False
    ocr_pages = list(ocr_document.pages)
    form_pages = list(form_document.pages) if form_document is not None else []

    for page_index, page in enumerate(ocr_pages):
        paragraphs = list(page.paragraphs or [])
        form_page = form_pages[page_index] if page_index < len(form_pages) else None
        tables = list(form_page.tables or []) if form_page is not None else []
        table_bboxes = [_bbox_from_layout(t.layout) for t in tables]

        if paragraphs or tables:
            blocks: list[tuple[float, str, object]] = [
                (bbox[1] if bbox else 0.0, "table", t) for t, bbox in zip(tables, table_bboxes)
            ]
            for para in paragraphs:
                p_bbox = _bbox_from_layout(para.layout)
                if any(_bbox_overlaps(p_bbox, tb) for tb in table_bboxes):
                    continue  # region already covered by a detected table — skip to avoid duplicating it as text
                text = _layout_text(ocr_text, para.layout)
                if text.strip():
                    blocks.append((p_bbox[1] if p_bbox else 0.0, "paragraph", text))
            blocks.sort(key=lambda b: b[0])

            for _sort_key, kind, obj in blocks:
                if kind == "table":
                    _add_docx_table(docx_doc, form_text, obj, table_style, doc_has_arabic)
                else:
                    add_body_paragraph(obj)
                wrote_any = True
        elif page.layout:
            for line in _layout_text(ocr_text, page.layout).splitlines():
                if not line.strip():
                    continue
                add_body_paragraph(line)
                wrote_any = True

        if page_index < len(ocr_pages) - 1:
            docx_doc.add_page_break()

    if not wrote_any:
        raise DocAIUnavailable("Document AI لم يستخرج أي نص من الملف")

    docx_doc.save(output_path)


def _y_range(layout) -> tuple[float, float] | None:
    verts = list(layout.bounding_poly.normalized_vertices) if layout is not None else []
    if not verts:
        return None
    ys = [v.y for v in verts]
    return min(ys), max(ys)


def _text_outside_table(page, full_text: str, table, side: str) -> set[str]:
    """Text lines on `page` above ("above") or below ("below") `table`.
    Only lines with letters count, so a bare page number never does."""
    box = _y_range(table.layout)
    if box is None:
        return set()
    found = set()
    for para in list(page.paragraphs or []) or list(page.lines or []):
        r = _y_range(para.layout)
        if r is None:
            continue
        mid = (r[0] + r[1]) / 2
        if (side == "above" and mid < box[0]) or (side == "below" and mid > box[1]):
            text = " ".join(_layout_text(full_text, para.layout).split())
            if re.search(r"[^\W\d_]", text):
                found.add(text)
    return found


def _cell_box(layout) -> tuple[float, float, float, float] | None:
    verts = list(layout.bounding_poly.normalized_vertices) if layout is not None else []
    if not verts:
        return None
    xs = [v.x for v in verts]
    ys = [v.y for v in verts]
    if max(xs) <= min(xs) or max(ys) <= min(ys):
        return None
    return min(xs), min(ys), max(xs), max(ys)


_NUMBERISH = re.compile(r"^[\d٠-٩۰-۹,.٫٬%٪()+\-−]+$")


_BORDER_PIPES = re.compile(r"(^\s*\|+\s*|\s*\|+\s*$|\s\|+\s)")


def _clean_ocr(text: str) -> str:
    """OCR noise in table cells: table borders read as "|", and the Persian
    kaf (ک) Document AI sometimes outputs for the Arabic kaf (ك)."""
    text = _BORDER_PIPES.sub(" ", text).replace("ک", "ك")
    # A wrapped "(ج.م)" read back as ")(ج.م": a ")(" pair before text with
    # no other bracket is never valid.
    text = re.sub(r"\)\(([^()]+)$", r"(\1)", text.strip())
    return " ".join(text.split())


def _join_cell_lines(lines: list[str]) -> str:
    lines = [_clean_ocr(ln) for ln in lines]
    lines = [ln for ln in lines if ln]
    tight = re.sub(r"%+", "%", "".join(lines))  # "%" split into its own cell, then joined twice
    return tight if lines and _NUMBERISH.match(tight) else " ".join(lines)


def _tokens_in(page, full_text: str, layout) -> list[tuple[str, tuple[float, float, float, float]]]:
    """The page's OCR tokens that belong to one cell, with their boxes."""
    segs = [(int(sg.start_index or 0), int(sg.end_index)) for sg in layout.text_anchor.text_segments]
    found = []
    for tok in page.tokens or []:
        tsegs = tok.layout.text_anchor.text_segments
        if not tsegs:
            continue
        start = int(tsegs[0].start_index or 0)
        if any(a <= start < b for a, b in segs):
            box = _cell_box(tok.layout)
            text = _layout_text(full_text, tok.layout).strip()
            if box and text:
                found.append((start, text, box))
    return [(t, b) for _s, t, b in sorted(found)]


def _table_rows_from_geometry(full_text: str, table, page=None) -> list[list[str]] | None:
    """Rebuilds a Form Parser table from where its cells sit on the page,
    left to right as drawn. Real responses for right-to-left tables had
    cells listed left to right (an Arabic sheet came out mirrored), the
    header and the first data row fused into one 13-cell row, a duplicated
    cell shifting a whole row, and cells fusing neighbouring columns.

    Columns come from the rows that have the table's usual cell count.
    Document AI's row grouping is kept, except that a row is split in two
    when most of its columns hold two cells at clearly different heights
    (the fused header case). Returns None when positions are missing or
    don't separate the columns; the caller then keeps Document AI's rows.
    """
    from collections import Counter

    raw_rows = []
    for row in list(table.header_rows) + list(table.body_rows):
        cells = []
        for cell in row.cells:
            box = _cell_box(cell.layout)
            if box is None:
                return None
            cells.append({"box": box, "text": _layout_text(full_text, cell.layout), "layout": cell.layout})
        raw_rows.append(cells)
    if not raw_rows:
        return None

    def slots(cells):
        """The distinct horizontal positions in one row: cells overlapping
        (a duplicate, a "%" split off, two fused rows) count once."""
        out: list[list[float]] = []
        for c in sorted((c for c in cells if c["text"].strip()), key=lambda c: c["box"][0]):
            x0, _y0, x1, _y1 = c["box"]
            if out and x0 < out[-1][1] - 0.5 * min(x1 - x0, out[-1][1] - out[-1][0]):
                out[-1][1] = max(out[-1][1], x1)
            else:
                out.append([x0, x1])
        return out

    row_slots = [slots(r) for r in raw_rows]
    counts = Counter(len(s) for s in row_slots if s)
    if not counts:
        return None
    expected = max(counts, key=lambda n: (counts[n], n))
    if expected < 2:
        return None
    good = [s for s in row_slots if len(s) == expected]
    columns = [[min(s[k][0] for s in good), max(s[k][1] for s in good)] for k in range(expected)]
    for (a0, a1), (b0, b1) in zip(columns, columns[1:]):
        if (a0 + a1) / 2 >= (b0 + b1) / 2:
            return None  # positions don't order the columns: don't guess
    filled = [c for r in raw_rows for c in r if c["text"].strip()]
    heights = sorted((c["box"][3] - c["box"][1]) / max(len([l for l in c["text"].split("\n") if l.strip()]), 1) for c in filled)
    line_h = (heights[len(heights) // 2] if heights else 0.01) or 0.01

    def column_of(x0: float, x1: float) -> int:
        overlap = [min(x1, c1) - max(x0, c0) for c0, c1 in columns]
        best = max(range(len(columns)), key=lambda i: overlap[i])
        if overlap[best] > 0:
            return best
        mid = (x0 + x1) / 2
        return min(range(len(columns)), key=lambda i: abs((columns[i][0] + columns[i][1]) / 2 - mid))

    def spans_columns(x0: float, x1: float) -> bool:
        hits = [min(x1, c1) - max(x0, c0) for c0, c1 in columns]
        return sum(1 for o in hits if o > 0.25 * (x1 - x0) and o > 0.003) > 1

    rows: list[list[str]] = []
    for cells in raw_rows:
        items = []  # (column, top, bottom, lines, order)
        for order, c in enumerate(cells):
            if not c["text"].strip():
                continue
            x0, y0, x1, y1 = c["box"]
            tokens = _tokens_in(page, full_text, c["layout"]) if page is not None and spans_columns(x0, x1) else []
            if tokens:  # one cell covering two columns: place each word where it is
                for n, (text, (tx0, ty0, tx1, ty1)) in enumerate(tokens):
                    items.append((column_of(tx0, tx1), ty0, ty1, [text], order + n / 1000))
            else:
                lines = [l for l in c["text"].split("\n") if l.strip()]
                items.append((column_of(x0, x1), y0, y1, lines, order))
        if not items:
            continue

        per_col: dict[int, list[float]] = {}
        for col, top, *_ in items:
            per_col.setdefault(col, []).append(top)
        stacked = [col for col, tops in per_col.items() if len(tops) > 1 and max(tops) - min(tops) > 0.6 * line_h]
        if len(stacked) >= max(2, len(per_col) // 2):
            # Two table rows fused into one: split by height.
            tops: list[float] = []
            for top in sorted(t for _c, t, *_ in items):
                if not tops or top - tops[-1] > 0.6 * line_h:
                    tops.append(top)
            sub = [dict() for _ in tops]
            for col, top, bottom, lines, order in items:
                covered = [i for i, t in enumerate(tops) if t >= top - 0.6 * line_h and t < bottom - 0.3 * line_h]
                first = max(i for i, t in enumerate(tops) if t <= top + 0.6 * line_h)
                if len(covered) > 1 and len(lines) == len(covered):
                    for i, line in zip(covered, lines):
                        sub[i].setdefault(col, []).append((top, order, [line]))
                else:
                    sub[first].setdefault(col, []).append((top, order, lines))
            groups = sub
        else:
            groups = [{}]
            for col, top, _b, lines, order in items:
                groups[0].setdefault(col, []).append((top, order, lines))

        for g in groups:
            row = []
            for col in range(len(columns)):
                pieces = sorted(g.get(col, []), key=lambda p: (round(p[0] / (0.6 * line_h)), p[1]))
                seen, lines = [], []
                for _t, _o, ls in pieces:
                    if ls in seen:  # the same cell listed twice (seen in real output)
                        continue
                    seen.append(ls)
                    lines.extend(ls)
                text = _join_cell_lines(lines)
                row.append(text)
            if any(row):
                rows.append(row)
    return rows or None


def _drop_empty_columns(rows: list[list[str]]) -> list[list[str]]:
    """Empty cells Document AI scattered between real ones become columns
    that are blank in every row."""
    width = max((len(r) for r in rows), default=0)
    keep = [c for c in range(width) if any(c < len(r) and r[c] for r in rows)]
    return [[r[c] if c < len(r) else "" for c in keep] for r in rows]


def _split_trailing_paragraphs(rows: list[list[str]]) -> tuple[list[list[str]], list[str]]:
    """Document AI sometimes pulls the sentence printed under a table into
    the table as one more row, its words spread over the columns. A final
    row with no numbers and sentence-length text, at the bottom of a table
    whose rows carry numbers, is moved out as a paragraph."""
    from xlsx_builder import classify_numeric_cell

    def has_number(row):
        return any(classify_numeric_cell(c) is not None for c in row if c)

    numeric_rows = sum(1 for r in rows[1:] if has_number(r))
    if numeric_rows < max(2, (len(rows) - 1) // 2):
        return rows, []
    from xlsx_builder import is_arabic_heavy

    moved: list[str] = []
    while len(rows) > 2:
        last = rows[-1]
        words = [c for c in last if c]
        # Cells are left to right as drawn; an Arabic sentence reads from the right.
        text = " ".join(reversed(words) if is_arabic_heavy(" ".join(words)) else words)
        if has_number(last) or len(text.split()) < 6:
            break
        moved.insert(0, text)
        rows = rows[:-1]
    return rows, moved


def _build_xlsx_from_form(document, output_path: str) -> None:
    """The whole file from Form Parser (see _build_xlsx_from_pages)."""
    text = document.text or ""
    _build_xlsx_from_pages([(page, text) for page in document.pages], output_path)


def _build_xlsx_from_pages(pages_with_text, output_path: str) -> None:
    """Routes Document AI's Form Parser output through the same
    xlsx_builder used by the self-hosted pdfplumber provider, so both
    paths produce the same quality: real numbers, styled headers, one
    sheet per logical table, and reassembled paragraph text — instead of
    a raw "Page N" text/table dump.

    A table that runs onto the next page is merged back into one sheet,
    but only when it really is the same table (see _is_continuation): two
    different tables that happen to have the same number of columns on
    consecutive pages used to end up in one sheet, with the second
    table's header row sitting in the middle as if it were data.

    Document AI returns table/page text in logical reading order already
    (unlike naive PDF content-stream extraction), so unlike the pdfplumber
    provider, no RTL bidi-reversal is applied here.
    """
    from xlsx_builder import DocumentContent, TableBlock, build_workbook, looks_like_header

    tables: list[TableBlock] = []
    text_blocks: list[str] = []
    pending_rows: list[list[str]] | None = None
    # (page, table) of the last table added to pending_rows, and whether it
    # was the last table on its page.
    pending_src = None
    pending_was_last = False
    pending_physical = False  # rows rebuilt from positions are left to right as drawn

    def is_continuation(page, table, index: int, rows: list[list[str]]) -> bool:
        if pending_rows is None or index != 0 or not pending_was_last:
            return False
        if len(rows[0]) != len(pending_rows[0]):
            return False
        if looks_like_header(rows[0], pending_rows[0]):
            return False  # a different header: a new table
        prev_page, prev_table, prev_text = pending_src
        between = _text_outside_table(prev_page, prev_text, prev_table, "below") | _text_outside_table(
            page, full_text, table, "above"
        )
        # Running headers/footers repeat on every page; they don't separate
        # two tables. Anything else (a heading, a "Total:" line) does.
        repeated = _text_outside_table(prev_page, prev_text, prev_table, "above") & _text_outside_table(
            page, full_text, table, "above"
        )
        repeated |= _text_outside_table(prev_page, prev_text, prev_table, "below") & _text_outside_table(
            page, full_text, table, "below"
        )
        return not (between - repeated)

    for page, full_text in pages_with_text:
        page_tables = list(page.tables or [])
        if page_tables:
            for i, table in enumerate(page_tables):
                rows = _table_rows_from_geometry(full_text, table, page)
                physical = rows is not None
                if rows is not None:
                    rows, trailing_text = _split_trailing_paragraphs(rows)
                    rows = _drop_empty_columns(rows)
                    text_blocks.extend(trailing_text)
                if rows is None:
                    rows = []
                    for row in list(table.header_rows) + list(table.body_rows):
                        cells = [_layout_text(full_text, cell.layout) for cell in row.cells]
                        if any(cells):
                            rows.append(cells)
                if not rows:
                    continue
                if is_continuation(page, table, i, rows):
                    body = rows[1:] if rows[0] == pending_rows[0] else rows
                    pending_rows.extend(body)
                else:
                    if pending_rows is not None:
                        tables.append(TableBlock(rows=pending_rows, physical_order=pending_physical))
                    pending_rows = rows
                    pending_physical = physical
                pending_src = (page, table, full_text)
                pending_was_last = i == len(page_tables) - 1
        else:
            if pending_rows is not None:
                tables.append(TableBlock(rows=pending_rows, physical_order=pending_physical))
                pending_rows = None
            page_text = _layout_text(full_text, page.layout) if page.layout else ""
            text_blocks.extend(line.strip() for line in page_text.splitlines() if line.strip())

    if pending_rows is not None:
        tables.append(TableBlock(rows=pending_rows, physical_order=pending_physical))

    if not tables and not text_blocks:
        raise DocAIUnavailable("Document AI لم يستخرج أي جداول أو نص من الملف")

    wb = build_workbook(DocumentContent(tables=tables, text_blocks=text_blocks))
    wb.save(output_path)


class _FormPagesAt:
    """Form Parser's answer for some pages, set at their places in the whole
    file (None for the pages it was not asked about)."""

    def __init__(self, document, page_numbers: list[int], total: int):
        self.text = document.text or ""
        self.pages = [None] * total
        for j, i in enumerate(page_numbers):
            if j < len(document.pages) and i < total:
                self.pages[i] = document.pages[j]


def _subset_pdf(input_path: str, page_numbers: list[int], tag: str) -> str:
    """A copy of the file with only these pages, next to it (deleted by the caller)."""
    import fitz

    out = f"{input_path}.{tag}.pdf"
    with fitz.open(input_path) as src, fitz.open() as dst:
        for i in page_numbers:
            dst.insert_pdf(src, from_page=i, to_page=i)
        dst.save(out)
    return out


def _page_count(path: str) -> int:
    import fitz

    with fitz.open(path) as doc:
        return doc.page_count


def _check_daily_cap(pages: int) -> None:
    if DAILY_FORM_PAGE_CAP and docai_usage.get(docai_usage.today(), "form_pages") + pages > DAILY_FORM_PAGE_CAP:
        raise DocAIUnavailable("الحد اليومي لصفحات Form Parser", reason="daily_cap")


def _form_for_pages(input_path: str, page_numbers: list[int], total: int, reserve: float = FALLBACK_RESERVE_SECONDS):
    """Form Parser on these pages only; the whole file when that is all of them."""
    if len(page_numbers) == total:
        return _clean_response(_process_document(input_path, _env("GOOGLE_DOCAI_FORM_PROCESSOR_ID"), reserve), input_path)
    part = _subset_pdf(input_path, page_numbers, "form")
    try:
        return _FormPagesAt(
            _clean_response(_process_document(part, _env("GOOGLE_DOCAI_FORM_PROCESSOR_ID"), reserve), part), page_numbers, total
        )
    finally:
        try:
            os.remove(part)
        except OSError:
            pass


def process_pdf_to_docx(input_path: str, output_path: str, selective: Optional[bool] = None) -> None:
    """PDF → DOCX via Document AI.

    Calls the Document OCR processor for text (the source of the confirmed
    Arabic quality improvement) and additionally calls Form Parser for
    table detection — Document OCR alone often reports no tables at all
    for visually tabular documents like financial reports, since it isn't
    the processor built for that. Only a Document OCR failure raises
    DocAIUnavailable; if the extra Form Parser call fails, the conversion
    still proceeds as text-only rather than losing an otherwise-good
    result over a table-detection hiccup.

    ``selective`` (default: SELECTIVE_FORM): Form Parser only for the pages
    table_pages.py says may hold a table; none at all for plain text.

    Raises DocAIUnavailable on a Document OCR failure — the caller must
    catch this and fall back to the self-hosted/Adobe pipeline rather than
    propagate it.
    """
    selective = SELECTIVE_FORM if selective is None else selective
    try:
        _guard_page_count(input_path)
        total = _page_count(input_path)
        if not selective:
            _check_daily_cap(total)
        t0 = time.monotonic()
        ocr_document = _clean_response(_process_document(input_path, _env("GOOGLE_DOCAI_OCR_PROCESSOR_ID")), input_path)
        t_ocr = time.monotonic()
        t_tables = t_ocr
        form_pages = total if not selective else 0
        form_note = ""
        try:
            if selective:
                import table_pages

                pages = table_pages.table_pages(input_path, ocr_document)
                t_tables = time.monotonic()
                form_pages = len(pages)
                if pages:
                    _check_daily_cap(len(pages))
                # Tables get what is left after the OCR call, keeping time to build the .docx: when too
                # little is left (or the call times out) the file is made from the OCR text alone.
                form_document = _form_for_pages(input_path, pages, total, DOCX_BUILD_RESERVE_SECONDS) if pages else None
            else:
                form_document = _clean_response(
                    _process_document(input_path, _env("GOOGLE_DOCAI_FORM_PROCESSOR_ID"), DOCX_BUILD_RESERVE_SECONDS), input_path
                )
        except DocAIUnavailable as exc:
            if exc.reason == "daily_cap":
                raise
            form_document = None
            form_note = f" form_skipped={exc.reason or 'error'}"
        t_form = time.monotonic()
        _build_docx_from_ocr(ocr_document, form_document, output_path)
        t_end = time.monotonic()
        # Counts and seconds only (no file name, no content): where a slow conversion spent its time.
        log.info(
            "docai word: pages=%d ocr=%.1fs tables=%.1fs form_pages=%d form=%.1fs build=%.1fs total=%.1fs%s",
            total, t_ocr - t0, t_tables - t_ocr, form_pages, t_form - t_tables, t_end - t_form, t_end - t0, form_note,
        )
    except DocAIUnavailable:
        raise
    except Exception as exc:
        raise DocAIUnavailable(f"خطأ غير متوقع أثناء معالجة Document AI: {exc}")

    if not os.path.exists(output_path) or os.path.getsize(output_path) == 0:
        raise DocAIUnavailable("لم يُنشئ Document AI ملف Word صالح")


def process_pdf_to_xlsx(input_path: str, output_path: str, selective: Optional[bool] = None) -> None:
    """PDF → XLSX via Document AI's Form Parser processor.

    ``selective`` (default: SELECTIVE_FORM): Form Parser only for the pages
    that may hold a table; the text of the other pages from Document OCR.
    A scanned page with no lines to go by counts as a table page.

    Raises DocAIUnavailable on any failure — the caller must catch this and
    fall back to the self-hosted/Adobe pipeline rather than propagate it.
    """
    selective = SELECTIVE_FORM if selective is None else selective
    try:
        _guard_page_count(input_path)
        total = _page_count(input_path)
        pages = list(range(total))
        if selective:
            import table_pages

            pages = table_pages.table_pages(input_path)
        _check_daily_cap(len(pages))
        if len(pages) == total:
            document = _clean_response(_process_document(input_path, _env("GOOGLE_DOCAI_FORM_PROCESSOR_ID")), input_path)
            _build_xlsx_from_form(document, output_path)
        else:
            form = _form_for_pages(input_path, pages, total) if pages else None
            rest = [i for i in range(total) if i not in pages]
            part = _subset_pdf(input_path, rest, "ocr")
            try:
                ocr = _clean_response(_process_document(part, _env("GOOGLE_DOCAI_OCR_PROCESSOR_ID")), part)
            finally:
                try:
                    os.remove(part)
                except OSError:
                    pass
            ocr_pages = dict(zip(rest, ocr.pages))
            ocr_text = ocr.text or ""
            ordered = []
            for i in range(total):
                if form is not None and form.pages[i] is not None:
                    ordered.append((form.pages[i], form.text))
                elif i in ocr_pages:
                    ordered.append((ocr_pages[i], ocr_text))
            _build_xlsx_from_pages(ordered, output_path)
    except DocAIUnavailable:
        raise
    except Exception as exc:
        raise DocAIUnavailable(f"خطأ غير متوقع أثناء معالجة Document AI: {exc}")

    if not os.path.exists(output_path) or os.path.getsize(output_path) == 0:
        raise DocAIUnavailable("لم يُنشئ Document AI ملف Excel صالح")


def _reset_client_cache_for_testing() -> None:
    """Used by unit tests to force _get_client() to rebuild. NOT wired to
    any production path."""
    with _client_lock:
        _client_cache.pop("client", None)
