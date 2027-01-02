"""Private visit counter: no cookies, no IP address stored, no consent needed.

GA4 stays as it is; this counts alongside it, because GA4 only sees the
visitors who accept cookies (about 1 in 5 on pdfmasry.com).

What is stored, per event (see SCHEMA): time, event type, page path, tool
name, the referrer's domain, utm source/medium/campaign, a country code,
mobile/desktop/tablet, and visitor_day_hash:

    visitor_day_hash = SHA-256(daily secret salt | IP | User-Agent)

The salt is random, made per day (Cairo time) and deleted once that day is
over, so the same person can't be linked across two days and the IP can't
be worked back from the hash. The IP itself only lives in memory while one
request is handled: it is never written to the database or to a log line.

Because the hash changes every day, "visitors" over several days is the sum
of each day's visitors: someone who comes on 3 days counts 3 times.

Raw events are kept 90 days. Each finished day is also rolled up into the
`daily` table (counts only), which is kept for good, so old periods still
have their numbers after the raw rows are gone.

Storage: Railway Postgres when DATABASE_URL is set; otherwise SQLite in the
cache folder, which does NOT survive a redeploy (tests and local runs).
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
from collections import Counter, defaultdict, deque
from datetime import date, datetime, timedelta
from typing import Any, Iterable, Optional
from zoneinfo import ZoneInfo

log = logging.getLogger("pdfmasry")

TZ = ZoneInfo(os.environ.get("ANALYTICS_TZ", "Africa/Cairo"))
RAW_RETENTION_DAYS = int(os.environ.get("ANALYTICS_RAW_RETENTION_DAYS", "90"))
EVENT_TYPES = ("pageview", "tool_upload", "tool_success", "tool_download", "tool_error")
ALLOWED_ORIGINS = {"https://pdfmasry.com", "https://www.pdfmasry.com"}
MAX_BODY_BYTES = 2048
# Per visitor_day_hash: at most this many events in RATE_WINDOW seconds.
RATE_MAX_EVENTS = int(os.environ.get("ANALYTICS_RATE_MAX_EVENTS", "120"))
RATE_WINDOW_SECONDS = 600
GEOIP_PATH = os.environ.get("GEOIP_COUNTRY_DB", os.path.join(os.path.dirname(os.path.abspath(__file__)), "geo", "dbip-country.mmdb"))

_BOT_RE = re.compile(
    r"bot|crawl|spider|slurp|scrap|preview|fetch|monitor|check|scan|archive|"
    r"facebookexternalhit|facebookcatalog|meta-externalagent|^whatsapp/|discord|mediapartners|google-|inspectiontool|"
    r"headless|phantomjs|puppeteer|playwright|selenium|webdriver|lighthouse|pagespeed|gtmetrix|"
    r"python|curl|wget|httpclient|http-client|okhttp|go-http|java/|axios|node-fetch|libwww|postman|insomnia",
    re.IGNORECASE,
)
_PATH_RE = re.compile(r"^/[A-Za-z0-9\-._~/%]{0,199}$")
_TOOL_RE = re.compile(r"^[a-z0-9][a-z0-9\-]{0,39}$")
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,64}$")
_DOMAIN_RE = re.compile(r"^(?=.{1,253}$)([a-z0-9-]{1,63}\.)+[a-z]{2,63}$")
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


# ───────────────────────────────────────────────────────────────────────
# Storage
# ───────────────────────────────────────────────────────────────────────

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS events (
        ts BIGINT NOT NULL,
        day TEXT NOT NULL,
        hour SMALLINT NOT NULL,
        type TEXT NOT NULL,
        path TEXT NOT NULL DEFAULT '',
        tool TEXT NOT NULL DEFAULT '',
        ref TEXT NOT NULL DEFAULT '',
        utm_source TEXT NOT NULL DEFAULT '',
        utm_medium TEXT NOT NULL DEFAULT '',
        utm_campaign TEXT NOT NULL DEFAULT '',
        country TEXT NOT NULL DEFAULT '',
        device TEXT NOT NULL DEFAULT '',
        vhash TEXT NOT NULL,
        error_type TEXT NOT NULL DEFAULT '',
        engine TEXT NOT NULL DEFAULT '',
        nf SMALLINT NOT NULL DEFAULT 0,
        os TEXT NOT NULL DEFAULT '',
        detail TEXT NOT NULL DEFAULT '',
        rb TEXT NOT NULL DEFAULT ''
    )""",
    "CREATE INDEX IF NOT EXISTS events_day ON events (day)",
    "CREATE INDEX IF NOT EXISTS events_ts ON events (ts)",
    "CREATE TABLE IF NOT EXISTS salts (day TEXT PRIMARY KEY, salt TEXT NOT NULL)",
    """CREATE TABLE IF NOT EXISTS daily (
        day TEXT NOT NULL,
        kind TEXT NOT NULL,
        key TEXT NOT NULL,
        value BIGINT NOT NULL,
        PRIMARY KEY (day, kind, key)
    )""",
    # Document AI pages, cache hits and limit hits per day (docai_usage.py): counts only.
    """CREATE TABLE IF NOT EXISTS docai_usage (
        day TEXT NOT NULL,
        key TEXT NOT NULL,
        value BIGINT NOT NULL,
        PRIMARY KEY (day, key)
    )""",
]

EVENT_COLUMNS = ("ts", "day", "hour", "type", "path", "tool", "ref", "utm_source", "utm_medium",
                 "utm_campaign", "country", "device", "vhash", "error_type", "engine", "nf", "os", "detail", "rb")


class Store:
    """One connection behind a lock: the API runs one uvicorn worker, and
    analytics writes are tiny. SQL is written with "?" placeholders and only
    uses what both Postgres and SQLite understand."""

    def __init__(self, url: Optional[str] = None, sqlite_path: Optional[str] = None):
        self._lock = threading.Lock()
        self.url = url
        self.postgres = bool(url) and url.split(":", 1)[0] in ("postgres", "postgresql")
        self.persistent = self.postgres
        self._sqlite_path = sqlite_path
        self._conn = None
        self._connect()
        with self._lock:
            for stmt in SCHEMA:
                self._run(stmt, ())
            self._migrate()

    def _migrate(self):
        """Columns added after the first release (nf: the page was the
        site's 404 page; os: android / ios / other, from the user agent;
        detail: server tools' phase | size | pages | browser | app, see detail_of;
        rb: how long since this browser's first visit, see RETURN_BUCKETS)."""
        for col, ddl in (("nf", "SMALLINT NOT NULL DEFAULT 0"), ("os", "TEXT NOT NULL DEFAULT ''"),
                         ("detail", "TEXT NOT NULL DEFAULT ''"), ("rb", "TEXT NOT NULL DEFAULT ''")):
            if self.postgres:
                self._run(f"ALTER TABLE events ADD COLUMN IF NOT EXISTS {col} {ddl}", ())
            elif col not in {row[1] for row in self._run("PRAGMA table_info(events)", ())}:
                self._run(f"ALTER TABLE events ADD COLUMN {col} {ddl}", ())

    def _connect(self):
        if self.postgres:
            import psycopg

            self._conn = psycopg.connect(self.url, autocommit=True, connect_timeout=5)
        else:
            path = self._sqlite_path or ":memory:"
            if path != ":memory:":
                os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
            self._conn.execute("PRAGMA journal_mode=WAL")

    def _run(self, sql: str, params: tuple):
        if self.postgres:
            with self._conn.cursor() as cur:
                cur.execute(sql.replace("?", "%s"), params)
                return cur.fetchall() if cur.description else []
        cur = self._conn.execute(sql, params)
        return cur.fetchall()

    def execute(self, sql: str, params: Iterable = ()) -> list[tuple]:
        params = tuple(params)
        with self._lock:
            try:
                return self._run(sql, params)
            except Exception:
                if not self.postgres:
                    raise
                # A dropped Postgres connection (restart, idle timeout): one retry.
                try:
                    self._conn.close()
                except Exception:
                    pass
                self._connect()
                return self._run(sql, params)

    def executemany(self, sql: str, rows: list[tuple]) -> None:
        if not rows:
            return
        with self._lock:
            if self.postgres:
                with self._conn.cursor() as cur:
                    cur.executemany(sql.replace("?", "%s"), rows)
            else:
                self._conn.executemany(sql, rows)

    def close(self):
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass


# ───────────────────────────────────────────────────────────────────────
# Helpers: day, salt, hash, country, device
# ───────────────────────────────────────────────────────────────────────

def local_now(now: Optional[float] = None) -> datetime:
    return datetime.fromtimestamp(time.time() if now is None else now, TZ)


def day_of(ts: float) -> str:
    return local_now(ts).strftime("%Y-%m-%d")


class Salts:
    """The day's salt: made the first time it is needed, kept in the
    database so a restart during the day keeps counting the same visitors,
    and deleted as soon as the day is over."""

    def __init__(self, store: Store):
        self.store = store
        self._cache: dict[str, str] = {}
        self._lock = threading.Lock()

    def get(self, day: str) -> str:
        with self._lock:
            salt = self._cache.get(day)
            if salt:
                return salt
            self.store.execute("DELETE FROM salts WHERE day < ?", (day,))
            rows = self.store.execute("SELECT salt FROM salts WHERE day = ?", (day,))
            if not rows:
                self.store.execute(
                    "INSERT INTO salts (day, salt) VALUES (?, ?) ON CONFLICT (day) DO NOTHING",
                    (day, secrets.token_hex(32)),
                )
                rows = self.store.execute("SELECT salt FROM salts WHERE day = ?", (day,))
            salt = rows[0][0]
            self._cache = {day: salt}  # older days' salts leave memory too
            return salt

    def drop_old(self, today: str) -> None:
        with self._lock:
            self.store.execute("DELETE FROM salts WHERE day < ?", (today,))
            self._cache = {d: s for d, s in self._cache.items() if d >= today}


def visitor_day_hash(salt: str, ip: str, user_agent: str) -> str:
    return hashlib.sha256(f"{salt}|{ip}|{user_agent}".encode("utf-8", "replace")).hexdigest()


class Geo:
    def __init__(self, path: str = GEOIP_PATH):
        self.reader = None
        try:
            import maxminddb

            if os.path.exists(path):
                self.reader = maxminddb.open_database(path)
        except Exception as exc:  # never with the address: only the error type
            log.warning("analytics: country database not loaded (%s)", type(exc).__name__)

    def country(self, ip: str) -> str:
        if self.reader is None:
            return ""
        try:
            addr = ipaddress.ip_address(ip)
            if not addr.is_global:
                return ""
            rec = self.reader.get(str(addr))
        except Exception:
            return ""  # the exception text would contain the address: dropped
        code = (rec or {}).get("country_code") or ""
        return code.upper() if re.fullmatch(r"[A-Za-z]{2}", code) else ""


_RANDOM_SEGMENT_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$|^[0-9a-f]{16,}$", re.IGNORECASE
)


def is_not_found(path: str, nf: Any = 0) -> bool:
    """The site said it served its 404 page, or the path is a random id
    (a UUID or a long hex string) that no page on the site has: scanners
    and broken links, recorded before the site sent the 404 flag."""
    if nf:
        return True
    return any(_RANDOM_SEGMENT_RE.match(seg) for seg in path.split("/") if seg)


def device_of(user_agent: str, touch_mac: bool = False) -> str:
    ua = user_agent.lower()
    if "ipad" in ua or "tablet" in ua or ("android" in ua and "mobile" not in ua):
        return "tablet"
    if "macintosh" in ua and touch_mac:  # iPadOS asks for the desktop site
        return "tablet"
    if "mobi" in ua or "iphone" in ua or "android" in ua:
        return "mobile"
    return "desktop"


def os_of(user_agent: str, touch_mac: bool = False) -> str:
    """android, ios or other: only the phone's system family, for the
    "open in Chrome" numbers (Android opens Chrome by itself, iPhone can't)."""
    ua = user_agent.lower()
    if "android" in ua:
        return "android"
    if "iphone" in ua or "ipad" in ua or "ipod" in ua or ("macintosh" in ua and touch_mac):
        return "ios"
    return "other"


# Server conversions (PDF to Word / Excel): where a failure happened and on what, so /stats can
# say why without logs. The site sends "phase|size|pages" (fixed values, buckets only: no name,
# no exact size); the browser and the app it runs inside come from the user agent here.
DETAIL_TOOLS = {"pdf-to-word", "pdf-to-excel", "word-to-pdf", "excel-to-pdf"}
DETAIL_PHASES = {"upload", "server", "-"}
DETAIL_SIZES = {"under_1mb", "1_to_5mb", "5_to_20mb", "over_20mb"}
DETAIL_PAGES = {"1-15", "16-30", "31-100", "101-300", "300+", "unknown"}
# Word / Excel to PDF: the kind of file instead of the page count (what it is, read from its
# first bytes on the device, not its name).
DETAIL_KINDS = {"docx", "doc", "rtf", "odt", "web", "xlsx", "xls", "pptx", "pdf", "image", "other"}


def browser_of(user_agent: str) -> tuple[str, str]:
    """(browser, app): app is facebook / messenger / instagram when the page runs in that
    app's own browser, else "none"."""
    ua = user_agent.lower()
    if "instagram" in ua:
        app = "instagram"
    elif "messenger" in ua or "fb_iab/messenger" in ua or "fban/messenger" in ua:
        app = "messenger"
    elif "fban" in ua or "fbav" in ua or "fb_iab" in ua or "fbios" in ua:
        app = "facebook"
    else:
        app = "none"
    if app != "none":
        return "in-app", app
    for key, name in (("samsungbrowser", "samsung"), ("edg", "edge"), ("opr/", "opera"), ("firefox", "firefox"),
                      ("fxios", "firefox"), ("crios", "chrome"), ("chrome", "chrome"), ("safari", "safari")):
        if key in ua:
            return name, app
    return "other", app


def detail_of(raw, user_agent: str) -> str:
    """"phase|size|pages|browser|app", or "" when the site's part isn't exactly the expected values."""
    if not isinstance(raw, str) or len(raw) > 40:
        return ""
    parts = raw.split("|")
    if len(parts) != 3 or parts[0] not in DETAIL_PHASES or parts[1] not in DETAIL_SIZES or parts[2] not in DETAIL_PAGES | DETAIL_KINDS:
        return ""
    browser, app = browser_of(user_agent)
    return "|".join(parts + [browser, app])


def is_bot(user_agent: str) -> bool:
    return not user_agent or bool(_BOT_RE.search(user_agent))


def _clean_token(v: Any) -> str:
    if not isinstance(v, str):
        return ""
    v = v.strip().lower()
    return v if _TOKEN_RE.fullmatch(v) else ""


def _clean_domain(v: Any) -> str:
    if not isinstance(v, str):
        return ""
    v = v.strip().lower().rstrip(".")
    if v.startswith("www."):
        v = v[4:]
    return v if _DOMAIN_RE.fullmatch(v) else ""


def _clean_path(v: Any) -> str:
    if not isinstance(v, str):
        return ""
    v = v.split("?", 1)[0].split("#", 1)[0]
    return v if _PATH_RE.fullmatch(v) else ""


# ───────────────────────────────────────────────────────────────────────
# Counting one hit
# ───────────────────────────────────────────────────────────────────────

class RateLimiter:
    def __init__(self, max_events: int = RATE_MAX_EVENTS, window: int = RATE_WINDOW_SECONDS):
        self.max_events, self.window = max_events, window
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str, now: float) -> bool:
        with self._lock:
            if len(self._hits) > 50_000:  # forget idle visitors
                self._hits = defaultdict(deque, {k: q for k, q in self._hits.items() if q and q[-1] > now - self.window})
            q = self._hits[key]
            while q and q[0] <= now - self.window:
                q.popleft()
            if len(q) >= self.max_events:
                return False
            q.append(now)
            return True


# The site's "open in Chrome / Safari" message inside Facebook / Messenger / Instagram
# (tool_error types sent by the site): shown, button tapped, opened by itself (Android),
# "continue here", and visits that then arrived in a real browser (from_inapp=1).
# in_app_browser: a download tried inside the app's browser (the older fallback).
IN_APP_STEPS = ("in_app_gate_shown", "in_app_open_click", "in_app_open_auto", "in_app_stay",
                "in_app_arrived", "in_app_browser")
IN_APP_SYSTEMS = ("android", "ios", "other", "unknown")


# The installed app (the site's pwa.ts), sent as tool_error of the "app" tool:
# the install card shown, tapped, and the app installed. Counted apart, by
# phone system, never among tool errors.
APP_STEPS = ("app_install_prompt_shown", "app_install_click", "app_installed")
# A click on one of the home page's tool icons (the site's home-quick.ts), sent as tool_error of
# the tool clicked: counted per tool, apart, never as a tool error.
HOME_QUICK = "home_quick_tool_click"
# ID card sheets by arrangement (the site's idcard-layout.ts), sent as tool_error of id-card-a4:
# counted apart, never as a tool error.
# Returning visitors. With the first pageview of its day the site sends how long ago this
# browser first came (it keeps only the day of the first and of the last visit, in
# localStorage; no id): "new", within 7 days, 8-30, over 30. "unknown" = the browser
# can't keep it (storage blocked): stored, shown apart, left out of the rate.
RETURN_BUCKETS = ("new", "d1_7", "d8_30", "d30p", "unknown")
RETURNING = ("d1_7", "d8_30", "d30p")
# Paid campaigns (utm_campaign), left out of «الزيارات المجانية». Comma-separated, case-insensitive.
def parse_campaigns(raw: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(c.strip().lower() for c in raw.split(",") if c.strip()))


PAID_CAMPAIGNS = parse_campaigns(os.environ.get("ANALYTICS_PAID_CAMPAIGNS", "idcard_eg,hijri_sa"))
# Rolled-up days carry ("meta", "rollup", ROLLUP_VERSION). Days rolled up by an older version
# (without the campaigns each visitor had, needed for free visits) are rolled up again while
# their raw events are still kept. The numbers already there come out the same.
ROLLUP_VERSION = 2


def returning_summary(counts: Counter) -> dict:
    """counts: "bucket|web" / "bucket|app" -> visitors. Rate = returning / (new + returning)."""
    def part(which):
        c = {b: sum(v for k, v in counts.items() if k.split("|")[0] == b and (which is None or k.endswith("|" + which)))
             for b in RETURN_BUCKETS}
        known = c["new"] + sum(c[b] for b in RETURNING)
        back = sum(c[b] for b in RETURNING)
        return {**c, "known": known, "returning": back, "rate": round(100 * back / known, 1) if known else None}
    return {**part(None), "app": part("app")}


def free_visitors(visitors: int, visit_campaigns: Counter, paid: Iterable[str] = None) -> int:
    """Visitors minus those who came that day with a paid campaign (any of their hits)."""
    paid = set(PAID_CAMPAIGNS if paid is None else paid)
    return visitors - sum(v for k, v in visit_campaigns.items() if paid & set(k.split(",")))


IDCARD_LAYOUTS = {"idcard_layout_stacked": "stacked", "idcard_layout_side_by_side": "side_by_side"}
# The ID card tool's steps, each sent once per visit (the site's idcard-funnel.ts), so /stats shows
# where people stop: photo chosen, corners done, preview shown, sheet downloaded/printed/shared.
# And the advice shown about a photo that will print badly (once per reason per visit).
# Sent as tool_error of id-card-a4; counted apart, never as a tool error.
IDCARD_STEPS = ("upload", "corners", "preview", "download")
IDCARD_WARNINGS = ("low_res", "dark", "blurry")
IDCARD_FUNNEL = {**{f"idcard_step_{s}": f"step:{s}" for s in IDCARD_STEPS},
                 **{f"idcard_warn_{w}": f"warn:{w}" for w in IDCARD_WARNINGS}}


def app_summary(counts: Counter, source_visitors: Counter, source_successes: Counter) -> dict:
    """Install steps by phone system, and visits that came from the app's
    icon or a shortcut (utm "pwa" / "pwa-shortcut", see _UTM_SOURCES)."""
    steps = {st: {sy: 0 for sy in IN_APP_SYSTEMS} for st in APP_STEPS}
    for key, n in counts.items():
        step, _, system = key.partition("|")
        if step in steps:
            steps[step][system if system in IN_APP_SYSTEMS else "unknown"] += n
    for st in steps.values():
        st["total"] = sum(st[sy] for sy in IN_APP_SYSTEMS)
    return {"steps": steps, "visitors": source_visitors.get("app", 0), "successes": source_successes.get("app", 0)}


DETAIL_FIELDS = ("tool", "outcome", "device", "os", "phase", "size", "pages", "browser", "app")


def errors_by_tool(counts: Counter) -> list[dict]:
    """Every error of every tool (not only the most frequent overall): tools with the most
    errors first, and inside each tool its errors from the most frequent."""
    per_tool: Counter = Counter()
    for key, n in counts.items():
        per_tool[key.split("|", 1)[0]] += n
    rows = []
    for key, n in counts.items():
        tool, _, err = key.partition("|")
        rows.append({"tool": tool, "error": err, "count": n, "tool_errors": per_tool[tool]})
    rows.sort(key=lambda r: (-r["tool_errors"], r["tool"], -r["count"], r["error"]))
    return rows[:400]


def server_detail_rows(counts: Counter) -> list[dict]:
    """PDF to Word / Excel results with their detail, failures first, most frequent first."""
    rows = []
    for key, n in counts.items():
        parts = key.split("|")
        if len(parts) != len(DETAIL_FIELDS):
            continue
        rows.append({**dict(zip(DETAIL_FIELDS, parts)), "count": n})
    rows.sort(key=lambda r: (r["outcome"] == "success", r["tool"], -r["count"], r["outcome"], r["pages"]))
    return rows[:200]


def in_app_conversion(counts: Counter) -> dict:
    """{"steps": {step: {android, ios, other, unknown, total}}, "success_rate": {system: %}}.
    Success = arrivals in a real browser ÷ times the message was shown."""
    steps = {st: {sy: 0 for sy in IN_APP_SYSTEMS} for st in IN_APP_STEPS}
    for key, v in counts.items():
        st, _, sy = key.partition("|")
        if st in steps:
            steps[st][sy if sy in steps[st] else "unknown"] += v
    for st in steps:
        steps[st]["total"] = sum(steps[st][sy] for sy in IN_APP_SYSTEMS)
    shown, arrived = steps["in_app_gate_shown"], steps["in_app_arrived"]
    rate = {sy: (round(min(100.0, 100 * arrived[sy] / shown[sy]), 1) if shown[sy] else None)
            for sy in ("android", "ios", "total")}
    return {"steps": steps, "success_rate": rate}


class Analytics:
    def __init__(self, store: Store, geo: Optional[Geo] = None):
        self.store = store
        self.salts = Salts(store)
        self.geo = geo if geo is not None else Geo()
        self.limiter = RateLimiter()

    # -- ingest -----------------------------------------------------------
    def accept(self, origin: str, user_agent: str) -> bool:
        """Cheap checks that need no body: the real site only, no bots."""
        return origin in ALLOWED_ORIGINS and not is_bot(user_agent)

    def record(self, body: bytes, ip: str, user_agent: str, now: Optional[float] = None) -> bool:
        """Stores one event. Returns False (and stores nothing) for anything
        malformed, over the rate limit, or without a usable address."""
        now = time.time() if now is None else now
        if not ip or len(body) > MAX_BODY_BYTES:
            return False
        try:
            data = json.loads(body.decode("utf-8"))
        except Exception:
            return False
        if not isinstance(data, dict):
            return False
        etype = data.get("t")
        if etype not in EVENT_TYPES:
            return False
        path = _clean_path(data.get("p"))
        tool = data.get("tool") if isinstance(data.get("tool"), str) and _TOOL_RE.fullmatch(data.get("tool")) else ""
        if etype == "pageview" and not path:
            return False
        if etype != "pageview" and not tool:
            return False
        day = day_of(now)
        vhash = visitor_day_hash(self.salts.get(day), ip, user_agent)
        if not self.limiter.allow(vhash, now):
            return False
        row = (
            int(now), day, local_now(now).hour, etype, path, tool,
            _clean_domain(data.get("r")),
            _clean_token(data.get("us")), _clean_token(data.get("um")), _clean_token(data.get("uc")),
            self.geo.country(ip), device_of(user_agent, data.get("tm") is True), vhash,
            _clean_token(data.get("et")) if etype == "tool_error" else "",
            _clean_token(data.get("en")) if etype == "tool_success" else "",
            1 if etype == "pageview" and data.get("nf") is True else 0,
            os_of(user_agent, data.get("tm") is True),
            detail_of(data.get("dt"), user_agent) if etype in ("tool_success", "tool_error") and tool in DETAIL_TOOLS else "",
            data.get("rb") if etype == "pageview" and data.get("rb") in RETURN_BUCKETS else "",
        )
        self.store.execute(
            f"INSERT INTO events ({', '.join(EVENT_COLUMNS)}) VALUES ({', '.join('?' * len(EVENT_COLUMNS))})", row
        )
        return True

    # -- daily roll-up ----------------------------------------------------
    def summarize_day(self, day: str, until: Optional[int] = None) -> list[tuple[str, str, int]]:
        """(kind, key, value) counts for one day, from its raw events (only those
        before the time `until`, if given: the day "up to the same hour").

        A pageview of the site's 404 page (flagged by the site, or a path
        that is plainly a random id such as a UUID) is counted apart, under
        "404", not among the pages. A visitor who saw nothing but 404 pages
        that day (a scanner, or someone with a broken link) is not counted
        as a visitor: they show up only in the 404 numbers."""
        rows = self.store.execute(
            "SELECT ts, hour, type, path, tool, ref, utm_source, utm_campaign, country, device, vhash, error_type, nf, os, detail, rb "
            "FROM events WHERE day = ?" + (" AND ts < ?" if until is not None else "") + " ORDER BY ts",
            (day,) if until is None else (day, int(until)),
        )
        if not rows:
            return []
        out: list[tuple[str, str, int]] = []
        real = {r[10] for r in rows if not (r[2] == "pageview" and is_not_found(r[3], r[12]))}
        lost = {r[10] for r in rows} - real
        pages, pages404, hour_pv = Counter(), Counter(), Counter()
        hour_v: dict[int, set] = defaultdict(set)
        first: dict[str, tuple] = {}
        success, tools, errors, inapp, app, home_quick = Counter(), Counter(), Counter(), Counter(), Counter(), Counter()
        idcard_layout, idcard_funnel, server_detail = Counter(), Counter(), Counter()
        bucket: dict[str, str] = {}
        campaigns_of: dict[str, set] = defaultdict(set)
        for ts, hour, etype, path, tool, ref, us, uc, country, device, vh, err, nf, os_, detail, rb in rows:
            if rb and vh not in bucket:
                bucket[vh] = f"{rb}|{'app' if us in ('pwa', 'pwa-shortcut') else 'web'}"
            if uc:
                campaigns_of[vh].add(uc.lower().replace(",", "_"))
            if vh not in first or (first[vh][0] == ts and etype == "pageview" and first[vh][1] != "pageview"):
                first[vh] = (ts, etype, ref, us, uc, country, device)
            if etype == "pageview":
                if is_not_found(path, nf):
                    pages404[path] += 1
                    continue
                pages[path] += 1
                hour_pv[int(hour)] += 1
                hour_v[int(hour)].add(vh)
                continue
            if etype == "tool_error" and err in IDCARD_LAYOUTS:
                idcard_layout[IDCARD_LAYOUTS[err]] += 1
                continue
            if etype == "tool_error" and err in IDCARD_FUNNEL:
                idcard_funnel[IDCARD_FUNNEL[err]] += 1
                continue
            if etype == "tool_error" and err == HOME_QUICK:
                home_quick[tool] += 1
                continue
            if etype == "tool_error" and err in APP_STEPS:
                app[f"{err}|{os_ or 'unknown'}"] += 1
                continue
            if etype == "tool_error" and err in IN_APP_STEPS:
                # The "open in Chrome" message, not a tool failure: counted apart, by phone system.
                inapp[f"{err}|{os_ or 'unknown'}"] += 1
                continue
            tools[f"{tool}|{etype}"] += 1
            if detail and etype in ("tool_success", "tool_error"):
                outcome = "success" if etype == "tool_success" else (err or "unknown")
                server_detail[f"{tool}|{outcome}|{device or 'desktop'}|{os_ or 'other'}|{detail}"] += 1
            if etype == "tool_success":
                success[vh] += 1
            elif etype == "tool_error":
                errors[f"{tool}|{err or 'unknown'}"] += 1
        out += [("total", "pageviews", sum(pages.values())), ("total", "visitors", len(real)),
                ("total", "pageviews_404", sum(pages404.values())), ("total", "visitors_404_only", len(lost))]
        out += [("path", k, n) for k, n in pages.items()]
        out += [("path404", k, n) for k, n in pages404.items()]
        for h in hour_pv:
            out += [("hour_pv", f"{h:02d}", hour_pv[h]), ("hour_v", f"{h:02d}", len(hour_v[h]))]
        src_v, src_s, camp_v, camp_s, ctry, dev = Counter(), Counter(), Counter(), Counter(), Counter(), Counter()
        returning, visit_campaigns = Counter(), Counter()
        for vh in real:
            if vh in bucket:
                returning[bucket[vh]] += 1
            if campaigns_of.get(vh):
                visit_campaigns[",".join(sorted(campaigns_of[vh]))] += 1
            _, _, ref, us, uc, country, device = first[vh]
            src = source_of(us, ref)
            src_v[src] += 1
            src_s[src] += success.get(vh, 0)
            if uc:
                camp_v[uc] += 1
                camp_s[uc] += success.get(vh, 0)
            ctry[country or "??"] += 1
            dev[device or "desktop"] += 1
        for kind, counter in (("source_v", src_v), ("source_s", src_s), ("campaign_v", camp_v),
                              ("campaign_s", camp_s), ("country", ctry), ("device", dev),
                              ("tool", tools), ("error", errors), ("inapp", inapp), ("app", app),
                              ("home_quick", home_quick), ("idcard_layout", idcard_layout),
                              ("idcard_funnel", idcard_funnel),
                              ("server_detail", server_detail), ("return", returning),
                              ("visit_campaigns", visit_campaigns)):
            out += [(kind, k, n) for k, n in counter.items() if n]
        out.append(("meta", "rollup", ROLLUP_VERSION))
        return out

    def maintain(self, now: Optional[float] = None) -> dict:
        """Hourly: drop old salts, roll finished days into `daily`, delete
        raw events older than RAW_RETENTION_DAYS."""
        now = time.time() if now is None else now
        today = day_of(now)
        self.salts.drop_old(today)
        recent = (local_now(now).date() - timedelta(days=2)).isoformat()
        raw_days = [d for (d,) in self.store.execute("SELECT DISTINCT day FROM events WHERE day < ?", (today,))]
        have = {d for (d,) in self.store.execute(
            "SELECT day FROM daily WHERE kind = 'meta' AND key = 'rollup' AND value >= ?", (ROLLUP_VERSION,))}
        rolled = 0
        for d in sorted(raw_days):
            # The last two days are redone (a late beacon from just before
            # midnight); older ones only if they were never rolled up.
            if d in have and d < recent:
                continue
            rows = self.summarize_day(d)
            self.store.execute("DELETE FROM daily WHERE day = ?", (d,))
            self.store.executemany("INSERT INTO daily (day, kind, key, value) VALUES (?, ?, ?, ?)",
                                   [(d, k, key, v) for k, key, v in rows])
            rolled += 1
        cutoff = (local_now(now).date() - timedelta(days=RAW_RETENTION_DAYS)).isoformat()
        stale = self.store.execute("SELECT COUNT(*) FROM events WHERE day < ?", (cutoff,))[0][0]
        if stale:
            self.store.execute("DELETE FROM events WHERE day < ?", (cutoff,))
        return {"rolled_up_days": rolled, "deleted_raw_events": stale}

    # -- reading ----------------------------------------------------------
    def _summarize(self, day: str, memo: Optional[dict], until: Optional[int] = None) -> list[tuple[str, str, int]]:
        """summarize_day, once per day within one /stats request (memo is that request's)."""
        if memo is None:
            return self.summarize_day(day, until)
        key = day if until is None else (day, until)
        if key not in memo:
            memo[key] = self.summarize_day(day, until)
        return memo[key]

    def _has_raw(self, day: str) -> bool:
        return bool(self.store.execute("SELECT 1 FROM events WHERE day = ? LIMIT 1", (day,)))

    def _day_rows(self, day: str, today: str, memo: Optional[dict] = None,
                  cut: Optional[tuple[str, int]] = None) -> list[tuple[str, str, int]]:
        if cut and cut[0] == day:
            return self._summarize(day, memo, cut[1])
        if day >= today:
            return self._summarize(day, memo)
        rows = self.store.execute("SELECT kind, key, value FROM daily WHERE day = ?", (day,))
        return [(k, key, int(v)) for k, key, v in rows] if rows else self._summarize(day, memo)

    def _period(self, start: date, end: date, today: str, memo: Optional[dict] = None,
                cut: Optional[tuple[str, int]] = None) -> dict:
        """Counts for start..end. cut = (day, until): that day only up to the time `until`."""
        totals: Counter = Counter()
        by_day = []
        kinds: dict[str, Counter] = defaultdict(Counter)
        d = start
        while d <= end:
            ds = d.isoformat()
            rows = self._day_rows(ds, today, memo, cut) if ds <= today else []
            day_tot = {key: v for k, key, v in rows if k == "total"}
            by_day.append({"day": ds, "visitors": day_tot.get("visitors", 0), "pageviews": day_tot.get("pageviews", 0)})
            for k, key, v in rows:
                if k == "total":
                    totals[key] += v
                else:
                    kinds[k][key] += v
            d += timedelta(days=1)
        tools = defaultdict(lambda: {"upload": 0, "success": 0, "download": 0, "error": 0})
        for key, v in kinds["tool"].items():
            tool, etype = key.split("|", 1)
            tools[tool][etype.replace("tool_", "")] += v
        tool_rows = []
        for tool, c in tools.items():
            tried = c["success"] + c["error"]
            tool_rows.append({"tool": tool, **c, "success_rate": round(100 * c["success"] / tried, 1) if tried else None})
        tool_rows.sort(key=lambda r: (-r["upload"] - r["success"], r["tool"]))
        totals["tool_success"] = sum(r["success"] for r in tool_rows)
        totals["tool_upload"] = sum(r["upload"] for r in tool_rows)
        totals["tool_error"] = sum(r["error"] for r in tool_rows)

        def top(kind, n=20):
            return [{"key": k, "value": v} for k, v in kinds[kind].most_common(n)]

        # Ties (many pages with 1 view) in a stable order, so a page doesn't
        # come and go between reloads.
        pages = sorted(kinds["path"].items(), key=lambda kv: (-kv[1], kv[0]))
        pages404 = sorted(kinds["path404"].items(), key=lambda kv: (-kv[1], kv[0]))

        sources = [{"source": k, "visitors": v, "tool_success": kinds["source_s"].get(k, 0)}
                   for k, v in kinds["source_v"].most_common()]
        campaigns = [{"campaign": k, "visitors": v, "tool_success": kinds["campaign_s"].get(k, 0)}
                     for k, v in kinds["campaign_v"].most_common()]
        hours = [{"hour": f"{h:02d}", "pageviews": kinds["hour_pv"].get(f"{h:02d}", 0),
                  "visitors": kinds["hour_v"].get(f"{h:02d}", 0)} for h in range(24)]
        return {
            "inapp": in_app_conversion(kinds["inapp"]),
            "app": app_summary(kinds["app"], kinds["source_v"], kinds["source_s"]),
            "home_quick": [{"key": k, "value": v} for k, v in sorted(kinds["home_quick"].items(), key=lambda kv: (-kv[1], kv[0]))],
            "idcard_layout": {k: kinds["idcard_layout"].get(k, 0) for k in ("stacked", "side_by_side")},
            "idcard_funnel": {"steps": {k: kinds["idcard_funnel"].get(f"step:{k}", 0) for k in IDCARD_STEPS},
                              "warnings": {k: kinds["idcard_funnel"].get(f"warn:{k}", 0) for k in IDCARD_WARNINGS}},
            "server_detail": server_detail_rows(kinds["server_detail"]),
            "returning": returning_summary(kinds["return"]),
            "free": self._free(start, end, today, memo, cut),
            "totals": {"visitors": totals["visitors"], "pageviews": totals["pageviews"],
                       "tool_upload": totals["tool_upload"], "tool_success": totals["tool_success"],
                       "tool_error": totals["tool_error"]},
            "not_found": {"pageviews": totals["pageviews_404"], "visitors_only_404": totals["visitors_404_only"],
                          "paths": [{"key": k, "value": v} for k, v in pages404[:50]]},
            "by_day": by_day,
            "by_hour": hours,
            "pages": [{"key": k, "value": v} for k, v in pages[:500]],
            "pages_count": len(pages),
            "sources": sources,
            "campaigns": campaigns,
            "countries": top("country", 50),
            "devices": top("device", 5),
            "tools": tool_rows,
            "errors": top("error", 20),
            "errors_by_tool": errors_by_tool(kinds["error"]),
        }

    def _free_days(self, start: date, end: date, today: str, memo: Optional[dict] = None,
                   cut: Optional[tuple[str, int]] = None) -> dict[str, tuple[int, Counter]]:
        """day -> (visitors, visit_campaigns) for days whose roll-up knows the campaigns."""
        out: dict[str, tuple[int, Counter]] = {}
        rows = self.store.execute(
            "SELECT day, kind, key, value FROM daily WHERE day >= ? AND day <= ? AND kind IN ('total', 'visit_campaigns', 'meta')",
            (start.isoformat(), end.isoformat()))
        by_day: dict[str, list] = defaultdict(list)
        for day, kind, key, value in rows:
            by_day[day].append((kind, key, int(value)))
        d = start
        while d <= end and d.isoformat() <= today:
            ds = d.isoformat()
            day_rows = by_day.get(ds) if ds < today else None
            if cut and cut[0] == ds:
                day_rows = self._summarize(ds, memo, cut[1])
            elif not day_rows or not any(k == "meta" and key == "rollup" and v >= ROLLUP_VERSION for k, key, v in day_rows):
                day_rows = self._summarize(ds, memo) if ds >= today or self.store.execute(
                    "SELECT 1 FROM events WHERE day = ? LIMIT 1", (ds,)) else []
            if day_rows:
                vc = Counter({key: v for k, key, v in day_rows if k == "visit_campaigns"})
                out[ds] = (next((v for k, key, v in day_rows if k == "total" and key == "visitors"), 0), vc)
            d += timedelta(days=1)
        return out

    def _free(self, start: date, end: date, today: str, memo: Optional[dict] = None,
              cut: Optional[tuple[str, int]] = None) -> dict:
        days = self._free_days(start, end, today, memo, cut)
        visitors = sum(v for v, _ in days.values())
        free = sum(free_visitors(v, vc) for v, vc in days.values())
        return {"free": free, "visitors": visitors, "days": len(days), "paid_campaigns": list(PAID_CAMPAIGNS)}

    def free_weeks(self, today_date: date, today: str, weeks: int = 8, memo: Optional[dict] = None) -> list[dict]:
        """Free visitors in the last `weeks` blocks of 7 days, the last one ending today, oldest first."""
        start = today_date - timedelta(days=7 * weeks - 1)
        days = self._free_days(start, today_date, today, memo)
        out = []
        for w in range(weeks):
            a = start + timedelta(days=7 * w)
            ds = [(a + timedelta(days=i)).isoformat() for i in range(7)]
            have = [days[x] for x in ds if x in days]
            out.append({"from": ds[0], "to": ds[-1], "free": sum(free_visitors(v, vc) for v, vc in have),
                        "visitors": sum(v for v, _ in have), "days": len(have)})
        return out

    def summary(self, start: date, end: date, now: Optional[float] = None, compare: str = "same_time") -> dict:
        """compare: for a period that ends today (not over yet), "same_time" compares it with the
        period just before cut at the same time of day (today 13:05 against yesterday 00:00-13:05;
        7 days against the 7 before, whose last day stops at 13:05); "full_day" with the whole
        days. Periods that are over always compare whole days."""
        now = time.time() if now is None else now
        today = day_of(now)
        memo: dict = {}
        cur = self._period(start, end, today, memo)
        length = (end - start).days + 1
        prev_end = start - timedelta(days=1)
        is_open = end.isoformat() >= today
        cut, cut_missing = None, False
        if is_open and compare != "full_day":
            ln = local_now(now)
            until = int(datetime(prev_end.year, prev_end.month, prev_end.day, ln.hour, ln.minute, ln.second,
                                 tzinfo=TZ).timestamp())
            # The day's hits are kept 90 days; past that only its whole-day totals remain.
            if self._has_raw(prev_end.isoformat()) or not self.store.execute(
                    "SELECT 1 FROM daily WHERE day = ? LIMIT 1", (prev_end.isoformat(),)):
                cut = (prev_end.isoformat(), until)
            else:
                cut_missing = True
        prev = self._period(prev_end - timedelta(days=length - 1), prev_end, today, memo, cut)
        since = int(now) - 30 * 60
        recent = [(vh, path) for vh, path, nf in self.store.execute(
            "SELECT vhash, path, nf FROM events WHERE ts >= ? AND type = 'pageview'", (since,)
        ) if not is_not_found(path, nf)]
        live = (len({vh for vh, _ in recent}), len(recent))
        first_ts = self.store.execute("SELECT MIN(ts) FROM events WHERE day = ?", (today,))[0][0]
        return {
            "from": start.isoformat(), "to": end.isoformat(), "timezone": str(TZ),
            "persistent_storage": self.store.persistent,
            "current": {"visitors": live[0], "pageviews": live[1],
                        "since": local_now(since).strftime("%H:%M"), "until": local_now(now).strftime("%H:%M")},
            "first_event_today": local_now(first_ts).strftime("%H:%M") if first_ts else None,
            **cur,
            "previous": {"from": (prev_end - timedelta(days=length - 1)).isoformat(), "to": prev_end.isoformat(),
                         "open": is_open, "compare": "same_time" if cut else "full_day",
                         "until": local_now(cut[1]).strftime("%H:%M") if cut else None,
                         "until_unavailable": cut_missing,
                         "totals": prev["totals"], "returning": prev["returning"], "free": prev["free"]},
            "free_weeks": self.free_weeks(local_now(now).date(), today, memo=memo),
        }


# ───────────────────────────────────────────────────────────────────────
# Where a visitor came from
# ───────────────────────────────────────────────────────────────────────

_UTM_SOURCES = {
    "facebook": "facebook", "fb": "facebook", "meta": "facebook", "facebook_ads": "facebook", "fbads": "facebook",
    "instagram": "instagram", "ig": "instagram",
    "google": "google", "googleads": "google", "adwords": "google", "google_ads": "google",
    "whatsapp": "whatsapp", "wa": "whatsapp", "tiktok": "tiktok", "youtube": "youtube",
    "twitter": "x", "x": "x", "telegram": "telegram", "bing": "bing",
    # Opened from the installed app's icon (start_url /?source=pwa) or a long-press shortcut.
    "pwa": "app", "pwa-shortcut": "app",
}
_REF_SOURCES = [
    (re.compile(r"(^|\.)(facebook\.com|fb\.com|fb\.me|messenger\.com)$"), "facebook"),
    (re.compile(r"(^|\.)instagram\.com$"), "instagram"),
    (re.compile(r"(^|\.)google\.[a-z.]{2,6}$|(^|\.)googleadservices\.com$|(^|\.)googlesyndication\.com$"), "google"),
    (re.compile(r"(^|\.)bing\.com$"), "bing"),
    (re.compile(r"(^|\.)(yahoo\.com|duckduckgo\.com|yandex\.[a-z]{2,3})$"), "other_search"),
    (re.compile(r"(^|\.)(whatsapp\.com|wa\.me)$"), "whatsapp"),
    (re.compile(r"(^|\.)(t\.co|twitter\.com|x\.com)$"), "x"),
    (re.compile(r"(^|\.)youtube\.com$"), "youtube"),
    (re.compile(r"(^|\.)tiktok\.com$"), "tiktok"),
    (re.compile(r"(^|\.)(t\.me|telegram\.org)$"), "telegram"),
    (re.compile(r"(^|\.)(chatgpt\.com|openai\.com|perplexity\.ai|gemini\.google\.com|claude\.ai)$"), "ai"),
]


def source_of(utm_source: str, ref: str) -> str:
    if utm_source:
        return _UTM_SOURCES.get(utm_source, f"utm:{utm_source}")
    if not ref or ref == "pdfmasry.com" or ref.endswith(".pdfmasry.com"):
        return "direct"
    for rx, name in _REF_SOURCES:
        if rx.search(ref):
            return name
    return ref


def parse_range(rng: Optional[str], start: Optional[str], end: Optional[str], now: Optional[float] = None) -> tuple[date, date]:
    today = local_now(now).date()
    if start and end and _DAY_RE.fullmatch(start) and _DAY_RE.fullmatch(end):
        a, b = date.fromisoformat(start), date.fromisoformat(end)
        if a > b:
            a, b = b, a
        b = min(b, today)
        a = max(a, b - timedelta(days=730))
        return a, b
    if rng == "yesterday":
        y = today - timedelta(days=1)
        return y, y
    if rng == "7d":
        return today - timedelta(days=6), today
    if rng == "30d":
        return today - timedelta(days=29), today
    return today, today


# ───────────────────────────────────────────────────────────────────────
# Process-wide instance
# ───────────────────────────────────────────────────────────────────────

_instance: Optional[Analytics] = None


def init() -> Optional[Analytics]:
    """Opens the store at startup. A failure (database down, bad URL) turns
    the counter off; it never stops the API from serving."""
    global _instance
    url = os.environ.get("ANALYTICS_DATABASE_URL") or os.environ.get("DATABASE_URL")
    sqlite_path = os.environ.get("ANALYTICS_SQLITE_PATH", os.path.join("cache", "analytics.sqlite3"))
    try:
        store = Store(url=url, sqlite_path=sqlite_path)
        _instance = Analytics(store)
        log.info("analytics: on (%s storage)", "postgres" if store.postgres else "temporary sqlite")
    except Exception as exc:
        _instance = None
        log.warning("analytics: off, storage unavailable (%s)", type(exc).__name__)
    return _instance


def get() -> Optional[Analytics]:
    return _instance


def set_instance(a: Optional[Analytics]) -> None:
    global _instance
    _instance = a
