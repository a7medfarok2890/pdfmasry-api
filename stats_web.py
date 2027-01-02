"""HTTP side of the private counter (analytics.py):

POST /api/hit             the site's beacon (no cookies, always 204)
GET  /stats               sign-in page, or the dashboard once signed in
POST /stats/login         password from STATS_PASSWORD (set in Railway)
POST /stats/logout
GET  /stats/api/summary   the dashboard's numbers as JSON (same session)

The session is a signed expiry time in an httpOnly, Secure, SameSite=Strict
cookie limited to /stats, valid 30 days. Its key comes from STATS_PASSWORD,
so changing the password signs everyone out.
"""
from __future__ import annotations

import hashlib
import hmac
import html
import os
import secrets
import threading
import time
from collections import deque
from typing import Callable

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

import analytics
import docai_usage

COOKIE = "pm_stats"
SESSION_SECONDS = 30 * 24 * 3600
LOGIN_MAX_FAILURES = 5          # per address, per window
LOGIN_MAX_FAILURES_ALL = 50     # all addresses together, per window
LOGIN_WINDOW_SECONDS = 15 * 60


def _password() -> str:
    return os.environ.get("STATS_PASSWORD", "")


def _session_key(password: str) -> bytes:
    return hashlib.sha256(f"pdfmasry-stats-session|{password}".encode()).digest()


def make_session(now: float | None = None) -> str:
    exp = int((time.time() if now is None else now) + SESSION_SECONDS)
    sig = hmac.new(_session_key(_password()), f"stats|{exp}".encode(), hashlib.sha256).hexdigest()
    return f"{exp}.{sig}"


def session_ok(value: str | None, now: float | None = None) -> bool:
    password = _password()
    if not password or not value or "." not in value:
        return False
    exp, sig = value.split(".", 1)
    if not exp.isdigit() or int(exp) < (time.time() if now is None else now):
        return False
    want = hmac.new(_session_key(password), f"stats|{exp}".encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, want)


class LoginThrottle:
    """Failed sign-ins, counted in memory by a hash of the address (the
    address itself isn't kept even here)."""

    def __init__(self):
        self._by_key: dict[str, deque] = {}
        self._all: deque = deque()
        self._lock = threading.Lock()

    def _trim(self, q: deque, now: float):
        while q and q[0] <= now - LOGIN_WINDOW_SECONDS:
            q.popleft()

    def blocked(self, ip: str, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        key = hashlib.sha256(ip.encode()).hexdigest()
        with self._lock:
            q = self._by_key.get(key, deque())
            self._trim(q, now)
            self._trim(self._all, now)
            return len(q) >= LOGIN_MAX_FAILURES or len(self._all) >= LOGIN_MAX_FAILURES_ALL

    def failed(self, ip: str, now: float | None = None):
        now = time.time() if now is None else now
        key = hashlib.sha256(ip.encode()).hexdigest()
        with self._lock:
            self._by_key.setdefault(key, deque()).append(now)
            self._all.append(now)
            if len(self._by_key) > 10_000:
                self._by_key = {k: q for k, q in self._by_key.items() if q and q[-1] > now - LOGIN_WINDOW_SECONDS}

    def reset(self):
        with self._lock:
            self._by_key.clear()
            self._all.clear()


throttle = LoginThrottle()


def _secure_headers(resp: Response, nonce: str | None = None) -> Response:
    script = f"'nonce-{nonce}'" if nonce else "'none'"
    style = f"'nonce-{nonce}'" if nonce else "'none'"
    resp.headers["Content-Security-Policy"] = (
        f"default-src 'none'; script-src {script}; style-src {style}; connect-src 'self'; img-src 'self' data:; "
        "form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
    )
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    return resp


def register(app: FastAPI, client_ip: Callable[[Request], str]) -> None:
    @app.post("/api/hit", include_in_schema=False)
    async def hit(request: Request):
        a = analytics.get()
        origin = request.headers.get("origin", "")
        ua = request.headers.get("user-agent", "")
        if a is not None and a.accept(origin, ua):
            body = await request.body()
            ip = client_ip(request)
            try:
                await run_in_threadpool(a.record, body, ip, ua)
            except Exception as exc:  # the counter never breaks anything
                analytics.log.warning("analytics: hit not stored (%s)", type(exc).__name__)
        return Response(status_code=204)

    @app.get("/stats", include_in_schema=False)
    async def stats_page(request: Request):
        nonce = secrets.token_urlsafe(16)
        if session_ok(request.cookies.get(COOKIE)):
            return _secure_headers(HTMLResponse(dashboard_html(nonce)), nonce)
        return _secure_headers(HTMLResponse(login_html(nonce)), nonce)

    @app.post("/stats/login", include_in_schema=False)
    async def stats_login(request: Request):
        nonce = secrets.token_urlsafe(16)
        if not _password():
            return _secure_headers(HTMLResponse(login_html(nonce, "الدخول مقفول: STATS_PASSWORD مش متحط في Railway."), 503), nonce)
        ip = client_ip(request)
        if throttle.blocked(ip):
            return _secure_headers(HTMLResponse(login_html(nonce, "محاولات كتير. استنى ربع ساعة وجرّب تاني."), 429), nonce)
        form = await request.form()
        given = str(form.get("password", ""))
        if not hmac.compare_digest(given.encode(), _password().encode()):
            throttle.failed(ip)
            return _secure_headers(HTMLResponse(login_html(nonce, "كلمة السر غلط."), 401), nonce)
        resp = RedirectResponse("/stats", status_code=303)
        resp.set_cookie(COOKIE, make_session(), max_age=SESSION_SECONDS, path="/stats",
                        httponly=True, secure=True, samesite="strict")
        return _secure_headers(resp)

    @app.post("/stats/logout", include_in_schema=False)
    async def stats_logout():
        resp = RedirectResponse("/stats", status_code=303)
        resp.delete_cookie(COOKIE, path="/stats", httponly=True, secure=True, samesite="strict")
        return _secure_headers(resp)

    @app.get("/stats/api/summary", include_in_schema=False)
    async def stats_summary(request: Request, range: str | None = None, start: str | None = None,
                            end: str | None = None, compare: str | None = None):
        if not session_ok(request.cookies.get(COOKIE)):
            return _secure_headers(JSONResponse({"detail": "sign in at /stats"}, status_code=401))
        a = analytics.get()
        if a is None:
            return _secure_headers(JSONResponse({"detail": "analytics storage unavailable"}, status_code=503))
        # ?from=&to= as asked for; start/end work too ("from" is a Python keyword).
        start = start or request.query_params.get("from")
        end = end or request.query_params.get("to")
        s, e = analytics.parse_range(range, start, end)
        data = await run_in_threadpool(a.summary, s, e, None, "full_day" if compare == "full_day" else "same_time")
        data["docai"] = await run_in_threadpool(docai_usage.between, s, e)
        return _secure_headers(JSONResponse(data))


# ───────────────────────────────────────────────────────────────────────
# Pages (Arabic, no external files, works on a phone)
# ───────────────────────────────────────────────────────────────────────

_BASE_CSS = """
:root{--bg:#f4f6f9;--card:#fff;--ink:#14213d;--muted:#5b6475;--line:#e3e7ee;--accent:#0f4c81;--good:#18794e;--bad:#b42318}
*{box-sizing:border-box}body{margin:0;font-family:system-ui,-apple-system,"Segoe UI",Tahoma,Arial,sans-serif;background:var(--bg);color:var(--ink);line-height:1.5}
a{color:var(--accent)}.wrap{max-width:1100px;margin:0 auto;padding:16px}
h1{font-size:1.25rem;margin:0}h2{font-size:1rem;margin:0 0 10px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px}
button,input{font:inherit}button{cursor:pointer}
"""


def login_html(nonce: str, error: str = "") -> str:
    err = f'<p class="err" role="alert">{html.escape(error)}</p>' if error else ""
    return f"""<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex,nofollow">
<title>إحصائيات PDF مصري</title><style nonce="{nonce}">{_BASE_CSS}
.login{{max-width:360px;margin:12vh auto 0}}label{{display:block;margin:12px 0 6px;color:var(--muted)}}
input{{width:100%;padding:10px;border:1px solid var(--line);border-radius:8px}}
button{{margin-top:14px;width:100%;padding:10px;border:0;border-radius:8px;background:var(--accent);color:#fff}}
.err{{color:var(--bad);margin:10px 0 0}}</style></head><body><div class="wrap">
<form class="card login" method="post" action="/stats/login"><h1>إحصائيات PDF مصري</h1>
<label for="pw">كلمة السر</label><input id="pw" name="password" type="password" autocomplete="current-password" required autofocus>
<button type="submit">دخول</button>{err}</form></div></body></html>"""


def dashboard_html(nonce: str) -> str:
    return f"""<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex,nofollow">
<title>إحصائيات PDF مصري</title><style nonce="{nonce}">{_BASE_CSS}
header{{display:flex;flex-wrap:wrap;gap:10px;align-items:center;justify-content:space-between;margin-bottom:12px}}
.filters{{display:flex;flex-wrap:wrap;gap:6px;align-items:center}}
.filters button{{padding:6px 12px;border:1px solid var(--line);border-radius:999px;background:#fff}}
.filters button.on{{background:var(--accent);color:#fff;border-color:var(--accent)}}
.filters input{{padding:5px 8px;border:1px solid var(--line);border-radius:8px}}
#custom{{display:none;gap:6px;align-items:center}}#custom.show{{display:flex}}
.logout{{background:none;border:0;color:var(--muted);text-decoration:underline}}
.kpis{{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-bottom:10px}}
.kpi .v{{font-size:1.6rem;font-weight:700}}.kpi .l{{color:var(--muted);font-size:.85rem}}
.d{{font-size:.8rem}}.d .cmp{{display:block;color:var(--muted);font-size:.74rem}}.up{{color:var(--good)}}
.cmpbar{{display:none;flex-wrap:wrap;gap:6px;align-items:center;margin-bottom:10px;font-size:.85rem}}.cmpbar.show{{display:flex}}
.cmpbar button{{padding:4px 10px;border:1px solid var(--line);border-radius:999px;background:#fff;font-size:.85rem}}
.cmpbar button.on{{background:var(--ink);color:#fff;border-color:var(--ink)}}.down{{color:var(--bad)}}.live .v{{color:var(--good)}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:10px;margin-bottom:10px}}
.bars{{display:flex;align-items:flex-end;gap:2px;height:150px;direction:ltr;padding-top:6px}}
.bars div{{flex:1;background:var(--accent);border-radius:3px 3px 0 0;min-height:1px;opacity:.85}}
.axis{{display:flex;justify-content:space-between;direction:ltr;color:var(--muted);font-size:.72rem;margin-top:4px}}
table{{width:100%;border-collapse:collapse;font-size:.9rem}}th,td{{padding:6px 4px;border-bottom:1px solid var(--line);text-align:right}}
th{{color:var(--muted);font-weight:600}}td.n,th.n{{text-align:left;direction:ltr;white-space:nowrap}}
.scroll{{overflow-x:auto}}.note{{color:var(--muted);font-size:.8rem}}
.banner{{background:#fff4e5;border:1px solid #f5c26b;border-radius:10px;padding:10px;margin-bottom:10px;display:none}}
.banner.show{{display:block}}.path{{direction:ltr;unicode-bidi:isolate;display:inline-block;text-align:left;word-break:break-all}}
footer{{margin:16px 0;color:var(--muted);font-size:.8rem}}
.more{{display:none;margin-top:8px;background:none;border:1px solid var(--line);border-radius:8px;padding:5px 10px;color:var(--accent)}}.more.show{{display:inline-block}}
.live .note{{margin-top:4px}}.gap{{margin-bottom:10px}}
</style></head><body><div class="wrap">
<header><h1>إحصائيات PDF مصري</h1>
<div class="filters" id="filters">
<button data-r="today">النهارده</button><button data-r="yesterday">امبارح</button><button data-r="7d">7 أيام</button>
<button data-r="30d">30 يوم</button><button data-r="custom">مخصص</button>
<span id="custom"><input type="date" id="from" aria-label="من"><input type="date" id="to" aria-label="إلى"><button id="apply">عرض</button></span>
</div><form method="post" action="/stats/logout"><button class="logout" type="submit">خروج</button></form></header>
<div class="banner" id="banner">التخزين دلوقتي مؤقت (DATABASE_URL مش متحط)، والأرقام هتتمسح مع أي deploy.</div>
<div class="cmpbar" id="cmpbar" role="group" aria-label="المقارنة"><span>قارن بـ:</span><button type="button" data-c="same_time" id="c-same">نفس الساعة امبارح</button><button type="button" data-c="full_day" id="c-full">امبارح كله</button></div>
<div class="kpis">
<div class="card kpi"><div class="l">زوار</div><div class="v" id="k-visitors">–</div><div class="d" id="d-visitors"></div></div>
<div class="card kpi" id="returning-card"><div class="l">زوار راجعين</div><div class="v" id="k-returning">–</div><div class="d" id="d-returning"></div><div class="note" id="n-returning"></div></div>
<div class="card kpi" id="free-card"><div class="l">الزيارات المجانية (من غير إعلانات)</div><div class="v" id="k-free">–</div><div class="d" id="d-free"></div><div class="note" id="n-free"></div></div>
<div class="card kpi"><div class="l">عمليات ناجحة</div><div class="v" id="k-success">–</div><div class="d" id="d-success"></div></div>
<div class="card kpi"><div class="l">زيارات صفحات</div><div class="v" id="k-pageviews">–</div><div class="d" id="d-pageviews"></div></div>
<div class="card kpi live"><div class="l">موجودين دلوقتي (آخر 30 دقيقة)</div><div class="v" id="k-live">–</div><div class="d" id="d-live"></div><div class="note" id="n-live"></div></div>
</div>
<div class="card gap" id="free-weeks-card"><h2>الزيارات المجانية آخر 8 أسابيع</h2><p class="note">زوار كل أسبوع (7 أيام، آخرهم النهارده) من غير الحملات المدفوعة: جوجل، مباشر، التطبيق، Bing، والشير والريلات العادية. بيبيّن الاتجاه بعيد عن الإعلانات. الحملات المشالة: <span id="paid-list"></span>.</p><div class="bars" id="free-weeks"></div><div class="axis" id="a-free-weeks"></div><table id="t-free-weeks"></table></div>
<div class="grid">
<div class="card"><h2 id="t-days">الزوار باليوم</h2><div class="bars" id="c-days"></div><div class="axis" id="a-days"></div></div>
<div class="card"><h2>زيارات الصفحات بالساعة</h2><div class="bars" id="c-hours"></div><div class="axis"><span>00</span><span>06</span><span>12</span><span>18</span><span>23</span></div></div>
</div>
<div class="grid">
<div class="card scroll"><h2>المصادر</h2><table id="t-sources"></table></div>
<div class="card scroll"><h2>الحملات (utm_campaign)</h2><table id="t-campaigns"></table></div>
</div>
<div class="card scroll gap" id="tools-card"><h2>الأدوات</h2><table id="t-tools"></table></div>
<div class="card scroll gap" id="inapp-card"><h2>التحويل لـ Chrome (من جوه فيسبوك وإنستجرام وماسنجر)</h2><p class="note">الرسالة اللي بتطلب من الزائر يفتح الصفحة في Chrome (أو Safari على آيفون) قبل ما يبدأ. «وصلوا Chrome فعلاً» = زيارات وصلت المتصفح الحقيقي من اللينك ده. نسبة النجاح = اللي وصلوا ÷ مرات ظهور الرسالة. الخطوات دي مش محسوبة في أخطاء الأدوات.</p><table id="t-inapp"></table></div>
<div class="card scroll gap" id="home-quick-card"><h2>ضغطات أيقونات الرئيسية</h2><p class="note">مرات الضغط على كل أيقونة في الشريط اللي في أعلى الصفحة الرئيسية (تحت «تصفح الأدوات»). مش محسوبة في أخطاء الأدوات.</p><table id="t-homequick"></table></div>
<div class="card scroll gap" id="idcard-layout-card"><h2>صورة البطاقة: الترتيب</h2><p class="note">الأوراق اللي اتعملت (تحميل PDF أو JPG، طباعة، مشاركة) بكل ترتيب: «فوق بعض» أو «جنب بعض». بتتحسب مرة لكل ترتيب في الزيارة، ومش محسوبة في أخطاء الأدوات.</p><table id="t-idcard-layout"></table></div>
<div class="card scroll gap" id="idcard-funnel-card"><h2>صورة البطاقة: الناس بتقف فين</h2><p class="note">كل خطوة بتتحسب مرة واحدة في الزيارة: اختار صورة ← خلّص الأركان (دوس «تم») ← شاف المعاينة ← نزّل أو طبع أو شارك الورقة. والتنبيهات اللي ظهرت عن صورة هتطلع مش واضحة. مش محسوبين في أخطاء الأدوات.</p><table id="t-idcard-funnel"></table><table id="t-idcard-warn"></table></div>
<div class="card scroll gap" id="server-detail-card"><h2>تحويلات السيرفر (PDF ↔ Word وExcel): النجاح والأخطاء بالتفصيل</h2><p class="note">كل تحويل نجح أو فشل، ومعاه: المرحلة («رفع» = الملف ما وصلش السيرفر، «سيرفر» = وصل والتحويل اتأخر أو فشل)، حجم الملف، عدد الصفحات (تقريبي، من الموبايل نفسه) أو نوع الملف في Word/Excel إلى PDF، الجهاز والمتصفح، وهل الصفحة كانت مفتوحة من جوه فيسبوك أو ماسنجر أو إنستجرام. من غير اسم الملف ولا حجمه بالظبط. الجدول الأول نسبة النجاح حسب عدد الصفحات.</p><table id="t-server-rate"></table><table id="t-server-detail"></table></div>
<div class="card scroll gap" id="app-card"><h2>التطبيق (الموقع متثبّت على الموبايل)</h2><p class="note">«عرض التثبيت» = الكارت أو زرار «ثبّت التطبيق» ظهر للزائر. «ضغط ثبّت» = داس عليه (على أندرويد بتفتح نافذة التثبيت، وعلى الآيفون بتظهر الخطوات). «اتثبّت» = Chrome أكّد إن التطبيق اتثبّت (الآيفون ما بيبلّغش بده). «زيارات من التطبيق» = زوار فتحوا الموقع من أيقونة التطبيق أو اختصاراتها.</p><table id="t-app"></table></div>
<div class="card scroll gap" id="docai-card"><h2>Google Document AI (Word و Excel)</h2><p class="note">صفحات اتبعتت لـ Google كل يوم. Form Parser بـ 30 دولار لكل 1000 صفحة، و OCR بـ 1.5 دولار. «من الكاش» = نفس الملف اترفع تاني خلال ساعة فما اتدفعش تاني. «الحد اتعدى» (docai_limit_hit) = ملف اتحوّل بالمحرك المحلي بسبب حد: أكتر من 15 صفحة، أو حصة Google، أو الحد اليومي لو متفعّل.</p><table id="t-docai"></table></div>
<div class="grid">
<div class="card scroll"><h2>أكتر الصفحات</h2><table id="t-pages"></table><button class="more" id="more-pages" type="button"></button></div>
<div class="card scroll"><h2>صفحات مش موجودة (404)</h2><p class="note" id="nf-note"></p><table id="t-404"></table></div>
</div>
<div class="grid">
<div class="card scroll"><h2>أكتر الأخطاء</h2><table id="t-errors"></table></div>
<div class="card scroll gap"><h2>أخطاء كل أداة</h2><p class="note">كل الأخطاء، مش بس أكتر 10: الأدوات اللي أخطاؤها أكتر الأول، وجوه كل أداة أخطاؤها من الأكتر. «من أخطاء الأداة» = نصيب الخطأ ده من كل أخطائها.</p><table id="t-errors-tool"></table></div>
</div>
<div class="grid">
<div class="card scroll"><h2>الدول</h2><table id="t-countries"></table></div>
<div class="card scroll"><h2>الأجهزة</h2><table id="t-devices"></table></div>
</div>
<footer><p id="period"></p>
<p>الزائر بيتعدّ مرة واحدة في اليوم: اللي بيرجع 3 أيام بيتعدّ 3 مرات في مدة الـ 7 أيام. مفيش كوكيز ولا IP متخزن. المصدر والحملة من أول صفحة دخلها الزائر في اليوم. الأوقات بتوقيت القاهرة.</p>
<p><a href="https://db-ip.com" rel="noopener">IP Geolocation by DB-IP</a></p></footer>
</div>
<script nonce="{nonce}">
(function(){{
var SRC={{app:'التطبيق (من الأيقونة)',facebook:'فيسبوك',instagram:'انستجرام',google:'جوجل',bing:'Bing',direct:'مباشر',whatsapp:'واتساب',x:'X (تويتر)',youtube:'يوتيوب',tiktok:'تيك توك',telegram:'تليجرام',ai:'ذكاء اصطناعي (ChatGPT وغيره)',other_search:'محركات بحث تانية'}};
var DEV={{mobile:'موبايل',desktop:'كمبيوتر',tablet:'تابلت'}};
var EV={{upload:'رفع',success:'نجاح',download:'تحميل',error:'أخطاء'}};
var ERRN={{idcard_open_failed:'فتح الصورة فشل',idcard_crop_failed:'قص البطاقة (الأركان) فشل',idcard_pdf_failed:'عمل الـ PDF فشل',idcard_jpg_failed:'عمل الـ JPG فشل',idcard_print_failed:'الطباعة فشلت'}};
var STEPN={{upload:'اختار صورة',corners:'خلّص الأركان',preview:'شاف المعاينة',download:'نزّل / طبع / شارك'}};
var WARNN={{low_res:'دقتها قليلة',dark:'ضلمة',blurry:'مهزوزة'}};
var CMP='same_time',NOTE='',LASTQ='range=today';
try{{if(localStorage.getItem('stats_compare')==='full_day')CMP='full_day';}}catch(e){{}}
var region; try{{region=new Intl.DisplayNames(['ar'],{{type:'region'}});}}catch(e){{}}
function $(id){{return document.getElementById(id);}}
function fmt(n){{return (n||0).toLocaleString('en-US');}}
function pct(a,b){{return b?(100*a/b).toFixed(1)+'%':'–';}}
function esc(s){{return String(s).replace(/[&<>"']/g,function(c){{return {{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c];}});}}
function srcName(k){{if(SRC[k])return SRC[k];if(k.indexOf('utm:')===0)return 'utm: '+k.slice(4);return k;}}
function country(c){{if(c==='??')return 'غير معروفة';try{{return (region&&region.of(c))+' ('+c+')';}}catch(e){{return c;}}}}
function note(el,text,cls){{el.textContent=text;el.className='d '+(cls||'');if(text&&NOTE){{var c=document.createElement('span');c.className='cmp';c.textContent=NOTE;el.appendChild(c);}}}}
function delta(el,cur,prev){{
  if(!prev&&!cur){{note(el,'');return;}}
  if(!prev){{note(el,'جديد (كان 0)','up');return;}}
  var p=Math.round(100*(cur-prev)/prev);note(el,(p>0?'▲ ':p<0?'▼ ':'')+Math.abs(p)+'% (كان '+fmt(prev)+')',p>0?'up':p<0?'down':'');}}
function cmpNote(d){{
  var pv=d.previous,n=d.by_day.length,one=n===1;
  var what=one?(pv.open?'امبارح':'اليوم اللي قبله'):('الـ '+n+(n<=10?' أيام':' يوم')+' اللي قبلها');
  if(pv.open&&pv.until)return 'مقارنة ب'+what+' لحد نفس الساعة ('+pv.until+')';
  if(pv.open)return 'مقارنة ب'+what+(one?' كله':' كاملة')+(pv.until_unavailable?' (ساعات اليوم ده مش متخزنة)':'');
  return 'مقارنة ب'+what;}}
function bars(el,vals,labels){{
  el.innerHTML='';var max=Math.max.apply(null,vals.concat([1]));
  vals.forEach(function(v,i){{var b=document.createElement('div');b.style.height=(100*v/max)+'%';b.title=labels[i]+': '+fmt(v);el.appendChild(b);}});}}
function table(el,head,rows){{
  var h='<thead><tr>'+head.map(function(c){{return '<th'+(c[1]?' class="n"':'')+'>'+c[0]+'</th>';}}).join('')+'</tr></thead><tbody>';
  if(!rows.length)h+='<tr><td colspan="'+head.length+'" class="note">مفيش بيانات في المدة دي</td></tr>';
  rows.forEach(function(r){{h+='<tr>'+r.map(function(c,i){{return '<td'+(head[i][1]?' class="n"':'')+'>'+c+'</td>';}}).join('')+'</tr>';}});
  el.innerHTML=h+'</tbody>';}}
function render(d){{
  $('banner').className='banner'+(d.persistent_storage?'':' show');
  var t=d.totals,p=d.previous.totals,pv=d.previous;
  NOTE=cmpNote(d);
  $('cmpbar').className='cmpbar'+(pv.open?' show':'');
  var one=d.by_day.length===1;
  $('c-same').textContent=one?'نفس الساعة امبارح':'لحد نفس الساعة';$('c-full').textContent=one?'امبارح كله':'الأيام كاملة';
  $('c-same').className=CMP==='same_time'?'on':'';$('c-full').className=CMP==='full_day'?'on':'';
  $('k-visitors').textContent=fmt(t.visitors);delta($('d-visitors'),t.visitors,p.visitors);
  $('k-pageviews').textContent=fmt(t.pageviews);delta($('d-pageviews'),t.pageviews,p.pageviews);
  var rt=d.returning||{{}},prt=(d.previous.returning||{{}});
  $('k-returning').textContent=rt.rate==null?'–':rt.rate+'%';
  var dr0=$('d-returning');
  if(rt.rate==null||prt.rate==null){{note(dr0,'');}}
  else{{var pp=(rt.rate-prt.rate).toFixed(1);note(dr0,(pp>=0?'▲ ':'▼ ')+Math.abs(pp)+' نقطة (كان \u2066'+prt.rate+'%\u2069)',pp>=0?'up':'down');}}
  var ap=rt.app||{{}};
  $('n-returning').innerHTML=rt.known?[fmt(rt.returning)+' من '+fmt(rt.known)+' زائر رجعوا',
    'خلال أسبوع '+fmt(rt.d1_7)+' · شهر '+fmt(rt.d8_30)+' · أكتر '+fmt(rt.d30p),
    ap.known?('التطبيق: '+ap.rate+'% ('+fmt(ap.returning)+' من '+fmt(ap.known)+')'):'',
    rt.unknown?('مش معروف: '+fmt(rt.unknown)+' (مش محسوبين)'):''].filter(Boolean).join('<br>'):'لسه مفيش بيانات (بتبدأ من يوم تشغيل الميزة)';
  var fr=d.free||{{}},pfr=(d.previous.free||{{}});
  $('k-free').textContent=fr.days?fmt(fr.free):'–';
  if(fr.days&&pfr.days)delta($('d-free'),fr.free,pfr.free);else note($('d-free'),'');
  $('n-free').textContent=fr.visitors?(pct(fr.free,fr.visitors)+' من '+fmt(fr.visitors)+' زائر'+(fr.days<d.by_day.length?(' (في '+fr.days+' يوم من '+d.by_day.length+' فيهم بيانات)'):'')):'';
  $('paid-list').textContent=(fr.paid_campaigns||[]).join('، ')||'مفيش';
  var fw=d.free_weeks||[];
  bars($('free-weeks'),fw.map(function(w){{return w.free;}}),fw.map(function(w){{return w.from.slice(5)+' → '+w.to.slice(5);}}));
  if(fw.length)$('a-free-weeks').innerHTML='<span>'+fw[0].from.slice(5)+'</span><span>'+fw[fw.length-1].to.slice(5)+'</span>';
  table($('t-free-weeks'),[['الأسبوع'],['مجانية',1],['كل الزوار',1],['%',1]],fw.filter(function(w){{return w.days;}}).slice().reverse().map(function(w){{return [w.from.slice(5)+' → '+w.to.slice(5)+(w.days<7?' ('+w.days+' أيام)':''),fmt(w.free),fmt(w.visitors),pct(w.free,w.visitors)];}}));
  $('k-success').textContent=fmt(t.tool_success);delta($('d-success'),t.tool_success,p.tool_success);
  $('k-live').textContent=fmt(d.current.visitors);
  $('d-live').textContent=fmt(d.current.pageviews)+' زيارة صفحة · من '+d.current.since+' لـ '+d.current.until;
  $('n-live').textContent=(d.first_event_today&&d.first_event_today>=d.current.since)?('العدّ النهارده بدأ '+d.first_event_today+'، فكل زيارات النهارده لسه جوه آخر 30 دقيقة.'):'';
  var single=d.by_day.length===1;
  $('t-days').textContent=single?'الزوار بالساعة':'الزوار باليوم';
  if(single){{bars($('c-days'),d.by_hour.map(function(h){{return h.visitors;}}),d.by_hour.map(function(h){{return h.hour+':00';}}));
    $('a-days').innerHTML='<span>00</span><span>06</span><span>12</span><span>18</span><span>23</span>';}}
  else{{bars($('c-days'),d.by_day.map(function(x){{return x.visitors;}}),d.by_day.map(function(x){{return x.day;}}));
    $('a-days').innerHTML='<span>'+d.by_day[0].day.slice(5)+'</span><span>'+d.by_day[d.by_day.length-1].day.slice(5)+'</span>';}}
  bars($('c-hours'),d.by_hour.map(function(h){{return h.pageviews;}}),d.by_hour.map(function(h){{return h.hour+':00';}}));
  var tv=t.visitors||0;
  table($('t-sources'),[['المصدر'],['زوار',1],['%',1],['نجاح',1]],d.sources.map(function(s){{return [esc(srcName(s.source)),fmt(s.visitors),pct(s.visitors,tv),fmt(s.tool_success)];}}));
  table($('t-campaigns'),[['الحملة'],['زوار',1],['نجاح',1],['نجاح لكل زائر',1]],d.campaigns.map(function(c){{return [esc(c.campaign),fmt(c.visitors),fmt(c.tool_success),pct(c.tool_success,c.visitors)];}}));
  table($('t-tools'),[['الأداة'],['رفع',1],['نجاح',1],['تحميل',1],['أخطاء',1],['نسبة النجاح',1]],d.tools.map(function(r){{return [esc(r.tool),fmt(r.upload),fmt(r.success),fmt(r.download),fmt(r.error),r.success_rate==null?'–':r.success_rate+'%'];}}));
  var pageRows=d.pages.map(function(r){{return ['<span class="path">'+esc(r.key)+'</span>',fmt(r.value)];}});
  function showPages(all){{table($('t-pages'),[['الصفحة'],['زيارات',1]],all?pageRows:pageRows.slice(0,20));
    var m=$('more-pages');m.className='more'+(pageRows.length>20?' show':'');m.textContent=all?'أكتر 20 بس':'عرض كل الصفحات ('+fmt(d.pages_count)+')';m.onclick=function(){{showPages(!all);}};}}
  showPages(false);
  var nf=d.not_found;
  $('nf-note').textContent=fmt(nf.pageviews)+' زيارة لصفحات مش موجودة. '+fmt(nf.visitors_only_404)+' منهم ما شافوش غير صفحة 404 (غالباً بوتات أو روابط غلط) ومش محسوبين في الزوار.';
  table($('t-404'),[['المسار'],['زيارات',1]],nf.paths.slice(0,10).map(function(r){{return ['<span class="path">'+esc(r.key)+'</span>',fmt(r.value)];}}));
  var ia=d.inapp||{{steps:{{}},success_rate:{{}}}},IA=[['ظهور الرسالة','in_app_gate_shown'],['ضغط «افتح في Chrome»','in_app_open_click'],['فتح تلقائي (أندرويد بس)','in_app_open_auto'],['«كمّل هنا على أي حال»','in_app_stay'],['وصلوا Chrome فعلاً','in_app_arrived'],['تحميل اتجرّب جوه التطبيق','in_app_browser']];
  function iaCell(st,sy){{var r=ia.steps[st]||{{}};return fmt(r[sy]||0);}}
  function rate(sy){{var v=ia.success_rate[sy];return v==null?'–':v+'%';}}
  var iaRows=IA.map(function(x){{return [x[0],iaCell(x[1],'android'),iaCell(x[1],'ios'),iaCell(x[1],'total')];}});
  iaRows.push(['<strong>نسبة النجاح</strong>','<strong>'+rate('android')+'</strong>','<strong>'+rate('ios')+'</strong>','<strong>'+rate('total')+'</strong>']);
  var dr=(d.docai||[]).filter(function(x){{return x.form_pages||x.ocr_pages||x.cache_hits||x.limit_hits;}}).map(function(x){{
    var cost=(x.form_pages*0.03+x.ocr_pages*0.0015).toFixed(2);
    var why=Object.keys(x.limit_hit_reasons||{{}}).map(function(k){{return k+': '+x.limit_hit_reasons[k];}}).join('، ');
    return [x.day,x.form_pages,x.ocr_pages,x.cache_hits,x.limit_hits+(why?' ('+why+')':''),'$'+cost];}});
  table($('t-docai'),[['اليوم'],['Form Parser',1],['OCR',1],['من الكاش',1],['الحد اتعدى',1],['التكلفة التقريبية',1]],dr);
  var ap=d.app||{{steps:{{}},visitors:0,successes:0}},AP=[['عرض التثبيت','app_install_prompt_shown'],['ضغط «ثبّت»','app_install_click'],['اتثبّت','app_installed']];
  var apCell=function(st,sy){{return fmt(((ap.steps[st]||{{}})[sy])||0);}};
  var apRows=AP.map(function(x){{return [x[0],apCell(x[1],'android'),apCell(x[1],'ios'),apCell(x[1],'total')];}});
  apRows.push(['<strong>زيارات من التطبيق</strong>','','','<strong>'+fmt(ap.visitors||0)+'</strong> (عمليات ناجحة: '+fmt(ap.successes||0)+')']);
  table($('t-app'),[['الخطوة'],['أندرويد',1],['آيفون',1],['الكل',1]],apRows);
  var HQ={{'id-card-a4':'البطاقة وش وضهر','compress':'ضغط PDF','compress-image':'ضغط الصور','pdf-to-word':'PDF إلى Word','merge':'دمج PDF','image-to-pdf':'صورة إلى PDF','hijri-date-converter':'هجري وميلادي','pdf-to-excel':'PDF إلى Excel'}};
  var hq=d.home_quick||[],hqTotal=hq.reduce(function(a,r){{return a+r.value;}},0);
  var hqRows=hq.map(function(r){{return [esc(HQ[r.key]||r.key),fmt(r.value)];}});
  if(hq.length)hqRows.push(['<strong>المجموع</strong>','<strong>'+fmt(hqTotal)+'</strong>']);
  table($('t-homequick'),[['الأيقونة'],['ضغطات',1]],hqRows);
  var SD={{'pdf-to-word':'Word','pdf-to-excel':'Excel','word-to-pdf':'Word ← PDF','excel-to-pdf':'Excel ← PDF'}},PH={{'upload':'رفع','server':'سيرفر','-':'—'}},SZ={{'under_1mb':'أقل من 1MB','1_to_5mb':'1–5MB','5_to_20mb':'5–20MB','over_20mb':'أكتر من 20MB'}},AP={{'facebook':'فيسبوك','messenger':'ماسنجر','instagram':'إنستجرام','none':'—'}};
  var sd=d.server_detail||[],rate={{}};
  sd.forEach(function(r){{var k=r.tool+'|'+r.pages;rate[k]=rate[k]||{{ok:0,all:0}};rate[k].all+=r.count;if(r.outcome==='success')rate[k].ok+=r.count;}});
  var PG=['1-15','16-30','31-100','101-300','300+','unknown'],rateRows=[];
  ['pdf-to-word','pdf-to-excel'].forEach(function(t){{PG.forEach(function(g){{var c=rate[t+'|'+g];if(c)rateRows.push([SD[t]+' · '+(g==='unknown'?'مش معروف':g+' صفحة'),fmt(c.ok)+' / '+fmt(c.all),pct(c.ok,c.all)]);}});}});
  var KN={{docx:'docx',doc:'doc قديم',rtf:'rtf',odt:'odt',web:'صفحة ويب باسم doc/xls',xlsx:'xlsx',xls:'xls قديم',pptx:'PowerPoint',pdf:'PDF (غلط)',image:'صورة (غلط)',other:'نوع تاني'}};
  ['word-to-pdf','excel-to-pdf'].forEach(function(t){{Object.keys(KN).forEach(function(g){{var c=rate[t+'|'+g];if(c)rateRows.push([SD[t]+' · '+KN[g],fmt(c.ok)+' / '+fmt(c.all),pct(c.ok,c.all)]);}});}});
  table($('t-server-rate'),[['الأداة · الصفحات / النوع'],['نجح / الكل',1],['النجاح',1]],rateRows);
  table($('t-server-detail'),[['الأداة'],['النتيجة'],['المرحلة'],['الحجم'],['الصفحات / النوع'],['الجهاز'],['المتصفح'],['من جوه'],['عدد',1]],sd.map(function(r){{return [esc(SD[r.tool]||r.tool),r.outcome==='success'?'نجح':esc(r.outcome),esc(PH[r.phase]||r.phase),esc(SZ[r.size]||r.size),esc(r.pages==='unknown'?'؟':r.pages),esc(r.device+' / '+r.os),esc(r.browser),esc(AP[r.app]||r.app),fmt(r.count)];}}));
  var il=d.idcard_layout||{{}},ilRows=[['فوق بعض',fmt(il.stacked||0)],['جنب بعض',fmt(il.side_by_side||0)]];
  table($('t-idcard-layout'),[['الترتيب'],['أوراق',1]],(il.stacked||il.side_by_side)?ilRows:[]);
  var fu=d.idcard_funnel||{{steps:{{}},warnings:{{}}}},st=fu.steps||{{}},ST=['upload','corners','preview','download'],up=st.upload||0;
  table($('t-idcard-funnel'),[['الخطوة'],['زيارات',1],['من اللي اختاروا صورة',1],['وقفوا هنا',1]],up?ST.map(function(k,i){{var v=st[k]||0,nx=i<ST.length-1?(st[ST[i+1]]||0):null;return [STEPN[k],fmt(v),pct(v,up),nx==null?'–':fmt(Math.max(0,v-nx))];}}):[]);
  var wa=fu.warnings||{{}},WR=['low_res','dark','blurry'].filter(function(k){{return wa[k];}});
  table($('t-idcard-warn'),[['تنبيه الصورة'],['زيارات',1],['من اللي خلّصوا الأركان',1]],WR.map(function(k){{return [WARNN[k],fmt(wa[k]),pct(wa[k],st.corners||0)];}}));
  table($('t-inapp'),[['الخطوة'],['أندرويد',1],['آيفون',1],['الكل',1]],(ia.steps.in_app_gate_shown||{{}}).total||(ia.steps.in_app_arrived||{{}}).total?iaRows:[]);
  var et=d.errors_by_tool||[];
  table($('t-errors-tool'),[['الأداة'],['الخطأ'],['عدد',1],['من أخطاء الأداة',1]],et.map(function(r){{return [esc(r.tool),ERRN[r.error]?esc(ERRN[r.error])+' <span class="note">('+esc(r.error)+')</span>':esc(r.error||'unknown'),fmt(r.count),pct(r.count,r.tool_errors)];}}));
  table($('t-errors'),[['الأداة / الخطأ'],['عدد',1]],d.errors.slice(0,10).map(function(r){{var k=r.key.split('|');return [esc(k[0])+' / '+(ERRN[k[1]]?esc(ERRN[k[1]])+' <span class="note">('+esc(k[1])+')</span>':esc(k[1])),fmt(r.value)];}}));
  var cs=d.countries.slice(0,15),rest=d.countries.slice(15).reduce(function(n,r){{return n+r.value;}},0);
  var crow=cs.map(function(r){{return [esc(country(r.key)),fmt(r.value),pct(r.value,tv)];}});if(rest)crow.push(['دول تانية ('+(d.countries.length-15)+')',fmt(rest),pct(rest,tv)]);
  table($('t-countries'),[['الدولة'],['زوار',1],['%',1]],crow);
  table($('t-devices'),[['الجهاز'],['زوار',1],['%',1]],d.devices.map(function(r){{return [esc(DEV[r.key]||r.key),fmt(r.value),pct(r.value,tv)];}}));
  $('period').textContent='المدة: '+d.from+' إلى '+d.to+' · مقارنة بـ '+d.previous.from+' إلى '+d.previous.to+(d.previous.until?' لحد '+d.previous.until:'')+(d.first_event_today?' · أول حدث النهارده '+d.first_event_today:'');}}
function load(q){{
  LASTQ=q;
  fetch('/stats/api/summary?'+q+'&compare='+CMP,{{credentials:'same-origin',cache:'no-store'}}).then(function(r){{
    if(r.status===401){{location.reload();return null;}}return r.json();}}).then(function(d){{if(d)render(d);}})
  .catch(function(){{$('period').textContent='الأرقام ما وصلتش. حدّث الصفحة.';}});}}
function pick(r){{
  Array.prototype.forEach.call(document.querySelectorAll('#filters [data-r]'),function(b){{b.className=b.getAttribute('data-r')===r?'on':'';}});
  $('custom').className=r==='custom'?'show':'';
  if(r!=='custom')load('range='+r);}}
document.getElementById('filters').addEventListener('click',function(e){{var r=e.target.getAttribute&&e.target.getAttribute('data-r');if(r)pick(r);}});
$('cmpbar').addEventListener('click',function(e){{var c=e.target.getAttribute&&e.target.getAttribute('data-c');if(!c||c===CMP)return;CMP=c;try{{localStorage.setItem('stats_compare',c);}}catch(x){{}}load(LASTQ);}});
$('apply').addEventListener('click',function(){{if($('from').value&&$('to').value)load('from='+$('from').value+'&to='+$('to').value);}});
pick('today');setInterval(function(){{var on=document.querySelector('#filters .on');if(on&&on.getAttribute('data-r')==='today')load('range=today');}},60000);
}})();
</script></body></html>"""
