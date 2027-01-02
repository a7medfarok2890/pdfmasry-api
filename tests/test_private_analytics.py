"""Private visit counter (analytics.py, stats_web.py): no cookies on the
site, no IP stored anywhere, bots and previews left out, raw rows deleted
after 90 days, and the stats page closed without a session.

Runs on SQLite; set PG_TEST_URL=postgresql://... to run the same tests on
Postgres too (what Railway uses)."""
from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import time
from collections import Counter
from datetime import date, datetime, timedelta

import pytest

httpx = pytest.importorskip("httpx")

import analytics
import main
import stats_web

CHROME = "Mozilla/5.0 (Linux; Android 14; SM-A546E) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36"
DESKTOP = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
IP = "41.33.187.204"
SITE = "https://pdfmasry.com"
NOON = datetime(2026, 12, 20, 12, 0, tzinfo=analytics.TZ).timestamp()  # a Cairo noon


class FakeGeo:
    def country(self, ip):
        return "EG" if ip.startswith("41.33.") else "SA" if ip.startswith("2.88.") else ""


BACKENDS = ["sqlite"] + (["postgres"] if os.environ.get("PG_TEST_URL") else [])


@pytest.fixture(params=BACKENDS)
def a(request, tmp_path):
    if request.param == "postgres":
        store = analytics.Store(url=os.environ["PG_TEST_URL"])
        for t in ("events", "salts", "daily"):
            store.execute(f"DELETE FROM {t}")
    else:
        store = analytics.Store(sqlite_path=str(tmp_path / "a.sqlite3"))
    inst = analytics.Analytics(store, geo=FakeGeo())
    analytics.set_instance(inst)
    stats_web.throttle.reset()
    main.limiter.reset()
    yield inst
    analytics.set_instance(None)
    store.close()


def hit(a, t="pageview", now=NOON, ip=IP, ua=CHROME, **fields):
    body = {"t": t, "p": fields.pop("p", "/" if t == "pageview" else ""), **fields}
    return a.record(json.dumps(body).encode(), ip, ua, now=now)


def all_values(a):
    out = []
    for t in ("events", "salts", "daily"):
        for row in a.store.execute(f"SELECT * FROM {t}"):
            out.extend(str(v) for v in row)
    return out


def _http(fn):
    async def go():
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(transport=transport, base_url="https://api.test") as client:
            return await fn(client)

    return asyncio.run(go())


def post_hit(body: dict, origin=SITE, ua=CHROME, ip=IP):
    headers = {"user-agent": ua, "x-real-ip": ip, "content-type": "text/plain;charset=UTF-8"}
    if origin is not None:
        headers["origin"] = origin
    return _http(lambda c: c.post("/api/hit", content=json.dumps(body), headers=headers))


# ── the visitor hash ──────────────────────────────────────────────────

def test_hash_is_the_same_all_day_and_changes_the_next_day(a):
    hit(a, now=NOON)
    hit(a, now=NOON + 3 * 3600)
    hit(a, now=NOON + 24 * 3600)
    hashes = [h for (h,) in a.store.execute("SELECT vhash FROM events ORDER BY ts")]
    assert hashes[0] == hashes[1]
    assert hashes[2] != hashes[0]
    assert all(len(h) == 64 for h in hashes)


def test_yesterdays_salt_is_deleted(a):
    hit(a, now=NOON)
    hit(a, now=NOON + 24 * 3600)
    days = [d for (d,) in a.store.execute("SELECT day FROM salts")]
    assert days == ["2026-12-21"]
    a.maintain(now=NOON + 48 * 3600)
    assert [d for (d,) in a.store.execute("SELECT day FROM salts")] == []
    assert list(a.salts._cache) == []


def test_ip_is_not_in_any_table(a):
    for i in range(5):
        hit(a, now=NOON + i, p=f"/tools/merge/", r="facebook.com", us="facebook", uc="idcard_eg")
        hit(a, "tool_success", now=NOON + 10 + i, tool="merge")
    a.maintain(now=NOON + 48 * 3600)
    values = " ".join(all_values(a))
    assert IP not in values
    assert "41.33" not in values
    assert CHROME not in values  # the User-Agent isn't kept either, only mobile/desktop/tablet


def test_ip_is_not_in_any_log_line(a):
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    root = logging.getLogger()
    old_level = root.level
    root.setLevel(logging.DEBUG)
    root.addHandler(handler)
    main.log.addHandler(handler)
    try:
        post_hit({"t": "pageview", "p": "/"})
        post_hit({"t": "nonsense", "p": "/"})
        post_hit({"t": "pageview", "p": "/"}, ua="Googlebot/2.1")
        # storage failing mid-request: the warning names the error type only
        analytics.set_instance(None)
        post_hit({"t": "pageview", "p": "/"})
    finally:
        root.removeHandler(handler)
        root.setLevel(old_level)
        main.log.removeHandler(handler)
    assert IP not in stream.getvalue()


def test_access_log_line_for_the_beacon_is_dropped():
    access = logging.getLogger("uvicorn.access")
    rec = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1,
                            '%s - "%s %s HTTP/%s" %d', (IP + ":5555", "POST", "/api/hit", "1.1", 204), None)
    assert not all(f.filter(rec) for f in access.filters)
    other = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1,
                              '%s - "%s %s HTTP/%s" %d', ("10.0.0.1:5555", "GET", "/health", "1.1", 200), None)
    assert all(f.filter(other) for f in access.filters)


# ── what gets counted ─────────────────────────────────────────────────

def test_beacon_from_the_site_is_counted(a):
    r = post_hit({"t": "pageview", "p": "/tools/id-card-a4/?utm_source=facebook", "r": "l.facebook.com",
                  "us": "facebook", "um": "paid", "uc": "idcard_eg"})
    assert r.status_code == 204
    rows = a.store.execute("SELECT type, path, ref, utm_source, utm_medium, utm_campaign, country, device FROM events")
    assert rows == [("pageview", "/tools/id-card-a4/", "l.facebook.com", "facebook", "paid", "idcard_eg", "EG", "mobile")]


@pytest.mark.parametrize("ua", [
    "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) HeadlessChrome/131.0 Safari/537.36",
    "facebookexternalhit/1.1 (+http://www.facebook.com/externalhit_uatext.php)",
    "Mozilla/5.0 (compatible; bingbot/2.0; +http://www.bing.com/bingbot.htm)",
    "Mediapartners-Google",
    "WhatsApp/2.23.20.0 A",
    "python-requests/2.32",
    "curl/8.5.0",
    "",
])
def test_bots_are_left_out(a, ua):
    assert post_hit({"t": "pageview", "p": "/"}, ua=ua).status_code == 204
    assert a.store.execute("SELECT COUNT(*) FROM events")[0][0] == 0


@pytest.mark.parametrize("origin", [
    "https://deploy-preview-37--pdfmasry-staging.netlify.app",
    "https://pdfmasry-staging.netlify.app",
    "http://localhost:4321",
    "http://pdfmasry.com",
    "https://pdfmasry.com.evil.example",
    None,
])
def test_previews_localhost_and_other_origins_are_left_out(a, origin):
    assert post_hit({"t": "pageview", "p": "/"}, origin=origin).status_code == 204
    assert a.store.execute("SELECT COUNT(*) FROM events")[0][0] == 0


def test_www_is_the_same_site(a):
    post_hit({"t": "pageview", "p": "/"}, origin="https://www.pdfmasry.com")
    assert a.store.execute("SELECT COUNT(*) FROM events")[0][0] == 1


@pytest.mark.parametrize("body", [
    {"t": "page_view", "p": "/"},                 # not one of the 5 event names
    {"t": "pageview"},                            # no path
    {"t": "tool_success"},                        # no tool
    {"t": "tool_success", "tool": "Merge PDF"},   # not a tool id
    {"t": "pageview", "p": "https://evil.example/"},
    {"t": "pageview", "p": "/" + "a" * 300},
    ["pageview"],
])
def test_malformed_hits_are_ignored(a, body):
    assert post_hit(body).status_code == 204
    assert a.store.execute("SELECT COUNT(*) FROM events")[0][0] == 0


def test_only_known_fields_are_kept_and_cleaned(a):
    post_hit({"t": "tool_error", "tool": "unlock", "et": "wrong_password", "file_name": "عقد سري.pdf",
              "p": "/tools/unlock/", "us": "Face Book!", "r": "javascript:alert(1)"})
    rows = a.store.execute("SELECT type, tool, error_type, utm_source, ref FROM events")
    assert rows == [("tool_error", "unlock", "wrong_password", "", "")]
    assert "عقد" not in " ".join(all_values(a))


def test_one_visitor_cannot_flood_the_table(a):
    stored = sum(hit(a, now=NOON + i * 0.1) for i in range(analytics.RATE_MAX_EVENTS + 30))
    assert stored == analytics.RATE_MAX_EVENTS
    assert hit(a, ip="2.88.14.9")  # someone else still gets in
    assert hit(a, now=NOON + analytics.RATE_WINDOW_SECONDS + 60)  # and so does the same visitor later


def test_beacon_answers_204_even_when_storage_is_down():
    analytics.set_instance(None)
    assert post_hit({"t": "pageview", "p": "/"}).status_code == 204


def test_device_and_source():
    assert analytics.device_of(CHROME) == "mobile"
    assert analytics.device_of(DESKTOP) == "desktop"
    assert analytics.device_of("Mozilla/5.0 (iPad; CPU OS 17_0 like Mac OS X)") == "tablet"
    assert analytics.device_of("Mozilla/5.0 (Linux; Android 13; SM-X200) Chrome/120 Safari/537.36") == "tablet"
    assert analytics.device_of("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Safari/605", touch_mac=True) == "tablet"
    assert analytics.source_of("", "") == "direct"
    assert analytics.source_of("", "pdfmasry.com") == "direct"
    assert analytics.source_of("", "lm.facebook.com") == "facebook"
    assert analytics.source_of("", "google.com.eg") == "google"
    assert analytics.source_of("", "chatgpt.com") == "ai"
    assert analytics.source_of("facebook", "") == "facebook"
    assert analytics.source_of("newsletter", "") == "utm:newsletter"
    assert analytics.source_of("", "example.org") == "example.org"


# ── retention ─────────────────────────────────────────────────────────

def test_raw_events_go_after_90_days_but_their_daily_counts_stay(a):
    now = NOON
    old = now - 91 * 86400
    kept = now - 89 * 86400
    for i in range(3):
        hit(a, now=old + i, ip=f"41.33.0.{i + 1}")
    hit(a, "tool_success", now=old + 5, ip="41.33.0.1", tool="merge")
    hit(a, now=kept)
    result = a.maintain(now=now)
    assert result["deleted_raw_events"] == 4
    days = {d for (d,) in a.store.execute("SELECT DISTINCT day FROM events")}
    assert days == {analytics.day_of(kept)}
    old_day = date.fromisoformat(analytics.day_of(old))
    s = a.summary(old_day, old_day, now=now)
    assert s["totals"]["visitors"] == 3
    assert s["totals"]["pageviews"] == 3
    assert s["tools"][0]["tool"] == "merge" and s["tools"][0]["success"] == 1


def test_finished_days_are_rolled_up_once_and_recent_ones_redone(a):
    hit(a, now=NOON)
    a.maintain(now=NOON + 86400)
    assert a.store.execute("SELECT value FROM daily WHERE kind='total' AND key='pageviews'")[0][0] == 1
    hit(a, now=NOON + 600)  # a late beacon for that day
    a.maintain(now=NOON + 86400 + 3600)
    assert a.store.execute("SELECT value FROM daily WHERE kind='total' AND key='pageviews'")[0][0] == 2


# ── the numbers ───────────────────────────────────────────────────────

def test_summary_sources_campaigns_tools_and_comparison(a):
    day = date(2026, 12, 20)
    t = NOON
    # 2 visitors from a Facebook campaign, one converts twice
    hit(a, now=t, ip="41.33.1.1", p="/tools/id-card-a4/", r="l.facebook.com", us="facebook", uc="idcard_eg")
    hit(a, "tool_upload", now=t + 5, ip="41.33.1.1", tool="id-card-a4")
    hit(a, "tool_success", now=t + 9, ip="41.33.1.1", tool="id-card-a4")
    hit(a, "tool_success", now=t + 20, ip="41.33.1.1", tool="id-card-a4")
    hit(a, "tool_download", now=t + 25, ip="41.33.1.1", tool="id-card-a4")
    hit(a, now=t + 30, ip="41.33.1.2", p="/tools/id-card-a4/", r="m.facebook.com", us="facebook", uc="idcard_eg")
    hit(a, "tool_error", now=t + 35, ip="41.33.1.2", tool="id-card-a4", et="invalid_input")
    # 1 from Google search, 1 direct on desktop from Saudi Arabia
    hit(a, now=t + 40, ip="41.33.1.3", p="/tools/hijri-converter/", r="google.com")
    hit(a, now=t + 50, ip="2.88.14.9", ua=DESKTOP, p="/")
    hit(a, now=t + 55, ip="2.88.14.9", ua=DESKTOP, p="/tools/")
    # the day before: 1 visitor
    hit(a, now=t - 86400, ip="41.33.1.9", p="/")
    s = a.summary(day, day, now=t + 120)
    assert s["totals"] == {"visitors": 4, "pageviews": 5, "tool_upload": 1, "tool_success": 2, "tool_error": 1}
    assert {x["source"]: (x["visitors"], x["tool_success"]) for x in s["sources"]} == {
        "facebook": (2, 2), "google": (1, 0), "direct": (1, 0)}
    assert s["campaigns"] == [{"campaign": "idcard_eg", "visitors": 2, "tool_success": 2}]
    tool = s["tools"][0]
    assert (tool["tool"], tool["upload"], tool["success"], tool["download"], tool["error"]) == ("id-card-a4", 1, 2, 1, 1)
    assert tool["success_rate"] == pytest.approx(66.7)
    assert {x["key"]: x["value"] for x in s["countries"]} == {"EG": 3, "SA": 1}
    assert {x["key"]: x["value"] for x in s["devices"]} == {"mobile": 3, "desktop": 1}
    assert s["pages"][0] == {"key": "/tools/id-card-a4/", "value": 2}
    assert s["by_hour"][12]["pageviews"] == 5
    assert {k: s["current"][k] for k in ("visitors", "pageviews")} == {"visitors": 4, "pageviews": 5}
    assert s["first_event_today"] == "12:00"
    assert s["previous"]["totals"]["visitors"] == 1
    assert s["errors"] == [{"key": "id-card-a4|invalid_input", "value": 1}]


def test_ranges():
    now = NOON
    assert analytics.parse_range("today", None, None, now) == (date(2026, 12, 20), date(2026, 12, 20))
    assert analytics.parse_range("yesterday", None, None, now) == (date(2026, 12, 19), date(2026, 12, 19))
    assert analytics.parse_range("7d", None, None, now) == (date(2026, 12, 14), date(2026, 12, 20))
    assert analytics.parse_range("30d", None, None, now) == (date(2026, 11, 21), date(2026, 12, 20))
    assert analytics.parse_range(None, "2026-12-01", "2026-12-05", now) == (date(2026, 12, 1), date(2026, 12, 5))
    assert analytics.parse_range(None, "2026-12-05", "2027-01-30", now) == (date(2026, 12, 5), date(2026, 12, 20))


# ── the stats page ────────────────────────────────────────────────────

@pytest.fixture
def password(monkeypatch):
    monkeypatch.setenv("STATS_PASSWORD", "test-only-password-x9")
    return "test-only-password-x9"


def test_stats_without_a_session_shows_only_the_sign_in_form(a, password):
    hit(a)
    r = _http(lambda c: c.get("/stats"))
    assert r.status_code == 200
    assert 'name="password"' in r.text and "k-visitors" not in r.text
    assert r.headers["x-robots-tag"] == "noindex, nofollow"
    assert "default-src 'none'" in r.headers["content-security-policy"]
    api = _http(lambda c: c.get("/stats/api/summary?range=today"))
    assert api.status_code == 401
    assert "visitors" not in api.text


def test_wrong_password_is_refused_and_throttled(a, password):
    for _ in range(stats_web.LOGIN_MAX_FAILURES):
        r = _http(lambda c: c.post("/stats/login", data={"password": "guess"}, headers={"x-real-ip": IP}))
        assert r.status_code == 401
        assert "set-cookie" not in r.headers
    r = _http(lambda c: c.post("/stats/login", data={"password": password}, headers={"x-real-ip": IP}))
    assert r.status_code == 429  # even the right password waits out the window
    r = _http(lambda c: c.post("/stats/login", data={"password": password}, headers={"x-real-ip": "2.88.14.9"}))
    assert r.status_code == 303


def test_right_password_gives_a_strict_30_day_session(a, password):
    hit(a)

    async def flow(c):
        r = await c.post("/stats/login", data={"password": password}, headers={"x-real-ip": IP})
        cookie = r.headers["set-cookie"]
        page = await c.get("/stats")
        api = await c.get("/stats/api/summary?from=2026-12-01&to=2026-12-31")
        return r, cookie, page, api

    r, cookie, page, api = _http(flow)
    assert r.status_code == 303 and r.headers["location"] == "/stats"
    low = cookie.lower()
    for part in ("httponly", "secure", "samesite=strict", "max-age=2592000", "path=/stats"):
        assert part in low
    assert "k-visitors" in page.text
    assert api.status_code == 200
    assert api.json()["from"] == "2026-12-01"


def test_forged_expired_or_old_password_sessions_are_refused(password, monkeypatch):
    good = stats_web.make_session()
    assert stats_web.session_ok(good)
    exp, sig = good.split(".")
    assert not stats_web.session_ok(f"{int(exp) + 999}.{sig}")
    assert not stats_web.session_ok(stats_web.make_session(now=time.time() - stats_web.SESSION_SECONDS - 5))
    assert not stats_web.session_ok("garbage")
    monkeypatch.setenv("STATS_PASSWORD", "a-new-password")
    assert not stats_web.session_ok(good)  # changing the password signs everyone out


def test_no_password_set_means_no_way_in(monkeypatch):
    monkeypatch.delenv("STATS_PASSWORD", raising=False)
    stats_web.throttle.reset()
    r = _http(lambda c: c.post("/stats/login", data={"password": ""}))
    assert r.status_code == 503
    assert not stats_web.session_ok(stats_web.make_session())


def test_health_says_where_the_counter_keeps_its_data(a):
    r = _http(lambda c: c.get("/health"))
    assert r.json() == {"status": "ok", "analytics": "postgres" if a.store.postgres else "temporary"}
    analytics.set_instance(None)
    assert _http(lambda c: c.get("/health")).json() == {"status": "ok", "analytics": "off"}


# ── live visitors, every page listed, 404s apart ──────────────────────

def test_live_counts_only_the_last_30_minutes(a):
    now = NOON + 3 * 3600
    for i, ago in enumerate([3 * 3600, 2 * 3600, 3600, 31 * 60, 29 * 60, 60]):
        hit(a, now=now - ago, ip=f"41.33.2.{i + 1}")
    day = date.fromisoformat(analytics.day_of(now))
    s = a.summary(day, day, now=now)
    assert s["totals"]["visitors"] == 6
    assert s["current"]["visitors"] == 2
    assert (s["current"]["since"], s["current"]["until"]) == ("14:30", "15:00")
    assert s["first_event_today"] == "12:00"


def test_a_page_seen_once_is_listed_even_with_many_pages(a):
    for i in range(40):
        for _ in range(3):
            hit(a, now=NOON + i, ip=f"41.33.3.{i + 1}", p=f"/blog/post-{i}/")
    hit(a, now=NOON + 100, ip="41.33.4.1", p="/ci-check/")
    s = a.summary(date(2026, 12, 20), date(2026, 12, 20), now=NOON + 200)
    assert {"key": "/ci-check/", "value": 1} in s["pages"]
    assert s["pages_count"] == 41
    assert s["pages"][-1]["key"] == "/ci-check/"  # least seen last, ties in a stable order


def test_404_pages_are_counted_apart_and_404_only_visitors_are_not_visitors(a):
    uuid = "/e9a298cf-d785-4180-a9c5-84037f180da6"
    hit(a, now=NOON, ip="41.33.5.1", p=uuid)                              # scanner: random id, no flag
    hit(a, now=NOON + 1, ip="41.33.5.2", p="/tools/old-name/", nf=True)   # broken link, flagged by the site
    hit(a, now=NOON + 2, ip="41.33.5.2", p="/tools/merge/")               # ...then found a real page
    hit(a, now=NOON + 3, ip="41.33.5.3", p="/")
    s = a.summary(date(2026, 12, 20), date(2026, 12, 20), now=NOON + 60)
    assert s["totals"] == {"visitors": 2, "pageviews": 2, "tool_upload": 0, "tool_success": 0, "tool_error": 0}
    assert [p["key"] for p in s["pages"]] == ["/", "/tools/merge/"]
    assert s["not_found"]["pageviews"] == 2
    assert s["not_found"]["visitors_only_404"] == 1
    assert {p["key"] for p in s["not_found"]["paths"]} == {uuid, "/tools/old-name/"}
    assert s["current"]["visitors"] == 2
    assert sum(x["visitors"] for x in s["sources"]) == 2
    # the same split survives the daily roll-up
    a.maintain(now=NOON + 86400)
    s2 = a.summary(date(2026, 12, 20), date(2026, 12, 20), now=NOON + 86400)
    assert s2["totals"] == s["totals"] and s2["not_found"]["pageviews"] == 2


def test_nf_flag_counts_only_on_pageviews(a):
    hit(a, "tool_success", now=NOON, tool="merge", nf=True)
    assert a.store.execute("SELECT nf FROM events")[0][0] == 0


def test_is_not_found():
    assert analytics.is_not_found("/e9a298cf-d785-4180-a9c5-84037f180da6")
    assert analytics.is_not_found("/x/0123456789abcdef0123/")
    assert analytics.is_not_found("/tools/merge/", 1)
    assert not analytics.is_not_found("/tools/merge/")
    assert not analytics.is_not_found("/blog/pdf-to-excel-tables/")
    assert not analytics.is_not_found("/tools/hijri-converter/")


def test_old_table_without_nf_gets_the_column(tmp_path):
    import sqlite3
    path = str(tmp_path / "old.sqlite3")
    con = sqlite3.connect(path)
    con.execute(analytics.SCHEMA[0].replace(",\n        nf SMALLINT NOT NULL DEFAULT 0", ""))
    con.execute("INSERT INTO events (ts, day, hour, type, path, vhash) VALUES (1, '2026-12-20', 12, 'pageview', '/', 'h')")
    con.commit(); con.close()
    store = analytics.Store(sqlite_path=path)
    assert store.execute("SELECT nf FROM events") == [(0,)]
    store.close()


# ── "Open in Chrome" conversion (site: in_app_* tool_error types) ──────────
FB_ANDROID = "Mozilla/5.0 (Linux; Android 13; SM-A515F Build/TP1A.220624.014; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/120.0.6099.230 Mobile Safari/537.36 [FB_IAB/FB4A;FBAV/447.0.0.40.110;]"
FB_IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_2 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 [FBAN/FBIOS;FBDV/iPhone14,5;FBSV/17.2]"
SAFARI_IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_2 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.2 Mobile/15E148 Safari/604.1"


def test_os_of():
    assert analytics.os_of(FB_ANDROID) == "android"
    assert analytics.os_of(CHROME) == "android"
    assert analytics.os_of(FB_IPHONE) == "ios"
    assert analytics.os_of(SAFARI_IPHONE) == "ios"
    assert analytics.os_of("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Safari/605", touch_mac=True) == "ios"
    assert analytics.os_of(DESKTOP) == "other"


def test_in_app_conversion_by_system_and_kept_out_of_tool_errors(a):
    t = "id-card-a4"
    for i in range(10):  # 10 Android visitors see the message, 6 tap, 3 stay, 7 arrive in Chrome
        ip = f"41.33.1.{i}"
        hit(a, "tool_error", ua=FB_ANDROID, ip=ip, tool=t, et="in_app_gate_shown")
        if i < 6:
            hit(a, "tool_error", ua=FB_ANDROID, ip=ip, tool=t, et="in_app_open_click")
        if i < 8:
            hit(a, "tool_error", ua=FB_ANDROID, ip=ip, tool=t, et="in_app_open_auto")
        if i >= 7:
            hit(a, "tool_error", ua=FB_ANDROID, ip=ip, tool=t, et="in_app_stay")
        if i < 7:
            hit(a, "tool_error", ua=CHROME, ip=ip, tool=t, et="in_app_arrived")
    for i in range(4):  # 4 iPhone visitors, 1 arrives in Safari
        ip = f"41.33.2.{i}"
        hit(a, "tool_error", ua=FB_IPHONE, ip=ip, tool=t, et="in_app_gate_shown")
        hit(a, "tool_error", ua=FB_IPHONE, ip=ip, tool=t, et="in_app_open_click")
    hit(a, "tool_error", ua=SAFARI_IPHONE, ip="41.33.2.0", tool=t, et="in_app_arrived")
    hit(a, "tool_error", ua=CHROME, tool=t, et="corrupted_pdf")  # a real tool error
    hit(a, "tool_success", ua=CHROME, tool=t)

    day = date(2026, 12, 20)
    s = a.summary(day, day, now=NOON + 60)
    st = s["inapp"]["steps"]
    assert st["in_app_gate_shown"] == {"android": 10, "ios": 4, "other": 0, "unknown": 0, "total": 14}
    assert st["in_app_open_click"]["android"] == 6 and st["in_app_open_click"]["ios"] == 4
    assert st["in_app_open_auto"]["android"] == 8 and st["in_app_open_auto"]["ios"] == 0
    assert st["in_app_stay"]["total"] == 3
    assert st["in_app_arrived"] == {"android": 7, "ios": 1, "other": 0, "unknown": 0, "total": 8}
    assert s["inapp"]["success_rate"] == {"android": 70.0, "ios": 25.0, "total": round(100 * 8 / 14, 1)}
    # The tool table and the error list only see the real error.
    row = next(r for r in s["tools"] if r["tool"] == t)
    assert row["error"] == 1 and row["success"] == 1 and row["success_rate"] == 50.0
    assert s["errors"] == [{"key": f"{t}|corrupted_pdf", "value": 1}]
    assert s["totals"]["tool_error"] == 1


def test_in_app_conversion_survives_the_daily_rollup(a):
    hit(a, "tool_error", ua=FB_ANDROID, tool="merge", et="in_app_gate_shown")
    hit(a, "tool_error", ua=CHROME, tool="merge", et="in_app_arrived")
    a.maintain(now=NOON + 2 * 86400)  # the day is rolled into `daily`
    day = date(2026, 12, 20)
    s = a.summary(day, day, now=NOON + 2 * 86400)
    assert s["inapp"]["steps"]["in_app_gate_shown"]["android"] == 1
    assert s["inapp"]["success_rate"]["android"] == 100.0


def test_events_from_before_the_os_column_count_as_unknown(a):
    hit(a, "tool_error", ua=FB_ANDROID, tool="merge", et="in_app_gate_shown")
    a.store.execute("UPDATE events SET os = ''")
    day = date(2026, 12, 20)
    st = a.summary(day, day, now=NOON + 60)["inapp"]["steps"]["in_app_gate_shown"]
    assert st["unknown"] == 1 and st["total"] == 1 and st["android"] == 0


def test_old_table_without_os_gets_the_column(tmp_path):
    import sqlite3
    path = str(tmp_path / "old.sqlite3")
    con = sqlite3.connect(path)
    con.execute(analytics.SCHEMA[0].replace(",\n        os TEXT NOT NULL DEFAULT ''", ""))
    con.execute("INSERT INTO events (ts, day, hour, type, path, vhash) VALUES (1, '2026-12-20', 12, 'pageview', '/', 'h')")
    con.commit(); con.close()
    store = analytics.Store(sqlite_path=path)
    assert store.execute("SELECT os FROM events") == [("",)]
    store.close()


def test_stats_page_has_the_conversion_section(a):
    src = open(stats_web.__file__, encoding="utf-8").read()
    assert "التحويل لـ Chrome" in src and "t-inapp" in src and "نسبة النجاح" in src


# ── The installed app (site: pwa.ts) ───────────────────────────────────
def test_app_installs_and_visits_from_the_app(a):
    for i in range(5):  # 5 Android visitors see the card, 3 tap, 2 install
        ip = f"41.40.1.{i}"
        hit(a, "tool_error", ua=CHROME, ip=ip, tool="app", et="app_install_prompt_shown")
        if i < 3:
            hit(a, "tool_error", ua=CHROME, ip=ip, tool="app", et="app_install_click")
        if i < 2:
            hit(a, "tool_error", ua=CHROME, ip=ip, tool="app", et="app_installed")
    hit(a, "tool_error", ua=SAFARI_IPHONE, ip="41.40.2.1", tool="app", et="app_install_prompt_shown")
    hit(a, "tool_error", ua=SAFARI_IPHONE, ip="41.40.2.1", tool="app", et="app_install_click")
    # Two visits opened from the app's icon / a shortcut, one of them converts a file.
    hit(a, "pageview", ip="41.40.3.1", us="pwa")
    hit(a, "tool_success", ip="41.40.3.1", tool="merge")
    hit(a, "pageview", ip="41.40.3.2", us="pwa-shortcut", p="/tools/id-card-a4/")
    hit(a, "tool_error", ua=CHROME, tool="merge", et="corrupted_pdf")  # a real tool error

    day = date(2026, 12, 20)
    s = a.summary(day, day, now=NOON + 60)
    st = s["app"]["steps"]
    assert st["app_install_prompt_shown"] == {"android": 5, "ios": 1, "other": 0, "unknown": 0, "total": 6}
    assert st["app_install_click"]["android"] == 3 and st["app_install_click"]["ios"] == 1
    assert st["app_installed"]["total"] == 2
    assert s["app"]["visitors"] == 2 and s["app"]["successes"] == 1
    assert {"source": "app", "visitors": 2, "tool_success": 1} in s["sources"]
    # Never a tool, never a tool error.
    assert all(r["tool"] != "app" for r in s["tools"])
    assert s["errors"] == [{"key": "merge|corrupted_pdf", "value": 1}]


def test_app_counts_survive_the_daily_rollup(a):
    hit(a, "tool_error", ua=CHROME, tool="app", et="app_installed")
    hit(a, "pageview", ip="41.40.3.9", us="pwa")
    a.maintain(now=NOON + 2 * 86400)
    day = date(2026, 12, 20)
    s = a.summary(day, day, now=NOON + 2 * 86400)
    assert s["app"]["steps"]["app_installed"]["android"] == 1 and s["app"]["visitors"] == 1


def test_home_icon_clicks_per_tool_kept_out_of_tool_errors(a):
    for i in range(3):
        hit(a, "tool_error", ip=f"41.40.5.{i}", tool="id-card-a4", et="home_quick_tool_click")
    hit(a, "tool_error", ip="41.40.5.9", tool="compress", et="home_quick_tool_click")
    hit(a, "tool_error", tool="merge", et="corrupted_pdf")  # a real tool error
    day = date(2026, 12, 20)
    s = a.summary(day, day, now=NOON + 60)
    assert s["home_quick"] == [{"key": "id-card-a4", "value": 3}, {"key": "compress", "value": 1}]
    assert s["errors"] == [{"key": "merge|corrupted_pdf", "value": 1}]
    assert all(r["tool"] not in ("id-card-a4", "compress") for r in s["tools"])
    assert s["totals"]["tool_error"] == 1


def test_home_icon_clicks_survive_the_daily_rollup(a):
    hit(a, "tool_error", tool="pdf-to-word", et="home_quick_tool_click")
    a.maintain(now=NOON + 2 * 86400)
    day = date(2026, 12, 20)
    s = a.summary(day, day, now=NOON + 2 * 86400)
    assert s["home_quick"] == [{"key": "pdf-to-word", "value": 1}]


def test_idcard_layouts_counted_apart(a):
    for i in range(3):
        hit(a, "tool_error", ip=f"41.40.6.{i}", tool="id-card-a4", et="idcard_layout_side_by_side")
    hit(a, "tool_error", ip="41.40.6.9", tool="id-card-a4", et="idcard_layout_stacked")
    hit(a, "tool_success", ip="41.40.6.9", tool="id-card-a4")
    day = date(2026, 12, 20)
    s = a.summary(day, day, now=NOON + 60)
    assert s["idcard_layout"] == {"stacked": 1, "side_by_side": 3}
    assert s["errors"] == []
    assert s["totals"]["tool_error"] == 0
    a.maintain(now=NOON + 2 * 86400)
    s = a.summary(day, day, now=NOON + 2 * 86400)
    assert s["idcard_layout"] == {"stacked": 1, "side_by_side": 3}


FB_ANDROID = ("Mozilla/5.0 (Linux; Android 14; SM-A146B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 "
              "Mobile Safari/537.36 [FB_IAB/FB4A;FBAV/490.0.0.0;]")


def test_word_and_excel_results_carry_their_detail(a):
    """Phase, size and pages from the site; browser and app from the user agent. Counted per day."""
    hit(a, "tool_error", ip="41.40.7.1", ua=FB_ANDROID, tool="pdf-to-word", et="timeout", dt="server|5_to_20mb|101-300")
    hit(a, "tool_error", ip="41.40.7.2", ua=FB_ANDROID, tool="pdf-to-word", et="timeout", dt="server|5_to_20mb|101-300")
    hit(a, "tool_success", ip="41.40.7.3", tool="pdf-to-word", dt="server|under_1mb|1-15")
    hit(a, "tool_success", ip="41.40.7.4", tool="pdf-to-excel", dt="server|1_to_5mb|16-30")
    day = date(2026, 12, 20)
    for now in (NOON + 60, NOON + 2 * 86400):
        if now > NOON + 86400:
            a.maintain(now=now)
        rows = a.summary(day, day, now=now)["server_detail"]
        assert rows[0] == {"tool": "pdf-to-word", "outcome": "timeout", "device": "mobile", "os": "android", "phase": "server",
                           "size": "5_to_20mb", "pages": "101-300", "browser": "in-app", "app": "facebook", "count": 2}
        assert {(r["tool"], r["outcome"], r["pages"], r["browser"]) for r in rows[1:]} == {
            ("pdf-to-word", "success", "1-15", "chrome"), ("pdf-to-excel", "success", "16-30", "chrome")}
    # The error counts themselves are unchanged.
    assert a.summary(day, day, now=NOON + 2 * 86400)["errors"] == [{"key": "pdf-to-word|timeout", "value": 2}]


@pytest.mark.parametrize("dt", ["server|5_to_20mb", "server|5_to_20mb|101-300|x", "server|7mb|1-15", "upload|under_1mb|17",
                                "<script>|under_1mb|1-15", 12, "server|under_1mb|1-15" + "x" * 40])
def test_detail_outside_the_fixed_values_is_dropped(a, dt):
    hit(a, "tool_error", ip="41.40.8.1", tool="pdf-to-word", et="timeout", dt=dt)
    day = date(2026, 12, 20)
    s = a.summary(day, day, now=NOON + 60)
    assert s["server_detail"] == [] and s["errors"] == [{"key": "pdf-to-word|timeout", "value": 1}]


def test_word_to_pdf_detail_carries_the_file_kind(a):
    hit(a, "tool_error", ip="41.40.9.2", tool="word-to-pdf", et="unsupported_file", dt="server|under_1mb|rtf")
    hit(a, "tool_success", ip="41.40.9.3", tool="word-to-pdf", dt="server|1_to_5mb|docx")
    hit(a, "tool_error", ip="41.40.9.4", tool="word-to-pdf", et="timeout", dt="server|under_1mb|macro")  # not a known kind
    day = date(2026, 12, 20)
    rows = a.summary(day, day, now=NOON + 60)["server_detail"]
    assert {(r["tool"], r["outcome"], r["pages"]) for r in rows} == {
        ("word-to-pdf", "unsupported_file", "rtf"), ("word-to-pdf", "success", "docx")}


def test_every_error_of_every_tool_is_listed(a):
    """The overall list stops at the most frequent; this one has all of them, per tool."""
    for i in range(12):
        hit(a, "tool_error", ip=f"41.40.10.{i}", tool="compress", et=f"err_{i:02d}")
    hit(a, "tool_error", ip="41.40.10.50", tool="word-to-pdf", et="protected_office")
    hit(a, "tool_error", ip="41.40.10.51", tool="word-to-pdf", et="unsupported_file")
    hit(a, "tool_error", ip="41.40.10.52", tool="word-to-pdf", et="unsupported_file")
    day = date(2026, 12, 20)
    for now in (NOON + 60, NOON + 2 * 86400):
        if now > NOON + 86400:
            a.maintain(now=now)
        rows = a.summary(day, day, now=now)["errors_by_tool"]
        assert len(rows) == 14
        assert rows[0]["tool"] == "compress" and rows[0]["tool_errors"] == 12
        word = [(r["error"], r["count"], r["tool_errors"]) for r in rows if r["tool"] == "word-to-pdf"]
        assert word == [("unsupported_file", 2, 3), ("protected_office", 1, 3)]


def test_detail_only_for_word_and_excel(a):
    hit(a, "tool_error", ip="41.40.9.1", tool="compress", et="timeout", dt="server|under_1mb|1-15")
    day = date(2026, 12, 20)
    assert a.summary(day, day, now=NOON + 60)["server_detail"] == []


@pytest.mark.parametrize("ua, expected", [
    (FB_ANDROID, ("in-app", "facebook")),
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/22B83 [FBAN/MessengerForiOS;FBAV/480.0]", ("in-app", "messenger")),
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/22B83 Instagram 360.0", ("in-app", "instagram")),
    ("Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) SamsungBrowser/27.0 Chrome/125.0 Mobile Safari/537.36", ("samsung", "none")),
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1", ("safari", "none")),
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36 Edg/131.0", ("edge", "none")),
])
def test_browser_and_app_from_the_user_agent(ua, expected):
    from analytics import browser_of
    assert browser_of(ua) == expected


# ── returning visitors and free visits ─────────────────────────────────
DAY = 86400


def test_returning_visitors_by_bucket_and_app(a):
    hit(a, ip="41.40.20.1", rb="new")
    hit(a, ip="41.40.20.1", p="/tools/")                   # later pages: no bucket, still one visitor
    hit(a, ip="41.40.20.2", rb="d1_7")
    hit(a, ip="41.40.20.3", rb="d8_30")
    hit(a, ip="41.40.20.4", rb="d30p", us="pwa")            # the installed app
    hit(a, ip="41.40.20.5", rb="unknown")                   # storage blocked: shown, not in the rate
    hit(a, ip="41.40.20.6")                                 # no bucket at all
    day = date(2026, 12, 20)
    for now in (NOON + 60, NOON + 2 * DAY):
        if now > NOON + DAY:
            a.maintain(now=now)
        s = a.summary(day, day, now=now)
        r = s["returning"]
        assert (r["new"], r["d1_7"], r["d8_30"], r["d30p"], r["unknown"]) == (1, 1, 1, 1, 1)
        assert r["known"] == 4 and r["returning"] == 3 and r["rate"] == 75.0
        assert r["app"]["d30p"] == 1 and r["app"]["known"] == 1 and r["app"]["rate"] == 100.0
        assert s["totals"]["visitors"] == 6                 # counted exactly as before


def test_bucket_only_on_pageviews_and_only_fixed_values(a):
    hit(a, ip="41.40.21.1", rb="d2")
    hit(a, ip="41.40.21.2", rb={"x": 1})
    hit(a, ip="41.40.21.3", rb="2026-12-01")
    hit(a, "tool_success", ip="41.40.21.4", tool="compress", rb="d1_7")
    assert a.store.execute("SELECT rb FROM events WHERE rb != ''") == []


def test_visitor_count_is_the_same_with_or_without_buckets(tmp_path):
    def run(with_rb):
        store = analytics.Store(sqlite_path=str(tmp_path / f"v{with_rb}.sqlite3"))
        inst = analytics.Analytics(store, geo=FakeGeo())
        for i in range(7):
            kw = {"rb": ["new", "d1_7", "unknown"][i % 3]} if with_rb else {}
            hit(inst, ip=f"41.40.22.{i}", **kw)
            hit(inst, ip=f"41.40.22.{i}", p="/tools/merge/")
        day = date(2026, 12, 20)
        t = inst.summary(day, day, now=NOON + 60)["totals"]
        store.close()
        return t
    assert run(True) == run(False)


def test_free_visits_leave_out_paid_campaigns_only(a):
    hit(a, ip="41.40.23.1", uc="idcard_eg", us="facebook")                       # paid
    hit(a, ip="41.40.23.1", p="/tools/id-card-a4/")
    hit(a, ip="41.40.23.2", uc="IDCARD_EG", us="facebook")                       # paid, any case
    hit(a, ip="41.40.23.3", p="/tools/")                                         # paid on a later hit
    hit(a, ip="41.40.23.3", p="/tools/hijri-date-converter/", uc="hijri_sa")
    hit(a, ip="41.40.23.4", uc="newsletter", us="whatsapp")                      # a campaign, not paid
    hit(a, ip="41.40.23.5", r="www.google.com")
    hit(a, ip="41.40.23.6", us="pwa")
    hit(a, ip="41.40.23.7", r="www.bing.com")
    day = date(2026, 12, 20)
    for now in (NOON + 60, NOON + 2 * DAY):
        if now > NOON + DAY:
            a.maintain(now=now)
        s = a.summary(day, day, now=now)
        assert s["totals"]["visitors"] == 7
        assert s["free"] == {"free": 4, "visitors": 7, "days": 1, "paid_campaigns": ["idcard_eg", "hijri_sa"]}
    vc = Counter(dict(a.store.execute("SELECT key, value FROM daily WHERE kind = 'visit_campaigns'")))
    assert analytics.free_visitors(7, vc, ["newsletter"]) == 6                   # the list can change later
    assert analytics.free_visitors(7, vc, []) == 7


def test_paid_campaigns_list_from_the_environment():
    assert analytics.parse_campaigns(" IDcard_eg , summer_sale,,idcard_eg") == ("idcard_eg", "summer_sale")
    assert analytics.PAID_CAMPAIGNS == ("idcard_eg", "hijri_sa")       # the default


def test_free_visits_by_week_and_against_the_previous_period(a):
    # Week by week (blocks of 7 days ending on the last day): 1 free + 1 paid visitor a day
    # in the last 3 weeks, nothing before.
    last = NOON + 30 * DAY                                      # 2027-01-19
    for d in range(21):
        t = last - d * DAY
        hit(a, ip=f"41.40.24.{d}", now=t, r="www.google.com", rb="d1_7" if d < 7 else "new")
        hit(a, ip=f"41.40.25.{d}", now=t, uc="idcard_eg", rb="new")
    a.maintain(now=last + 60)
    end = date(2027, 1, 19)
    s = a.summary(end - timedelta(days=6), end, now=last + 60)
    weeks = s["free_weeks"]
    assert len(weeks) == 8 and weeks[-1]["to"] == "2027-01-19" and weeks[0]["from"] == "2026-11-25"
    assert [w["free"] for w in weeks] == [0, 0, 0, 0, 0, 7, 7, 7]
    assert [w["visitors"] for w in weeks][-3:] == [14, 14, 14]
    assert s["free"]["free"] == 7 and s["previous"]["free"]["free"] == 7
    assert s["returning"]["rate"] == 50.0 and s["previous"]["returning"]["rate"] == 0.0


def test_older_roll_ups_are_redone_with_the_same_numbers(a):
    for d in range(5):
        hit(a, ip=f"41.40.26.{d}", now=NOON + d * DAY, uc="idcard_eg")
        hit(a, ip=f"41.40.27.{d}", now=NOON + d * DAY)
    a.maintain(now=NOON + 10 * DAY)
    keep = sorted(r for r in a.store.execute("SELECT day, kind, key, value FROM daily") if r[1] not in ("meta", "visit_campaigns"))
    # As a roll-up made before this version: no campaigns per visitor, no marker.
    a.store.execute("DELETE FROM daily WHERE kind IN ('meta', 'visit_campaigns')")
    s = a.summary(date(2026, 12, 20), date(2026, 12, 24), now=NOON + 10 * DAY)
    assert s["free"]["free"] == 5                               # read from the raw events meanwhile
    a.maintain(now=NOON + 10 * DAY + 3600)
    again = sorted(r for r in a.store.execute("SELECT day, kind, key, value FROM daily") if r[1] not in ("meta", "visit_campaigns"))
    assert again == keep
    assert len(a.store.execute("SELECT day FROM daily WHERE kind = 'meta'")) == 5


def test_stats_page_has_the_engagement_cards(a):
    src = open(stats_web.__file__, encoding="utf-8").read()
    for k in ("k-returning", "k-free", "free-weeks", "زوار راجعين", "الزيارات المجانية"):
        assert k in src


# ── comparing a day that isn't over with the day before "up to the same time" ──

def at(day: date, h: int, m: int, s: int = 0) -> float:
    return datetime(day.year, day.month, day.day, h, m, s, tzinfo=analytics.TZ).timestamp()


TODAY = date(2026, 12, 20)
YDAY = TODAY - timedelta(days=1)


def _two_days(a):
    """Yesterday: 5 visitors at 09:00 (back within a week, from the paid campaign, 1 success),
    12:30, 13:04, 13:06 (back within a month) and 20:00 (1 success). Today: 10:00 (back, 1 success), 12:00."""
    hit(a, now=at(YDAY, 9, 0), ip="41.50.0.1", rb="d1_7", uc="idcard_eg", us="facebook")
    hit(a, "tool_success", now=at(YDAY, 9, 1), ip="41.50.0.1", tool="merge")
    hit(a, now=at(YDAY, 12, 30), ip="41.50.0.2", rb="new")
    hit(a, now=at(YDAY, 13, 4, 59), ip="41.50.0.3", rb="new")
    hit(a, now=at(YDAY, 13, 6), ip="41.50.0.4", rb="d8_30")
    hit(a, now=at(YDAY, 20, 0), ip="41.50.0.5", rb="new")
    hit(a, "tool_success", now=at(YDAY, 20, 1), ip="41.50.0.5", tool="merge")
    hit(a, now=at(TODAY, 10, 0), ip="41.50.0.6", rb="d1_7")
    hit(a, "tool_success", now=at(TODAY, 10, 1), ip="41.50.0.6", tool="merge")
    hit(a, now=at(TODAY, 12, 0), ip="41.50.0.7", rb="new")


def test_today_compares_with_yesterday_up_to_the_same_time(a):
    _two_days(a)
    s = a.summary(TODAY, TODAY, now=at(TODAY, 13, 5))
    p = s["previous"]
    assert (p["from"], p["to"], p["open"], p["compare"], p["until"]) == ("2026-12-19", "2026-12-19", True, "same_time", "13:05")
    assert s["totals"]["visitors"] == 2 and s["totals"]["tool_success"] == 1
    # yesterday 00:00-13:05: the 09:00, 12:30 and 13:04:59 visitors; not 13:06 or 20:00
    assert p["totals"] == {"visitors": 3, "pageviews": 3, "tool_upload": 0, "tool_success": 1, "tool_error": 0}
    assert p["free"]["free"] == 2 and p["free"]["visitors"] == 3  # the 09:00 one came from the paid campaign
    assert (p["returning"]["known"], p["returning"]["returning"], p["returning"]["rate"]) == (3, 1, 33.3)
    # every card follows the same comparison: visitors ▼33%, successes 0%, free 0%, pageviews ▼33%, returning +16.7 points


def test_whole_yesterday_when_asked(a):
    _two_days(a)
    s = a.summary(TODAY, TODAY, now=at(TODAY, 13, 5), compare="full_day")
    p = s["previous"]
    assert (p["open"], p["compare"], p["until"]) == (True, "full_day", None)
    assert p["totals"] == {"visitors": 5, "pageviews": 5, "tool_upload": 0, "tool_success": 2, "tool_error": 0}
    assert p["free"]["free"] == 4
    assert (p["returning"]["known"], p["returning"]["returning"], p["returning"]["rate"]) == (5, 2, 40.0)
    assert s["totals"]["visitors"] == 2  # today itself doesn't change


@pytest.mark.parametrize("hm, visitors, until", [((0, 30), 0, "00:30"), ((9, 0), 0, "09:00"), ((9, 0, 1), 1, "09:00"),
                                                  ((12, 45), 2, "12:45"), ((13, 6, 1), 4, "13:06"), ((23, 59), 5, "23:59")])
def test_the_cut_follows_the_time_of_day(a, hm, visitors, until):
    _two_days(a)
    p = a.summary(TODAY, TODAY, now=at(TODAY, *hm))["previous"]
    assert p["totals"]["visitors"] == visitors and p["until"] == until


def test_finished_periods_compare_whole_days(a):
    _two_days(a)
    hit(a, now=at(YDAY - timedelta(days=1), 22, 0), ip="41.50.0.9")
    for compare in ("same_time", "full_day"):
        s = a.summary(YDAY, YDAY, now=at(TODAY, 13, 5), compare=compare)  # «امبارح»
        assert s["totals"]["visitors"] == 5
        p = s["previous"]
        assert (p["from"], p["open"], p["compare"], p["until"]) == ("2026-12-18", False, "full_day", None)
        assert p["totals"]["visitors"] == 1  # 22:00, after 13:05, still counted


def test_seven_days_ending_today_cut_their_last_day_too(a):
    _two_days(a)
    d13, d8 = date(2026, 12, 13), date(2026, 12, 8)
    hit(a, now=at(d8, 18, 0), ip="41.50.1.1")    # inside the 7 days before, whole day
    hit(a, now=at(d13, 11, 0), ip="41.50.1.2")   # their last day, before 13:05
    hit(a, now=at(d13, 15, 0), ip="41.50.1.3")   # their last day, after 13:05
    start = TODAY - timedelta(days=6)
    s = a.summary(start, TODAY, now=at(TODAY, 13, 5))
    p = s["previous"]
    assert (p["from"], p["to"], p["compare"], p["until"]) == ("2026-12-07", "2026-12-13", "same_time", "13:05")
    assert p["totals"]["visitors"] == 2
    assert a.summary(start, TODAY, now=at(TODAY, 13, 5), compare="full_day")["previous"]["totals"]["visitors"] == 3
    # 7 days that ended yesterday: whole days on both sides
    done = a.summary(date(2026, 12, 13), YDAY, now=at(TODAY, 13, 5))
    assert (done["previous"]["open"], done["previous"]["compare"], done["previous"]["until"]) == (False, "full_day", None)
    assert done["previous"]["totals"]["visitors"] == 1 and done["totals"]["visitors"] == 7


def test_30_days_cut_and_a_day_whose_hits_are_gone(a):
    _two_days(a)
    a.maintain(now=at(TODAY, 0, 30))  # yesterday rolled up; the cut still reads its hits
    s = a.summary(TODAY, TODAY, now=at(TODAY, 13, 5))
    assert s["previous"]["until"] == "13:05" and s["previous"]["totals"]["visitors"] == 3
    # Once a day's hits are deleted only its whole-day totals are left: say so, compare the whole day.
    a.store.execute("DELETE FROM events WHERE day = ?", (YDAY.isoformat(),))
    p = a.summary(TODAY, TODAY, now=at(TODAY, 13, 5))["previous"]
    assert (p["compare"], p["until"], p["until_unavailable"]) == ("full_day", None, True)
    assert p["totals"]["visitors"] == 5


def test_idcard_steps_and_photo_warnings_counted_apart(a):
    for i, steps in enumerate([("upload", "corners", "preview", "download"), ("upload", "corners", "preview"), ("upload",)]):
        for st in steps:
            hit(a, "tool_error", ip=f"41.40.8.{i}", tool="id-card-a4", et=f"idcard_step_{st}")
    hit(a, "tool_error", ip="41.40.8.1", tool="id-card-a4", et="idcard_warn_dark")
    hit(a, "tool_error", ip="41.40.8.1", tool="id-card-a4", et="idcard_warn_blurry")
    hit(a, "tool_error", ip="41.40.8.2", tool="id-card-a4", et="idcard_open_failed")  # a real failure, named
    s = a.summary(TODAY, TODAY, now=NOON + 60)
    want = {"steps": {"upload": 3, "corners": 2, "preview": 2, "download": 1},
            "warnings": {"low_res": 0, "dark": 1, "blurry": 1}}
    assert s["idcard_funnel"] == want
    assert s["errors"] == [{"key": "id-card-a4|idcard_open_failed", "value": 1}]
    assert s["totals"]["tool_error"] == 1
    a.maintain(now=NOON + 2 * 86400)
    assert a.summary(TODAY, TODAY, now=NOON + 2 * 86400)["idcard_funnel"] == want


def test_stats_page_compare_choice(a, password):
    hit(a)

    async def flow(c):
        await c.post("/stats/login", data={"password": password}, headers={"x-real-ip": IP})
        page = await c.get("/stats")
        same = await c.get("/stats/api/summary?range=today")
        full = await c.get("/stats/api/summary?range=today&compare=full_day")
        done = await c.get("/stats/api/summary?range=yesterday")
        return page, same, full, done

    page, same, full, done = _http(flow)
    assert "نفس الساعة امبارح" in page.text and "امبارح كله" in page.text
    assert "stats_compare" in page.text and "idcard-funnel-card" in page.text
    assert same.json()["previous"]["compare"] == "same_time" and same.json()["previous"]["until"]
    assert full.json()["previous"]["compare"] == "full_day"
    assert done.json()["previous"]["open"] is False
