"""Spending less on Document AI without changing what visitors get.

- table_pages.py: which pages may hold a table (only those go to Form Parser).
- docai.py selective mode: Word and Excel give the same file as before when
  the pages left out have no table (checked on real Form Parser responses
  and on the Word fixtures built from production output).
- docai_cache.py: the same file again within an hour is not paid twice.
- docai_usage.py: pages per day, cache hits, docai_limit_hit; /api/docai-usage.
"""
from __future__ import annotations

import asyncio
import copy
import io
import os
import zipfile

import fitz
import pytest
from google.cloud import documentai

import docai
import docai_cache
import docai_usage
import table_pages

httpx = pytest.importorskip("httpx")
import main  # noqa: E402

from docai_fixture import load as load_word_fixture  # noqa: E402

FIX = os.path.join(os.path.dirname(__file__), "fixtures")
RAW = os.path.join(FIX, "docai_raw")
OCR_ID, FORM_ID = "ocr-processor", "form-processor"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("GOOGLE_DOCAI_OCR_PROCESSOR_ID", OCR_ID)
    monkeypatch.setenv("GOOGLE_DOCAI_FORM_PROCESSOR_ID", FORM_ID)
    monkeypatch.setattr(docai, "DAILY_FORM_PAGE_CAP", 0)


# ── PDFs made here ─────────────────────────────────────────────────────

def _text_page(page, n):
    y = 80
    for i in range(18):
        page.insert_text((60, y), f"Paragraph {n}.{i}: plain running text that fills the line from margin to margin.", fontsize=10)
        y += 16


def _table_page(page, rows=6, cols=4):
    for r in range(rows):
        for c in range(cols):
            x, y = 60 + c * 120, 90 + r * 26
            page.draw_rect(fitz.Rect(x, y - 16, x + 120, y + 8), color=(0, 0, 0), width=0.6)
            page.insert_text((x + 6, y), f"{r * 10 + c},50" if r else f"Col {c}", fontsize=10)


def _pdf(tmp_path, kinds, name="doc.pdf"):
    doc = fitz.open()
    for n, kind in enumerate(kinds):
        page = doc.new_page(width=595, height=842)
        if kind == "T":
            _table_page(page)
        else:
            _text_page(page, n)
    path = str(tmp_path / name)
    doc.save(path)
    return path


def _scan_of(src, tmp_path, name):
    """Each page as a picture only (a scan): no text layer, no drawings."""
    out = fitz.open()
    with fitz.open(src) as doc:
        for page in doc:
            pix = page.get_pixmap(dpi=110)
            p = out.new_page(width=page.rect.width, height=page.rect.height)
            p.insert_image(p.rect, stream=pix.tobytes("png"))
    path = str(tmp_path / name)
    out.save(path)
    return path


# ── table_pages ────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", sorted(f[:-5] for f in os.listdir(RAW)))
def test_every_page_where_form_parser_found_a_table_is_kept(name):
    """Real Form Parser responses: every page with a table must still go to Form Parser."""
    with open(os.path.join(RAW, name + ".json"), encoding="utf-8") as fh:
        doc = documentai.Document.from_json(fh.read(), ignore_unknown_fields=True)
    with_tables = [i for i, p in enumerate(doc.pages) if p.tables]
    assert with_tables
    picked = table_pages.table_pages(os.path.join(FIX, name + ".pdf"))
    assert set(with_tables) <= set(picked)


def test_plain_text_pages_skip_form_parser(tmp_path):
    assert table_pages.table_pages(_pdf(tmp_path, "PPPP")) == []
    assert table_pages.table_pages(os.path.join(FIX, "numerals_mixed.pdf")) == []  # production found no table here


def test_only_the_table_pages_are_picked(tmp_path):
    assert table_pages.table_pages(_pdf(tmp_path, "TPTP")) == [0, 2]


def test_a_column_of_figures_counts_as_a_table(tmp_path):
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((400, 60), "Balance", fontsize=10)
    for i in range(20):
        page.insert_text((400, 80 + i * 14), f"{(i - 7) * 1234.5:,.2f}", fontsize=10)
    path = str(tmp_path / "column.pdf")
    doc.save(path)
    assert table_pages.table_pages(path) == [0]


def test_a_scan_with_ruled_table_lines_is_picked(tmp_path):
    scan = _scan_of(_pdf(tmp_path, "T"), tmp_path, "scan.pdf")
    assert table_pages.table_pages(scan) == [0]


def test_a_scan_with_nothing_to_go_by_goes_to_form_parser(tmp_path):
    """No text layer, no lines and no OCR words: when in doubt, Form Parser looks."""
    scan = _scan_of(_pdf(tmp_path, "P"), tmp_path, "scan-text.pdf")
    assert table_pages.table_pages(scan) == [0]


def test_a_scan_of_text_is_skipped_once_ocr_words_show_running_text(tmp_path):
    scan = _scan_of(_pdf(tmp_path, "P"), tmp_path, "scan-text.pdf")
    with fitz.open(_pdf(tmp_path, "P", "src.pdf")) as src:
        page = src[0]
        w, h = page.rect.width, page.rect.height
        words = [(x0 / w, y0 / h, x1 / w, y1 / h, t) for x0, y0, x1, y1, t, *_ in page.get_text("words")]
    with fitz.open(scan) as doc:
        assert table_pages.page_has_table(doc[0], words) is False


def test_columns_in_words_needs_aligned_gaps():
    row = lambda y, xs: [(x, y, x + 40, y + 10, "123") for x in xs]
    aligned = row(0, [10, 200, 400]) + row(20, [10, 200, 400]) + row(40, [10, 200, 400])
    assert table_pages.columns_in_words(aligned, 595)
    scattered = row(0, [10, 150, 300]) + row(20, [60, 250, 480]) + row(40, [110, 330, 520])
    assert not table_pages.columns_in_words(scattered, 595)


# ── selective Word ─────────────────────────────────────────────────────

def _fake_google(monkeypatch, ocr_doc, form_doc, calls):
    """Stands in for Google: answers with these documents, cut down to the
    pages actually sent (a file of fewer pages = the pages it was cut to)."""
    sent_pages: dict[str, list[int]] = {}
    orig_subset = docai._subset_pdf

    def subset(path, pages, tag):
        out = orig_subset(path, pages, tag)
        sent_pages[out] = list(pages)
        return out

    def process(path, processor_id, reserve=None):
        # Like the real call: no call without enough of the request's budget left.
        docai._call_timeout(docai.FALLBACK_RESERVE_SECONDS if reserve is None else reserve)
        with fitz.open(path) as d:
            n = d.page_count
        which = sent_pages.get(path, list(range(n)))
        src = ocr_doc if processor_id == OCR_ID else form_doc
        calls.append(("ocr" if processor_id == OCR_ID else "form", which))
        out = copy.deepcopy(src)
        del out.pages[:]
        out.pages.extend(copy.deepcopy(src.pages[i]) for i in which)
        return out

    monkeypatch.setattr(docai, "_subset_pdf", subset)
    monkeypatch.setattr(docai, "_process_document", process)


def _document_xml(path):
    with zipfile.ZipFile(path) as z:
        return z.read("word/document.xml")


def test_selective_word_sends_only_table_pages_and_gives_the_same_file(tmp_path, monkeypatch):
    """The Arabic report fixture (built from production output): tables on pages 1-2, text on 3-4."""
    ocr_doc, form_doc = load_word_fixture("arabic")
    pdf = _pdf(tmp_path, "TTPP")
    calls: list = []
    _fake_google(monkeypatch, ocr_doc, form_doc, calls)

    docai.process_pdf_to_docx(pdf, str(tmp_path / "full.docx"), selective=False)
    assert calls == [("ocr", [0, 1, 2, 3]), ("form", [0, 1, 2, 3])]
    calls.clear()
    docai.process_pdf_to_docx(pdf, str(tmp_path / "selective.docx"), selective=True)
    assert calls == [("ocr", [0, 1, 2, 3]), ("form", [0, 1])]
    assert _document_xml(tmp_path / "full.docx") == _document_xml(tmp_path / "selective.docx")


@pytest.mark.parametrize("name", ["english", "mixed"])
def test_selective_word_on_one_page_tables_is_unchanged(name, tmp_path, monkeypatch):
    ocr_doc, form_doc = load_word_fixture(name)
    pdf = _pdf(tmp_path, "T")
    calls: list = []
    _fake_google(monkeypatch, ocr_doc, form_doc, calls)
    docai.process_pdf_to_docx(pdf, str(tmp_path / "full.docx"), selective=False)
    docai.process_pdf_to_docx(pdf, str(tmp_path / "sel.docx"), selective=True)
    assert _document_xml(tmp_path / "full.docx") == _document_xml(tmp_path / "sel.docx")


def test_selective_word_on_plain_text_skips_form_parser(tmp_path, monkeypatch):
    ocr_doc, form_doc = load_word_fixture("arabic")
    for p in form_doc.pages:
        del p.tables[:]  # Form Parser would find no table in a text file
    pdf = _pdf(tmp_path, "PPPP")
    calls: list = []
    _fake_google(monkeypatch, ocr_doc, form_doc, calls)
    docai.process_pdf_to_docx(pdf, str(tmp_path / "full.docx"), selective=False)
    calls.clear()
    docai.process_pdf_to_docx(pdf, str(tmp_path / "sel.docx"), selective=True)
    assert calls == [("ocr", [0, 1, 2, 3])]
    assert _document_xml(tmp_path / "full.docx") == _document_xml(tmp_path / "sel.docx")


# ── the request's time budget ───────────────────────────────────────────

def test_each_call_gets_what_is_left_minus_a_reserve(monkeypatch):
    monkeypatch.setattr(docai, "DOCAI_TIMEOUT_SECONDS", 40)
    monkeypatch.setattr(docai, "remaining_seconds", lambda: 30.0)
    assert docai._call_timeout(15) == 15.0
    monkeypatch.setattr(docai, "remaining_seconds", lambda: 100.0)
    assert docai._call_timeout(15) == 40.0  # never more than its own limit
    monkeypatch.setattr(docai, "remaining_seconds", lambda: 18.0)
    with pytest.raises(docai.DocAIUnavailable) as exc:
        docai._call_timeout(15)
    assert exc.value.reason == "timeout"


def test_the_real_call_passes_the_budget_to_google(monkeypatch, tmp_path):
    pdf = _pdf(tmp_path, "P")
    seen = {}

    class Result:
        document = documentai.Document(pages=[documentai.Document.Page()])

    class Client:
        def process_document(self, request, timeout):
            seen["timeout"] = timeout
            return Result()

    monkeypatch.setattr(docai, "_get_client", lambda: Client())
    monkeypatch.setattr(docai, "DOCAI_TIMEOUT_SECONDS", 40)
    monkeypatch.setattr(docai, "remaining_seconds", lambda: 27.0)
    docai._process_document(pdf, OCR_ID)
    assert seen["timeout"] == 27.0 - docai.FALLBACK_RESERVE_SECONDS
    docai._process_document(pdf, FORM_ID, docai.DOCX_BUILD_RESERVE_SECONDS)
    assert seen["timeout"] == 27.0 - docai.DOCX_BUILD_RESERVE_SECONDS


def test_word_tables_are_left_out_instead_of_a_504_when_time_runs_out(tmp_path, monkeypatch, caplog):
    """OCR took most of the budget: the file is made from the OCR text, no Form call, no failure."""
    ocr_doc, form_doc = load_word_fixture("arabic")
    pdf = _pdf(tmp_path, "TTPP")
    calls: list = []
    _fake_google(monkeypatch, ocr_doc, form_doc, calls)
    left = iter([50.0, 9.0])  # before the OCR call, then before the Form call
    monkeypatch.setattr(docai, "remaining_seconds", lambda: next(left))
    caplog.set_level("INFO", logger="pdfmasry")
    out = tmp_path / "short.docx"
    docai.process_pdf_to_docx(pdf, str(out), selective=True)
    assert calls == [("ocr", [0, 1, 2, 3])]
    assert out.exists() and out.stat().st_size > 0
    assert any("form_skipped=timeout" in r.getMessage() for r in caplog.records)
    assert any("docai word: pages=4" in r.getMessage() for r in caplog.records)


def test_no_ocr_call_without_time_left_for_the_fallback(tmp_path, monkeypatch):
    ocr_doc, form_doc = load_word_fixture("arabic")
    pdf = _pdf(tmp_path, "TTPP")
    calls: list = []
    _fake_google(monkeypatch, ocr_doc, form_doc, calls)
    monkeypatch.setattr(docai, "remaining_seconds", lambda: 18.0)
    with pytest.raises(docai.DocAIUnavailable) as exc:
        docai.process_pdf_to_docx(pdf, str(tmp_path / "x.docx"), selective=True)
    assert exc.value.reason == "timeout" and calls == []


# ── selective Excel ────────────────────────────────────────────────────

def _raw(name):
    with open(os.path.join(RAW, name + ".json"), encoding="utf-8") as fh:
        return documentai.Document.from_json(fh.read(), ignore_unknown_fields=True)


def _sheets(path):
    import openpyxl

    wb = openpyxl.load_workbook(path)
    return [[[c.value for c in row] for row in ws.iter_rows()] for ws in wb.worksheets]


@pytest.mark.parametrize("name", sorted(f[:-5] for f in os.listdir(RAW)))
def test_selective_excel_on_real_responses_is_unchanged(name, tmp_path, monkeypatch):
    """Real Form Parser responses for table files: every page is a table page,
    so the selective mode sends the same whole file and builds the same workbook."""
    form_doc = _raw(name)
    calls: list = []
    _fake_google(monkeypatch, form_doc, form_doc, calls)
    pdf = os.path.join(FIX, name + ".pdf")
    docai.process_pdf_to_xlsx(pdf, str(tmp_path / "full.xlsx"), selective=False)
    docai.process_pdf_to_xlsx(pdf, str(tmp_path / "sel.xlsx"), selective=True)
    assert [c[0] for c in calls] == ["form", "form"]
    assert _sheets(tmp_path / "full.xlsx") == _sheets(tmp_path / "sel.xlsx")


def test_selective_excel_reads_text_pages_with_ocr(tmp_path, monkeypatch):
    """A table page and a text page: Form Parser for the first, Document OCR for the second."""
    form_doc = _raw("english_table")
    text_doc = documentai.Document(text="A closing note\n", pages=[documentai.Document.Page(
        layout=documentai.Document.Page.Layout(text_anchor=documentai.Document.TextAnchor(
            text_segments=[documentai.Document.TextAnchor.TextSegment(start_index=0, end_index=14)])))])
    two = documentai.Document(text=form_doc.text, pages=[form_doc.pages[0], form_doc.pages[0]])
    ocr_two = documentai.Document(text=text_doc.text, pages=[text_doc.pages[0], text_doc.pages[0]])
    calls: list = []
    _fake_google(monkeypatch, ocr_two, two, calls)
    pdf = _pdf(tmp_path, "TP")
    docai.process_pdf_to_xlsx(pdf, str(tmp_path / "sel.xlsx"), selective=True)
    assert calls == [("form", [0]), ("ocr", [1])]
    cells = [v for sheet in _sheets(tmp_path / "sel.xlsx") for row in sheet for v in row if v]
    assert "A closing note" in cells
    assert "Region" in cells and "North" in cells  # the table, from Form Parser


# ── through the API: variant, cache, counters ──────────────────────────

PDF_BYTES = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


@pytest.fixture
def api(monkeypatch):
    async def no_op(*a, **k):
        return None

    monkeypatch.setattr(main, "_delete_job_after_delay", no_op)
    main.limiter.reset()
    monkeypatch.setattr(docai, "is_configured", lambda: True)
    calls: list = []

    def run(i, o, selective=None):
        calls.append(selective)
        with open(o, "wb") as fh:
            fh.write(b"PK result")

    monkeypatch.setattr(docai, "process_pdf_to_docx", run)
    monkeypatch.setattr(docai, "process_pdf_to_xlsx", run)

    def post(tool, data=PDF_BYTES, headers=None):
        async def go():
            transport = httpx.ASGITransport(app=main.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                return await client.post(f"/api/{tool}", files={"file": ("x.pdf", data, "application/pdf")}, headers=headers or {})
        return asyncio.run(go())

    return post, calls


@pytest.mark.parametrize("tool", ["pdf-to-word", "pdf-to-excel"])
def test_visitors_keep_the_full_mode_until_it_is_switched_on(tool, api, monkeypatch):
    post, calls = api
    monkeypatch.setattr(docai, "SELECTIVE_FORM", False)
    assert post(tool).json()["engine"] == "docai"
    assert calls == [False]


def test_a_check_can_ask_for_either_mode(api, monkeypatch):
    post, calls = api
    monkeypatch.setattr(docai, "SELECTIVE_FORM", False)
    post("pdf-to-word", PDF_BYTES + b"1", {"X-Pdfmasry-Variant": "selective"})
    monkeypatch.setattr(docai, "SELECTIVE_FORM", True)
    post("pdf-to-word", PDF_BYTES + b"2")
    post("pdf-to-word", PDF_BYTES + b"3", {"X-Pdfmasry-Variant": "full"})
    post("pdf-to-word", PDF_BYTES + b"4", {"X-Pdfmasry-Variant": "anything"})
    assert calls == [True, True, False, True]


def test_the_same_file_within_an_hour_is_not_paid_twice(api, monkeypatch):
    post, calls = api
    r1 = post("pdf-to-excel")
    r2 = post("pdf-to-excel")
    assert r1.status_code == r2.status_code == 200 and r2.json()["engine"] == "docai"
    assert len(calls) == 1
    assert docai_usage.get(docai_usage.today(), "cache_hits") == 1
    post("pdf-to-word")  # another format is another result
    assert len(calls) == 2


def test_the_cache_forgets_after_an_hour(tmp_path):
    src = tmp_path / "in.pdf"
    src.write_bytes(b"%PDF same")
    out = tmp_path / "out.docx"
    out.write_bytes(b"PK")
    key = docai_cache.key_for(str(src), "docx", "full", "v1")
    docai_cache.put(key, str(out), now=1000)
    assert docai_cache.get(key, str(tmp_path / "a"), now=1000 + 3599)
    assert not docai_cache.get(key, str(tmp_path / "b"), now=1000 + 3601)
    assert not docai_cache.get(docai_cache.key_for(str(src), "docx", "selective", "v1"), str(tmp_path / "c"), now=1000)


def test_a_limit_hit_is_counted(api, monkeypatch):
    post, calls = api

    def too_long(i, o, selective=None):
        raise docai.DocAIUnavailable("x", reason="pages_over_15")

    monkeypatch.setattr(docai, "process_pdf_to_docx", too_long)
    monkeypatch.setattr(main, "process_pdf_to_docx", lambda i, o: open(o, "wb").write(b"PK local"))
    r = post("pdf-to-word")
    assert r.status_code == 200 and r.json()["fallback_reason"] == "pages_over_15"
    day = docai_usage.day_rows(docai_usage.today())
    assert day["limit_hits"] == 1 and day["limit_hit_reasons"] == {"pages_over_15": 1}


def test_a_timeout_is_not_a_limit_hit(api, monkeypatch):
    post, calls = api

    def slow(i, o, selective=None):
        raise docai.DocAIUnavailable("x", reason="timeout")

    monkeypatch.setattr(docai, "process_pdf_to_xlsx", slow)
    monkeypatch.setattr(main, "process_pdf_to_xlsx", lambda i, o: open(o, "wb").write(b"PK local"))
    post("pdf-to-excel")
    assert docai_usage.day_rows(docai_usage.today())["limit_hits"] == 0


def test_pages_are_counted_per_processor(monkeypatch, tmp_path):
    """What Google bills: pages of each successful call."""
    class Client:
        def process_document(self, request, timeout):
            n = 3 if request.name.endswith(FORM_ID) else 2
            return documentai.ProcessResponse(document=documentai.Document(pages=[documentai.Document.Page()] * n))

    monkeypatch.setattr(docai, "_get_client", lambda: Client())
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT_ID", "p")
    monkeypatch.setenv("GOOGLE_CLOUD_LOCATION", "us")
    pdf = tmp_path / "a.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    docai._process_document(str(pdf), FORM_ID)
    docai._process_document(str(pdf), OCR_ID)
    day = docai_usage.day_rows(docai_usage.today())
    assert (day["form_pages"], day["ocr_pages"], day["form_calls"], day["ocr_calls"]) == (3, 2, 1, 1)


def test_daily_cap_sends_files_to_the_free_engine(tmp_path, monkeypatch):
    monkeypatch.setattr(docai, "DAILY_FORM_PAGE_CAP", 5)
    docai_usage.add("form_pages", 5)
    with pytest.raises(docai.DocAIUnavailable) as exc:
        docai.process_pdf_to_xlsx(_pdf(tmp_path, "T"), str(tmp_path / "x.xlsx"))
    assert exc.value.reason == "daily_cap"


def test_usage_endpoint_gives_counts_per_day(api):
    post, _ = api
    docai_usage.add("form_pages", 7)
    docai_usage.add("ocr_pages", 4)

    async def go():
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.get("/api/docai-usage")

    body = asyncio.run(go()).json()
    today = body["days"][0]
    assert today["day"] == docai_usage.today() and today["form_pages"] == 7 and today["ocr_pages"] == 4
    assert len(body["days"]) == 8
