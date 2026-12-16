"""In-memory fleet state: occupancy per floor, sensor health, metrics.

All MQTT messages funnel into FleetState.apply_event(), which is the one place
that decides whether an event counts. It is thread-safe (the MQTT client calls
it from its own thread while the web server reads snapshots).
"""
import threading
import time
from collections import deque
from typing import Dict, Optional

from .layout import build_layout

RECENT_EVENTS = 200          # ring buffer shown on the map
LATENCY_SAMPLES = 20000      # most recent end-to-end latencies kept for percentiles


class FleetState:
    def __init__(self, layout: Optional[Dict] = None, clock=time.time):
        layout = layout or build_layout()
        self._lock = threading.Lock()
        self._clock = clock
        self.version = 0  # bumps on every visible change; WebSocket clients poll it
        self.garages = {g["id"]: g for g in layout["garages"]}
        self.floors = {}
        for g in layout["garages"]:
            for f in g["floors"]:
                self.floors[(g["id"], f["floor"])] = {
                    "garage": g["id"], "floor": f["floor"], "capacity": f["capacity"],
                    "occupied": 0, "version": 0}
        self.sensors = {
            s.sensor_id: {"id": s.sensor_id, "garage": s.garage, "floor": s.floor,
                          "direction": s.direction, "online": False, "boot": None,
                          "last_seq": 0, "events": 0, "last_seen": None, "version": 0}
            for s in layout["sensors"]}
        self.recent = deque(maxlen=RECENT_EVENTS)
        self.latencies = deque(maxlen=LATENCY_SAMPLES)
        self.counters = {"received": 0, "applied": 0, "duplicate": 0, "out_of_range": 0,
                         "unknown_sensor": 0, "invalid": 0, "missed": 0}
        self.started = clock()
        self.pending_log = []  # applied events waiting to be written to SQLite

    # ---- writes ----

    def seed(self, fill: float = 0.4):
        """Start each floor partly full so the demo map is not empty."""
        with self._lock:
            for f in self.floors.values():
                f["occupied"] = int(f["capacity"] * fill)
            self.version += 1

    def restore(self, floors, sensors):
        """Load counts and per-sensor sequence numbers saved by FleetStore."""
        with self._lock:
            for garage, floor, occupied in floors:
                f = self.floors.get((garage, floor))
                if f:
                    f["occupied"] = max(0, min(f["capacity"], occupied))
            for sensor_id, boot, last_seq in sensors:
                s = self.sensors.get(sensor_id)
                if s:
                    s["boot"], s["last_seq"] = boot, last_seq
            self.version += 1

    def apply_event(self, topic_garage, topic_floor, sensor_id, payload) -> str:
        """Apply one sensor event. Returns what happened to it (a key of self.counters).

        payload: {"event": "entry"|"exit", "seq": int, "boot": str, "ts": float}
        """
        now = self._clock()
        with self._lock:
            self.counters["received"] += 1
            result = self._apply_locked(topic_garage, topic_floor, sensor_id, payload, now)
            self.counters[result] += 1
            return result

    def _apply_locked(self, topic_garage, topic_floor, sensor_id, payload, now) -> str:
        s = self.sensors.get(sensor_id)
        # the topic must match where this sensor is registered, so a client that
        # can publish cannot move a sensor to another garage by changing the topic
        if s is None or s["garage"] != topic_garage or s["floor"] != topic_floor:
            return "unknown_sensor"
        if not isinstance(payload, dict):
            return "invalid"
        event, seq, boot = payload.get("event"), payload.get("seq"), payload.get("boot")
        expected = "entry" if s["direction"] == "in" else "exit"
        if event != expected or isinstance(seq, bool) or not isinstance(seq, int) or seq < 1 \
                or not isinstance(boot, str) or not 1 <= len(boot) <= 32:
            return "invalid"

        # QoS 1 means "at least once": the broker may deliver a message twice.
        # (boot, seq) identifies a message, so a repeat is dropped here.
        if boot == s["boot"]:
            if seq <= s["last_seq"]:
                return "duplicate"
            self.counters["missed"] += seq - s["last_seq"] - 1
        s["boot"], s["last_seq"] = boot, seq
        s["last_seen"] = now
        s["version"] = self.version + 1

        f = self.floors[(s["garage"], s["floor"])]
        change = 1 if event == "entry" else -1
        if not 0 <= f["occupied"] + change <= f["capacity"]:
            self.version += 1  # the sensor's seq advanced, so sensor state did change
            return "out_of_range"

        f["occupied"] += change
        self.version += 1
        f["version"] = self.version
        s["events"] += 1
        ts = payload.get("ts")
        if isinstance(ts, (int, float)) and not isinstance(ts, bool):
            self.latencies.append(max(0.0, now - ts))
        record = {"v": self.version, "sensor": sensor_id, "garage": s["garage"],
                  "floor": s["floor"], "event": event, "at": now}
        self.recent.append(record)
        self.pending_log.append((sensor_id, s["garage"], s["floor"], event, boot, seq, now))
        return "applied"

    def set_sensor_status(self, sensor_id, online: bool):
        with self._lock:
            s = self.sensors.get(sensor_id)
            if s is None or s["online"] == online:
                return
            s["online"] = online
            self.version += 1
            s["version"] = self.version

    def drain_log(self):
        """Hand the store everything applied since the last call, plus current counts."""
        with self._lock:
            events, self.pending_log = self.pending_log, []
            if not events:
                return [], [], []
            floors = [(f["garage"], f["floor"], f["occupied"]) for f in self.floors.values()]
            sensors = [(s["id"], s["boot"], s["last_seq"]) for s in self.sensors.values() if s["boot"]]
            return events, floors, sensors

    # ---- reads ----

    def _garage_view(self):
        out = []
        for gid, g in self.garages.items():
            floors = [{"floor": f["floor"], "capacity": f["capacity"], "occupied": f["occupied"]}
                      for (fg, _), f in sorted(self.floors.items()) if fg == gid]
            occupied = sum(f["occupied"] for f in floors)
            out.append({"id": gid, "name": g["name"], "lat": g["lat"], "lng": g["lng"],
                        "capacity": g["capacity"], "occupied": occupied,
                        "percentage": round(100 * occupied / g["capacity"], 1), "floors": floors})
        return out

    def snapshot(self) -> Dict:
        with self._lock:
            return {"type": "snapshot", "version": self.version, "garages": self._garage_view(),
                    "sensors": [{k: s[k] for k in ("id", "garage", "floor", "direction", "online", "events")}
                                for s in self.sensors.values()],
                    "recent": list(self.recent)[-30:], "metrics": self._metrics_locked()}

    def delta(self, since: int) -> Optional[Dict]:
        """Changes after version `since`, or None if nothing changed."""
        with self._lock:
            if self.version == since:
                return None
            floors = [{"garage": f["garage"], "floor": f["floor"], "occupied": f["occupied"]}
                      for f in self.floors.values() if f["version"] > since]
            sensors = [{"id": s["id"], "online": s["online"], "events": s["events"]}
                       for s in self.sensors.values() if s["version"] > since]
            recent = [r for r in self.recent if r["v"] > since][-50:]
            return {"type": "delta", "version": self.version, "floors": floors, "sensors": sensors,
                    "recent": recent, "metrics": self._metrics_locked()}

    def metrics(self) -> Dict:
        with self._lock:
            return self._metrics_locked()

    def _metrics_locked(self) -> Dict:
        lat = sorted(self.latencies)

        def pct(p):
            return round(1000 * lat[min(len(lat) - 1, int(p * len(lat)))], 2) if lat else None

        return {**self.counters,
                "sensors_online": sum(s["online"] for s in self.sensors.values()),
                "sensors_total": len(self.sensors),
                "uptime_s": round(self._clock() - self.started, 1),
                "latency_ms": {"p50": pct(0.50), "p95": pct(0.95), "p99": pct(0.99),
                               "samples": len(lat)}}
