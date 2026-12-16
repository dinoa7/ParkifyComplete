"""HTTP and WebSocket endpoints for the fleet."""
import asyncio
import os

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse

STATIC_DIR = os.path.join(os.path.dirname(__file__), "..", "static")
PUSH_INTERVAL = 0.25  # seconds; changes are batched so 1000 events/s is still 4 messages/s


def _state(app):
    state = getattr(app.state, "fleet", None)
    if state is None:
        raise HTTPException(503, "Fleet mode is off. Set PARKIFY_MQTT_HOST to enable it.")
    return state


def install(app):
    """Attach the fleet routes to the FastAPI app."""
    fleet_router = APIRouter()
    @fleet_router.get("/api/fleet", tags=["fleet"])
    def fleet_snapshot():
        """Every garage, floor and sensor, plus pipeline metrics."""
        return _state(app).snapshot()

    @fleet_router.get("/api/fleet/metrics", tags=["fleet"])
    def fleet_metrics():
        """Counters and end-to-end latency percentiles for the MQTT pipeline."""
        return _state(app).metrics()

    @fleet_router.get("/fleet", include_in_schema=False)
    def fleet_page():
        return FileResponse(os.path.join(STATIC_DIR, "fleet.html"))

    @fleet_router.websocket("/ws/fleet")
    async def fleet_ws(ws: WebSocket):
        state = getattr(app.state, "fleet", None)
        await ws.accept()
        if state is None:
            await ws.send_json({"type": "error", "message": "Fleet mode is off."})
            await ws.close()
            return
        try:
            snap = state.snapshot()
            await ws.send_json(snap)
            version = snap["version"]
            while True:
                await asyncio.sleep(PUSH_INTERVAL)
                delta = state.delta(version)
                if delta is not None:
                    version = delta["version"]
                    await ws.send_json(delta)
        except (WebSocketDisconnect, RuntimeError):
            pass  # browser tab closed

    app.include_router(fleet_router)
