import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse

from . import db
from .config import settings
from .routers import atoms, commits, conflicts, scopes

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    await db.connect()
    yield
    await db.disconnect()


app = FastAPI(title="ContextSync core", version="0.1.0", lifespan=lifespan)

app.include_router(atoms.router)
app.include_router(commits.router)
app.include_router(conflicts.router)
app.include_router(scopes.router)


DASHBOARD = Path("/app/dashboard/index.html")


@app.get("/", response_class=HTMLResponse)
async def dashboard():
    if not DASHBOARD.exists():
        return HTMLResponse(
            "<pre>dashboard/index.html not mounted. It lives at the repo root and is "
            "bind-mounted into the core container by docker-compose.</pre>",
            status_code=404,
        )
    return FileResponse(DASHBOARD, media_type="text/html")


@app.get("/health")
async def health() -> dict:
    async with db.pool().acquire() as conn:
        await conn.fetchval("SELECT 1")
    return {
        "status": "ok",
        "llm_base_url": settings.llm_base_url,
        "llm_key_configured": settings.llm_configured,
        "extraction_model": settings.extraction_model,
        "classifier_model": settings.classifier_model,
    }
