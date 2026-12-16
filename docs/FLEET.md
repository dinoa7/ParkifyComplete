# Parkify Fleet: scaling from one sensor pair to a campus

The prototype is one Arduino wired to one Raspberry Pi over USB. That works for one gate. A
campus has several garages, several floors each, and a sensor pair on every ramp. This part of
the project is the pipeline for that case: 100 sensors publishing over MQTT to one ingest
service, with a live map in the browser.

All 100 sensors are simulated. The single-garage path (Arduino, serial, `parking_db.py`) is
untouched and still the only thing that has run on real hardware.

![Live fleet map](images/fleet-map.png)

## Run it

```bash
docker compose -f docker-compose.fleet.yml up --build
# open http://localhost:8000/fleet
```

Without Docker (needs `mosquitto` installed):

```bash
mosquitto -p 1883 &
PARKIFY_MQTT_HOST=localhost uvicorn app:app --app-dir api --port 8000 &
cd api && python -m fleet.simulate --rate 15
```

## Architecture

```mermaid
flowchart LR
    subgraph sensors["100 sensors (simulated), one MQTT client each"]
        S1["cg-f1-in-1"]
        S2["tr-f3-out-2"]
        S3["..."]
    end
    B["Arduino + Pi<br>serial_bridge.py"] -.-> M
    S1 & S2 & S3 -- "QoS 1 publish<br>Last Will: offline" --> M["Mosquitto broker"]
    M -- "subscribe parkify/v1/+/+/+/event" --> I["Ingest<br>dedup, validation, range checks"]
    I --> ST["In-memory state"]
    ST -- "batched every 250 ms" --> DB[("SQLite")]
    ST -- "WebSocket, deltas 4x per second" --> W["Live map /fleet"]
    ST --> R["REST /api/fleet"]
```

### Topics and messages

```
parkify/v1/<garage>/<floor>/<sensor>/event     {"event":"entry","seq":42,"boot":"9f1c2a7b","ts":1765768000.12}
parkify/v1/<garage>/<floor>/<sensor>/status    online | offline      (retained)
```

### Design decisions

- **MQTT, not HTTP polling.** Sensors are small, battery or USB powered devices on unreliable
  Wi-Fi. MQTT keeps one cheap connection open, and the broker tells us when a sensor dies.
- **QoS 1 plus idempotent ingest.** QoS 1 guarantees delivery but may deliver twice. Every event
  carries a boot id and a sequence number, and the ingest drops anything it has already
  counted, so a retransmission never becomes a second car. The database has the same rule as
  a unique constraint.
- **No ordering across sensors.** MQTT orders messages per client only, so an exit can arrive
  before the entry that preceded it on another sensor. Counts are sums, so order normally does
  not matter. The exception is an exit that overtakes its entry on an empty floor: it is
  rejected and counted in `out_of_range`, which leaves that floor one car high.
- **Sequence gaps are counted.** A jump from 41 to 44 means two events never arrived. The
  pipeline cannot recover them, but it reports them instead of hiding them.
- **Last Will for sensor health.** Each sensor registers an "offline" message with the broker.
  If its connection drops without a goodbye, the broker publishes it and the map greys the dot.
- **Topic must match the registry.** A sensor registered on Cottage Grove floor 1 cannot report
  for Tropicana by publishing to another topic, and an entry sensor cannot send exits.
- **Persistent session for the ingest.** It connects with a fixed client id and
  `clean_session=False`, so the broker queues events while the ingest restarts.
- **Batched writes.** One SQLite transaction every 250 ms instead of one per event.
- **Batched pushes.** Browsers get at most four WebSocket messages a second containing only
  what changed, however fast events arrive.
- **Bridge for the real hardware.** `fleet/serial_bridge.py` republishes the Arduino's serial
  lines as fleet events, so the existing board can appear on the map as two sensors.

## Load test

`python -m fleet.loadtest` (from `api/`) starts a broker, the real API in its own process and
100 sensor clients, publishes at a fixed rate for 20 seconds, and compares what was published
with what was applied and saved.

Measured on a 4 vCPU cloud VM (Intel Xeon 2.1 GHz), everything on one machine over loopback:

| Target rate | Published | Applied | Saved to SQLite | Lost | Latency p50 | p95 | p99 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 100 /s | 2,001 | 2,001 | 2,001 | 0 | 0.73 ms | 1.26 ms | 2.50 ms |
| 500 /s | 10,001 | 10,001 | 10,001 | 0 | 0.51 ms | 0.84 ms | 1.90 ms |
| 1,000 /s | 20,001 | 20,001 | 20,001 | 0 | 0.43 ms | 0.83 ms | 2.13 ms |
| 2,000 /s | 40,001 | 40,001 | 40,001 | 0 | 0.39 ms | 1.61 ms | 4.78 ms |
| 3,000 /s | 60,001 | 60,001 | 60,001 | 0 | 0.55 ms | 1.93 ms | 3.63 ms |

Latency is from the sensor's publish call to the ingest applying the event, over the most
recent 20,000 events of each run.

How to read these numbers:

- 3,000 events per second is where the Python load generator tops out (about 3,300 /s), not
  where the pipeline was seen to fail. The pipeline's own limit was not reached.
- For scale, a real garage gate sees a car every few seconds. 100 sensors at rush hour is
  tens of events per second, so there is a wide margin.
- Loopback hides network latency and packet loss. Real Wi-Fi sensors would add both.
- The browser sees changes up to 250 ms later by design, because pushes are batched.

## Failure cases covered by tests

`tests/test_fleet.py` runs these against a real Mosquitto broker:

- 100 sensors end to end: every event applied once, saved once, and the ingest's per-floor
  counts equal the simulator's own model.
- The same event sent six times is counted once.
- A sensor whose connection is cut is marked offline through its Last Will.
- The broker is killed and restarted: the ingest and sensors reconnect and counting continues.
- Malformed JSON, oversized payloads, wrong topics and unknown sensors change nothing.
- The WebSocket delivers a snapshot, then a delta containing a new event.

## What this is not

- Not tested with real radios or real sensors. Every sensor here is a Python MQTT client.
- The demo broker accepts anonymous clients. A deployment needs TLS, a login per sensor and
  ACLs that limit each sensor to its own topics. Signing each sensor message is proposed
  separately as part of the security work.
- Floors and sensor counts per garage are illustrative. Garage names, coordinates and total
  capacities are the ones the Parkify website shows.
- State is one process and one SQLite file. That is right for a campus, not for a city.
