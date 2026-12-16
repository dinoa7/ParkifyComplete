<p align="center">
  <img src="ParkifyDemo/logo%20for%20poster.png" alt="Parkify: parking made easy" width="420">
</p>

# UNLV Parkify

[![CI](https://github.com/dinoa7/ParkifyComplete/actions/workflows/ci.yml/badge.svg)](https://github.com/dinoa7/ParkifyComplete/actions/workflows/ci.yml)

Parkify counts cars entering and leaving a parking garage with ultrasonic sensors and shows live
occupancy to drivers. An Arduino classifies what passes each sensor, a Raspberry Pi keeps the
count in a database, and a web page and an iPhone app display it.

It started as a UNLV Computer Science senior design project built by a team of four. The team
version was not finished. I completed and revamped it on my own afterward: I fixed the firmware
and the Pi software, and later added tests and a hardware-free demo. The [project history](#project-history) section
says exactly which parts are which.

<p align="center">
  <img src="ParkifyDemo/hard1.png" alt="Sensor unit: ultrasonic sensor on the enclosure, Raspberry Pi on top" width="48%">
  <img src="ParkifyDemo/hard3.png" alt="Inside the enclosure: Arduino and breadboard" width="48%">
</p>
<p align="center"><em>The prototype sensor unit. Left: ultrasonic sensor on the enclosure with the Raspberry Pi on top. Right: the Arduino and breadboard inside.</em></p>

## Try it in one command (no hardware needed)

```bash
docker compose up --build
```

Open <http://localhost:8000> for a live dashboard and <http://localhost:8000/docs> for the API.

The demo does not fake the detection logic. It compiles the real Arduino sketch
(`ArduinoCode/carCounter.ino`, unmodified) for your computer, feeds it simulated echo timings
from the two ultrasonic sensors, and pipes the serial lines it prints into the same Python code
that runs on the Raspberry Pi. Only the physical sensors and the USB cable are simulated.

## How it works

```mermaid
flowchart LR
    S1["Ultrasonic sensor 1<br>(entry lane)"] --> A
    S2["Ultrasonic sensor 2<br>(exit lane)"] --> A
    A["Arduino<br>carCounter.ino<br>one state machine per sensor"]
    A -- "USB serial, 9600 baud<br>CarEnters,1 / CarExits,2 / Human,1" --> P
    P["Raspberry Pi<br>parking_db.py"] --> DB[("SQLite<br>parking.db")]
    DB --> F["Flask server<br>parking-status.py"]
    DB --> API["FastAPI service<br>api/app.py"]
    F --> W["Website"]
    API --> D["Live dashboard"]
    SIM["Host simulator<br>(same sketch, fake sensors)"] -. "demo mode" .-> P
```

### Firmware: telling cars from people

Each sensor gets its own small state machine, so the two lanes never block each other:

```
IDLE  --object closer than 50 cm-->  DETECTING  --event sent-->  COOLDOWN  --1 s-->  IDLE
```

While an object is in view, the firmware tracks how long it stays and how much its distance changes:

| What the sensor sees | Classified as | Serial message |
| --- | --- | --- |
| Object holds a steady distance for 500 ms | Car | `CarEnters,1` or `CarExits,2` |
| Object is gone in under 200 ms | Person walking past | `Human,<sensor>` |
| Distance jumps by more than 10 cm | Person (erratic movement) | `Human,<sensor>` |

The one second cooldown stops one car from being counted twice. The Pi ignores `Human` messages,
so pedestrians never change the count.

The prototype runs on an Arduino UNO R4 WiFi. The sketch uses only the core Arduino API, so it
also builds for a classic Uno.

| Signal | Arduino pin |
| --- | --- |
| Sensor 1 trigger / echo | 9 / 10 |
| Sensor 2 trigger / echo | 11 / 12 |

### Raspberry Pi

`Raspberry Pi/parking_db.py` reads the serial port, reconnects on its own if the cable drops,
and writes each entry and exit to SQLite (per-floor occupancy plus an event log).
`Raspberry Pi/parking-status.py` is a small Flask server that serves the website and the
occupancy as JSON. `startup.sh` and `INSTRUCTIONS.txt` describe the boot setup and wiring order
used on the prototype.

### Clients

<p align="center">
  <img src="ParkifyDemo/webpage%20final.PNG" alt="Parkify website with a map and garage cards" width="62%">
  <img src="ParkifyDemo/app2.png" alt="Parkify iPhone app" width="18%">
  <img src="ParkifyDemo/app3.png" alt="Parkify iPhone app garage list" width="18%">
</p>

- **Website** (`Website/`): Google Map of the three UNLV garages with capacity cards.
- **iPhone app** (`IPhoneApp/`): SwiftUI and MapKit, with a Core Motion check that blocks use while driving.

Both clients currently show fixed sample numbers for the three garages. They are not wired to
the live count yet. The new dashboard at `/` in the API is the view that reads live data.

## Testing embedded code without the board

The firmware is tested on a PC by compiling the unmodified `.ino` against a small mock of the
Arduino API (`ArduinoCode/host/arduino_mock.h`). The mock provides a virtual clock and turns a
scripted distance into the echo time `pulseIn()` would return, so tests can say "a car sits at
30 cm for 0.8 s" and check the serial output.

```bash
make -C ArduinoCode/host test
```

The 14 tests cover car, pedestrian and erratic-movement classification, the distance threshold,
the cooldown, both sensors firing at once, and the message format the Pi parser expects. Two
tests pin down known limitations of the current thresholds instead of hiding them:

- A car that clears the sensor between 200 ms and 500 ms reads as `Human`.
- A car that parks under a sensor is reported again after every cooldown.

A second suite of 17 tests covers the signed firmware and its HMAC code. The Python side has 71 tests (`python -m pytest`) covering the database, the serial protocol,
reconnect behaviour, both web servers, and an end-to-end run where the simulated firmware's
output drives the real Pi reader. GitHub Actions runs everything, compiles the sketch for an
classic Arduino Uno with `avr-gcc` as a build check (the UNO R4 WiFi build is done in the
Arduino IDE), and builds the Docker image on every push.

## Security

[`docs/SECURITY.md`](docs/SECURITY.md) is a threat model and an attack-and-fix write-up for the
project. In the original design the Pi believed any line of text on the serial link, so a
handful of injected lines could fill or empty a garage on the dashboard. The fixes:

- **Signed sensor messages.** An opt-in firmware (`ArduinoCode/carCounterSigned/`) signs every
  event with HMAC-SHA256 over a session nonce and a sequence number. The Pi rejects forged,
  altered and replayed messages. SHA-256 and HMAC are implemented from scratch for the
  microcontroller (about 150 lines, 10.4 KB of flash on an Uno) and checked against RFC 4231.
- **Range checks.** The count can no longer go below zero or above capacity.
- **An attack demo** you can run without hardware:

```
$ python3 security/attack_demo.py
Attack                                        Unsigned   Signed   Rejected because
Spoof 7 entries (fill the lot)                   10 cars   3 cars   7 bad format
Spoof 7 exits (hide real cars)                    0 cars   3 cars   7 bad format
Replay one captured entry 7 times                10 cars   3 cars   7 replayed
Flip a real exit into an entry                    4 cars   3 cars   1 bad tag
```

Signed mode has been tested in the simulator and compiled for an Uno, not yet run on the
physical prototype. The original unsigned firmware keeps working as before.

## Scaling up: 100 sensors over MQTT

The prototype is one sensor pair on one USB cable. [`docs/FLEET.md`](docs/FLEET.md) covers the
campus-sized version: 100 simulated sensors, each its own MQTT client, publishing to a Mosquitto
broker, one ingest service, and a live map pushed to the browser over a WebSocket.

```bash
docker compose -f docker-compose.fleet.yml up --build     # then open http://localhost:8000/fleet
```

<p align="center"><img src="docs/images/fleet-map.png" alt="Live fleet map of three garages" width="85%"></p>

- QoS 1 delivery with an idempotent ingest, so a retransmitted event never counts twice.
- Sensor health from MQTT Last Will messages, and a count of events that never arrived.
- Load tested at 3,000 events per second with none lost and p99 latency under 5 ms, on a
  4 vCPU cloud VM over loopback. That rate was the load generator's limit, not the pipeline's.
- Tests kill the broker mid-run, cut sensor connections and publish hostile messages.

All 100 sensors are simulated. A bridge (`api/fleet/serial_bridge.py`) lets the real Arduino
join as two of them.

## Camera occupancy with YOLO (added later)

The gate sensors count cars going in and out. They cannot say which spaces are free, and one
missed car makes the count drift. As a second, independent measurement, `vision/` has a small
YOLO model that looks at a photo of a car park and marks each space empty or occupied.

<p align="center"><img src="docs/images/camera-demo.jpg" alt="Camera demo page: detected empty and occupied spaces" width="80%"></p>

It is trained and tested on the public PKLot dataset, split by day. On days the model never
saw, from the same three camera views, it finds 99.2% of the labelled spaces and gets the
status right for 98.6% of those. It does not transfer to a new camera view: a model trained
without one of the three views found only 2.9% of that view's spaces, so it needs training
photos from each camera it is used with. Run the Docker demo and open
<http://localhost:8000/camera>, or read [`vision/README.md`](vision/README.md) for the data,
the numbers and the limits.

This is a software experiment on dataset photos. No camera was ever fitted to the Parkify
prototype, and the model does not feed the garage counts.

## Running it

### On the real hardware (original flow, unchanged)

1. Wire the sensors, Arduino and Pi in the order given in `INSTRUCTIONS.txt`.
2. Flash `ArduinoCode/carCounter.ino` with the Arduino IDE (board: Arduino UNO R4 WiFi).
3. On the Pi: `pip install -r "Raspberry Pi/requirements.txt"`
4. `python3 "Raspberry Pi/parking_db.py"` to start counting.
5. `python3 "Raspberry Pi/parking-status.py"` to serve the site and JSON on port 5000.

The serial port defaults to `/dev/ttyACM0`. Set `PARKIFY_SERIAL_PORT` to change it.
For the map, copy `Website/config.example.js` to `Website/config.js` and add a Google Maps key.

### Without hardware, without Docker

```bash
pip install -r requirements-dev.txt
make -C ArduinoCode/host firmware_sim            # optional, needs g++

python3 "Raspberry Pi/parking_db.py" --demo firmware   # real sketch in the simulator
python3 "Raspberry Pi/parking_db.py" --demo            # pure Python traffic, no compiler needed

# or the API with a built-in feed and dashboard:
PARKIFY_INGEST=firmware uvicorn app:app --app-dir api --port 8000
```

`PARKIFY_INGEST` can be `firmware`, `python`, `serial` (a real Arduino) or `none` (read only).

### API

| Endpoint | Returns |
| --- | --- |
| `GET /api/parking-status` | Occupancy for every floor (same JSON as the Flask server) |
| `GET /api/floors/{n}` | One floor |
| `GET /api/recent-events?limit=10` | Latest entries and exits |
| `GET /camera`, `POST /api/camera/analyze` | Camera demo page and free-space count for a photo ([details](vision/README.md)) |
| `GET /health` | Service and database state |
| `GET /docs` | Interactive OpenAPI docs |

### Known-good versions

`requirements-lock.txt` lists the exact library versions the test suite last passed with. CI
and the Docker image install with it. For the same set on your machine:

```bash
pip install -r requirements-dev.txt -c requirements-lock.txt
```

The Dockerfile pins Python 3.12 and gcc 14, and the AVR build script pins ArduinoCore-avr
1.8.6. Tagged releases mark commits where every check passed.

## Repository layout

```
ArduinoCode/carCounter.ino    Firmware (the sketch that runs on the board)
ArduinoCode/carCounterSigned/ Same firmware with HMAC-signed messages (opt-in)
ArduinoCode/host/             PC build of the firmware: Arduino mock, unit tests, simulator
Raspberry Pi/                 Serial reader, SQLite layer, Flask server, fake serial ports
api/                          FastAPI service and live dashboard
api/fleet/                    MQTT pipeline: ingest, simulator, load test, serial bridge
Website/                      Public web page, plus demo.py (GPIO proof of concept)
IPhoneApp/                    SwiftUI app (Xcode project)
vision/                       YOLO camera occupancy: training, evaluation, exported model (AGPL-3.0)
tests/                        Python tests
security/                     Attack demo script
docs/SECURITY.md              Threat model and attack-and-fix write-up
ParkifyDemo/                  Poster, slides, hardware photos, UML
```

## Project history

**Senior design (team of four).** The concept, the hardware prototype in the photos, the first
versions of the Arduino sketch and Pi scripts, the website, the iPhone app, and the poster and
slides in `ParkifyDemo/`. `Website/demo.py` is from this stage: a GPIO-only fallback the team
used at the judging demo because the Arduino link and campus Wi-Fi were unreliable.

**My follow-up work (June 2026).** Rewrote the firmware as the non-blocking per-sensor state
machine described above, rewrote the Pi serial parsing with automatic reconnect, fixed the
Flask routes and file paths, removed a committed API key, and refreshed the website UI.

**Added later (December 2026), with AI assistance.** The host-side firmware tests and simulator,
demo mode, the FastAPI service and dashboard, Docker, the Python test suite, CI, this README,
the security work (threat model, signed firmware, range checks), and the MQTT fleet pipeline
with its simulated sensors. The original firmware
sketch was not changed in this stage. These additions have been run in the
simulator and in CI, not on the physical prototype.

The camera occupancy model in `vision/` is also from this stage. It was trained and tested on
the public PKLot dataset only and has never been run against a camera on the prototype.

The full senior design poster is at [`ParkifyDemo/PosterFinal.png`](ParkifyDemo/PosterFinal.png)
and the UML diagram at [`ParkifyDemo/UML.png`](ParkifyDemo/UML.png).

## License

MIT. See [LICENSE](LICENSE). The one exception is `vision/`: its training code and model
weights are AGPL-3.0 because they use Ultralytics YOLO, and its sample photos are from PKLot
(CC BY 4.0). See [`vision/LICENSE-NOTICE.md`](vision/LICENSE-NOTICE.md).
