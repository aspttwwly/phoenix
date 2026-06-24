"""WebSocket router — real-time progress updates."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

router = APIRouter(tags=["websocket"])

# Connected WebSocket clients (mutable set, managed by ConnectionManager)
_ws_clients: set[WebSocket] = set()


async def broadcast(message: dict[str, Any]) -> None:
    """Send a message to all connected WebSocket clients."""
    if not _ws_clients:
        return
    payload = json.dumps(message, ensure_ascii=False)
    stale: list[WebSocket] = []
    for ws in list(_ws_clients):
        try:
            await ws.send_text(payload)
        except Exception:
            stale.append(ws)
    for ws in stale:
        _ws_clients.discard(ws)


@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    """WebSocket endpoint for real-time updates.

    Clients connect here to receive:
    - Committee run progress (model_calls, synthesis, etc.)
    - Autopilot cycle status
    - Patch operation results
    """
    await websocket.accept()
    _ws_clients.add(websocket)
    try:
        # Send a welcome message
        await websocket.send_text(
            json.dumps(
                {
                    "type": "connected",
                    "message": "Connected to Phoenix WebSocket",
                }
            )
        )
        # Keep connection alive, process any incoming messages
        while True:
            data = await websocket.receive_text()
            # Echo back for now — could handle commands later
            await websocket.send_text(json.dumps({"type": "echo", "data": data}))
    except WebSocketDisconnect:
        pass
    finally:
        _ws_clients.discard(websocket)
