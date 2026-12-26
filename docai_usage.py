"""Daily Document AI counters: pages sent to each processor, results served
from the one-hour cache, and the times a limit kept a file away from
Document AI (``limit_hit:<reason>``, the "docai_limit_hit" counter).

Counts only: no file, no name, no visitor. Kept in the analytics database
(table ``docai_usage``) when there is one, else in memory until a restart.
Days are Cairo days, like the rest of the counter.
"""
from __future__ import annotations

import threading
import time
from collections import Counter
from datetime import timedelta
from typing import Optional

import analytics

_lock = threading.Lock()
_memory: Counter = Counter()  # (day, key) -> value, when there is no database

KEYS = ("form_pages", "ocr_pages", "form_calls", "ocr_calls", "cache_hits")


def _store():
    a = analytics.get()
    return a.store if a is not None else None


def today(now: Optional[float] = None) -> str:
    return analytics.day_of(time.time() if now is None else now)


def add(key: str, n: int = 1, now: Optional[float] = None) -> None:
    """Never raises: a counter must not break a conversion."""
    if n <= 0:
        return
    day = today(now)
    try:
        store = _store()
        if store is not None:
            store.execute(
                "INSERT INTO docai_usage (day, key, value) VALUES (?, ?, ?) "
                "ON CONFLICT (day, key) DO UPDATE SET value = docai_usage.value + excluded.value",
                (day, key, int(n)),
            )
            return
    except Exception:
        pass
    with _lock:
        _memory[(day, key)] += int(n)


def limit_hit(reason: str) -> None:
    add(f"limit_hit:{reason}")


def get(day: str, key: str) -> int:
    try:
        store = _store()
        if store is not None:
            rows = store.execute("SELECT value FROM docai_usage WHERE day = ? AND key = ?", (day, key))
            return int(rows[0][0]) if rows else 0
    except Exception:
        pass
    with _lock:
        return int(_memory.get((day, key), 0))


def day_rows(day: str) -> dict:
    values: dict[str, int] = {}
    try:
        store = _store()
        if store is not None:
            values = {k: int(v) for k, v in store.execute("SELECT key, value FROM docai_usage WHERE day = ?", (day,))}
    except Exception:
        values = {}
    if not values:
        with _lock:
            values = {k: int(v) for (d, k), v in _memory.items() if d == day}
    hits = {k.split(":", 1)[1]: v for k, v in values.items() if k.startswith("limit_hit:")}
    return {"day": day, **{k: values.get(k, 0) for k in KEYS}, "limit_hits": sum(hits.values()), "limit_hit_reasons": hits}


def last_days(n: int = 8, now: Optional[float] = None) -> list[dict]:
    """The last n Cairo days, newest first."""
    d0 = analytics.local_now(time.time() if now is None else now).date()
    return [day_rows((d0 - timedelta(days=i)).isoformat()) for i in range(n)]


def between(start, end) -> list[dict]:
    out, d = [], start
    while d <= end:
        out.append(day_rows(d.isoformat()))
        d += timedelta(days=1)
    return out


def _reset_memory_for_testing() -> None:
    with _lock:
        _memory.clear()
