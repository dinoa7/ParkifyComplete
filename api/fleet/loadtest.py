"""Load test for the MQTT pipeline.

    python -m fleet.loadtest --rates 100,500,1000,2000 --seconds 15     (from the api/ folder)

Starts everything locally and measures it end to end:

    100 sensor clients -> Mosquitto -> ingest (dedup, range checks, SQLite) -> WebSocket client

For each target rate it reports how many events were published, applied and
persisted, how many were lost, and latency percentiles at two points: when the
ingest applied the event, and when a WebSocket client saw it. Needs the
`mosquitto` binary on PATH. Numbers depend on the machine; the README states
where the published ones were measured.
"""
import argparse
import asyncio
import contextlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

import websockets

from .simulate import Fleet


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextlib.contextmanager
def mosquitto(port: int):
    """A throwaway local broker on 127.0.0.1:port.

    No config file is used (Ubuntu's AppArmor profile blocks mosquitto from reading
    one outside /etc/mosquitto). `-p` alone means localhost only, anonymous allowed.
    """
    binary = shutil.which("mosquitto") or "/usr/sbin/mosquitto"
    if not os.path.exists(binary):
        raise SystemExit("mosquitto not found. Install it (apt install mosquitto) or use Docker.")
    proc = subprocess.Popen([binary, "-p", str(port)], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        for _ in range(100):
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    break
            if proc.poll() is not None:
                raise SystemExit("mosquitto exited: " + proc.stderr.read().decode(errors="replace")[-500:])
            time.sleep(0.1)
        yield proc
    finally:
        proc.terminate()
        proc.wait(timeout=5)


@contextlib.contextmanager
def api_server(mqtt_port: int, http_port: int, db_path: str):
    """The real API with fleet mode on, in its own process (as it runs in Docker),
    so the load generator and the ingest do not share one Python interpreter."""
    env = dict(os.environ, PARKIFY_MQTT_HOST="127.0.0.1", PARKIFY_MQTT_PORT=str(mqtt_port),
               PARKIFY_FLEET_DB=db_path, PARKIFY_INGEST="none",
               PARKIFY_DB=os.path.join(os.path.dirname(db_path), "parking.db"))
    api_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app:app", "--app-dir", api_dir,
                             "--host", "127.0.0.1", "--port", str(http_port), "--log-level", "warning"],
                            env=env)
    base = f"http://127.0.0.1:{http_port}"
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(base + "/health", timeout=1).read()
                break
            except OSError:
                time.sleep(0.1)
        yield base
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def get_metrics(base):
    with urllib.request.urlopen(base + "/api/fleet/metrics", timeout=5) as r:
        return json.load(r)


class WsProbe:
    """A WebSocket client that records when each event reached a browser-side consumer."""

    def __init__(self, url):
        self.url = url
        self.latencies = []
        self.messages = 0
        self.events = 0
        self._stop = threading.Event()
        self.ready = threading.Event()
        self._thread = threading.Thread(target=lambda: asyncio.run(self._run()), daemon=True)
        self._thread.start()

    async def _run(self):
        async with websockets.connect(self.url, max_size=None) as ws:
            while not self._stop.is_set():
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=0.2)
                except asyncio.TimeoutError:
                    continue
                now = time.time()
                msg = json.loads(raw)
                self.messages += 1
                if msg["type"] == "snapshot":
                    self.ready.set()
                    continue
                self.events += len(msg["recent"])
                # "at" is when the ingest applied it; the push interval dominates this number
                self.latencies.extend(now - e["at"] for e in msg["recent"])

    def stop(self):
        self._stop.set()
        self._thread.join(timeout=3)


def percentile(values, p):
    if not values:
        return None
    values = sorted(values)
    return round(1000 * values[min(len(values) - 1, int(p * len(values)))], 2)


def run_rate(rate, seconds, sensors):
    mqtt_port, http_port = free_port(), free_port()
    with tempfile.TemporaryDirectory() as tmp, mosquitto(mqtt_port), \
            api_server(mqtt_port, http_port, os.path.join(tmp, "fleet.db")) as base:
        probe = WsProbe(f"ws://127.0.0.1:{http_port}/ws/fleet")
        probe.ready.wait(5)
        fleet = Fleet("127.0.0.1", mqtt_port, seed=1, limit=sensors)
        online = fleet.wait_connected()
        start = time.perf_counter()
        sent = fleet.run(rate, seconds)
        publish_time = time.perf_counter() - start

        # wait for the pipeline to drain (or give up after 15 s and report the loss)
        deadline = time.time() + 15
        while time.time() < deadline and get_metrics(base)["received"] < sent:
            time.sleep(0.05)
        time.sleep(0.6)  # one more WebSocket push and one more store flush
        m = get_metrics(base)
        from .store import FleetStore
        persisted = FleetStore(os.path.join(tmp, "fleet.db")).count_events()
        probe.stop()
        fleet.stop()
        return {
            "target_rate": rate, "sensors": online, "seconds": seconds,
            "published": sent, "achieved_rate": round(sent / publish_time, 1),
            "received": m["received"], "applied": m["applied"], "persisted": persisted,
            "lost": sent - m["received"], "duplicates": m["duplicate"],
            "rejected": m["invalid"] + m["unknown_sensor"] + m["out_of_range"],
            "ingest_latency_ms": m["latency_ms"],
            "websocket_messages": probe.messages,
            "websocket_latency_ms": {"p50": percentile(probe.latencies, 0.5),
                                     "p95": percentile(probe.latencies, 0.95),
                                     "p99": percentile(probe.latencies, 0.99)},
        }


def main():
    parser = argparse.ArgumentParser(description="Parkify MQTT pipeline load test")
    parser.add_argument("--rates", default="100,500,1000", help="comma separated events per second")
    parser.add_argument("--seconds", type=float, default=10.0)
    parser.add_argument("--sensors", type=int, default=100)
    parser.add_argument("--json", help="also write the raw results to this file")
    args = parser.parse_args()

    results = []
    print(f"{'target/s':>9}{'actual/s':>10}{'published':>11}{'applied':>9}{'saved':>8}{'lost':>6}"
          f"{'ingest p50':>12}{'p95':>8}{'p99':>8}{'ws p95':>9}  (ms)")
    for rate in [float(r) for r in args.rates.split(",")]:
        r = run_rate(rate, args.seconds, args.sensors)
        results.append(r)
        lat, ws = r["ingest_latency_ms"], r["websocket_latency_ms"]
        print(f"{r['target_rate']:>9g}{r['achieved_rate']:>10g}{r['published']:>11}{r['applied']:>9}"
              f"{r['persisted']:>8}{r['lost']:>6}{lat['p50']:>12}{lat['p95']:>8}{lat['p99']:>8}{ws['p95']:>9}")
    if args.json:
        with open(args.json, "w") as f:
            json.dump(results, f, indent=2)


if __name__ == "__main__":
    main()
