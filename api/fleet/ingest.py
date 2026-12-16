"""MQTT ingest: subscribes to every sensor and feeds FleetState.

Reconnects on its own if the broker restarts (paho's reconnect loop), and
re-subscribes in on_connect so no subscription is lost across a reconnect.
"""
import json
import threading

import paho.mqtt.client as mqtt

from .layout import TOPIC_ROOT, parse_topic
from .state import FleetState
from .store import FleetStore

MAX_PAYLOAD = 512  # bytes; real events are about 80


class FleetIngest:
    def __init__(self, state: FleetState, host: str, port: int = 1883, store: FleetStore = None,
                 flush_interval: float = 0.25, client_id: str = "parkify-ingest"):
        self.state, self.store = state, store
        self.host, self.port = host, port
        self.flush_interval = flush_interval
        self.connected = threading.Event()
        self._stop = threading.Event()
        # clean_session=False + a fixed client id: the broker queues QoS 1 events
        # for us while we are down and delivers them when we come back
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id,
                                  clean_session=False)
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = self._on_message
        self.client.reconnect_delay_set(min_delay=1, max_delay=10)
        self._flusher = None

    def start(self):
        self.client.connect_async(self.host, self.port, keepalive=30)
        self.client.loop_start()
        if self.store:
            self._flusher = threading.Thread(target=self._flush_loop, daemon=True, name="fleet-flush")
            self._flusher.start()

    def stop(self):
        self._stop.set()
        self.client.loop_stop()
        self.client.disconnect()
        if self._flusher:
            self._flusher.join(timeout=2)
        self.flush()

    def flush(self) -> int:
        if not self.store:
            return 0
        return self.store.write_batch(*self.state.drain_log())

    def _flush_loop(self):
        while not self._stop.wait(self.flush_interval):
            try:
                self.flush()
            except Exception as e:  # keep ingesting even if a write fails
                print(f"fleet store write failed: {e}")

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code == 0:
            client.subscribe([(f"{TOPIC_ROOT}/+/+/+/event", 1), (f"{TOPIC_ROOT}/+/+/+/status", 1)])
            self.connected.set()

    def _on_disconnect(self, client, userdata, flags, reason_code, properties):
        self.connected.clear()

    def _on_message(self, client, userdata, msg):
        parsed = parse_topic(msg.topic)
        if parsed is None:
            return
        garage, floor, sensor_id, kind = parsed
        if kind == "status":
            self.state.set_sensor_status(sensor_id, msg.payload == b"online")
            return
        payload = None
        if len(msg.payload) <= MAX_PAYLOAD:
            try:
                payload = json.loads(msg.payload)
            except (ValueError, UnicodeDecodeError):
                payload = None
        self.state.apply_event(garage, floor, sensor_id, payload)
