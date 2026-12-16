"""Bridge the single-garage serial protocol onto MQTT.

    python -m fleet.serial_bridge --source firmware        (run from the api/ folder)

Reads the lines the Arduino sends ("CarEnters,1" / "CarExits,2") and republishes
them as fleet events, so the real board (or the firmware simulator) shows up on
the campus map as one entry sensor and one exit sensor. This is what would run
on the Raspberry Pi if each garage had a Pi forwarding to a central broker.
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "Raspberry Pi")))

from .layout import build_layout  # noqa: E402
from .simulate import SimSensor  # noqa: E402


class SerialBridge:
    def __init__(self, host, port, entry_sensor="cg-f1-in-1", exit_sensor="cg-f1-out-1"):
        by_id = {s.sensor_id: s for s in build_layout()["sensors"]}
        self.entry = SimSensor(by_id[entry_sensor], host, port)
        self.exit = SimSensor(by_id[exit_sensor], host, port)
        self.forwarded = 0

    def wait_connected(self, timeout=10):
        return self.entry.connected.wait(timeout) and self.exit.connected.wait(timeout)

    def handle_line(self, line: str):
        """Forward one serial line. Human detections and malformed lines are ignored."""
        event = line.strip().split(",")[0]
        target = {"CarEnters": self.entry, "CarExits": self.exit}.get(event)
        if target is None:
            return None
        self.forwarded += 1
        return target.publish_event()

    def run(self, ser, stop=lambda: False):
        while not stop():
            if ser.in_waiting > 0:
                self.handle_line(ser.readline().decode("utf-8", errors="replace"))
            else:
                time.sleep(0.01)

    def stop(self):
        self.entry.stop()
        self.exit.stop()


def main():
    parser = argparse.ArgumentParser(description="Forward Arduino serial events to MQTT")
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=1883)
    parser.add_argument("--source", choices=["serial", "firmware", "python"], default="serial",
                        help="serial: real Arduino; firmware: carCounter.ino in the simulator")
    parser.add_argument("--speed", type=float, default=1.0)
    args = parser.parse_args()

    import parking_db
    from fake_serial import open_demo_serial
    ser = parking_db.open_arduino_serial() if args.source == "serial" else open_demo_serial(args.source, args.speed)
    bridge = SerialBridge(args.host, args.port)
    if not bridge.wait_connected():
        raise SystemExit(f"could not reach the MQTT broker at {args.host}:{args.port}")
    print(f"Bridging {args.source} events to mqtt://{args.host}:{args.port}")
    try:
        bridge.run(ser)
    except KeyboardInterrupt:
        pass
    finally:
        bridge.stop()


if __name__ == "__main__":
    main()
