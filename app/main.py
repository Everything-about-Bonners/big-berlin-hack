"""App entry point: API under /api, static frontend (web/) at /. Run: uvicorn app.main:app --port 8000"""

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api import router
from app.config import IntegrationError, MissingKey
from app.integrations.vonage import VonageError

WEB_DIR = Path(__file__).resolve().parent.parent / "web"

app = FastAPI(title="Amtshelfer", version="0.1.0")
app.include_router(router)


@app.exception_handler(MissingKey)
async def missing_key(_: Request, exc: MissingKey) -> JSONResponse:
    return JSONResponse({"detail": str(exc)}, status_code=503)


@app.exception_handler(VonageError)
async def vonage_error(_: Request, exc: VonageError) -> JSONResponse:
    # Message never contains the phone number; the UI shows it on demo step 6.
    return JSONResponse({"detail": str(exc)}, status_code=exc.status)


@app.exception_handler(IntegrationError)
async def integration_failed(_: Request, exc: IntegrationError) -> JSONResponse:
    return JSONResponse({"detail": str(exc)}, status_code=502)


@app.exception_handler(RequestValidationError)
async def invalid_body(_: Request, exc: RequestValidationError) -> JSONResponse:
    # Never echo submitted values (phone numbers, ID numbers) back in error bodies.
    errors = [{"loc": e.get("loc"), "msg": e.get("msg")} for e in exc.errors()]
    return JSONResponse({"detail": errors}, status_code=422)


app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
