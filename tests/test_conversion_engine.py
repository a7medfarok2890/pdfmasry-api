"""Which engine converted each Word/Excel file, and why Document AI wasn't
used when it wasn't: returned to the site (engine, fallback_reason) and
logged as one line per conversion, without file names."""
from __future__ import annotations

import asyncio
import io
import logging
import time

import pytest

httpx = pytest.importorskip("httpx")

import docai
import docai_cache
import main

PDF_BYTES = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
SECRET_NAME = "عقد-ايجار-سري.pdf"


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    async def no_op(*args, **kwargs):
        return None

    monkeypatch.setattr(main, "_delete_job_after_delay", no_op)
    main.limiter.reset()


@pytest.fixture
def server_log():
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    main.log.addHandler(handler)
    yield stream
    main.log.removeHandler(handler)


def _write(path, data=b"PK converted"):
    with open(path, "wb") as fh:
        fh.write(data)


def _post(tool):
    async def go():
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.post(f"/api/{tool}", files={"file": (SECRET_NAME, PDF_BYTES, "application/pdf")})

    return asyncio.run(go())


def _docai(monkeypatch, *, configured=True, fails_with=None):
    monkeypatch.setattr(docai, "is_configured", lambda: configured)

    def run(input_path, output_path, **kw):
        if fails_with:
            raise fails_with
        _write(output_path)

    monkeypatch.setattr(docai, "process_pdf_to_docx", run)
    monkeypatch.setattr(docai, "process_pdf_to_xlsx", run)
    monkeypatch.setattr(main, "process_pdf_to_docx", lambda i, o: _write(o))
    monkeypatch.setattr(main, "process_pdf_to_xlsx", lambda i, o: _write(o))


@pytest.mark.parametrize("tool", ["pdf-to-word", "pdf-to-excel"])
def test_document_ai_conversion_reports_docai(tool, monkeypatch, server_log):
    _docai(monkeypatch)
    r = _post(tool)
    assert r.status_code == 200
    assert r.json()["engine"] == "docai"
    assert r.json()["fallback_reason"] is None
    line = server_log.getvalue()
    assert f"conversion tool={tool} engine=docai fallback_reason=- outcome=ok" in line
    assert SECRET_NAME not in line and "عقد" not in line


@pytest.mark.parametrize("reason", ["pages_over_15", "timeout", "quota", "error"])
@pytest.mark.parametrize("tool", ["pdf-to-word", "pdf-to-excel"])
def test_fallback_reports_why(tool, reason, monkeypatch, server_log):
    _docai(monkeypatch, fails_with=docai.DocAIUnavailable("simulated", reason=reason))
    r = _post(tool)
    assert r.status_code == 200
    assert r.json()["engine"] == "fallback"
    assert r.json()["fallback_reason"] == reason
    assert f"engine=fallback fallback_reason={reason} outcome=ok" in server_log.getvalue()
    assert SECRET_NAME not in server_log.getvalue()


def test_without_document_ai_keys_the_reason_is_not_configured(monkeypatch):
    _docai(monkeypatch, configured=False)
    body = _post("pdf-to-word").json()
    assert (body["engine"], body["fallback_reason"]) == ("fallback", "not_configured")


def test_only_engine_and_reason_reach_the_site(monkeypatch):
    _docai(monkeypatch, fails_with=docai.DocAIUnavailable("400 internal detail", reason="error"))
    body = _post("pdf-to-word").json()
    assert set(body) == {"status", "download_url", "expires_in", "engine", "fallback_reason"}
    assert "internal detail" not in str(body)


def test_a_conversion_that_times_out_is_still_logged_with_its_engine(monkeypatch, server_log):
    _docai(monkeypatch, fails_with=docai.DocAIUnavailable("slow", reason="timeout"))
    monkeypatch.setattr(main, "CONVERSION_TIMEOUT_SECONDS", 0.3)
    monkeypatch.setattr(main, "process_pdf_to_docx", lambda i, o: time.sleep(1.0))
    r = _post("pdf-to-word")
    assert r.status_code == 504
    assert "conversion tool=pdf-to-word engine=fallback fallback_reason=timeout outcome=timeout" in server_log.getvalue()
    time.sleep(0.8)  # let the worker thread finish before the next test


# ── docai.py names the reason where Document AI gives up ────────────────

def _pdf_with_pages(path, pages):
    import fitz

    doc = fitz.open()
    for _ in range(pages):
        doc.new_page()
    doc.save(path)


def test_more_than_15_pages_is_pages_over_15(tmp_path):
    big, ok = tmp_path / "big.pdf", tmp_path / "ok.pdf"
    _pdf_with_pages(big, 16)
    _pdf_with_pages(ok, 15)
    docai._guard_page_count(str(ok))  # no exception
    with pytest.raises(docai.DocAIUnavailable) as exc:
        docai._guard_page_count(str(big))
    assert exc.value.reason == "pages_over_15"


@pytest.mark.parametrize(
    "error,reason",
    [
        ("ResourceExhausted", "quota"),
        ("DeadlineExceeded", "timeout"),
        ("InternalServerError", "error"),
        (TimeoutError("read timed out"), "timeout"),
        (RuntimeError("boom"), "error"),
    ],
)
def test_google_errors_map_to_reasons(error, reason, monkeypatch, tmp_path):
    from google.api_core import exceptions as google_exceptions

    exc = getattr(google_exceptions, error)("simulated") if isinstance(error, str) else error

    class Client:
        def process_document(self, request, timeout):
            raise exc

    monkeypatch.setattr(docai, "_get_client", lambda: Client())
    pdf = tmp_path / "x.pdf"
    pdf.write_bytes(PDF_BYTES)
    with pytest.raises(docai.DocAIUnavailable) as caught:
        docai._process_document(str(pdf), "processor")
    assert caught.value.reason == reason


def test_bank_statement_is_rebuilt_from_its_text_without_document_ai(monkeypatch, server_log):
    """A statement exported from a program goes through text_table: debit and
    credit stay separate, and no Document AI transaction is spent."""
    import os

    called = []
    _docai(monkeypatch)
    monkeypatch.setattr(docai, "process_pdf_to_xlsx", lambda i, o, **kw: called.append("docai"))
    pdf = open(os.path.join(os.path.dirname(__file__), "fixtures", "text_tables", "statement.pdf"), "rb").read()

    async def go():
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.post("/api/pdf-to-excel", files={"file": (SECRET_NAME, pdf, "application/pdf")})

    r = asyncio.run(go())
    assert r.status_code == 200
    assert r.json()["engine"] == "textlayer"
    assert r.json()["fallback_reason"] is None
    assert called == []
    assert "conversion tool=pdf-to-excel engine=textlayer fallback_reason=- outcome=ok" in server_log.getvalue()


def _post_marked(tool, *, header=False, query=False):
    async def go():
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.post(
                f"/api/{tool}" + ("?test=1" if query else ""),
                files={"file": (SECRET_NAME, PDF_BYTES, "application/pdf")},
                headers={"X-Pdfmasry-Test": "1"} if header else {},
            )

    return asyncio.run(go())


@pytest.mark.parametrize("tool", ["pdf-to-word", "pdf-to-excel"])
@pytest.mark.parametrize("how", ["header", "query"])
def test_marked_test_request_never_calls_document_ai(tool, how, monkeypatch, server_log):
    """Our automated checks mark their requests: they get the free engine and spend no Document AI page."""
    _docai(monkeypatch)
    calls = []
    monkeypatch.setattr(docai, "process_pdf_to_docx", lambda i, o, **kw: calls.append(i))
    monkeypatch.setattr(docai, "process_pdf_to_xlsx", lambda i, o, **kw: calls.append(i))
    r = _post_marked(tool, header=how == "header", query=how == "query")
    assert r.status_code == 200
    assert calls == []
    assert r.json()["engine"] == "fallback" and r.json()["fallback_reason"] == "test"
    assert f"conversion tool={tool} engine=fallback fallback_reason=test outcome=ok" in server_log.getvalue()


@pytest.mark.parametrize("tool", ["pdf-to-word", "pdf-to-excel"])
def test_unmarked_request_still_uses_document_ai(tool, monkeypatch):
    """A visitor's request (no mark, or any other value) is unchanged."""
    _docai(monkeypatch)
    calls = []

    def run(i, o, **kw):
        calls.append(i)
        _write(o)

    monkeypatch.setattr(docai, "process_pdf_to_docx", run)
    monkeypatch.setattr(docai, "process_pdf_to_xlsx", run)

    async def go(headers, url):
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.post(url, files={"file": (SECRET_NAME, PDF_BYTES, "application/pdf")}, headers=headers)

    for headers, url in (({}, f"/api/{tool}"), ({"X-Pdfmasry-Test": "0"}, f"/api/{tool}?test=0")):
        docai_cache._reset_for_testing()  # the same file twice: not from the one-hour cache here
        r = asyncio.run(go(headers, url))
        assert r.status_code == 200 and r.json()["engine"] == "docai"
    assert len(calls) == 2


# ── A scanned PDF to Excel without Document AI: a clear message, not a server error ──
def _scanned_pdf_bytes(pages=1):
    import fitz
    doc = fitz.open()
    img = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 60, 40), False)
    img.clear_with(200)
    for _ in range(pages):
        page = doc.new_page()
        page.insert_image(fitz.Rect(50, 50, 550, 400), pixmap=img)
    return doc.tobytes()


def _post_bytes(tool, data):
    async def go():
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.post(f"/api/{tool}", files={"file": ("scan.pdf", data, "application/pdf")})

    return asyncio.run(go())


@pytest.mark.parametrize("reason", ["timeout", "quota", "error", "daily_cap"])
def test_scanned_pdf_to_excel_without_docai_says_busy(reason, monkeypatch):
    _docai(monkeypatch, fails_with=docai.DocAIUnavailable("x", reason=reason))
    called = []
    monkeypatch.setattr(main, "process_pdf_to_xlsx", lambda i, o: called.append(i))
    r = _post_bytes("pdf-to-excel", _scanned_pdf_bytes())
    assert r.status_code == 503
    assert r.json()["detail"].endswith("(scanned_busy)") and "حوّل الملف لـ Word" in r.json()["detail"]
    assert called == []  # the engine that can't read scans is not even tried


def test_long_scanned_pdf_to_excel_says_split(monkeypatch):
    _docai(monkeypatch, fails_with=docai.DocAIUnavailable("x", reason="pages_over_15"))
    r = _post_bytes("pdf-to-excel", _scanned_pdf_bytes())
    assert r.status_code == 422 and r.json()["detail"].endswith("(scanned_too_long)")


@pytest.mark.parametrize("configured, reason", [(False, None), (True, "test")])
def test_scan_over_15_pages_says_split_whatever_the_reason(monkeypatch, configured, reason):
    # Not configured, or our test mark: the page count alone says waiting won't help.
    if configured:
        _docai(monkeypatch, fails_with=docai.DocAIUnavailable("x", reason=reason))
    else:
        _docai(monkeypatch, configured=False)
    r = _post_bytes("pdf-to-excel", _scanned_pdf_bytes(pages=16))
    assert r.status_code == 422 and r.json()["detail"].endswith("(scanned_too_long)")


def test_scan_of_15_pages_is_still_busy_not_too_long(monkeypatch):
    _docai(monkeypatch, configured=False)
    r = _post_bytes("pdf-to-excel", _scanned_pdf_bytes(pages=15))
    assert r.status_code == 503 and r.json()["detail"].endswith("(scanned_busy)")


def test_scanned_pdf_to_excel_not_configured_says_busy(monkeypatch):
    _docai(monkeypatch, configured=False)
    r = _post_bytes("pdf-to-excel", _scanned_pdf_bytes())
    assert r.status_code == 503 and "(scanned_busy)" in r.json()["detail"]


def test_scanned_pdf_with_docai_is_unchanged(monkeypatch):
    _docai(monkeypatch)
    r = _post_bytes("pdf-to-excel", _scanned_pdf_bytes())
    assert r.status_code == 200 and r.json()["engine"] == "docai"


def test_text_pdf_to_excel_fallback_is_unchanged(monkeypatch):
    import fitz
    doc = fitz.open()
    doc.new_page().insert_text((72, 72), "Item 12 45.50", fontsize=12)
    _docai(monkeypatch, fails_with=docai.DocAIUnavailable("x", reason="timeout"))
    r = _post_bytes("pdf-to-excel", doc.tobytes())
    assert r.status_code == 200 and r.json()["engine"] == "fallback"


def test_scanned_pdf_to_word_fallback_is_unchanged(monkeypatch):
    """Word's own engine keeps the page pictures: it is not refused."""
    _docai(monkeypatch, fails_with=docai.DocAIUnavailable("x", reason="timeout"))
    r = _post_bytes("pdf-to-word", _scanned_pdf_bytes())
    assert r.status_code == 200 and r.json()["engine"] == "fallback"


# ── what the upload is really (PDF to Word complaints of 26 Dec) ────────────

def _office_bytes(part: str) -> bytes:
    import zipfile as zf

    buf = io.BytesIO()
    with zf.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr(part, "<x/>")
    return buf.getvalue()


def _real_pdf_bytes() -> bytes:
    import fitz

    doc = fitz.open()
    doc.new_page().insert_text((72, 72), "hello")
    return doc.tobytes()


def test_a_pdf_with_stray_bytes_before_its_header_is_converted(monkeypatch):
    """Readers open these (the header is found within the first 1024 bytes); we used to answer 415."""
    _docai(monkeypatch)
    seen = {}

    def run(i, o, selective=None):
        with open(i, "rb") as f:
            seen["head"] = f.read(5)
        _write(o)

    monkeypatch.setattr(docai, "process_pdf_to_docx", run)
    r = _post_bytes("pdf-to-word", b"\xef\xbb\xbf\r\n<!-- saved -->\r\n" + _real_pdf_bytes())
    assert r.status_code == 200, r.text
    assert seen["head"] == b"%PDF-"  # the engine gets a normal PDF


def test_stray_bytes_beyond_1024_are_still_refused(monkeypatch):
    _docai(monkeypatch)
    r = _post_bytes("pdf-to-word", b"x" * 2000 + _real_pdf_bytes())
    assert r.status_code == 415 and "غير مدعوم" in r.json()["detail"]


@pytest.mark.parametrize("part, token", [("word/document.xml", "(word_file)"), ("xl/workbook.xml", "(excel_file)"), ("ppt/presentation.xml", "(powerpoint_file)")])
def test_an_office_file_sent_to_pdf_to_word_is_named(part, token, monkeypatch):
    _docai(monkeypatch)
    r = _post_bytes("pdf-to-word", _office_bytes(part))
    assert r.status_code == 415
    assert r.json()["detail"].startswith("نوع الملف لا يتوافق مع هذه الأداة") and r.json()["detail"].endswith(token)
