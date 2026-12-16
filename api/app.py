"""Parkify REST API (FastAPI).

A typed, documented API over the same SQLite database the Raspberry Pi writes.
It reuses parking_db.py from "Raspberry Pi/" so there is one source of truth for
the schema and queries. The original Flask server (Raspberry Pi/parking-status.py)
still works and is unchanged.

Run locally:   uvicorn app:app --app-dir api --port 8000
Interactive docs: http://localhost:8000/docs

PARKIFY_INGEST picks what feeds the database while the API runs:
  firmware  real carCounter.ino in the host simulator (default in Docker)
  firmware-signed  the signed sketch in the simulator, verified with the public demo key
  python    Python traffic simulator
  serial    a real Arduino on PARKIFY_SERIAL_PORT (default /dev/ttyACM0);
            set PARKIFY_HMAC_KEY to require signed messages (carCounterSigned firmware)
  none      read only; another process (for example parking_db.py) writes the DB

Fleet mode (many sensors over MQTT, see api/fleet/) is separate and off by default:
  PARKIFY_MQTT_HOST   broker to subscribe to; setting it turns fleet mode on
  PARKIFY_MQTT_PORT   default 1883
  PARKIFY_FLEET_DB    SQLite file for fleet events; omit to keep fleet state in memory
"""
import os
import sqlite3
import sys
import threading
from contextlib import asynccontextmanager
from typing import Dict, List

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel

PI_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'Raspberry Pi'))
sys.path.insert(0, PI_DIR)

import parking_db  # noqa: E402  (path set up above)
from fleet import routes as fleet_routes  # noqa: E402
import camera  # noqa: E402  (optional camera occupancy model, see vision/)

STATIC_DIR = os.path.join(os.path.dirname(__file__), 'static')
FLOORS = {1: 10, 2: 15, 3: 20}  #same layout parking_db.py uses on the Pi
INGEST_MODES = ('none', 'python', 'firmware', 'firmware-signed', 'serial')


class FloorStatus(BaseModel):
    occupied: int
    total: int
    percentage: float


class ParkingStatus(BaseModel):
    total_floors: int
    total_cars: int
    floor_counts: Dict[int, FloorStatus]


class ParkingEvent(BaseModel):
    event_type: str
    floor_number: int
    timestamp: str


class Health(BaseModel):
    status: str
    ingest: str
    database_ready: bool
    signed_messages: bool = False


def ingest_mode() -> str:
    mode = os.environ.get('PARKIFY_INGEST', 'none').lower()
    if mode not in INGEST_MODES:
        raise ValueError(f"PARKIFY_INGEST must be one of {INGEST_MODES}, got {mode!r}")
    return mode


def start_ingest(app: FastAPI, mode: str, speed: float) -> None:
    """Initialise the DB and start the serial reader on a daemon thread."""
    parking_db.init_db(floors=len(FLOORS), spaces_per_floor=FLOORS)
    link = None
    if mode == 'serial':
        connect = parking_db.open_arduino_serial
        if os.environ.get('PARKIFY_HMAC_KEY'):
            import secure_link
            link = secure_link.from_env()  #raises on a placeholder or short key
    else:
        from fake_serial import open_demo_serial
        connect = lambda: open_demo_serial(mode, speed, FLOORS[1])  # noqa: E731
        if mode == 'firmware-signed':
            import secure_link
            link = secure_link.SecureLink(secure_link.DEMO_KEY)
    app.state.link = link

    def opener():
        app.state.port = connect()  #kept so shutdown can close it
        return app.state.port

    threading.Thread(target=parking_db.process_arduino_input, args=(opener, link),
                     daemon=True, name=f"ingest-{mode}").start()


def start_fleet(app: FastAPI):
    """Start the MQTT ingest if PARKIFY_MQTT_HOST is set. Returns it, or None."""
    app.state.fleet = None
    host = os.environ.get('PARKIFY_MQTT_HOST')
    if not host:
        return None
    from fleet.ingest import FleetIngest
    from fleet.state import FleetState
    from fleet.store import FleetStore

    state = FleetState()
    store = None
    db_path = os.environ.get('PARKIFY_FLEET_DB')
    if db_path:
        store = FleetStore(db_path)
        floors, sensors = store.load()
        if floors:
            state.restore(floors, sensors)  #carry on from the saved counts
        else:
            state.seed()
    else:
        state.seed()
    ingest = FleetIngest(state, host, int(os.environ.get('PARKIFY_MQTT_PORT', '1883')), store)
    ingest.start()
    app.state.fleet = state
    return ingest


@asynccontextmanager
async def lifespan(app: FastAPI):
    mode = ingest_mode()
    app.state.ingest = mode
    app.state.port = None
    app.state.link = None
    if mode != 'none':
        start_ingest(app, mode, float(os.environ.get('PARKIFY_SPEED', '1')))
    fleet_ingest = start_fleet(app)
    yield
    if fleet_ingest is not None:
        fleet_ingest.stop()
    if app.state.port is not None:
        app.state.port.close()  #stops the simulator; the reader thread then idles


app = FastAPI(
    title="Parkify API",
    description="Live occupancy for UNLV parking garages, fed by Arduino ultrasonic sensors.",
    version="2.0.0",
    lifespan=lifespan,
)


@app.middleware("http")
async def security_headers(request, call_next):
    """Headers that stop the pages being framed or content-sniffed by a browser."""
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    return response


def _db_ready() -> bool:
    try:
        parking_db.get_parking_status()
        return True
    except (sqlite3.Error, TypeError):
        #no tables yet, or the lot row is missing (fetchone() returned None)
        return False


@app.get("/health", response_model=Health)
def health():
    return Health(status="ok", ingest=app.state.ingest, database_ready=_db_ready(),
                  signed_messages=app.state.link is not None)


@app.get("/api/parking-status", response_model=ParkingStatus)
def parking_status():
    """Current occupancy for every floor. Same JSON shape as the Flask server."""
    if not _db_ready():
        raise HTTPException(503, "Database not initialised. Start an ingest mode or run parking_db.py.")
    return parking_db.get_parking_status()


@app.get("/api/floors/{floor}", response_model=FloorStatus)
def floor_status(floor: int):
    if not _db_ready():
        raise HTTPException(503, "Database not initialised.")
    floors = parking_db.get_parking_status()['floor_counts']
    if floor not in floors:
        raise HTTPException(404, f"Floor {floor} does not exist")
    return floors[floor]


@app.get("/api/recent-events", response_model=List[ParkingEvent])
def recent_events(limit: int = Query(10, ge=1, le=100)):
    """Most recent entries, exits and moves, newest first."""
    if not _db_ready():
        raise HTTPException(503, "Database not initialised.")
    return [dict(e, timestamp=str(e['timestamp'])) for e in parking_db.get_recent_events(limit)]


fleet_routes.install(app)
app.include_router(camera.router)


@app.get("/", include_in_schema=False)
def dashboard():
    return FileResponse(os.path.join(STATIC_DIR, 'dashboard.html'))
