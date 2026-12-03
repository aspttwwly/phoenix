"""Isolated P3 synthetic sample preview; every engineering stage is a separate owner command."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    import uvicorn
    from fastapi.responses import JSONResponse

    from collaboration.engineering_store import EngineeringStore
    from web.api.app import app
    from web.api.routers.collaboration import get_collaboration_store

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8769)
    args = parser.parse_args()
    root = ROOT / ".model_committee_backups/p3_preview"
    store = EngineeringStore(root)
    app.dependency_overrides[get_collaboration_store] = lambda: store
    app.state.conversation_data_root = root
    app.state.conversation_worker_enabled = True
    app.state.engineering_worker_enabled = True

    @app.middleware("http")
    async def restricted_preview(request, call_next):
        if request.method not in {"GET", "HEAD", "OPTIONS"} and not request.url.path.startswith("/api/collaboration/"):
            return JSONResponse(
                status_code=403,
                content={
                    "detail": {
                        "code": "restricted_p3_preview",
                        "message": "此预览仅开放审批记录、讨论和固定合成样例工程阶段。",
                    }
                },
            )
        return await call_next(request)

    uvicorn.run(app, host="127.0.0.1", port=args.port, proxy_headers=False)


if __name__ == "__main__":
    main()
