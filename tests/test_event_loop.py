"""A slow conversion must never freeze the server.

Before the fix, every conversion ran synchronously inside an `async def`
route, blocking uvicorn's only event loop: /health took 91s to answer while a
single 120-page PDF converted, which Railway reported as "upstream error" and
which left every other user's upload stuck at 1%.
"""
from __future__ import annotations

import asyncio
import time

import pytest

httpx = pytest.importorskip("httpx")

import main

PDF_BYTES = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


@pytest.fixture(autouse=True)
def _no_hour_long_cleanup(monkeypatch):
    # httpx's in-process transport waits for background tasks before
    # returning, and job cleanup sleeps for an hour; real uvicorn sends the
    # response first, so this only affects the test harness.
    async def no_op(*args, **kwargs):
        return None

    monkeypatch.setattr(main, "_delete_job_after_delay", no_op)


def _slow_docx(seconds: float):
    def convert(input_path: str, output_path: str) -> None:
        time.sleep(seconds)
        with open(output_path, "wb") as fh:
            fh.write(b"PK fake docx")

    return convert


async def _post_pdf(client):
    return await client.post(
        "/api/pdf-to-word",
        files={"file": ("doc.pdf", PDF_BYTES, "application/pdf")},
    )


def test_health_answers_while_a_slow_conversion_runs(monkeypatch):
    monkeypatch.setattr(main, "process_pdf_to_docx", _slow_docx(2.0))

    async def scenario():
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # Timed from the start, not from when /health is sent: a blocked
            # loop also stalls this test's own sleep below, so a stopwatch
            # started after it would miss the freeze entirely.
            started = time.perf_counter()
            conversion = asyncio.create_task(_post_pdf(client))
            await asyncio.sleep(0.3)  # let the conversion start first
            health = await client.get("/health")
            health_answered_at = time.perf_counter() - started
            return health, health_answered_at, await conversion

    health, health_answered_at, conversion = asyncio.run(scenario())

    assert health.status_code == 200
    assert health_answered_at < 1.0, (
        f"/health only answered {health_answered_at:.1f}s in, behind a 2s conversion"
    )
    assert conversion.status_code == 200
    assert conversion.json()["status"] == "success"


def test_conversion_past_the_limit_returns_a_clear_504(monkeypatch):
    monkeypatch.setattr(main, "process_pdf_to_docx", _slow_docx(2.0))
    monkeypatch.setattr(main, "CONVERSION_TIMEOUT_SECONDS", 0.5)

    async def scenario():
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await _post_pdf(client)

    response = asyncio.run(scenario())

    assert response.status_code == 504
    assert response.json()["detail"] == main.CONVERSION_TIMEOUT_DETAIL


def test_hung_subprocess_is_killed_and_reported_as_timeout(monkeypatch):
    monkeypatch.setattr(main, "CONVERSION_TIMEOUT_SECONDS", 0.5)

    async def scenario():
        with pytest.raises(main.HTTPException) as exc:
            await main._run_blocking(main._run_cmd, ["sleep", "5"])
        return exc.value

    started = time.perf_counter()
    error = asyncio.run(scenario())

    assert error.status_code == 504
    assert time.perf_counter() - started < 3
