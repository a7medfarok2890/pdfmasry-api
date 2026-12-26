"""Every test starts with an empty one-hour Document AI cache and empty
in-memory Document AI counters (docai_cache.py, docai_usage.py), so one
test's conversion is never served from another test's cache."""
import pytest

import docai_cache
import docai_usage


@pytest.fixture(autouse=True)
def _fresh_docai_cache_and_counters(tmp_path, monkeypatch):
    monkeypatch.setattr(docai_cache, "CACHE_DIR", str(tmp_path / "docai-cache"))
    docai_cache._reset_for_testing()
    docai_usage._reset_memory_for_testing()
    yield
    docai_cache._reset_for_testing()
