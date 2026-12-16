"""Fake Arduino serial ports so the Pi software runs without hardware.

Both classes mimic the small part of pyserial's Serial that parking_db uses:
in_waiting, readline() and close(). Lines are produced on a background thread
and come out as bytes ending in CRLF, which is what Serial.println() sends.

PythonTraffic  generates "CarEnters,1" / "CarExits,2" / "Human,N" lines directly.
FirmwareSim    runs the real carCounter.ino in the host simulator
               (ArduinoCode/host/firmware_sim) and forwards what it prints, so
               the detection logic is the actual firmware, not a Python copy.
"""
import os
import queue
import random
import shutil
import subprocess
import threading

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
FIRMWARE_SIM = os.environ.get(
    'PARKIFY_FIRMWARE_SIM',
    os.path.join(REPO_ROOT, 'ArduinoCode', 'host', 'firmware_sim'))


class _QueuedSerial:
    """Shared plumbing: a producer thread fills a queue that readline() drains."""

    def __init__(self):
        self._lines = queue.Queue()
        self._stop = threading.Event()

    @property
    def in_waiting(self):
        return self._lines.qsize()

    def readline(self):
        try:
            return self._lines.get(timeout=1)
        except queue.Empty:
            return b''  #same as a real port hitting its read timeout

    def _emit(self, text):
        self._lines.put(text.encode('utf-8') + b'\r\n')

    def write(self, data):
        """Bytes from the Pi to the Arduino. Ignored unless a subclass uses them."""
        return len(data)

    def close(self):
        self._stop.set()


class PythonTraffic(_QueuedSerial):
    """Random but plausible traffic for one garage floor.

    Tracks how many cars it has let in so exits never outnumber entries and
    entries stop at capacity, which keeps the dashboard numbers sensible.
    """

    def __init__(self, speed=1.0, capacity=10, seed=None, start=True):
        super().__init__()
        self.speed = max(speed, 0.01)
        self.capacity = capacity
        self.parked = 0
        self._rng = random.Random(seed)
        if start:
            threading.Thread(target=self._run, daemon=True).start()

    def next_event(self):
        """Pick the next message without any waiting; used by the thread and the tests."""
        r = self._rng.random()
        if r < 0.15:
            return f"Human,{self._rng.choice([1, 2])}"
        want_enter = self._rng.random() < 0.55
        if self.parked == 0 or (want_enter and self.parked < self.capacity):
            self.parked += 1
            return "CarEnters,1"
        self.parked -= 1
        return "CarExits,2"

    def _run(self):
        while not self._stop.is_set():
            #a gap of 1.5 to 5 seconds between detections, scaled by speed
            if self._stop.wait(self._rng.uniform(1.5, 5.0) / self.speed):
                break
            self._emit(self.next_event())


class FirmwareSim(_QueuedSerial):
    """Streams serial output from the host build of carCounter.ino."""

    def __init__(self, speed=1.0, capacity=10, binary=FIRMWARE_SIM):
        super().__init__()
        if not (os.path.isfile(binary) and os.access(binary, os.X_OK)):
            raise FileNotFoundError(
                f"{binary} not found. Build it with: make -C ArduinoCode/host {os.path.basename(binary)}")
        self._proc = subprocess.Popen(
            [binary, '--realtime', '--speed', str(speed), '--capacity', str(capacity)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        threading.Thread(target=self._pump, daemon=True).start()

    def write(self, data):
        """Forward bytes from the Pi (the session nonce) to the simulated firmware."""
        try:
            self._proc.stdin.write(data.decode('utf-8', errors='replace'))
            self._proc.stdin.flush()
        except (BrokenPipeError, ValueError):
            pass  #simulator already stopped
        return len(data)

    def _pump(self):
        for line in self._proc.stdout:
            if self._stop.is_set():
                break
            self._emit(line.strip())

    def close(self):
        super().close()
        self._proc.terminate()


def open_demo_serial(kind='python', speed=1.0, capacity=10):
    """Return a fake serial port. 'firmware' falls back to 'python' if the
    simulator has not been built and no compiler is available to build it."""
    if kind in ('firmware', 'firmware-signed'):
        binary = FIRMWARE_SIM + ('_signed' if kind == 'firmware-signed' else '')
        if not os.path.exists(binary) and shutil.which('make') and shutil.which('g++'):
            subprocess.run(['make', '-s', '-C', os.path.dirname(binary), os.path.basename(binary)],
                           check=False)
        try:
            return FirmwareSim(speed=speed, capacity=capacity, binary=binary)
        except FileNotFoundError as e:
            if kind == 'firmware-signed':
                raise  #an unsigned fallback would be rejected by the signature check
            print(f"{e}\nFalling back to the Python traffic simulator.")
    return PythonTraffic(speed=speed, capacity=capacity)
