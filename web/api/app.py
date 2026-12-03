"""Phoenix FastAPI application — main entry point.

Registers all API routers and mounts the Vue.js frontend as static files.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from collaboration.lifecycle import conversation_lifespan
from web.api.routers import (
    autopilot,
    collaboration,
    collaboration_legacy,
    config,
    conversations,
    engineering,
    metrics,
    operations,
    patch,
    quant_tasks,
    reports,
    research,
    runs,
    studio,
    task_plans,
    ws,
)

# Resolve frontend dist directory
_FRONTEND_DIST = Path(__file__).resolve().parent.parent / "frontend" / "dist"

app = FastAPI(
    lifespan=conversation_lifespan,
    title="Phoenix API",
    description="Local-first, multi-model AI research and engineering command center.",
    version="3.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
)

# CORS for development (Vite dev server on :5173)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Health check ─────────────────────────────────────────────────────


@app.get("/api/health", tags=["system"])
async def health_check() -> dict[str, str]:
    """Simple health check endpoint."""
    return {"status": "ok", "version": "3.0.0"}


# ── Register API routers ─────────────────────────────────────────────

app.include_router(runs.router, prefix="/api/runs")
app.include_router(reports.router, prefix="/api/reports")
app.include_router(metrics.router, prefix="/api/metrics")
app.include_router(config.router, prefix="/api/config")
app.include_router(patch.router, prefix="/api/patch")
app.include_router(autopilot.router, prefix="/api/autopilot")
app.include_router(research.router, prefix="/api/research")
app.include_router(task_plans.router, prefix="/api/task-plans")
app.include_router(collaboration.router, prefix="/api/collaboration")
app.include_router(collaboration_legacy.router, prefix="/api/collaboration")
app.include_router(conversations.router, prefix="/api/collaboration/conversations")
app.include_router(engineering.router, prefix="/api/collaboration/engineering")
app.include_router(operations.router, prefix="/api/collaboration/operations")
app.include_router(quant_tasks.router, prefix="/api/collaboration/quant")
app.include_router(studio.router, prefix="/api/collaboration/studio")
app.include_router(ws.router)


# ── Serve frontend ───────────────────────────────────────────────────

def frontend_file(full_path: str) -> Path:
    """Resolve assets within the built frontend; never expose project files."""
    if full_path == "api" or full_path.startswith("api/"):
        raise HTTPException(status_code=404, detail="API endpoint not found.")
    root = _FRONTEND_DIST.resolve()
    candidate = (root / full_path).resolve()
    if not candidate.is_relative_to(root):
        raise HTTPException(status_code=404, detail="Page not found.")
    return candidate if candidate.is_file() else root / "index.html"


if _FRONTEND_DIST.exists():
    # Mount static assets (JS, CSS, images)
    app.mount("/assets", StaticFiles(directory=str(_FRONTEND_DIST / "assets")), name="assets")

    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str) -> FileResponse:
        """Serve the Vue.js SPA — all non-API routes return index.html."""
        return FileResponse(frontend_file(full_path))
else:
    # No frontend built yet — return a helpful message
    @app.get("/")
    async def no_frontend() -> JSONResponse:
        return JSONResponse(
            {
                "message": "Phoenix API is running. Frontend not built yet.",
                "docs": "/docs",
                "build_instructions": "cd web/frontend && npm install && npm run build",
            }
        )
