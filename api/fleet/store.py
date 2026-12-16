"""SQLite persistence for the fleet, written in batches.

Committing once per event would cap the pipeline at a few hundred events per
second on an SD card. Instead the ingest service hands over everything applied
in the last interval and it is written in one transaction.
"""
import sqlite3


class FleetStore:
    def __init__(self, path: str):
        self.path = path
        conn = sqlite3.connect(path)
        conn.executescript(
            "CREATE TABLE IF NOT EXISTS fleet_events ("
            " id INTEGER PRIMARY KEY, sensor_id TEXT NOT NULL, garage TEXT NOT NULL,"
            " floor INTEGER NOT NULL, event TEXT NOT NULL, boot TEXT NOT NULL,"
            " seq INTEGER NOT NULL, received_at REAL NOT NULL,"
            " UNIQUE (sensor_id, boot, seq));"  # the database also refuses a duplicate
            "CREATE TABLE IF NOT EXISTS fleet_floors ("
            " garage TEXT NOT NULL, floor INTEGER NOT NULL, occupied INTEGER NOT NULL,"
            " PRIMARY KEY (garage, floor));"
            "CREATE TABLE IF NOT EXISTS fleet_sensors ("
            " sensor_id TEXT PRIMARY KEY, boot TEXT NOT NULL, last_seq INTEGER NOT NULL);")
        conn.commit()
        conn.close()

    def load(self):
        conn = sqlite3.connect(self.path)
        floors = conn.execute("SELECT garage, floor, occupied FROM fleet_floors").fetchall()
        sensors = conn.execute("SELECT sensor_id, boot, last_seq FROM fleet_sensors").fetchall()
        conn.close()
        return floors, sensors

    def write_batch(self, events, floors, sensors) -> int:
        if not events:
            return 0
        conn = sqlite3.connect(self.path)
        try:
            with conn:  # one transaction for the whole batch
                conn.executemany(
                    "INSERT OR IGNORE INTO fleet_events "
                    "(sensor_id, garage, floor, event, boot, seq, received_at) VALUES (?,?,?,?,?,?,?)",
                    events)
                conn.executemany(
                    "INSERT INTO fleet_floors (garage, floor, occupied) VALUES (?,?,?) "
                    "ON CONFLICT (garage, floor) DO UPDATE SET occupied = excluded.occupied", floors)
                conn.executemany(
                    "INSERT INTO fleet_sensors (sensor_id, boot, last_seq) VALUES (?,?,?) "
                    "ON CONFLICT (sensor_id) DO UPDATE SET boot = excluded.boot, last_seq = excluded.last_seq",
                    sensors)
        finally:
            conn.close()
        return len(events)

    def count_events(self) -> int:
        conn = sqlite3.connect(self.path)
        n = conn.execute("SELECT COUNT(*) FROM fleet_events").fetchone()[0]
        conn.close()
        return n
