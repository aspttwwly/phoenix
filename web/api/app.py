"""Phoenix FastAPI application — main entry point.

Registers all API routers and mounts the Vue.js frontend as static files.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from web.api.routers import autopilot, config, metrics, patch, reports, research, runs, task_plans, ws

# Resolve frontend dist directory
_FRONTEND_DIST = Path(__file__).resolve().parent.parent / "frontend" / "dist"

app = FastAPI(
    title="Phoenix API",
    description="Local-first, multi-model AI research and engineering command center.",
    version="3.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
)

# CORS for development (Vite dev server on :5173)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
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
app.include_router(ws.router)


# ── Serve frontend ───────────────────────────────────────────────────

if _FRONTEND_DIST.exists():
    # Mount static assets (JS, CSS, images)
    app.mount("/assets", StaticFiles(directory=str(_FRONTEND_DIST / "assets")), name="assets")

    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str) -> FileResponse:
        """Serve the Vue.js SPA — all non-API routes return index.html."""
        # Try to serve a static file first
        file_path = _FRONTEND_DIST / full_path
        if file_path.is_file():
            return FileResponse(file_path)
        # Fall back to index.html for SPA routing
        return FileResponse(_FRONTEND_DIST / "index.html")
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
