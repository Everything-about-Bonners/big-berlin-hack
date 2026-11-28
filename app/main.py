"""App entry point: API under /api, static frontend (web/) at /. Run: uvicorn app.main:app --port 8000"""

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api import router
from app.config import IntegrationError, MissingKey
from app.integrations.vonage import VonageError
from app.log import RequestContext, log_structured, set_request_context
from app.reminders import reminder_worker_loop

WEB_DIR = Path(__file__).resolve().parent.parent / "web"


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(reminder_worker_loop())
    yield
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


app = FastAPI(title="Amtshelfer", version="0.1.0", lifespan=lifespan)
app.include_router(router)


def _set_error_state(request: Request, detail: str):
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


@app.middleware("http")
async def log_errors(request: Request, call_next):
    request_id = request.headers.get("x-request-id") or uuid4().hex
    request.state.request_id = request_id
    
    set_request_context(RequestContext(request_id, request.method, request.url.path))
    
    exc = None
    response = None
    try:
        response = await call_next(request)
    except Exception as e:
        exc = e
    
    status_code = response.status_code if response else 500
    
    if status_code >= 500 or exc:
        detail = "Internal Server Error"
        integration = None
        
        if exc:
            detail = f"{type(exc).__name__}: {str(exc)}"
        else:
            detail = getattr(request.state, "error_detail", detail)
            integration = getattr(request.state, "integration", None)
            
        log_structured("error", status_code, detail, integration)

    if exc:
        return JSONResponse({"detail": "Internal Server Error"}, status_code=500, headers={"X-Request-ID": request_id})
    
    response.headers["X-Request-ID"] = request_id
    return response


@app.exception_handler(MissingKey)
async def missing_key(request: Request, exc: MissingKey) -> JSONResponse:
    _set_error_state(request, str(exc))
    return JSONResponse({"detail": str(exc)}, status_code=503)


@app.exception_handler(VonageError)
async def vonage_error(request: Request, exc: VonageError) -> JSONResponse:
    # Message never contains the phone number; the UI shows it on demo step 6.
    _set_error_state(request, str(exc))
    return JSONResponse({"detail": str(exc)}, status_code=exc.status)


@app.exception_handler(IntegrationError)
async def integration_failed(request: Request, exc: IntegrationError) -> JSONResponse:
    _set_error_state(request, str(exc))
    return JSONResponse({"detail": str(exc)}, status_code=502)


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    if exc.status_code >= 500:
        _set_error_state(request, str(exc.detail))
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)


@app.exception_handler(RequestValidationError)
async def invalid_body(_: Request, exc: RequestValidationError) -> JSONResponse:
    # Never echo submitted values (phone numbers, ID numbers) back in error bodies.
    errors = [{"loc": e.get("loc"), "msg": e.get("msg")} for e in exc.errors()]
    return JSONResponse({"detail": errors}, status_code=422)


app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
