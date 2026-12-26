"""One-hour cache of Document AI results, so the same file uploaded again
(a second try, a refresh, a second click) is not paid for twice.

The key is the SHA-256 of the uploaded bytes plus the output format, the
way the file was converted and the builder version: the uploaded file
itself is never kept. What is kept, for one hour at most, is the converted
Word/Excel file, the same file the visitor can already download for an
hour. Always on; a separate, older cache (cache.py) stays behind
CACHE_ENABLED as before.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
import threading
import time
from typing import Optional

TTL_SECONDS = int(os.environ.get("DOCAI_CACHE_TTL_SECONDS", "3600"))
MAX_ENTRIES = int(os.environ.get("DOCAI_CACHE_MAX_ENTRIES", "300"))
CACHE_DIR = os.environ.get("DOCAI_CACHE_DIR") or os.path.join(tempfile.gettempdir(), "pdfmasry-docai-cache")

_lock = threading.Lock()
_index: dict[str, tuple[float, str]] = {}  # key -> (stored_at, path)


def key_for(input_path: str, target_ext: str, variant: str, version: str) -> Optional[str]:
    try:
        h = hashlib.sha256()
        with open(input_path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        return f"{h.hexdigest()}.{target_ext}.{variant}.{version}"
    except Exception:
        return None


def _sweep(now: float) -> None:
    for k, (at, path) in list(_index.items()):
        if now - at > TTL_SECONDS:
            _index.pop(k, None)
            try:
                os.remove(path)
            except OSError:
                pass
    while len(_index) > MAX_ENTRIES:
        oldest = min(_index, key=lambda k: _index[k][0])
        _, path = _index.pop(oldest)
        try:
            os.remove(path)
        except OSError:
            pass


def get(key: Optional[str], dest_path: str, now: Optional[float] = None) -> bool:
    """Copies a fresh cached result to dest_path; False if there is none."""
    if not key:
        return False
    now = time.time() if now is None else now
    with _lock:
        _sweep(now)
        entry = _index.get(key)
        if entry is None:
            return False
        try:
            shutil.copyfile(entry[1], dest_path)
            return True
        except OSError:
            _index.pop(key, None)
            return False


def put(key: Optional[str], src_path: str, now: Optional[float] = None) -> None:
    """Never raises: a cache problem must not break a conversion."""
    if not key:
        return
    now = time.time() if now is None else now
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        path = os.path.join(CACHE_DIR, hashlib.sha256(key.encode()).hexdigest())
        tmp = path + ".tmp"
        shutil.copyfile(src_path, tmp)
        os.replace(tmp, path)
        with _lock:
            _index[key] = (now, path)
            _sweep(now)
    except Exception:
        pass


def _reset_for_testing() -> None:
    with _lock:
        for _, path in _index.values():
            try:
                os.remove(path)
            except OSError:
                pass
        _index.clear()
