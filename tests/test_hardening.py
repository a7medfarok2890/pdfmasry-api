"""Tests for the review fixes: rate-limit identity, LibreOffice profiles,
restart-proof cleanup, Office ZIP validation, timeouts and concurrency,
error details, docs/CORS lockdown and Ghostscript flags.
"""
from __future__ import annotations

import asyncio
import io
import logging
import os
import shutil
import subprocess
import threading
import time
import zipfile

import pytest

httpx = pytest.importorskip("httpx")

import main

PDF_BYTES = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    async def no_op(*args, **kwargs):
        return None

    monkeypatch.setattr(main, "_delete_job_after_delay", no_op)
    main.limiter.reset()
    yield
    main.limiter.reset()


def _run(coro):
    return asyncio.run(coro)


async def _client_requests(fn):
    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await fn(client)


def _docx_bytes(text: str = "مرحبا") -> bytes:
    from docx import Document

    buf = io.BytesIO()
    doc = Document()
    doc.add_paragraph(text)
    doc.save(buf)
    return buf.getvalue()


# ── 1. Rate limiting is per visitor ─────────────────────────────────────

def _post_empty_compress(client, headers):
    # An empty file is rejected with 400 right after the limiter counts it.
    return client.post(
        "/api/compress",
        files={"file": ("a.pdf", b"", "application/pdf")},
        headers=headers,
    )


def test_each_visitor_gets_their_own_rate_limit():
    async def scenario(client):
        # Visitor A uses up their 20/minute...
        a = [await _post_empty_compress(client, {"X-Real-IP": "203.0.113.7"}) for _ in range(21)]
        # ...which must not block visitor B behind the same proxy.
        b = await _post_empty_compress(client, {"X-Real-IP": "198.51.100.9"})
        return a, b

    a, b = _run(_client_requests(scenario))
    assert [r.status_code for r in a[:20]] == [400] * 20
    assert a[20].status_code == 429
    assert b.status_code == 400


def test_fake_x_forwarded_for_does_not_reset_the_limit():
    async def scenario(client):
        return [
            await _post_empty_compress(
                client, {"X-Real-IP": "203.0.113.7", "X-Forwarded-For": f"10.0.0.{i}, 203.0.113.7"}
            )
            for i in range(21)
        ]

    responses = _run(_client_requests(scenario))
    assert responses[20].status_code == 429


def test_garbage_ip_header_falls_back_to_the_peer_address():
    class FakeRequest:
        headers = {"x-real-ip": "not-an-ip"}
        client = type("C", (), {"host": "192.0.2.1"})()

    assert main._client_ip(FakeRequest()) == "192.0.2.1"


# ── 2. LibreOffice: a private profile per conversion ────────────────────

def test_word_to_pdf_uses_a_private_libreoffice_profile_inside_the_job(monkeypatch):
    seen = {}

    def fake_run_cmd(cmd, env=None):
        seen["cmd"] = cmd
        outdir = cmd[cmd.index("--outdir") + 1]
        with open(os.path.join(outdir, "input.pdf"), "wb") as fh:
            fh.write(PDF_BYTES)

    monkeypatch.setattr(main, "_run_cmd", fake_run_cmd)

    async def scenario(client):
        return await client.post(
            "/api/word-to-pdf",
            files={"file": ("doc.docx", _docx_bytes(), "application/octet-stream")},
        )

    response = _run(_client_requests(scenario))
    assert response.status_code == 200
    profile_args = [a for a in seen["cmd"] if a.startswith("-env:UserInstallation=file://")]
    assert len(profile_args) == 1
    outdir = seen["cmd"][seen["cmd"].index("--outdir") + 1]
    assert profile_args[0].endswith(os.path.join(os.path.abspath(outdir), "lo-profile"))


@pytest.mark.skipif(shutil.which("libreoffice") is None, reason="LibreOffice not installed")
def test_simultaneous_word_to_pdf_conversions_all_succeed(monkeypatch, tmp_path):
    # Before the fix, 1 of 4 simultaneous conversions failed in each run:
    # they all fought over one LibreOffice profile.
    monkeypatch.setenv("HOME", str(tmp_path))  # start from an empty shared profile
    docs = [_docx_bytes("نص " * 500 + str(i)) for i in range(4)]

    async def scenario(client):
        return await asyncio.gather(
            *[
                client.post("/api/word-to-pdf", files={"file": (f"d{i}.docx", d, "application/octet-stream")})
                for i, d in enumerate(docs)
            ]
        )

    responses = _run(_client_requests(scenario))
    assert [r.status_code for r in responses] == [200] * 4


# ── 3. Cleanup that survives restarts ───────────────────────────────────

def test_sweep_removes_only_expired_jobs(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "UPLOAD_DIR", str(tmp_path))
    old_job, new_job = tmp_path / ("a" * 32), tmp_path / ("b" * 32)
    for job in (old_job, new_job):
        job.mkdir()
        (job / "output.bin").write_bytes(b"x")
    two_hours_ago = time.time() - 2 * 3600
    os.utime(old_job, (two_hours_ago, two_hours_ago))

    assert main._sweep_stale_jobs() == 1
    assert not old_job.exists()
    assert new_job.exists()


def test_leftover_jobs_from_before_a_restart_are_removed_at_boot(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "UPLOAD_DIR", str(tmp_path))
    leftover = tmp_path / ("c" * 32)
    leftover.mkdir()
    (leftover / "input.bin").write_bytes(b"private upload")
    long_ago = time.time() - 3 * 3600
    os.utime(leftover, (long_ago, long_ago))

    from fastapi.testclient import TestClient

    with TestClient(main.app) as client:  # runs the startup hooks
        assert client.get("/health").status_code == 200
    assert not leftover.exists()


def test_periodic_sweep_keeps_running(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "UPLOAD_DIR", str(tmp_path))
    monkeypatch.setattr(main, "SWEEP_INTERVAL_SECONDS", 0.1)
    calls = []
    monkeypatch.setattr(main, "_sweep_once", lambda: calls.append(1))

    async def scenario():
        task = asyncio.create_task(main._sweep_forever())
        await asyncio.sleep(0.45)
        task.cancel()

    _run(scenario())
    assert len(calls) >= 3


def test_boot_fails_when_uploads_cannot_be_written(monkeypatch, tmp_path):
    read_only = tmp_path / "ro"
    read_only.mkdir()
    read_only.chmod(0o500)
    if os.access(read_only, os.W_OK):  # running as root: permissions don't bite
        pytest.skip("cannot make a read-only directory as root")
    with pytest.raises(OSError):
        main._assert_writable(str(read_only))


# ── 4. Office ZIP validation ────────────────────────────────────────────

def _zip(path, members):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in members.items():
            zf.writestr(name, data)


def test_real_docx_and_xlsx_pass(tmp_path):
    docx = tmp_path / "a.docx"
    docx.write_bytes(_docx_bytes())
    main._validate_input(str(docx), {"office_zip"})

    from openpyxl import Workbook

    xlsx = tmp_path / "b.xlsx"
    Workbook().save(xlsx)
    main._validate_input(str(xlsx), {"office_zip"})


def test_zip_bomb_is_rejected_before_libreoffice_sees_it(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "MAX_OFFICE_UNCOMPRESSED_BYTES", 5 * 1024 * 1024)
    bomb = tmp_path / "bomb.docx"
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("word/document.xml", "<w:document/>")
        with zf.open("word/media/zeros.bin", "w") as member:
            for _ in range(10):
                member.write(b"\0" * (1024 * 1024))
    assert bomb.stat().st_size < 100 * 1024  # tiny upload, 10 MB inside

    with pytest.raises(main.HTTPException) as exc:
        main._validate_input(str(bomb), {"office_zip"})
    assert exc.value.status_code == 413


def test_zip_that_is_not_an_office_document_is_rejected(tmp_path):
    archive = tmp_path / "photos.docx"
    _zip(archive, {"photo.jpg": b"\xff\xd8\xff" + b"x" * 100})
    with pytest.raises(main.HTTPException) as exc:
        main._validate_input(str(archive), {"office_zip"})
    assert exc.value.status_code == 415


def test_zip_slip_member_names_are_rejected(tmp_path):
    archive = tmp_path / "evil.docx"
    _zip(archive, {"[Content_Types].xml": "<Types/>", "word/document.xml": "x", "../../etc/x": "x"})
    with pytest.raises(main.HTTPException) as exc:
        main._validate_input(str(archive), {"office_zip"})
    assert exc.value.status_code == 415


def test_truncated_zip_is_reported_as_corrupted(tmp_path):
    broken = tmp_path / "broken.docx"
    broken.write_bytes(_docx_bytes()[:200])
    with pytest.raises(main.HTTPException) as exc:
        main._validate_input(str(broken), {"office_zip"})
    assert exc.value.status_code == 415
    assert "تالف" in exc.value.detail  # the site classifies on this word


# ── 5. Timeouts and concurrency ─────────────────────────────────────────

def test_document_ai_timeout_leaves_time_for_the_fallback():
    assert main.docai.DOCAI_TIMEOUT_SECONDS + main.DOCAI_FALLBACK_RESERVE_SECONDS <= main.CONVERSION_TIMEOUT_SECONDS


def test_no_more_than_the_limit_run_at_once(monkeypatch):
    monkeypatch.setattr(main, "MAX_CONCURRENT_CONVERSIONS", 2)
    lock = threading.Lock()
    running, peak = [0], [0]

    def work():
        with lock:
            running[0] += 1
            peak[0] = max(peak[0], running[0])
        time.sleep(0.2)
        with lock:
            running[0] -= 1

    async def scenario():
        await asyncio.gather(*[main._run_blocking(work) for _ in range(6)])

    _run(scenario())
    assert peak[0] == 2


def test_a_timed_out_conversion_keeps_its_slot_until_it_really_ends(monkeypatch):
    # Python can't stop the thread, so it must keep counting against the cap
    # or a burst of slow files would run unbounded in the background.
    monkeypatch.setattr(main, "MAX_CONCURRENT_CONVERSIONS", 1)
    monkeypatch.setattr(main, "CONVERSION_TIMEOUT_SECONDS", 0.3)
    started = []

    def slow():
        started.append(time.monotonic())
        time.sleep(1.0)

    async def scenario():
        first = asyncio.create_task(main._run_blocking(slow))
        await asyncio.sleep(0.05)
        second = asyncio.create_task(main._run_blocking(slow))
        results = await asyncio.gather(first, second, return_exceptions=True)
        await asyncio.sleep(1.0)  # let the first thread finish before the loop closes
        return results

    first, second = _run(scenario())
    assert isinstance(first, main.HTTPException) and first.status_code == 504
    assert isinstance(second, main.HTTPException) and second.status_code == 504
    assert len(started) == 1  # the second never ran alongside the first


def test_timeout_kills_the_whole_process_tree(tmp_path, monkeypatch):
    # `libreoffice` is a launcher; its real worker is a child process.
    monkeypatch.setattr(main, "CONVERSION_TIMEOUT_SECONDS", 0.5)
    pidfile = tmp_path / "child.pid"

    async def scenario():
        with pytest.raises(main.HTTPException):
            await main._run_blocking(main._run_cmd, ["sh", "-c", f"sleep 30 & echo $! > {pidfile}; wait"])

    _run(scenario())
    child = int(pidfile.read_text())
    time.sleep(0.2)
    alive = _is_running(child)
    if alive:
        os.kill(child, 9)
    assert not alive, "the child process outlived the timeout"


def _is_running(pid: int) -> bool:
    # A killed child that nobody has reaped yet is a zombie: dead, but still
    # listed. Only a live state counts.
    try:
        with open(f"/proc/{pid}/stat") as fh:
            state = fh.read().rsplit(")", 1)[1].split()[0]
    except FileNotFoundError:
        return False
    return state not in ("Z", "X")


# ── 6. No API docs or internal errors for visitors ──────────────────────

@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_api_docs_are_off_in_production(path):
    response = _run(_client_requests(lambda c: c.get(path)))
    assert response.status_code == 404


@pytest.fixture
def pdfmasry_log():
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    main.log.addHandler(handler)
    yield stream
    main.log.removeHandler(handler)


def _post_pdf_to_word(client):
    return client.post("/api/pdf-to-word", files={"file": ("doc.pdf", PDF_BYTES, "application/pdf")})


def test_library_error_text_goes_to_the_log_not_the_visitor(monkeypatch, pdfmasry_log):
    def failing(input_path, output_path):
        raise main.HTTPException(
            status_code=500,
            detail="تعذّر تحويل الملف إلى Word — ربما الملف تالف أو مشفَّر. (FileNotFoundError: /app/temp_files/x)",
        )

    monkeypatch.setattr(main, "process_pdf_to_docx", failing)
    response = _run(_client_requests(_post_pdf_to_word))

    assert response.status_code == 500
    detail = response.json()["detail"]
    assert "/app/temp_files" not in detail and "FileNotFoundError" not in detail
    assert "تالف" in detail  # still classified as a corrupted file by the site
    assert "/app/temp_files/x" in pdfmasry_log.getvalue()


def test_unexpected_exception_gets_a_fixed_arabic_message(monkeypatch, pdfmasry_log):
    def crash(input_path, output_path):
        raise RuntimeError("secret internal detail")

    monkeypatch.setattr(main, "process_pdf_to_docx", crash)
    response = _run(_client_requests(_post_pdf_to_word))

    assert response.status_code == 500
    assert response.json()["detail"] == main.GENERIC_ERROR_DETAIL
    assert "secret internal detail" in pdfmasry_log.getvalue()


# ── 7. CORS and Ghostscript ─────────────────────────────────────────────

@pytest.mark.parametrize(
    "origin,allowed",
    [
        ("https://pdfmasry.com", True),
        ("https://www.pdfmasry.com", True),
        ("https://taupe-rugelach-921837.netlify.app", False),
        ("http://localhost:4321", False),
        ("https://evil.example", False),
        # Netlify deploy previews of the site: only this exact shape
        ("https://deploy-preview-36--pdfmasry-staging.netlify.app", True),
        ("https://deploy-preview-1--pdfmasry-staging.netlify.app", True),
        ("https://pdfmasry-staging.netlify.app", False),
        ("https://main--pdfmasry-staging.netlify.app", False),
        ("https://fix-unlock--pdfmasry-staging.netlify.app", False),
        ("https://deploy-preview---pdfmasry-staging.netlify.app", False),
        ("https://deploy-preview-abc--pdfmasry-staging.netlify.app", False),
        ("https://deploy-preview-36--evil-site.netlify.app", False),
        ("https://deploy-preview-36--pdfmasry-staging-evil.netlify.app", False),
        ("https://xdeploy-preview-36--pdfmasry-staging.netlify.app", False),
        ("https://deploy-preview-36--pdfmasry-staging.netlify.app.evil.example", False),
        ("https://deploy-preview-36--pdfmasry-stagingxnetlify.app", False),
        ("https://deploy-preview-36--pdfmasry-staging.netlifyxapp", False),
        ("https://deploy-preview-36--pdfmasry-staging.netlify.app:8443", False),
        ("https://deploy-preview-36--pdfmasry-staging.netlify.app/", False),
        ("http://deploy-preview-36--pdfmasry-staging.netlify.app", False),
        ("https://DEPLOY-PREVIEW-36--pdfmasry-staging.netlify.app", False),
        ("https://evil.example/https://deploy-preview-36--pdfmasry-staging.netlify.app", False),
    ],
)
def test_only_the_real_site_may_call_the_api_from_a_browser(origin, allowed):
    response = _run(_client_requests(lambda c: c.get("/health", headers={"Origin": origin})))
    assert (response.headers.get("access-control-allow-origin") == origin) is allowed
    assert "access-control-allow-credentials" not in response.headers


def test_compress_runs_ghostscript_with_safer(monkeypatch):
    seen = {}

    def fake_run_cmd(cmd, env=None):
        seen["cmd"] = cmd
        out = next(a for a in cmd if a.startswith("-sOutputFile=")).split("=", 1)[1]
        with open(out, "wb") as fh:
            fh.write(PDF_BYTES)

    monkeypatch.setattr(main, "_run_cmd", fake_run_cmd)
    response = _run(
        _client_requests(
            lambda c: c.post("/api/compress", files={"file": ("a.pdf", PDF_BYTES, "application/pdf")})
        )
    )
    assert response.status_code == 200
    assert "-dSAFER" in seen["cmd"]


def test_dockerfile_drops_root_before_starting_the_server():
    with open(os.path.join(os.path.dirname(__file__), "..", "Dockerfile"), encoding="utf-8") as fh:
        lines = [l.strip() for l in fh if l.strip() and not l.strip().startswith("#")]
    user_at = max(i for i, l in enumerate(lines) if l.startswith("USER "))
    cmd_at = max(i for i, l in enumerate(lines) if l.startswith("CMD "))
    assert lines[user_at] != "USER root" and user_at < cmd_at


def test_preflight_from_a_site_preview_is_allowed_but_not_from_another_netlify_site():
    def preflight(origin):
        return _run(_client_requests(lambda c: c.options(
            "/api/unlock",
            headers={"Origin": origin, "Access-Control-Request-Method": "POST"},
        )))

    ok = preflight("https://deploy-preview-36--pdfmasry-staging.netlify.app")
    assert ok.status_code == 200
    assert ok.headers["access-control-allow-origin"] == "https://deploy-preview-36--pdfmasry-staging.netlify.app"
    assert preflight("https://deploy-preview-36--evil-site.netlify.app").status_code == 400
