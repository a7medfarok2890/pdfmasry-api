"""PDFMasry API — secure edition (patched 2026-08-03).

Adds three Day-1-audit fixes on top of the 2026-07-30 UUID+HMAC baseline:

  1. MIME magic-byte validation before running any subprocess.
     Wrong file type now returns 415 (or 400 for empty/corrupt) instead
     of leaking 500 from the underlying tool.

  2. Per-IP rate limiting via slowapi.
     Convert endpoints: 20/minute. Downloads: 60/minute.
     Global default: 120/hour.

  3. HEAD method on /api/download/{job_id}/{token}.
     Same headers as GET, no body. Fixes crawler / link-preview probes
     that previously got 405.

Every convert endpoint still:
  * stores files in <uploads>/<job_uuid>/  (per-job isolation)
  * returns a signed one-time download URL: /api/download/<job_id>/<token>
  * token = HMAC(secret, "<job_id>.<expiry>") with 1h TTL
  * uses the ORIGINAL filename only in Content-Disposition (RFC 5987)
  * emits Cache-Control: private, no-store on downloads
  * deletes the whole job dir after 1 hour via background task

Endpoints unchanged from the frontend's perspective:
  POST /api/{tool}     → 200 {"status":"success","download_url":"/api/download/..."}
  GET  /api/download/{job_id}/{token}   → file with proper headers
  HEAD /api/download/{job_id}/{token}   → same headers, no body
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import logging
import os
import io
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
import unicodedata
import uuid
import weakref
import zipfile
import zlib
from contextlib import asynccontextmanager
from urllib.parse import quote

from fastapi import (
    BackgroundTasks,
    FastAPI,
    File,
    Form,
    HTTPException,
    Request,
    Response,
    UploadFile,
)
from fastapi.exception_handlers import http_exception_handler
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address
from starlette.concurrency import run_in_threadpool

# --- استدعاء مكتبات أدوبي الحديثة (V4) ---
from adobe.pdfservices.operation.auth.service_principal_credentials import ServicePrincipalCredentials
from adobe.pdfservices.operation.pdf_services import PDFServices
from adobe.pdfservices.operation.pdf_services_media_type import PDFServicesMediaType
from adobe.pdfservices.operation.pdfjobs.jobs.export_pdf_job import ExportPDFJob
from adobe.pdfservices.operation.pdfjobs.params.export_pdf.export_pdf_params import ExportPDFParams
from adobe.pdfservices.operation.pdfjobs.params.export_pdf.export_pdf_target_format import ExportPDFTargetFormat
from adobe.pdfservices.operation.pdfjobs.result.export_pdf_result import ExportPDFResult

# ───────────────────────────────────────────────────────────────────────
# Result cache + usage tracking (Phase 1 of arch redesign, 2026-08-05)
# ───────────────────────────────────────────────────────────────────────
# Design goal: skip Adobe transactions when the same file was already
# converted recently. Also tracks Adobe usage per endpoint so the admin
# dashboard can show remaining monthly quota.
#
# Feature flag CACHE_ENABLED controls whether cache lookups happen — set
# to "false" (default) means the wrapper functions bypass entirely and
# behavior is identical to the pre-cache codebase. Rollback = env var.
import cache as pdf_cache
import cache_stats
import analytics
import docai
import docai_cache
import docai_usage
import stats_web
import text_table
import loop_watchdog
import xlsx_builder

CACHE_ENABLED = os.environ.get("CACHE_ENABLED", "false").lower() == "true"

# Bump this on Adobe SDK upgrades or format-changing config changes so
# stored cache entries invalidate automatically. Format: freeform tag.
ADOBE_PROVIDER_VERSION = "adobe-sdk-v4-2026-08"

# Monthly Adobe free tier — surfaced by /api/admin/cache-stats so the
# dashboard can compute remaining quota. Bump if the paid tier is purchased.
ADOBE_MONTHLY_QUOTA = int(os.environ.get("ADOBE_MONTHLY_QUOTA", "500"))

# Monthly Google Document AI free tier (1000 pages/mo per processor as of
# 2026 — one "transaction" here is one converted file, not one page).
# Surfaced by /api/admin/cache-stats the same way as the Adobe quota.
GOOGLE_DOCAI_MONTHLY_QUOTA = int(os.environ.get("GOOGLE_DOCAI_MONTHLY_QUOTA", "1000"))

# Admin token gates /api/admin/cache-stats. Missing token → endpoint 401s
# for everyone (fail closed, don't accidentally expose usage counters).
ADMIN_STATS_TOKEN = os.environ.get("ADMIN_STATS_TOKEN")

# Railway keeps whatever the process writes to stdout as the deploy logs.
log = logging.getLogger("pdfmasry")
if not log.handlers:
    _handler = logging.StreamHandler(sys.stdout)
    _handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s [pdfmasry] %(message)s"))
    log.addHandler(_handler)
    log.setLevel(logging.INFO)
    log.propagate = False

# The private counter's beacon (/api/hit) must not leave a trace of who
# sent it: no access-log line at all for that path. (uvicorn sets up its
# loggers before importing this module, so the filter stays in place.)
class _DropAnalyticsBeacon(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return "/api/hit" not in record.getMessage()


logging.getLogger("uvicorn.access").addFilter(_DropAnalyticsBeacon())

# ───────────────────────────────────────────────────────────────────────
# Rate limiter — one bucket per visitor, not one for the whole site
# ───────────────────────────────────────────────────────────────────────
# slowapi's get_remote_address returns the TCP peer. On Railway that peer is
# Railway's own edge proxy, and uvicorn only trusts forwarding headers from
# 127.0.0.1 by default, so every visitor shared one bucket: 20 conversions a
# minute for the whole site. Railway's edge sets X-Real-IP to the client
# address it saw. We read that header instead of trusting X-Forwarded-For with
# --forwarded-allow-ips='*': uvicorn then uses the LEFT-most X-Forwarded-For
# entry, which the client writes itself, so anyone could dodge the limit by
# sending a new fake address with each request.
CLIENT_IP_HEADER = os.environ.get("CLIENT_IP_HEADER", "x-real-ip").strip().lower()
_client_ip_logged = False


def _client_ip(request: Request) -> str:
    global _client_ip_logged
    raw = request.headers.get(CLIENT_IP_HEADER, "") if CLIENT_IP_HEADER else ""
    candidate = raw.split(",")[0].strip()
    if not _client_ip_logged:
        # One line per process, no addresses: enough to confirm from the
        # Railway logs which headers the edge actually sends.
        _client_ip_logged = True
        xff = request.headers.get("x-forwarded-for", "")
        log.info(
            "client-ip: %s present=%s, x-forwarded-for entries=%d",
            CLIENT_IP_HEADER or "(none)",
            bool(candidate),
            len([h for h in xff.split(",") if h.strip()]),
        )
    if candidate:
        try:
            return str(ipaddress.ip_address(candidate))
        except ValueError:
            pass
    return get_remote_address(request)


limiter = Limiter(key_func=_client_ip, default_limits=["120/hour", "60/minute"])

UPLOAD_DIR = "./temp_files"
os.makedirs(UPLOAD_DIR, exist_ok=True)

# ───────────────────────────────────────────────────────────────────────
# Expired job cleanup that survives restarts
# ───────────────────────────────────────────────────────────────────────
# Each job is also deleted by a per-request asyncio.sleep(1h) task, but that
# lives only in memory: a restart (deploy, crash, the event-loop watchdog)
# drops it and the user's files stay on disk. This sweep runs at boot and
# every 10 minutes, and removes any job untouched for longer than its TTL.
# A job dir's mtime moves when its output is written, which is also when the
# 1-hour download token is issued, so nothing reachable is ever removed.
SWEEP_INTERVAL_SECONDS = int(os.environ.get("SWEEP_INTERVAL_SECONDS", "600"))


def _sweep_stale_jobs(now: float | None = None) -> int:
    now = time.time() if now is None else now
    removed = 0
    try:
        names = os.listdir(UPLOAD_DIR)
    except OSError:
        return 0
    for name in names:
        path = os.path.join(UPLOAD_DIR, name)
        try:
            if now - os.path.getmtime(path) <= JOB_TTL_SECONDS:
                continue
            if os.path.isdir(path) and not os.path.islink(path):
                shutil.rmtree(path, ignore_errors=True)
            else:
                os.remove(path)
            removed += 1
        except OSError:
            continue
    return removed


def _sweep_once() -> None:
    removed = _sweep_stale_jobs()
    if removed:
        log.info("cleanup: removed %d expired job(s)", removed)
    if CACHE_ENABLED:
        try:
            expired = pdf_cache.sweep_expired()
            if expired:
                log.info("cleanup: removed %d expired cache entr(ies)", expired)
        except Exception:
            log.exception("cleanup: cache sweep failed")


async def _sweep_forever() -> None:
    while True:
        await asyncio.sleep(SWEEP_INTERVAL_SECONDS)
        try:
            await run_in_threadpool(_sweep_once)
        except Exception:
            log.exception("cleanup: sweep failed")


def _assert_writable(directory: str) -> None:
    # The container runs as a non-root user. If a Railway volume (root-owned)
    # is ever mounted here, every upload would fail while /health stayed
    # green. Failing at boot makes the deploy fail instead, so Railway keeps
    # the previous deployment serving.
    os.makedirs(directory, exist_ok=True)
    probe = os.path.join(directory, f".write-probe-{os.getpid()}")
    with open(probe, "wb") as fh:
        fh.write(b"ok")
    os.remove(probe)


async def _analytics_forever():
    """Hourly: roll finished days up and delete raw events past 90 days."""
    while True:
        a = analytics.get()
        if a is not None:
            try:
                await run_in_threadpool(a.maintain)
            except Exception as exc:
                log.warning("analytics: maintenance failed (%s)", type(exc).__name__)
        await asyncio.sleep(3600)


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    _assert_writable(UPLOAD_DIR)
    if CACHE_ENABLED:
        _assert_writable(pdf_cache.CACHE_DIR)
    await run_in_threadpool(_sweep_once)
    sweeper = asyncio.create_task(_sweep_forever()) if SWEEP_INTERVAL_SECONDS > 0 else None
    if analytics.get() is None:
        await run_in_threadpool(analytics.init)
    analytics_task = asyncio.create_task(_analytics_forever())
    watchdog = None
    if loop_watchdog.STALL_SECONDS > 0:
        watchdog = loop_watchdog.EventLoopWatchdog(loop_watchdog.STALL_SECONDS)
        watchdog.start()
    try:
        yield
    finally:
        analytics_task.cancel()
        if sweeper is not None:
            sweeper.cancel()
        if watchdog is not None:
            watchdog.stop()


# Interactive docs list every endpoint and parameter; off in production
# unless ENABLE_API_DOCS=true.
_API_DOCS = os.environ.get("ENABLE_API_DOCS", "false").lower() == "true"

app = FastAPI(
    title="PDFMasry API Complete",
    version="5.1-secure",
    lifespan=_lifespan,
    docs_url="/docs" if _API_DOCS else None,
    redoc_url="/redoc" if _API_DOCS else None,
    openapi_url="/openapi.json" if _API_DOCS else None,
)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
stats_web.register(app, _client_ip)

GENERIC_ERROR_DETAIL = "حدث خطأ أثناء معالجة الملف. أعد المحاولة بعد قليل."


def _public_detail(detail) -> str:
    # Some 5xx messages end with the raw exception in parentheses, e.g.
    # "تعذّر تحويل الملف إلى Word — ربما الملف تالف أو مشفَّر. (<library error>)".
    # Visitors get the Arabic part only; the full text goes to the logs.
    if not isinstance(detail, str) or not detail.strip():
        return GENERIC_ERROR_DETAIL
    # Our own message whose (token) the site reads (a fixed text, no library error in it).
    if detail in PUBLIC_5XX_DETAILS:
        return detail
    public = detail.split("(", 1)[0].strip()
    return public or GENERIC_ERROR_DETAIL


@app.exception_handler(HTTPException)
async def _http_error(request: Request, exc: HTTPException):
    if exc.status_code >= 500:
        log.error("%s %s -> %d: %s", request.method, request.url.path, exc.status_code, exc.detail)
        exc = HTTPException(exc.status_code, detail=_public_detail(exc.detail), headers=exc.headers)
    return await http_exception_handler(request, exc)


@app.exception_handler(Exception)
async def _unhandled_error(request: Request, exc: Exception):
    log.error("%s %s -> unhandled %r", request.method, request.url.path, exc, exc_info=exc)
    return JSONResponse({"detail": GENERIC_ERROR_DETAIL}, status_code=500)


# Only the real site may call this API from a browser. Staging or local dev
# can be added per environment: CORS_EXTRA_ORIGINS=https://a.example,https://b.example
CORS_ORIGINS = ["https://pdfmasry.com", "https://www.pdfmasry.com"] + [
    o.strip() for o in os.environ.get("CORS_EXTRA_ORIGINS", "").split(",") if o.strip()
]
# Netlify deploy previews of the site's pull requests, and nothing else on
# netlify.app: https://deploy-preview-<PR number>--pdfmasry-staging.netlify.app
# Starlette matches this against the whole Origin (fullmatch).
CORS_PREVIEW_ORIGIN_REGEX = r"^https://deploy-preview-[0-9]+--pdfmasry-staging\.netlify\.app$"
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_origin_regex=CORS_PREVIEW_ORIGIN_REGEX,
    allow_credentials=False,  # the site sends no cookies or auth to this API
    allow_methods=["GET", "POST", "HEAD"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition"],
)

# Secret used to sign download tokens. Set DOWNLOAD_SECRET on Railway.
# A missing secret still boots the server (falls back to a random per-boot
# value) — but tokens generated by one boot cannot be verified by another.
DOWNLOAD_SECRET = os.environ.get("DOWNLOAD_SECRET") or secrets.token_urlsafe(32)
DOWNLOAD_TOKEN_TTL_SECONDS = 60 * 60  # 1 hour
JOB_TTL_SECONDS = 60 * 60             # cleanup after 1 hour
MAX_UPLOAD_BYTES = 50 * 1024 * 1024   # 50 MB — matches frontend claim

# Every conversion below is CPU-bound or a subprocess. Run directly inside an
# `async def` route, it froze uvicorn's single event loop for the whole
# conversion — confirmed: /health took 91s to answer while one 120-page PDF
# converted, which Railway surfaces as "upstream error" and which leaves every
# other user's upload stuck behind it. Kept below the frontend's 60s abort so
# the user sees this server's message rather than a generic network error.
CONVERSION_TIMEOUT_SECONDS = int(os.environ.get("CONVERSION_TIMEOUT_SECONDS", "55"))
CONVERSION_TIMEOUT_DETAIL = (
    "استغرقت معالجة الملف وقتاً أطول من المسموح. جرّب ملفاً أصغر أو أعد المحاولة بعد قليل."
)


# At most this many conversions run at once; the rest wait their turn, and
# the wait counts against the same 55s budget. Without a cap, a burst of
# uploads starts that many LibreOffice / Ghostscript / pdf2docx jobs together
# and the container runs out of memory, taking every request down with it.
MAX_CONCURRENT_CONVERSIONS = max(1, int(os.environ.get("MAX_CONCURRENT_CONVERSIONS", "4")))

# Document AI gets part of the budget, not all of it: when it's slow or down
# the self-hosted engine still needs time to run as the fallback. Its own
# 60s default was longer than the whole 55s budget, so a slow Document AI
# call always ended in a 504 and the fallback never ran.
DOCAI_FALLBACK_RESERVE_SECONDS = 15
docai.DOCAI_TIMEOUT_SECONDS = max(
    5, min(docai.DOCAI_TIMEOUT_SECONDS, CONVERSION_TIMEOUT_SECONDS - DOCAI_FALLBACK_RESERVE_SECONDS)
)
docai.FALLBACK_RESERVE_SECONDS = DOCAI_FALLBACK_RESERVE_SECONDS

_slots_by_loop: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore]" = (
    weakref.WeakKeyDictionary()
)
_thread_deadline = threading.local()


def _conversion_slots() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    slots = _slots_by_loop.get(loop)
    if slots is None:
        slots = _slots_by_loop[loop] = asyncio.Semaphore(MAX_CONCURRENT_CONVERSIONS)
    return slots


def _remaining_seconds() -> float:
    deadline = getattr(_thread_deadline, "value", None)
    if deadline is None:
        return float(CONVERSION_TIMEOUT_SECONDS)
    return max(0.5, deadline - time.monotonic())


# Document AI calls share this request's budget (see docai.remaining_seconds).
docai.remaining_seconds = _remaining_seconds


async def _run_blocking(func, *args, **kwargs):
    deadline = time.monotonic() + CONVERSION_TIMEOUT_SECONDS
    slots = _conversion_slots()

    # Wait for a free slot. asyncio.wait (not wait_for) so a slot granted at
    # the very moment the wait times out is handed back instead of leaked.
    acquire = asyncio.ensure_future(slots.acquire())
    done, _ = await asyncio.wait({acquire}, timeout=CONVERSION_TIMEOUT_SECONDS)
    if not done:
        acquire.cancel()
        try:
            await acquire
        except asyncio.CancelledError:
            pass
        else:
            slots.release()
        log.warning("busy: no free conversion slot within %ss", CONVERSION_TIMEOUT_SECONDS)
        raise HTTPException(status_code=504, detail=CONVERSION_TIMEOUT_DETAIL)

    def call():
        _thread_deadline.value = deadline
        try:
            return func(*args, **kwargs)
        finally:
            _thread_deadline.value = None

    try:
        task = asyncio.ensure_future(run_in_threadpool(call))
    except BaseException:
        slots.release()
        raise

    def finished(t: asyncio.Future) -> None:
        # The slot is held until the work really ends, not until the request
        # gives up on it: a timed-out pdf2docx thread keeps using CPU and
        # memory (Python can't kill a thread), so it must keep counting.
        slots.release()
        if not t.cancelled():
            t.exception()  # mark retrieved; the request already got its 504

    task.add_done_callback(finished)
    try:
        return await asyncio.wait_for(
            asyncio.shield(task), timeout=max(0.0, deadline - time.monotonic())
        )
    except (asyncio.TimeoutError, subprocess.TimeoutExpired):
        raise HTTPException(status_code=504, detail=CONVERSION_TIMEOUT_DETAIL)


def _describe_failure(exc: BaseException) -> str:
    if isinstance(exc, subprocess.CalledProcessError):
        stderr = (exc.stderr or b"")
        if isinstance(stderr, bytes):
            stderr = stderr.decode("utf-8", "replace")
        return f"{os.path.basename(str(exc.cmd[0]))} exited {exc.returncode}: {stderr.strip()[-500:]}"
    return repr(exc)


def _qpdf_requires_password(path: str) -> int:
    """qpdf --requires-password exit code: 0 needs a password to open,
    2 not encrypted, 3 encrypted but opens without one."""
    return subprocess.run(
        ["qpdf", "--requires-password", path], capture_output=True, timeout=_remaining_seconds()
    ).returncode


def _run_cmd(cmd: list[str], env: dict | None = None) -> None:
    # Own process group, so a timeout kills the whole tree: `libreoffice` is
    # a launcher script whose real worker (soffice.bin) would otherwise keep
    # running, and keep its memory, after the request has given up.
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
        env=env,
    )
    try:
        out, err = proc.communicate(timeout=_remaining_seconds())
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.communicate()
        raise
    if proc.returncode != 0:
        raise subprocess.CalledProcessError(proc.returncode, cmd, out, err)

# ───────────────────────────────────────────────────────────────────────
# MIME validation — magic bytes only, no reliance on filename extension
# ───────────────────────────────────────────────────────────────────────
# Accepted magic byte signatures per tool family.
MAGIC_PDF = b"%PDF-"
MAGIC_ZIP = b"PK\x03\x04"          # DOCX, XLSX, PPTX (Office 2007+)
MAGIC_OLE = b"\xd0\xcf\x11\xe0"    # DOC, XLS, PPT (Office 97-2003)
MAGIC_RTF = b"{\\rtf"              # RTF, often saved with a .doc name

# What many systems and sites export as "Word" or "Excel": a web page or Office 2003 XML
# with a .doc / .xls name. LibreOffice opens them by their content.
_MARKUP_SIGNS = (b"<html", b"<!doctype html", b"<w:worddocument", b"progid=\"word.document\"",
                 b"progid=\"excel.sheet\"", b"<workbook", b"urn:schemas-microsoft-com:office")


# PDF readers open a file whose "%PDF-" header comes after a few stray bytes
# (some sites and scanners prepend them); the spec's readers look in the
# first 1024 bytes. We do the same, then drop those bytes (see _validate_input).
PDF_HEADER_WINDOW = 1024


def _pdf_header_offset(path: str) -> int:
    """Where "%PDF-" starts in the first 1024 bytes, or -1."""
    try:
        with open(path, "rb") as f:
            head = f.read(PDF_HEADER_WINDOW)
    except (OSError, IOError):
        return -1
    return head.find(MAGIC_PDF)


def _detect_magic(path: str) -> str:
    """Return a canonical family name based on the first few bytes,
    or empty string if unrecognised. We only need to distinguish the
    types this API accepts.
    """
    try:
        with open(path, "rb") as f:
            head = f.read(8)
    except (OSError, IOError):
        return ""
    if head.startswith(MAGIC_PDF) or _pdf_header_offset(path) > 0:
        return "pdf"
    if head.startswith(MAGIC_ZIP):
        return "office_zip"     # docx/xlsx/pptx — distinguish later per endpoint
    if head.startswith(MAGIC_OLE):
        return "office_ole"     # doc/xls/ppt legacy
    if head.startswith(MAGIC_RTF):
        return "rtf"
    if _is_office_markup(path):
        return "markup"
    return ""


def _is_office_markup(path: str) -> bool:
    """A web page or Office 2003 XML document (what "Save as Word" on many systems writes)."""
    try:
        with open(path, "rb") as f:
            head = f.read(4096)
    except OSError:
        return False
    text = head.lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if text.startswith(b"\xff\xfe") or text.startswith(b"\xfe\xff"):
        # UTF-16 (Word's "Web page" can be saved so): look at it without the zero bytes.
        text = text[2:].replace(b"\x00", b"").lstrip()
    return text.startswith(b"<") and any(sign in text for sign in _MARKUP_SIGNS)


def _validate_input(path: str, allowed_families: set[str]) -> None:
    """Raise HTTPException if the file at `path` isn't in `allowed_families`.
    Files that don't match any known magic → 415.
    Empty files → 400.
    """
    try:
        size = os.path.getsize(path)
    except OSError:
        size = 0
    if size == 0:
        raise HTTPException(status_code=400, detail="الملف فارغ")
    family = _detect_magic(path)
    if not family:
        raise HTTPException(
            status_code=415,
            detail="نوع الملف غير مدعوم — تأكد إن الملف حقيقي وسليم",
        )
    if family not in allowed_families:
        # Name what it is, so the site can point to the right tool (the token in brackets).
        kind = _office_kind(path) if family in ("office_zip", "office_ole") else ""
        token = {"word": " (word_file)", "excel": " (excel_file)", "powerpoint": " (powerpoint_file)"}.get(kind, "")
        raise HTTPException(
            status_code=415,
            detail="نوع الملف لا يتوافق مع هذه الأداة" + token,
        )
    if family == "office_zip":
        _validate_office_zip(path)
    if family == "pdf":
        offset = _pdf_header_offset(path)
        if offset > 0:
            _strip_leading_bytes(path, offset)


def _office_kind(path: str) -> str:
    """word / excel / powerpoint for an Office 2007+ (ZIP) file, from its parts; "" otherwise."""
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
    except Exception:
        return ""
    if any(n.startswith("word/") for n in names):
        return "word"
    if any(n.startswith("xl/") for n in names):
        return "excel"
    if any(n.startswith("ppt/") for n in names):
        return "powerpoint"
    return ""


OFFICE_PASSWORD_DETAIL = "الملف محمي بكلمة سر، فمش هينفع يتحوّل. افتحه واشيل كلمة السر واحفظه، وبعدين ارفعه تاني. (password_protected)"


def _office_encrypted(path: str) -> bool:
    """An Office file saved with a password: Office 2007+ keeps it in an OLE container whose
    streams are named EncryptedPackage / EncryptionInfo (the names are in the file, UTF-16)."""
    marks = ("EncryptedPackage".encode("utf-16-le"), "EncryptionInfo".encode("utf-16-le"))
    try:
        with open(path, "rb") as f:
            while True:
                block = f.read(4 * 1024 * 1024)
                if not block:
                    return False
                if any(m in block for m in marks):
                    return True
                if len(block) < 4 * 1024 * 1024:
                    return False
                f.seek(-64, os.SEEK_CUR)  # a name cut between two blocks
    except OSError:
        return False


def _markup_is_html(path: str) -> bool:
    with open(path, "rb") as f:
        head = f.read(4096).lower().replace(b"\x00", b"")
    return b"<html" in head or b"<!doctype html" in head


# In a web page: anything that would load a file or reach the network when LibreOffice opens it
# (frames, objects, scripts, style sheets, and src/href pointing anywhere but the page itself).
_PAIRED_OPEN = re.compile(rb"<(script|iframe|object|applet|frameset)\b", re.IGNORECASE)


def _drop_paired_tags(data: bytes) -> bytes:
    """Removes <script>…</script> and the like with what is inside them, in one pass (a tag
    left open is dealt with by _SINGLE_TAGS, and never makes this scan the rest again)."""
    low = data.lower()
    out, pos, no_close_after = [], 0, {}
    for m in _PAIRED_OPEN.finditer(data):
        if m.start() < pos:
            continue
        name = m.group(1).lower()
        end = -1 if no_close_after.get(name, len(data) + 1) <= m.start() else low.find(b"</" + name, m.end())
        if end < 0:
            no_close_after[name] = m.start()
            continue
        close = low.find(b">", end)
        out.append(data[pos:m.start()])
        pos = len(data) if close < 0 else close + 1
    out.append(data[pos:])
    return b"".join(out)
_SINGLE_TAGS = re.compile(rb"<(?:script|iframe|object|applet|frameset|frame|embed|link|base)\b[^>]{0,4096}>?"
                          rb"|<meta\b[^>]{0,4096}?http-equiv\s*=\s*[\"']?refresh[^>]{0,4096}>", re.IGNORECASE)
_EXTERNAL_ATTRS = re.compile(rb"""\s(?:src|href|data|background|lowsrc|dynsrc|poster)\s*=\s*(?:"(?!data:|#)[^"]{0,4096}"|'(?!data:|#)[^']{0,4096}'|(?!["'#]|data:)[^\s>]{1,4096})""",
                             re.IGNORECASE)
# CSS: url(…) and @import are broken by a rename (an unknown function is ignored), not matched
# to their end, so the pass stays linear on any input.
_CSS_URL = re.compile(rb"\burl\s*\((?!\s*['\"]?data:)|@import\b", re.IGNORECASE)


def _strip_external_references(path: str) -> None:
    with open(path, "rb") as f:
        data = f.read()
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        data = data.decode("utf-16", errors="replace").encode("utf-8")
        data = re.sub(rb"(charset|encoding)\s*=\s*([\"']?)utf-16(le|be)?", rb"\1=\2utf-8", data, flags=re.IGNORECASE)
    data = _drop_paired_tags(data)
    data = _SINGLE_TAGS.sub(b"", data)
    data = _EXTERNAL_ATTRS.sub(b"", data)
    data = _CSS_URL.sub(b"x-blocked(", data)
    with open(path, "wb") as f:
        f.write(data)


def _strip_leading_bytes(path: str, offset: int) -> None:
    """Drops the stray bytes before "%PDF-". They were put in front of a finished
    PDF, so its internal byte offsets count from the header: without them the
    file is a normal PDF for every engine (Document AI, pdf2docx, qpdf)."""
    tmp = path + ".hdr"
    with open(path, "rb") as src, open(tmp, "wb") as dst:
        src.seek(offset)
        shutil.copyfileobj(src, dst, 1024 * 1024)
    os.replace(tmp, path)
    log.info("pdf header found at byte %d: the bytes before it were dropped", offset)


# ───────────────────────────────────────────────────────────────────────
# Office (ZIP) validation — a real document, and no decompression bomb
# ───────────────────────────────────────────────────────────────────────
# "PK\x03\x04" only says "some ZIP". LibreOffice would then inflate whatever
# is inside: a 50 MB upload can expand to many GB and fill the disk or the
# memory of the whole container. Every member is inflated here, streamed and
# counted, so the limit holds even when the ZIP headers lie about sizes.
MAX_OFFICE_ENTRIES = 10_000
MAX_OFFICE_UNCOMPRESSED_BYTES = 300 * 1024 * 1024
OFFICE_MAIN_PARTS = {"word/document.xml", "xl/workbook.xml", "ppt/presentation.xml"}
OFFICE_CORRUPT_DETAIL = "الملف تالف أو ليس مستند Office صالحاً"
OFFICE_TOO_BIG_DETAIL = "محتوى المستند بعد فك ضغطه أكبر من المسموح"


def _validate_office_zip(path: str) -> None:
    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError, EOFError):
        raise HTTPException(status_code=415, detail=OFFICE_CORRUPT_DETAIL)
    try:
        with zf:
            infos = zf.infolist()
            if len(infos) > MAX_OFFICE_ENTRIES:
                raise HTTPException(status_code=413, detail=OFFICE_TOO_BIG_DETAIL)
            names = set()
            for info in infos:
                name = info.filename.replace("\\", "/")
                if name.startswith("/") or ".." in name.split("/") or re.match(r"^[A-Za-z]:", name):
                    raise HTTPException(status_code=415, detail=OFFICE_CORRUPT_DETAIL)
                names.add(name)
            is_odf = "mimetype" in names and "content.xml" in names and \
                zf.open("mimetype").read(64).startswith(b"application/vnd.oasis.opendocument.")
            if not is_odf and ("[Content_Types].xml" not in names or not names & OFFICE_MAIN_PARTS):
                raise HTTPException(status_code=415, detail="نوع الملف لا يتوافق مع هذه الأداة")
            budget = MAX_OFFICE_UNCOMPRESSED_BYTES
            for info in infos:
                if info.is_dir():
                    continue
                with zf.open(info) as member:
                    while True:
                        chunk = member.read(1024 * 1024)
                        if not chunk:
                            break
                        budget -= len(chunk)
                        if budget < 0:
                            raise HTTPException(status_code=413, detail=OFFICE_TOO_BIG_DETAIL)
    except HTTPException:
        raise
    except (zipfile.BadZipFile, zlib.error, EOFError, OSError, RuntimeError, NotImplementedError, ValueError):
        # Bad CRC, truncated data, encrypted members, unknown compression.
        raise HTTPException(status_code=415, detail=OFFICE_CORRUPT_DETAIL)


# ───────────────────────────────────────────────────────────────────────
# Security helpers — UUID job dirs, signed tokens, sanitized names
# ───────────────────────────────────────────────────────────────────────

def _new_job_id() -> str:
    """32 hex chars, 128 bits of entropy — unguessable."""
    return uuid.uuid4().hex


def _job_dir(job_id: str) -> str:
    return os.path.join(UPLOAD_DIR, job_id)


def _sign(payload: str) -> str:
    return hmac.new(
        DOWNLOAD_SECRET.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _make_token(job_id: str) -> str:
    expiry = int(time.time()) + DOWNLOAD_TOKEN_TTL_SECONDS
    sig = _sign(f"{job_id}.{expiry}")
    return f"{expiry}.{sig}"


def _verify_token(job_id: str, token: str) -> bool:
    try:
        expiry_str, sig = token.split(".", 1)
        expiry = int(expiry_str)
    except (ValueError, AttributeError):
        return False
    if time.time() > expiry:
        return False
    expected = _sign(f"{job_id}.{expiry}")
    return hmac.compare_digest(sig, expected)


def _sanitize_filename(name: str) -> str:
    """Safe display filename for Content-Disposition. Storage uses UUID."""
    name = os.path.basename(name or "file")
    name = re.sub(r"[\x00-\x1f\x7f/\\:*?\"<>|]+", "_", name)
    name = unicodedata.normalize("NFC", name).strip(" .")
    if not name:
        name = "file"
    return name[:120]


def _content_disposition(download_name: str) -> str:
    ascii_fallback = re.sub(r"[^A-Za-z0-9._-]+", "_", download_name) or "file"
    quoted = quote(download_name, safe="")
    return f'attachment; filename="{ascii_fallback}"; filename*=UTF-8\'\'{quoted}'


async def _save_upload_to_job(file: UploadFile, allowed_families: set[str]) -> tuple[str, str, str]:
    """Create a fresh job dir, save upload as input.bin, validate its magic
    bytes against `allowed_families`. On rejection the job dir is cleaned
    up and an HTTPException is raised.

    Returns (job_id, job_dir, sanitized_original_name) on success.
    """
    job_id = _new_job_id()
    jdir = _job_dir(job_id)
    os.makedirs(jdir, exist_ok=True)
    input_path = os.path.join(jdir, "input.bin")
    total = 0
    try:
        with open(input_path, "wb") as buffer:
            # Stream in chunks so we can enforce size cap without loading
            # the whole file into memory.
            while True:
                chunk = await file.read(1024 * 1024)  # 1 MB
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_UPLOAD_BYTES:
                    buffer.close()
                    shutil.rmtree(jdir, ignore_errors=True)
                    raise HTTPException(
                        status_code=413,
                        detail="حجم الملف يتجاوز الحد المسموح (50 ميجابايت)",
                    )
                buffer.write(chunk)
        # Off the event loop: inflating a large Office file takes a moment.
        await run_in_threadpool(_validate_input, input_path, allowed_families)
    except HTTPException:
        shutil.rmtree(jdir, ignore_errors=True)
        raise
    except Exception:
        log.exception("upload %s: could not be received", job_id)
        shutil.rmtree(jdir, ignore_errors=True)
        raise HTTPException(status_code=500, detail="فشل استقبال الملف. أعد المحاولة.")

    return job_id, jdir, _sanitize_filename(file.filename or "file")


def _make_response(job_id: str, output_path: str, download_name: str, media_type: str) -> dict:
    """Move the produced file to <job_dir>/output.bin (canonical name),
    write meta so download endpoint knows the display name + type.
    """
    jdir = _job_dir(job_id)
    canonical = os.path.join(jdir, "output.bin")
    if os.path.abspath(output_path) != os.path.abspath(canonical):
        shutil.move(output_path, canonical)
    with open(os.path.join(jdir, "meta.txt"), "w", encoding="utf-8") as f:
        f.write(f"{media_type}\n{download_name}\n")
    return {
        "status": "success",
        "download_url": f"/api/download/{job_id}/{_make_token(job_id)}",
        "expires_in": DOWNLOAD_TOKEN_TTL_SECONDS,
    }


async def _delete_job_after_delay(job_id: str, delay_seconds: int = JOB_TTL_SECONDS):
    await asyncio.sleep(delay_seconds)
    jdir = _job_dir(job_id)
    if os.path.exists(jdir):
        shutil.rmtree(jdir, ignore_errors=True)

# ───────────────────────────────────────────────────────────────────────
# 1. المحرك الأساسي لأدوبي (Adobe V4) للتحويل العربي الدقيق
# ───────────────────────────────────────────────────────────────────────
def process_pdf_adobe_v4(input_path: str, output_path: str, target_format):
    client_id = os.getenv("ADOBE_CLIENT_ID")
    client_secret = os.getenv("ADOBE_CLIENT_SECRET")

    if not client_id or not client_secret:
        raise Exception("مفاتيح أدوبي غير موجودة في بيئة Railway")

    credentials = ServicePrincipalCredentials(client_id=client_id, client_secret=client_secret)
    pdf_services = PDFServices(credentials=credentials)

    with open(input_path, 'rb') as f:
        input_stream = f.read()
    input_asset = pdf_services.upload(input_stream=input_stream, mime_type=PDFServicesMediaType.PDF)

    export_pdf_params = ExportPDFParams(target_format=target_format)
    export_pdf_job = ExportPDFJob(input_asset=input_asset, export_pdf_params=export_pdf_params)

    location = pdf_services.submit(export_pdf_job)
    pdf_services_response = pdf_services.get_job_result(location, ExportPDFResult)

    result_asset = pdf_services_response.get_result().get_asset()
    stream_asset = pdf_services.get_content(result_asset)

    with open(output_path, "wb") as output_file:
        output_file.write(stream_asset.get_input_stream())

# ───────────────────────────────────────────────────────────────────────
# 2. Health + secure download (GET + HEAD)
# ───────────────────────────────────────────────────────────────────────
@app.get("/")
def health_check():
    return {"status": "PDFMasry API is running with ALL Server Tools!", "version": app.version}


@app.get("/health")
def health():
    # "analytics" says only where the private counter keeps its data
    # (postgres / temporary / off), so a deploy can be checked without the
    # Railway logs. No counts, nothing about visitors.
    a = analytics.get()
    storage = "off" if a is None else ("postgres" if a.store.persistent else "temporary")
    return {"status": "ok", "analytics": storage}


# ───────────────────────────────────────────────────────────────────────
# Admin: cache + Adobe usage stats
# ───────────────────────────────────────────────────────────────────────
# Behind a shared secret env var. No user data, no filenames — just
# counters. Fail closed: if ADMIN_STATS_TOKEN is unset, endpoint 401s
# for everyone.

@app.get("/api/docai-usage")
def docai_usage_days():
    """Document AI pages per Cairo day, newest first: counts only (no file,
    no visitor). The daily production check reads yesterday's Form Parser
    pages from here and raises an issue above 100."""
    return {"days": docai_usage.last_days(8), "selective_form": docai.SELECTIVE_FORM,
            "daily_form_page_cap": docai.DAILY_FORM_PAGE_CAP or None}


@app.get("/api/admin/cache-stats")
def admin_cache_stats(request: Request):
    """Returns cache hit rates + Adobe monthly usage. Requires admin token
    passed either as ``?token=`` query param or ``X-Admin-Token`` header.

    Response shape is documented in cache_stats.snapshot(). Safe to poll
    from a dashboard; O(1) work regardless of cache size.
    """
    if not ADMIN_STATS_TOKEN:
        raise HTTPException(status_code=401, detail="Admin stats endpoint not configured")
    supplied = request.query_params.get("token") or request.headers.get("X-Admin-Token", "")
    if not hmac.compare_digest(supplied, ADMIN_STATS_TOKEN):
        raise HTTPException(status_code=401, detail="Invalid admin token")
    return {
        "cache_enabled": CACHE_ENABLED,
        "adobe_provider_version": ADOBE_PROVIDER_VERSION,
        "docai_provider_version": docai.DOCAI_PROVIDER_VERSION,
        "docai_configured": docai.is_configured(),
        "counters": cache_stats.snapshot(
            monthly_quota=ADOBE_MONTHLY_QUOTA,
            docai_monthly_quota=GOOGLE_DOCAI_MONTHLY_QUOTA,
        ),
        "cache_health": pdf_cache.stats(),
    }


def _build_download_headers(job_id: str, token: str) -> tuple[dict, str, str, str] | JSONResponse:
    """Shared validation + header prep for both GET and HEAD download.
    Returns (headers, media_type, download_name, output_path) on success,
    or a JSONResponse to send directly on error.
    """
    if not re.fullmatch(r"[a-f0-9]{32}", job_id):
        return JSONResponse({"detail": "Not found"}, status_code=404)
    if not _verify_token(job_id, token):
        return JSONResponse({"detail": "Invalid or expired link"}, status_code=403)

    jdir = _job_dir(job_id)
    output = os.path.join(jdir, "output.bin")
    meta_path = os.path.join(jdir, "meta.txt")
    if not os.path.isfile(output) or not os.path.isfile(meta_path):
        return JSONResponse({"detail": "File not found or already deleted"}, status_code=404)

    with open(meta_path, "r", encoding="utf-8") as f:
        lines = f.read().splitlines()
    media_type = lines[0] if lines else "application/octet-stream"
    download_name = lines[1] if len(lines) > 1 else "download"

    headers = {
        "Content-Disposition": _content_disposition(download_name),
        "Cache-Control": "private, no-store",
        "Pragma": "no-cache",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
    }
    return headers, media_type, download_name, output


@app.get("/api/download/{job_id}/{token}")
@limiter.limit("60/minute")
def download_file(job_id: str, token: str, request: Request):
    result = _build_download_headers(job_id, token)
    if isinstance(result, JSONResponse):
        return result
    headers, media_type, _download_name, output = result
    response = FileResponse(output, media_type=media_type)
    for k, v in headers.items():
        response.headers[k] = v
    return response


@app.head("/api/download/{job_id}/{token}")
@limiter.limit("60/minute")
def head_download_file(job_id: str, token: str, request: Request):
    """HEAD variant: same headers as GET, no body.
    Some clients (link previewers, crawlers, download managers) probe with
    HEAD before GET. Without this handler they got 405 Method Not Allowed.
    """
    result = _build_download_headers(job_id, token)
    if isinstance(result, JSONResponse):
        return result
    headers, media_type, _download_name, output = result
    # Report actual file size so range requests and progress bars work.
    try:
        size = os.path.getsize(output)
    except OSError:
        size = 0
    headers["Content-Length"] = str(size)
    headers["Content-Type"] = media_type
    return Response(status_code=200, headers=headers)


# ───────────────────────────────────────────────────────────────────────
# 3. مسارات تحويل PDF → Office (اللغة العربية) — accept PDF only
# ───────────────────────────────────────────────────────────────────────
# Provider routing (2026-08 emergency fix):
#   Adobe PDF Services' free monthly quota (500 tx) got exhausted in
#   production, so every user request was returning 500 from the SDK.
#   We now route through LibreOffice by default — self-hosted, unlimited,
#   already on the Railway image (used for Word→PDF the other direction).
#   Adobe path is kept as an opt-in via USE_ADOBE=true env var for the
#   day the paid tier is turned on; the cache layer still fronts either
#   provider transparently.
#
# Quality note: LibreOffice's PDF→Office conversion is generally
# reasonable but weaker than Adobe on complex layouts (multi-column,
# heavy embedded fonts). For our Arabic user base, the RTL text is
# preserved correctly which is the main constraint.

USE_ADOBE = os.environ.get("USE_ADOBE", "false").lower() == "true"
SELF_HOSTED_PROVIDER_VERSIONS = {
    "docx": "pdf2docx-arabic-rtl-v1",
    "xlsx": "pdfplumber-xlsx-v1",
}


def process_pdf_to_docx(input_path: str, output_path: str) -> None:
    """PDF → DOCX via pdf2docx (pymupdf-backed).

    Chosen over LibreOffice for two reasons:
      1. LibreOffice imports PDFs as Draw docs, so --convert-to docx just
         drops the content and produces an empty Writer file.
      2. pdf2docx preserves text runs, tables, and images.  A post-processing
         pass then restores Arabic numeric order, RTL OOXML flags, and totals
         that pdf2docx may discard as overlapping content.

    Raises HTTPException 500 with a friendly Arabic message on failure.
    """
    try:
        # Lazy import so a broken install of pdf2docx doesn't crash boot.
        from pdf2docx import Converter
    except ImportError:
        raise HTTPException(status_code=500, detail="مكتبة التحويل غير مثبتة على الخادم")

    import pdf2docx_speed

    pdf2docx_speed.install()

    try:
        cv = Converter(input_path)
        try:
            cv.convert(output_path)
        finally:
            cv.close()

        from arabic_docx import repair_arabic_docx

        repair_arabic_docx(input_path, output_path)
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"تعذّر تحويل الملف إلى Word — ربما الملف تالف أو مشفَّر. ({str(e)[:150]})",
        )

    if not os.path.exists(output_path) or os.path.getsize(output_path) == 0:
        raise HTTPException(status_code=500, detail="فشل التحويل: لم يُنشأ ملف Word صالح")


def process_pdf_to_xlsx(input_path: str, output_path: str) -> None:
    """PDF → XLSX via pdfplumber (table + text extraction) and
    xlsx_builder (structuring + formatting).

    One sheet per logical table (continuation pages merged, not one sheet
    per PDF page), real numbers instead of text where the source formatting
    is unambiguous, styled header row, RTL layout for Arabic documents, and
    any paragraph that isn't part of a table collected onto its own sheet
    with each PDF-wrapped paragraph rejoined into a single cell.
    """
    try:
        import pdfplumber  # noqa: F401  (import-check only; used inside xlsx_builder)
    except ImportError:
        raise HTTPException(status_code=500, detail="مكتبة التحويل غير مثبتة على الخادم")

    try:
        content = xlsx_builder.extract_structured_content(input_path)
        if not content.tables and not content.text_blocks:
            raise HTTPException(status_code=500, detail="الملف لا يحتوي على صفحات")
        wb = xlsx_builder.build_workbook(content)
        wb.save(output_path)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"تعذّر تحويل الملف إلى Excel. ({str(e)[:150]})",
        )

    if not os.path.exists(output_path) or os.path.getsize(output_path) == 0:
        raise HTTPException(status_code=500, detail="فشل التحويل: لم يُنشأ ملف Excel صالح")


def _provider_info(name: str, target_ext: str) -> tuple[str, str]:
    if name == "docai":
        return "docai", docai.DOCAI_PROVIDER_VERSION
    if name == "adobe":
        return "adobe", ADOBE_PROVIDER_VERSION
    return f"selfhosted-{target_ext}", SELF_HOSTED_PROVIDER_VERSIONS[target_ext]


# A scanned PDF (pages that are pictures, no text) can only be read into Excel
# by Document AI: the self-hosted engine finds nothing in it and used to fail
# with a generic server error. The site turns the (token) at the end of these
# messages into its own clear message and a tool_error of the same name.
SCANNED_BUSY_DETAIL = (
    "الخدمة اللي بتقرا الملفات الممسوحة ضوئياً مشغولة دلوقتي. جرّب كمان شوية، أو حوّل الملف لـ Word. (scanned_busy)"
)
SCANNED_TOO_LONG_DETAIL = (
    "الملف ده صور ممسوحة ضوئياً وأطول من 15 صفحة، فمش هينفع يتحوّل لـ Excel مرة واحدة. "
    "قسّمه لملفات أقل من 15 صفحة وحوّل كل جزء. (scanned_too_long)"
)


PUBLIC_5XX_DETAILS = {SCANNED_BUSY_DETAIL}


def _scanned_page_count(path: str) -> int:
    """Number of pages if the PDF is a scan (pages with pictures and almost
    no text), else 0. Anything we can't tell (unreadable, no pages) counts
    as not scanned, as before."""
    try:
        import fitz

        with fitz.open(path) as doc:
            if doc.page_count == 0:
                return 0
            pages = [doc[i] for i in range(min(doc.page_count, 15))]
            text = sum(len(p.get_text().strip()) for p in pages)
            return doc.page_count if text < 20 and any(p.get_images() for p in pages) else 0
    except Exception:
        return 0


def _is_scanned_pdf(path: str) -> bool:
    return _scanned_page_count(path) > 0


def _is_test_request(request: Request) -> bool:
    """Our own automated checks mark their requests (header
    ``X-Pdfmasry-Test: 1`` or ``?test=1``) so they never spend Document AI
    pages: they get the self-hosted engine. The site never sends either, so
    a visitor's request is never affected; anyone else who sends it only
    gets the free engine."""
    return request.headers.get("x-pdfmasry-test") == "1" or request.query_params.get("test") == "1"


def _docai_variant(request: Request) -> str:
    """How Document AI reads the file: "selective" (Form Parser only for
    pages with a table) or "full" (Form Parser for every page). The default
    is docai.SELECTIVE_FORM; X-Pdfmasry-Variant lets a check ask for either,
    to compare the two on the live service before switching."""
    asked = (request.headers.get("x-pdfmasry-variant") or "").lower()
    if asked in ("selective", "full"):
        return asked
    return "selective" if docai.SELECTIVE_FORM else "full"


# Why Document AI was skipped because of a limit (the docai_limit_hit counter).
LIMIT_REASONS = {f"pages_over_{docai.MAX_SYNC_PAGES}", "quota", "daily_cap"}


def _convert_pdf_to_office(
    endpoint: str,
    input_path: str,
    output_path: str,
    target_ext: str,
    adobe_format,
    info: dict | None = None,
    skip_docai: bool = False,
    variant: str = "full",
) -> bool:
    """Run PDF→Office conversion with cache in front, provider auto-selected.

    ``info`` (optional) is filled in as the conversion goes, so it is right
    even if the conversion then fails or times out: ``engine`` is "docai",
    "textlayer" (a statement table rebuilt from the PDF's text, see
    text_table.py) or "fallback" (the self-hosted or Adobe engine), and
    ``fallback_reason`` is why Document AI wasn't used ("pages_over_15",
    "timeout", "quota", "error", "not_configured", or "test" for our own
    automated checks, see _is_test_request), else None.

    Args:
        endpoint: tool name for stats attribution ("pdf-to-word" / "pdf-to-excel")
        input_path: user-uploaded PDF
        output_path: destination for the DOCX/XLSX result
        target_ext: "docx" or "xlsx" (used for cache key + LibreOffice)
        adobe_format: Adobe ExportPDFTargetFormat enum (used only when
            USE_ADOBE is enabled)

    Returns:
        True if served from cache; False if a provider was invoked.

    Provider precedence:
        1. If cache HIT for the current provider+version → return the cached
           bytes (no upstream transaction spent)
        2. Else if Document AI is configured (all GOOGLE_* env vars set) →
           try it first for better Arabic quality. ANY failure (missing
           creds, timeout, quota exhausted, network error, bad response)
           falls straight through to step 3/4 — never surfaced to the user.
        3. Else if USE_ADOBE=true → call Adobe SDK
        4. Else (default) → call the self-hosted engine (pdf2docx / pdfplumber)

    This means the tools behave exactly as before if the Document AI env
    vars are never set — Document AI is purely additive.
    """
    info = info if info is not None else {}

    # A bank statement exported from a program (not scanned) is rebuilt
    # from its own text layer: Document AI merges its debit and credit
    # columns. Anything else returns False here and goes on as before.
    if target_ext == "xlsx" and text_table.process_pdf_to_xlsx(input_path, output_path):
        info["engine"] = "textlayer"
        info["fallback_reason"] = None
        return False

    docai_available = docai.is_configured() and not skip_docai
    primary_name = "docai" if docai_available else ("adobe" if USE_ADOBE else "selfhosted")
    provider_name, provider_version = _provider_info(primary_name, target_ext)
    info["engine"] = "docai" if docai_available else "fallback"
    info["fallback_reason"] = None if docai_available else ("test" if skip_docai else "not_configured")

    key = None
    if CACHE_ENABLED:
        try:
            key = pdf_cache.CacheKey(
                input_sha256=pdf_cache.hash_file(input_path),
                target_format=target_ext,
                provider_name=provider_name,
                provider_version=provider_version,
                password_hash="",
            )
            cached_path = pdf_cache.get(key)
            if cached_path is not None:
                shutil.copyfile(cached_path, output_path)
                cache_stats.record_cache_hit()
                return True
            cache_stats.record_cache_miss()
        except Exception:
            # Cache lookup broken — fall through to provider call.
            key = None

    # Provider dispatch, with automatic fallback out of Document AI.
    used_name = primary_name
    if docai_available:
        # The same file again within the hour: the result already paid for.
        recent = docai_cache.key_for(input_path, target_ext, variant, docai.DOCAI_PROVIDER_VERSION)
        if docai_cache.get(recent, output_path):
            docai_usage.add("cache_hits")
            return True
        try:
            selective = variant == "selective"
            if target_ext == "docx":
                docai.process_pdf_to_docx(input_path, output_path, selective=selective)
            else:
                docai.process_pdf_to_xlsx(input_path, output_path, selective=selective)
            cache_stats.record_docai_transaction(endpoint)
            docai_cache.put(recent, output_path)
        except docai.DocAIUnavailable as exc:
            used_name = "adobe" if USE_ADOBE else "selfhosted"
            info["engine"] = "fallback"
            info["fallback_reason"] = getattr(exc, "reason", "error")
            if info["fallback_reason"] in LIMIT_REASONS:
                docai_usage.limit_hit(info["fallback_reason"])
            if info["fallback_reason"] == "error":
                # Google's/our own message only; never the file name.
                info["detail"] = str(exc)[:160]

    if used_name != "docai":
        scanned_pages = _scanned_page_count(input_path) if used_name == "selfhosted" and target_ext == "xlsx" else 0
        if scanned_pages:
            # Over the limit, waiting won't help whatever the reason: say to split it.
            if scanned_pages > docai.MAX_SYNC_PAGES or info.get("fallback_reason") == f"pages_over_{docai.MAX_SYNC_PAGES}":
                raise HTTPException(status_code=422, detail=SCANNED_TOO_LONG_DETAIL)
            raise HTTPException(status_code=503, detail=SCANNED_BUSY_DETAIL)
        if used_name == "adobe":
            process_pdf_adobe_v4(input_path, output_path, adobe_format)
            cache_stats.record_adobe_transaction(endpoint)
        elif target_ext == "docx":
            process_pdf_to_docx(input_path, output_path)
        elif target_ext == "xlsx":
            process_pdf_to_xlsx(input_path, output_path)
        else:
            raise HTTPException(status_code=500, detail=f"صيغة إخراج غير مدعومة: {target_ext}")

    # Populate cache for next time — never let a cache write failure break
    # a successful conversion. If we fell back mid-request, the cache key
    # must reflect the provider that actually ran, not the one we planned.
    if CACHE_ENABLED:
        if used_name != primary_name and key is not None:
            used_provider_name, used_version = _provider_info(used_name, target_ext)
            key = pdf_cache.CacheKey(
                input_sha256=key.input_sha256,
                target_format=target_ext,
                provider_name=used_provider_name,
                provider_version=used_version,
                password_hash="",
            )
        if key is not None:
            try:
                pdf_cache.put(key, output_path)
            except Exception:
                pass
    return False


def _engine_fields(info: dict) -> dict:
    """What the site gets told about the engine: engine and, if Document AI
    wasn't used, why. Nothing else from `info` leaves the server."""
    return {"engine": info.get("engine"), "fallback_reason": info.get("fallback_reason")}


def _log_conversion(tool: str, info: dict, outcome: str, started: float) -> None:
    # One line per Word/Excel conversion. No file names, no job ids.
    line = "conversion tool=%s engine=%s fallback_reason=%s outcome=%s seconds=%.1f"
    args = [tool, info.get("engine", "-"), info.get("fallback_reason") or "-", outcome, time.monotonic() - started]
    if info.get("detail"):
        line += " detail=%r"
        args.append(info["detail"])
    log.info(line, *args)


@app.post("/api/pdf-to-word")
@limiter.limit("20/minute")
async def convert_pdf_to_word(request: Request, background_tasks: BackgroundTasks, file: UploadFile = File(...)):
    job_id, jdir, orig = await _save_upload_to_job(file, {"pdf"})
    input_path = os.path.join(jdir, "input.bin")
    output_path = os.path.join(jdir, "converted.docx")
    info: dict = {}
    started = time.monotonic()
    outcome = "failed"
    try:
        await _run_blocking(
            _convert_pdf_to_office, "pdf-to-word", input_path, output_path, "docx", ExportPDFTargetFormat.DOCX, info,
            _is_test_request(request), _docai_variant(request),
        )
        base = os.path.splitext(orig)[0] or "document"
        response_data = _make_response(
            job_id,
            output_path,
            f"{base}.docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
        response_data.update(_engine_fields(info))
        outcome = "ok"
        background_tasks.add_task(_delete_job_after_delay, job_id)
        return response_data
    except HTTPException as exc:
        # Preserve the tailored status + Arabic detail already raised by the provider.
        outcome = "timeout" if exc.status_code == 504 else "failed"
        background_tasks.add_task(_delete_job_after_delay, job_id, delay_seconds=5)
        raise
    except Exception:
        log.exception("%s %s: conversion failed", request.url.path, job_id)
        background_tasks.add_task(_delete_job_after_delay, job_id, delay_seconds=5)
        raise HTTPException(status_code=500, detail=GENERIC_ERROR_DETAIL)
    finally:
        _log_conversion("pdf-to-word", info, outcome, started)


@app.post("/api/pdf-to-excel")
@limiter.limit("20/minute")
async def convert_pdf_to_excel(request: Request, background_tasks: BackgroundTasks, file: UploadFile = File(...)):
    job_id, jdir, orig = await _save_upload_to_job(file, {"pdf"})
    input_path = os.path.join(jdir, "input.bin")
    output_path = os.path.join(jdir, "converted.xlsx")
    info: dict = {}
    started = time.monotonic()
    outcome = "failed"
    try:
        await _run_blocking(
            _convert_pdf_to_office, "pdf-to-excel", input_path, output_path, "xlsx", ExportPDFTargetFormat.XLSX, info,
            _is_test_request(request), _docai_variant(request),
        )
        base = os.path.splitext(orig)[0] or "document"
        response_data = _make_response(
            job_id,
            output_path,
            f"{base}.xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        response_data.update(_engine_fields(info))
        outcome = "ok"
        background_tasks.add_task(_delete_job_after_delay, job_id)
        return response_data
    except HTTPException as exc:
        outcome = "timeout" if exc.status_code == 504 else "failed"
        background_tasks.add_task(_delete_job_after_delay, job_id, delay_seconds=5)
        raise
    except Exception:
        log.exception("%s %s: conversion failed", request.url.path, job_id)
        background_tasks.add_task(_delete_job_after_delay, job_id, delay_seconds=5)
        raise HTTPException(status_code=500, detail=GENERIC_ERROR_DETAIL)
    finally:
        _log_conversion("pdf-to-excel", info, outcome, started)

# ───────────────────────────────────────────────────────────────────────
# 4. الأدوات المجانية (Ghostscript, qpdf, LibreOffice, Poppler) — PDF
# ───────────────────────────────────────────────────────────────────────
@app.post("/api/compress")
@limiter.limit("20/minute")
async def compress_pdf(request: Request, background_tasks: BackgroundTasks, file: UploadFile = File(...)):
    job_id, jdir, orig = await _save_upload_to_job(file, {"pdf"})
    input_path = os.path.join(jdir, "input.bin")
    output_path = os.path.join(jdir, "compressed.pdf")
    try:
        # -dSAFER is already Ghostscript's default since 9.50; stated so a
        # future flag or version change can't quietly turn it off.
        cmd = ["gs", "-dSAFER", "-sDEVICE=pdfwrite", "-dCompatibilityLevel=1.4",
               "-dPDFSETTINGS=/screen", "-dNOPAUSE", "-dQUIET", "-dBATCH",
               f"-sOutputFile={output_path}", input_path]
        await _run_blocking(_run_cmd, cmd)
        response_data = _make_response(job_id, output_path, f"compressed_{orig}", "application/pdf")
        background_tasks.add_task(_delete_job_after_delay, job_id)
        return response_data
    except HTTPException:
        background_tasks.add_task(_delete_job_after_delay, job_id, delay_seconds=5)
        raise
    except Exception as e:
        log.warning("%s %s: failed: %s", request.url.path, job_id, _describe_failure(e))
        background_tasks.add_task(_delete_job_after_delay, job_id, delay_seconds=5)
        raise HTTPException(status_code=500, detail="فشل ضغط الملف")


@app.post("/api/protect")
@limiter.limit("15/minute")
async def protect_pdf(
    request: Request,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    password: str = Form("pdfmasry"),
):
    job_id, jdir, orig = await _save_upload_to_job(file, {"pdf"})
    input_path = os.path.join(jdir, "input.bin")
    output_path = os.path.join(jdir, "protected.pdf")
    try:
        cmd = ["qpdf", "--encrypt", password, password, "256", "--", input_path, output_path]
        await _run_blocking(_run_cmd, cmd)
        response_data = _make_response(job_id, output_path, f"protected_{orig}", "application/pdf")
        background_tasks.add_task(_delete_job_after_delay, job_id)
        return response_data
    except HTTPException:
        background_tasks.add_task(_delete_job_after_delay, job_id, delay_seconds=5)
        raise
    except Exception as e:
        log.warning("%s %s: failed: %s", request.url.path, job_id, _describe_failure(e))
        background_tasks.add_task(_delete_job_after_delay, job_id, delay_seconds=5)
        raise HTTPException(status_code=500, detail="فشلت حماية الملف")


@app.post("/api/unlock")
@limiter.limit("15/minute")
async def unlock_pdf(
    request: Request,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    password: str = Form(""),
):
    job_id, jdir, orig = await _save_upload_to_job(file, {"pdf"})
    input_path = os.path.join(jdir, "input.bin")
    output_path = os.path.join(jdir, "unlocked.pdf")
    try:
        # qpdf --requires-password: 0 = needs a password to open, 2 = not
        # encrypted, 3 = opens without one (only owner limits: no printing,
        # copying, editing). Those limits come off with an empty password,
        # and would fail with whatever the visitor typed.
        needs = await _run_blocking(_qpdf_requires_password, input_path)
        if needs == 2:
            raise HTTPException(status_code=400, detail="الملف ده مش محمي أصلاً، وتقدر تستخدمه زي ما هو. (not_encrypted)")
        if needs == 0 and not password:
            raise HTTPException(status_code=403, detail="الملف ده محتاج كلمة مرور عشان يتفتح. اكتبها وجرّب تاني. (password_required)")
        use = password if needs == 0 else ""
        cmd = ["qpdf", f"--password={use}", "--decrypt", input_path, output_path]
        try:
            await _run_blocking(_run_cmd, cmd)
        except subprocess.CalledProcessError as exc:
            if b"invalid password" in (exc.stderr or b""):
                raise HTTPException(status_code=403, detail="كلمة المرور غير صحيحة. اتأكد من الحروف الكبيرة والصغيرة ولغة الكيبورد. (wrong_password)")
            raise
        response_data = _make_response(job_id, output_path, f"unlocked_{orig}", "application/pdf")
        background_tasks.add_task(_delete_job_after_delay, job_id)
        return response_data
    except HTTPException:
        background_tasks.add_task(_delete_job_after_delay, job_id, delay_seconds=5)
        raise
    except Exception as e:
        log.warning("%s %s: failed: %s", request.url.path, job_id, _describe_failure(e))
        background_tasks.add_task(_delete_job_after_delay, job_id, delay_seconds=5)
        raise HTTPException(status_code=500, detail="فشل فك الحماية، قد تكون كلمة المرور خاطئة")


@app.post("/api/pdf-to-image")
@limiter.limit("20/minute")
async def pdf_to_image(request: Request, background_tasks: BackgroundTasks, file: UploadFile = File(...)):
    job_id, jdir, orig = await _save_upload_to_job(file, {"pdf"})
    input_path = os.path.join(jdir, "input.bin")
    pages_dir = os.path.join(jdir, "pages")
    os.makedirs(pages_dir, exist_ok=True)
    try:
        cmd = ["pdftoppm", "-jpeg", "-r", "150", input_path, os.path.join(pages_dir, "page")]
        zip_base = os.path.join(jdir, "pages_archive")

        def _render_and_zip() -> None:
            _run_cmd(cmd)
            shutil.make_archive(zip_base, "zip", pages_dir)

        await _run_blocking(_render_and_zip)
        zip_path = f"{zip_base}.zip"

        base = os.path.splitext(orig)[0] or "document"
        response_data = _make_response(job_id, zip_path, f"{base}_images.zip", "application/zip")
        background_tasks.add_task(_delete_job_after_delay, job_id)
        return response_data
    except HTTPException:
        background_tasks.add_task(_delete_job_after_delay, job_id, delay_seconds=5)
        raise
    except Exception as e:
        log.warning("%s %s: failed: %s", request.url.path, job_id, _describe_failure(e))
        background_tasks.add_task(_delete_job_after_delay, job_id, delay_seconds=5)
        raise HTTPException(status_code=500, detail="فشل تحويل الملف إلى صور")


_PAGE_SETUP = re.compile(rb"<((?:\w+:)?pageSetup)\b([^>]*?)(/?)>")
_PAPER_SIZE = re.compile(rb'\spaperSize="(\d+)"')


def _a4_instead_of_letter(xlsx: bytes) -> bytes:
    """Sheets that print on Letter print on A4 instead.

    In an .xlsx a <pageSetup> without paperSize means Letter, and so does
    paperSize="1"; openpyxl, Google Sheets exports and US-locale Excel write
    one or the other, and LibreOffice then prints on 8.5 x 11 in. Only that
    attribute changes: every other byte of every part stays as it was, and
    other paper sizes (A3, Legal…) are kept. A file that is not an .xlsx is
    returned as it is."""
    try:
        src = zipfile.ZipFile(io.BytesIO(xlsx))
        names = src.namelist()
    except zipfile.BadZipFile:
        return xlsx
    if "xl/workbook.xml" not in names:
        return xlsx

    def fix(m: re.Match) -> bytes:
        attrs = m.group(2)
        size = _PAPER_SIZE.search(attrs)
        if size is None:
            attrs = b' paperSize="9"' + attrs
        elif size.group(1) == b"1":
            attrs = attrs[: size.start()] + b' paperSize="9"' + attrs[size.end():]
        return b"<" + m.group(1) + attrs + m.group(3) + b">"

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as dst:
        for info in src.infolist():
            data = src.read(info.filename)
            if info.filename.startswith("xl/worksheets/") and info.filename.endswith(".xml"):
                data = _PAGE_SETUP.sub(fix, data)
            dst.writestr(info, data)
    return out.getvalue()


@app.post("/api/word-to-pdf")
@app.post("/api/excel-to-pdf")
@limiter.limit("20/minute")
async def office_to_pdf(request: Request, background_tasks: BackgroundTasks, file: UploadFile = File(...)):
    # Office 2007+ and ODF (zip), legacy 97-2003 (ole), RTF, and web-page / Office 2003 XML
    # files saved with a Word or Excel name.
    job_id, jdir, orig = await _save_upload_to_job(file, {"office_zip", "office_ole", "rtf", "markup"})
    canonical_input = os.path.join(jdir, "input.bin")
    family = _detect_magic(canonical_input)
    if family == "office_ole" and await run_in_threadpool(_office_encrypted, canonical_input):
        background_tasks.add_task(_delete_job_after_delay, job_id, delay_seconds=5)
        raise HTTPException(status_code=422, detail=OFFICE_PASSWORD_DETAIL)
    # LibreOffice needs the input to have a proper extension; it reads the content, so a file
    # named .doc that is really RTF or a web page gets the extension of what it is.
    input_ext = os.path.splitext(orig)[1] or ".docx"
    if family == "rtf":
        input_ext = ".rtf"
    elif family == "markup":
        input_ext = ".html" if _markup_is_html(canonical_input) else ".xml"
        await run_in_threadpool(_strip_external_references, canonical_input)
    input_path = os.path.join(jdir, f"input{input_ext}")
    shutil.move(canonical_input, input_path)

    try:
        if input_ext.lower() in (".xlsx", ".xlsm"):
            with open(input_path, "rb") as fh:
                original = fh.read()
            fixed = _a4_instead_of_letter(original)
            if fixed is not original:
                with open(input_path, "wb") as fh:
                    fh.write(fixed)
        # A private LibreOffice profile per job: with the shared one, two
        # conversions at the same time collide on its lock and one fails
        # (1 of 4 failed in each run when tested side by side). It lives
        # inside the job dir, so it is deleted with the job.
        profile = os.path.join(os.path.abspath(jdir), "lo-profile")
        cmd = ["libreoffice", f"-env:UserInstallation=file://{profile}",
               "--headless", "--convert-to", "pdf", input_path, "--outdir", jdir]
        await _run_blocking(_run_cmd, cmd)
        # LibreOffice writes <basename>.pdf where basename = os.path.splitext(input_filename)[0]
        libre_output = os.path.join(jdir, f"input.pdf")
        if not os.path.exists(libre_output):
            # Some versions name it after original — glob for any .pdf just in case
            candidates = [f for f in os.listdir(jdir) if f.lower().endswith(".pdf")]
            if candidates:
                libre_output = os.path.join(jdir, candidates[0])
            else:
                raise RuntimeError("LibreOffice produced no PDF")

        base = os.path.splitext(orig)[0] or "document"
        response_data = _make_response(job_id, libre_output, f"{base}.pdf", "application/pdf")
        background_tasks.add_task(_delete_job_after_delay, job_id)
        return response_data
    except HTTPException:
        background_tasks.add_task(_delete_job_after_delay, job_id, delay_seconds=5)
        raise
    except Exception as e:
        log.warning("%s %s: failed: %s", request.url.path, job_id, _describe_failure(e))
        background_tasks.add_task(_delete_job_after_delay, job_id, delay_seconds=5)
        raise HTTPException(status_code=500, detail="فشل تحويل المستند إلى PDF")
