"""App entry point: API under /api, static frontend (web/) at /. Run: uvicorn app.main:app --port 8000"""

import asyncio
import hashlib
import logging
import os
import re
import time
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path
from uuid import uuid4

import anyio.to_thread
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import metrics, store
from app.api import router
from app.calls import router as calls_router
from app.cases import router as cases_router
from app.config import IntegrationError, MissingKey
from app.guard import AskGuard
from app.integrations import gradium
from app.integrations.vonage import VonageError
from app.letters import router as letters_router
from app.log import RequestContext, log_structured, set_request_context
from app.packet import router as packet_router
from app.profile import router as profile_router
from app.reminders import reminder_worker_loop

WEB_DIR = Path(__file__).resolve().parent.parent / "web"


REMINDER_LOCK_TTL_S = 150      # > one reminder pass (60 s sleep + work); renewed before every pass


async def single_reminder_worker() -> None:
    """Exactly one reminder sender across all workers AND containers: a store lock with a TTL (Redis; per
    container SQLite if Redis is down). The holder renews it before every pass; if it dies, the lock expires
    and another worker takes over within REMINDER_LOCK_TTL_S + 60 s. Others retry every minute."""
    while True:
        token = await asyncio.to_thread(store.acquire, "reminders", REMINDER_LOCK_TTL_S)
        if token is None:
            await asyncio.sleep(60)
            continue

        async def still_leader(token: str = token) -> bool:
            return await asyncio.to_thread(store.renew, "reminders", token, REMINDER_LOCK_TTL_S)

        try:
            await reminder_worker_loop(still_leader)
        finally:
            await asyncio.to_thread(store.release, "reminders", token)


class _QuietReady(logging.Filter):
    """Caddy polls /api/ready every few seconds: keep those lines out of the access log."""

    def filter(self, record: logging.LogRecord) -> bool:
        return "/api/ready" not in record.getMessage()


logging.getLogger("uvicorn.access").addFilter(_QuietReady())


@asynccontextmanager
async def lifespan(app: FastAPI):
    # REMINDERS_ENABLED=0 on the temporary green container (and staging), so SMS reminders go out only once.
    # Sync endpoints (forms, PDFs, case pages) run on Starlette's thread pool: 40 threads by default is too few for
    # 100 simultaneous users per worker; streams no longer use it (they run on their own pool, see app/api.py).
    anyio.to_thread.current_default_thread_limiter().total_tokens = int(os.environ.get("SYNC_THREADS", "100"))
    if not store.redis_ok() and os.environ.get("REDIS_URL"):
        logging.getLogger(__name__).warning("redis not reachable at startup: caches and limits are per container")
    enabled = os.environ.get("REMINDERS_ENABLED", "1") != "0"
    task = asyncio.create_task(single_reminder_worker() if enabled else asyncio.sleep(0))
    yield
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


app = FastAPI(title="BureauCat", version="0.1.0", lifespan=lifespan)
app.include_router(router)
app.include_router(cases_router)
app.include_router(calls_router)
app.include_router(letters_router)
app.include_router(profile_router)
app.include_router(packet_router)


def _set_error_state(request: Request, detail: str, level: str | None = None):
    request.state.error_detail = detail
    d = detail.lower()
    if "gemini" in d:
        request.state.integration = "gemini"
    elif "tavily" in d:
        request.state.integration = "tavily"
    elif "clickhouse" in d:
        request.state.integration = "clickhouse"
    elif "vonage" in d:
        request.state.integration = "vonage"
    elif "gradium" in d:
        request.state.integration = "gradium"

    if level:
        request.state.log_level = level
    elif "gradium" in d:
        request.state.log_level = "warning"


@app.middleware("http")
async def log_errors(request: Request, call_next):
    request_id = request.headers.get("x-request-id") or uuid4().hex
    request.state.request_id = request_id
    
    set_request_context(RequestContext(request_id, request.method, request.url.path))
    
    exc = None
    response = None
    started = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception as e:
        exc = e
    
    status_code = response.status_code if response else 500
    route = request.scope.get("route")
    path = getattr(route, "path", None)
    label = path if path and path.startswith("/api") else ("static" if path is not None else "unmatched")
    if label not in ("/api/ready",):
        metrics.observe("bbh_http_request_duration_seconds", time.perf_counter() - started, route=label,
                        method=request.method)
        metrics.inc("bbh_http_requests_total", route=label, method=request.method, status=f"{status_code // 100}xx")
    
    if status_code >= 500 or exc:
        detail = "Internal Server Error"
        integration = None
        level = "error"
        
        if exc:
            detail = f"{type(exc).__name__}: {str(exc)}"
            if isinstance(exc, (MissingKey, gradium.GradiumUnavailable)):
                level = "warning"
                if isinstance(exc, gradium.GradiumUnavailable):
                    integration = "gradium"
        else:
            detail = getattr(request.state, "error_detail", detail)
            integration = getattr(request.state, "integration", None)
            level = getattr(request.state, "log_level", level)
            
        log_structured(level, status_code, detail, integration)

    if exc:
        return JSONResponse({"detail": "Internal Server Error"}, status_code=500, headers={"X-Request-ID": request_id})
    
    response.headers["X-Request-ID"] = request_id
    return response


@app.exception_handler(MissingKey)
async def missing_key(request: Request, exc: MissingKey) -> JSONResponse:
    _set_error_state(request, str(exc), level="warning")
    return JSONResponse({"detail": str(exc)}, status_code=503)


@app.exception_handler(gradium.GradiumUnavailable)
async def gradium_unavailable(request: Request, exc: gradium.GradiumUnavailable) -> JSONResponse:
    _set_error_state(request, str(exc), level="warning")
    return JSONResponse({"detail": str(exc)}, status_code=503)


@app.exception_handler(VonageError)
async def vonage_error(request: Request, exc: VonageError) -> JSONResponse:
    # Message never contains the phone number; the UI shows it on demo step 6.
    _set_error_state(request, str(exc))
    return JSONResponse({"detail": str(exc)}, status_code=exc.status)


@app.exception_handler(IntegrationError)
async def integration_failed(request: Request, exc: IntegrationError) -> JSONResponse:
    _set_error_state(request, str(exc))
    msg = str(exc)
    if "ClickHouse" in msg:
        detail = "the case database is currently unreachable; please try again later"
        return JSONResponse({"detail": detail}, status_code=503)
    return JSONResponse({"detail": str(exc)}, status_code=502)


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    planned = bool((exc.headers or {}).get("X-Planned-Unavailable"))   # maintenance mode / feature flag off
    if planned:   # logged as info with a marker the brain's error watcher skips (like intentional stubs)
        _set_error_state(request, f"planned-unavailable: {exc.detail}", level="info")
    elif exc.status_code >= 500:
        level = "warning" if exc.status_code == 503 and "gradium" in str(exc.detail).lower() else "error"
        _set_error_state(request, str(exc.detail), level=level)
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers)


@app.exception_handler(RequestValidationError)
async def invalid_body(_: Request, exc: RequestValidationError) -> JSONResponse:
    # Never echo submitted values (phone numbers, ID numbers) back in error bodies.
    errors = [{"loc": e.get("loc"), "msg": e.get("msg")} for e in exc.errors()]
    return JSONResponse({"detail": errors}, status_code=422)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; frame-src 'self' blob:"
    )
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response

app.add_middleware(AskGuard)   # outermost: rate-limited requests never reach the app

ASSET_RE = re.compile(r'(href|src)="([\w.-]+\.(?:js|css|svg))"')


@lru_cache(maxsize=8)
def _versioned_html(name: str) -> str:
    """HTML with ?v=<content hash> on local assets, so Caddy can cache them for a year (immutable) and every
    deploy that changes a file changes its URL."""
    html = (WEB_DIR / name).read_text(encoding="utf-8")

    def sub(m: re.Match) -> str:
        path = WEB_DIR / m.group(2)
        if not path.is_file():
            return m.group(0)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()[:12]
        return f'{m.group(1)}="{m.group(2)}?v={digest}"'

    return ASSET_RE.sub(sub, html)


@app.get("/", include_in_schema=False)
@app.get("/index.html", include_in_schema=False)
def index_page() -> HTMLResponse:
    return HTMLResponse(_versioned_html("index.html"), headers={"Cache-Control": "no-cache"})


@app.get("/case.html", include_in_schema=False)
def case_page_html() -> HTMLResponse:
    return HTMLResponse(_versioned_html("case.html"), headers={"Cache-Control": "no-cache"})


app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
