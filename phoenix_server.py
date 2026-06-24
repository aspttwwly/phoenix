"""Phoenix Web Server entry point.

Starts the FastAPI application with uvicorn.

Usage::

    python phoenix_server.py              # default port 8000
    python phoenix_server.py --port 3000  # custom port
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Ensure project root is on sys.path
_PROJECT_ROOT = str(Path(__file__).resolve().parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)


def main() -> None:
    parser = argparse.ArgumentParser(description="Phoenix Web Server")
    parser.add_argument("--host", default="0.0.0.0", help="Bind address (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=8000, help="Port number (default: 8000)")
    parser.add_argument("--reload", action="store_true", help="Enable auto-reload for development")
    args = parser.parse_args()

    import uvicorn

    print(f"🔥 Phoenix Web Server starting on http://{args.host}:{args.port}")
    print(f"   API docs: http://localhost:{args.port}/docs")
    print(f"   Health:   http://localhost:{args.port}/api/health")

    uvicorn.run(
        "web.api.app:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
    )


if __name__ == "__main__":
    main()
