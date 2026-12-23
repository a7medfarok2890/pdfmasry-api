"""/api/unlock: what the visitor is told, and files with only edit limits.

What production showed (December 2026):
  - A wrong password came back as HTTP 500, so the site said "server error,
    try again later" instead of "wrong password".
  - A file that opens without a password but forbids printing/copying (it
    has only an owner password) could not be unlocked without that owner
    password, though qpdf can remove such limits with an empty password.
"""
from __future__ import annotations

import asyncio
import io
import subprocess

import httpx
import pytest

import main

pytestmark = pytest.mark.skipif(subprocess.run(["which", "qpdf"], capture_output=True).returncode != 0, reason="qpdf not installed")

_ip = iter(range(10, 250))


@pytest.fixture(autouse=True)
def _no_cleanup_wait(monkeypatch):
    async def no_op(*a, **k):
        return None

    monkeypatch.setattr(main, "_delete_job_after_delay", no_op)


def _plain_pdf(tmp_path):
    import fitz  # noqa: PLC0415  (PyMuPDF, already a dependency)

    path = tmp_path / "plain.pdf"
    doc = fitz.open()
    doc.new_page().insert_text((72, 72), "unlock test 2026")
    doc.save(path)
    return path


def _encrypt(tmp_path, user: str, owner: str, *limits: str):
    src = _plain_pdf(tmp_path)
    out = tmp_path / f"enc-{user or 'none'}-{owner}.pdf"
    subprocess.run(["qpdf", "--encrypt", user, owner, "256", *limits, "--", str(src), str(out)], check=True)
    return out.read_bytes()


def _post(pdf: bytes, password: str | None):
    async def go():
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            data = {} if password is None else {"password": password}
            r = await client.post(
                "/api/unlock",
                files={"file": ("doc.pdf", pdf, "application/pdf")},
                data=data,
                headers={"X-Real-IP": f"198.51.100.{next(_ip)}"},
            )
            body = None
            if r.status_code == 200:
                body = (await client.get(r.json()["download_url"])).content
            return r, body

    return asyncio.run(go())


def _is_encrypted(pdf: bytes, tmp_path) -> bool:
    p = tmp_path / "check.pdf"
    p.write_bytes(pdf)
    return subprocess.run(["qpdf", "--is-encrypted", str(p)]).returncode == 0


def test_right_password_unlocks(tmp_path):
    r, out = _post(_encrypt(tmp_path, "Masry-2026", "Masry-2026"), "Masry-2026")
    assert r.status_code == 200
    assert not _is_encrypted(out, tmp_path)


def test_wrong_password_says_so_and_is_not_a_server_error(tmp_path):
    r, _ = _post(_encrypt(tmp_path, "Masry-2026", "Masry-2026"), "wrong-pass")
    assert r.status_code == 403
    detail = r.json()["detail"]
    assert "wrong_password" in detail
    assert "كلمة المرور غير صحيحة" in detail


def test_missing_password_for_a_file_that_needs_one_asks_for_it(tmp_path):
    r, _ = _post(_encrypt(tmp_path, "Masry-2026", "Masry-2026"), "")
    assert r.status_code == 403
    assert "password_required" in r.json()["detail"]


@pytest.mark.parametrize("typed", ["", "anything-the-visitor-typed"])
def test_edit_limits_only_are_removed_without_the_owner_password(tmp_path, typed):
    pdf = _encrypt(tmp_path, "", "secret-owner", "--print=none", "--modify=none", "--extract=n")
    r, out = _post(pdf, typed)
    assert r.status_code == 200, r.text
    assert not _is_encrypted(out, tmp_path)


def test_a_file_that_is_not_protected_says_so(tmp_path):
    r, _ = _post(_plain_pdf(tmp_path).read_bytes(), "")
    assert r.status_code == 400
    assert "not_encrypted" in r.json()["detail"]
