"""Word to PDF takes the files people really send: RTF, ODT, web pages and Office 2003 XML
saved with a .doc name, and says clearly when a file is password-protected."""
from __future__ import annotations

import asyncio
import os
import shutil

import pytest

httpx = pytest.importorskip("httpx")

import main

HERE = os.path.join(os.path.dirname(__file__), "fixtures", "word")


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    async def no_op(*args, **kwargs):
        return None

    monkeypatch.setattr(main, "_delete_job_after_delay", no_op)
    main.limiter.reset()
    yield
    main.limiter.reset()


def _fixture(name: str) -> str:
    return os.path.join(HERE, name)


@pytest.mark.parametrize("name, family", [
    ("06-real.rtf", "rtf"),
    ("09-html-named.doc", "markup"),
    ("10-xml2003-named.doc", "markup"),
    ("07-real.odt", "office_zip"),
    ("11-password.docx", "office_ole"),
])
def test_families(name, family):
    assert main._detect_magic(_fixture(name)) == family


def test_odt_passes_the_office_check(tmp_path):
    p = tmp_path / "a.odt"
    shutil.copy(_fixture("07-real.odt"), p)
    main._validate_input(str(p), {"office_zip"})


def test_a_pdf_tool_still_refuses_rtf_and_web_pages(tmp_path):
    for name in ("06-real.rtf", "09-html-named.doc"):
        p = tmp_path / name
        shutil.copy(_fixture(name), p)
        with pytest.raises(main.HTTPException) as e:
            main._validate_input(str(p), {"pdf"})
        assert e.value.status_code == 415


def test_plain_text_and_random_xml_are_not_taken_for_word(tmp_path):
    txt = tmp_path / "a.doc"
    txt.write_bytes("مجرد نص".encode())
    svg = tmp_path / "b.doc"
    svg.write_bytes(b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg"></svg>')
    assert main._detect_magic(str(txt)) == ""
    assert main._detect_magic(str(svg)) == ""


def test_utf16_web_page_is_recognised(tmp_path):
    p = tmp_path / "a.doc"
    p.write_bytes("\ufeff<html><body><p>كشف</p></body></html>".encode("utf-16-le"))
    assert main._detect_magic(str(p)) == "markup"


def test_password_protected_office_file_is_named():
    assert main._office_encrypted(_fixture("11-password.docx"))


def test_ordinary_legacy_file_is_not_taken_for_a_password_one(tmp_path):
    p = tmp_path / "a.doc"
    p.write_bytes(main.MAGIC_OLE + b"\x00" * 5000 + "WordDocument".encode("utf-16-le"))
    assert not main._office_encrypted(str(p))


def test_web_page_loses_everything_that_reaches_outside(tmp_path):
    p = tmp_path / "a.html"
    p.write_bytes(
        b'<html><head><meta charset="utf-8"><link rel=stylesheet href="http://x/s.css">'
        b'<style>b{background:url(http://x/b.png)} @import "http://x/y.css";</style><script>alert(1)</script></head>'
        b'<body background="file:///etc"><iframe src="file:///etc/passwd">x</iframe><img src="http://1.2.3.4/a.png">'
        b'<img src="data:image/png;base64,AAA"><a href="#top">t</a><object data="file:///x"></object><embed src=/etc/x>'
        b'<meta http-equiv="refresh" content="0;url=http://x"><p>\xd9\x83\xd8\xb4\xd9\x81</p></body></html>')
    main._strip_external_references(str(p))
    out = p.read_bytes()
    for gone in (b"url(http", b"@import", b"file://", b"/etc", b"<script", b"<iframe", b"<object", b"<embed", b"<link",
                 b"refresh", b"1.2.3.4"):
        assert gone not in out, gone
    for kept in (b'<meta charset="utf-8">', b"data:image/png", b'href="#top"', "كشف".encode()):
        assert kept in out, kept


def test_stripping_is_linear_on_hostile_input(tmp_path):
    import time
    p = tmp_path / "a.html"
    p.write_bytes(b"<html>" + b"<script" * 400_000 + b"url(" * 400_000 + b" src=\"" * 400_000)
    t = time.monotonic()
    main._strip_external_references(str(p))
    assert time.monotonic() - t < 5


def _post(name: str):
    async def go():
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
            with open(_fixture(name), "rb") as fh:
                return await client.post("/api/word-to-pdf", files={"file": (name, fh.read(), "application/octet-stream")})
    return asyncio.run(go())


def test_password_protected_file_gets_a_clear_answer_not_a_server_error():
    r = _post("11-password.docx")
    assert r.status_code == 422
    assert "(password_protected)" in r.json()["detail"]


@pytest.mark.skipif(shutil.which("libreoffice") is None, reason="LibreOffice not installed")
@pytest.mark.parametrize("name", ["06-real.rtf", "07-real.odt", "09-html-named.doc", "10-xml2003-named.doc"])
def test_each_kind_becomes_a_pdf(name):
    r = _post(name)
    assert r.status_code == 200, r.text
    assert r.json()["download_url"]
