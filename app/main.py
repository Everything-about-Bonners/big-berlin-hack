"""App entry point: API under /api, static frontend (web/) at /. Run: uvicorn app.main:app --port 8000"""

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.api import router

WEB_DIR = Path(__file__).resolve().parent.parent / "web"

app = FastAPI(title="Amtshelfer", version="0.1.0")
app.include_router(router)
app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
