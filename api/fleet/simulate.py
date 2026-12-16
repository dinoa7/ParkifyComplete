"""Simulated sensor fleet: every sensor is its own MQTT client.

    python -m fleet.simulate --host localhost --rate 20        (run from the api/ folder)

Each simulated sensor behaves like a small device would:
- connects with its own client id and a Last Will, so the broker announces
  "offline" for it if the connection dies without a clean goodbye
- publishes a retained "online" status when it connects
- publishes events with QoS 1, a per-boot id and an increasing sequence number

A shared traffic model decides which sensor fires next so floors fill and empty
in a believable way (cars can only leave a floor that has cars on it).
"""
import argparse
import json
import random
import secrets
import threading
import time

import paho.mqtt.client as mqtt

from .layout import build_layout


class SimSensor:
    def __init__(self, sensor, host, port):
        self.sensor = sensor
        self.boot = secrets.token_hex(4)
        self.seq = 0
        self.connected = threading.Event()
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=sensor.sensor_id)
        self.client.will_set(sensor.status_topic, b"offline", qos=1, retain=True)
        self.client.on_connect = self._on_connect
        self.client.reconnect_delay_set(min_delay=1, max_delay=5)  # retry quickly after an outage
        self.client.connect_async(host, port, keepalive=30)
        self.client.loop_start()

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code == 0:
            client.publish(self.sensor.status_topic, b"online", qos=1, retain=True)
            self.connected.set()

    def publish_event(self):
        """Publish one event. Returns the paho MessageInfo (use it to wait for the broker's ack)."""
        self.seq += 1
        payload = {"event": "entry" if self.sensor.direction == "in" else "exit",
                   "seq": self.seq, "boot": self.boot, "ts": time.time()}
        return self.client.publish(self.sensor.event_topic, json.dumps(payload), qos=1)

    def republish_last(self):
        """Send the previous message again, as a retransmitting device would."""
        payload = {"event": "entry" if self.sensor.direction == "in" else "exit",
                   "seq": self.seq, "boot": self.boot, "ts": time.time()}
        return self.client.publish(self.sensor.event_topic, json.dumps(payload), qos=1)

    def stop(self, clean=True):
        if clean:
            self.client.publish(self.sensor.status_topic, b"offline", qos=1, retain=True).wait_for_publish(2)
            self.client.disconnect()
            self.client.loop_stop()
        else:
            # drop the TCP connection without an MQTT DISCONNECT: the broker fires the Last Will
            self.client.loop_stop()
            sock = self.client.socket()
            if sock:
                sock.close()


class Fleet:
    """All simulated sensors plus the traffic model that drives them."""

    def __init__(self, host="localhost", port=1883, fill=0.4, seed=None, limit=None):
        layout = build_layout()
        self.rng = random.Random(seed)
        sensors = layout["sensors"][:limit] if limit else layout["sensors"]
        self.sensors = [SimSensor(s, host, port) for s in sensors]
        self.occupied = {}
        self.capacity = {}
        for g in layout["garages"]:
            for f in g["floors"]:
                key = (g["id"], f["floor"])
                self.capacity[key] = f["capacity"]
                self.occupied[key] = int(f["capacity"] * fill)

    def wait_connected(self, timeout=20.0) -> int:
        deadline = time.time() + timeout
        for s in self.sensors:
            s.connected.wait(max(0.0, deadline - time.time()))
        return sum(s.connected.is_set() for s in self.sensors)

    def step(self):
        """Fire one plausible event: pick a sensor whose floor can take the change."""
        for _ in range(50):
            sim = self.rng.choice(self.sensors)
            key = (sim.sensor.garage, sim.sensor.floor)
            change = 1 if sim.sensor.direction == "in" else -1
            if 0 <= self.occupied[key] + change <= self.capacity[key]:
                self.occupied[key] += change
                return sim.publish_event()
        return None

    def run(self, rate: float, duration: float = None):
        """Publish at `rate` events per second until duration passes (or forever)."""
        start = time.perf_counter()
        sent = 0
        while duration is None or time.perf_counter() - start < duration:
            due = start + sent / rate
            delay = due - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
            self.step()
            sent += 1
        return sent

    def stop(self):
        for s in self.sensors:
            s.stop()


def main():
    parser = argparse.ArgumentParser(description="Simulated Parkify sensor fleet")
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=1883)
    parser.add_argument("--rate", type=float, default=10.0, help="events per second across the fleet")
    parser.add_argument("--sensors", type=int, default=None, help="use only the first N sensors")
    parser.add_argument("--seed", type=int, default=None)
    args = parser.parse_args()

    fleet = Fleet(args.host, args.port, seed=args.seed, limit=args.sensors)
    while True:
        online = fleet.wait_connected(timeout=5)
        if online == len(fleet.sensors):
            break
        print(f"waiting for broker at {args.host}:{args.port} ({online}/{len(fleet.sensors)} sensors connected)")
    print(f"{online} sensors online, publishing {args.rate:g} events/s")
    try:
        fleet.run(args.rate)
    except KeyboardInterrupt:
        pass
    finally:
        fleet.stop()


if __name__ == "__main__":
    main()
