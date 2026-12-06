"""Griffin365 Registry API and dashboard.

Run: uvicorn api.main:app --reload            (see api/README.md)

Routers:
    api/registry.py   search, detail, offenses, user entries          F3 F4 R1 R4 R5 R6 R12
    api/matching.py   face match, review queue, CCTV alerts           F5-F10 R7 R8 R9
    api/admin.py      /api/me, health dashboard, audit log            R10 R11

Registry data is read through a read-only connection. Writes go only to the app schemas
(docs/database/app_schema.sql), which the API creates at startup if missing.
Never deploy this publicly without reviewing DPS publication/removal obligations, and serve it
over HTTPS (docs/SECURITY.md).
"""
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from . import admin, matching, registry
from .db import close_pools, open_pools

CORS_ORIGINS = [v.strip() for v in os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",") if v.strip()]


@asynccontextmanager
async def lifespan(app: FastAPI):
    open_pools()
    try:
        yield
    finally:
        close_pools()


app = FastAPI(title="Griffin365 Registry API", version="0.2.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=CORS_ORIGINS, allow_credentials=False,
                   allow_methods=["GET", "POST"], allow_headers=["X-API-Key", "Content-Type"])


@app.middleware("http")
async def security_headers(request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("X-Frame-Options", "DENY")
    if request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https":
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    return response


@app.get("/health")
def health():
    """Liveness only (no database check); the admin dashboard has the full health view."""
    return {"status": "ok"}


app.include_router(registry.router)
app.include_router(matching.router)
app.include_router(admin.router)


@app.get("/", include_in_schema=False)
def dashboard():
    return FileResponse(Path(__file__).parent / "static" / "index.html")
