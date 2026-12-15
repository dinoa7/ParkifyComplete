"""Garage layout for the fleet demo.

Garage names, addresses, coordinates and total capacities are the ones the
Parkify website already shows. The split into floors and the number of sensors
per floor are illustrative: the prototype only ever had one sensor pair.
"""
from dataclasses import dataclass
from typing import Dict, List

TOPIC_ROOT = "parkify/v1"


@dataclass(frozen=True)
class Sensor:
    sensor_id: str   # e.g. "cg-f2-in-1"
    garage: str      # e.g. "cottage-grove"
    floor: int
    direction: str   # "in" or "out"

    @property
    def event_topic(self) -> str:
        return f"{TOPIC_ROOT}/{self.garage}/{self.floor}/{self.sensor_id}/event"

    @property
    def status_topic(self) -> str:
        return f"{TOPIC_ROOT}/{self.garage}/{self.floor}/{self.sensor_id}/status"


# id, display name, short code, lat, lng, capacity, floors, sensor pairs per floor
GARAGES = [
    ("cottage-grove", "Cottage Grove Garage", "cg", 36.1112, -115.1401, 2031, 5, 4),
    ("tropicana", "Tropicana Garage", "tr", 36.1030, -115.1431, 1752, 5, 4),
    ("gateway", "University Gateway Garage", "gw", 36.10342, -115.136193, 534, 5, 2),
]


def floor_capacities(total: int, floors: int) -> List[int]:
    """Split a garage's capacity evenly, giving any remainder to the lower floors."""
    base, extra = divmod(total, floors)
    return [base + (1 if i < extra else 0) for i in range(floors)]


def build_layout() -> Dict:
    """Garages with floors and the full sensor list (100 sensors by default)."""
    garages, sensors = [], []
    for gid, name, code, lat, lng, capacity, floors, pairs in GARAGES:
        caps = floor_capacities(capacity, floors)
        garages.append({
            "id": gid, "name": name, "lat": lat, "lng": lng, "capacity": capacity,
            "floors": [{"floor": f + 1, "capacity": caps[f]} for f in range(floors)],
        })
        for f in range(1, floors + 1):
            for p in range(1, pairs + 1):
                for direction in ("in", "out"):
                    sensors.append(Sensor(f"{code}-f{f}-{direction}-{p}", gid, f, direction))
    return {"garages": garages, "sensors": sensors}


def parse_topic(topic: str):
    """Return (garage, floor, sensor_id, kind) or None if the topic is not ours."""
    parts = topic.split("/")
    if len(parts) != 6 or "/".join(parts[:2]) != TOPIC_ROOT or parts[5] not in ("event", "status"):
        return None
    if not parts[3].isdigit():
        return None
    return parts[2], int(parts[3]), parts[4], parts[5]
