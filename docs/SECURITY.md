# Parkify security: threat model, attacks and fixes

This document looks at Parkify the way an attacker would, shows attacks that worked against the
original design, and describes the fixes. Every attack here can be re-run without hardware:

```bash
python3 security/attack_demo.py     # before and after table
python -m pytest tests/test_secure_link.py tests/test_parking_db.py
make -C ArduinoCode/host test       # includes the firmware HMAC tests
```

Signed messages are opt-in. The original `carCounter.ino` and the unsigned serial protocol still
work unchanged. Signing has been tested in the simulator and compiled for an Arduino Uno. It has
not been run on the physical prototype yet.

## 1. What is being protected

| Asset | Why it matters |
| --- | --- |
| Occupancy count | The whole product. Drivers choose a garage based on it. |
| Event log | The history used for any later analysis or billing. |
| Availability of the count | A frozen or wrong number is worse than none, because it looks trustworthy. |
| Secrets (sensor key, Google Maps key) | The sensor key signs messages. A leaked Maps key can be billed to the owner. |

## 2. System and trust boundaries

```mermaid
flowchart LR
    subgraph garage["Garage (physically reachable by anyone)"]
        S["Ultrasonic sensors"] --> A["Arduino"]
    end
    A -- "B1: serial link" --> P["Raspberry Pi<br>parking_db.py"]
    P --> DB[("SQLite")]
    DB --> API["Flask / FastAPI"]
    API -- "B2: HTTP" --> C["Website, app, dashboard"]
```

- **B1, the sensor link.** Today a USB cable. The board is an UNO R4 WiFi, so the obvious next
  step is a wireless link, where anyone in radio range can send packets. The Pi must not trust a
  line of text just because it arrived on this link.
- **B2, the HTTP API.** Read-only and public by design.

Attackers considered: a student who wants a "full" garage to look empty or the reverse, someone
with a laptop and brief access to the sensor box or its cable, and anyone on the network who can
reach the API. Not considered: an attacker with root on the Pi, who already controls the database.

## 3. Threats (STRIDE)

| # | Threat | Boundary | Status before | Status now |
| --- | --- | --- | --- | --- |
| T1 | **Spoofing:** inject `CarEnters,1` / `CarExits,2` lines | B1 | Works. Any text on the line is believed. | Fixed with signed mode (HMAC). |
| T2 | **Replay:** record a genuine message and send it again | B1 | Works. | Fixed with a per-session nonce and sequence numbers. |
| T3 | **Tampering:** change a real message in transit | B1 | Works. | Fixed. The tag covers the whole message. |
| T4 | **Tampering:** drive the count out of range | B1, DB | Works. Count reached -4 and 150%. | Fixed in all modes. The database refuses out-of-range updates. |
| T5 | **Denial of service:** garbage bytes on the serial line | B1 | Fixed earlier (PR 1). Invalid UTF-8 used to hit the generic error path. | Covered by tests. |
| T6 | **Denial of service:** unplug or jam the link | B1 | Possible. | Still possible. Signed mode makes missing messages visible (sequence gaps are counted). |
| T7 | **Information disclosure:** API key in the repository | repo | A Google Maps key was committed, then removed from the files. It is still in the git history. | Needs the owner: rotate or restrict the key. See 5.4. |
| T8 | **Tampering:** script injection through API data into the dashboard | B2 | Low. Values came only from the database, but were inserted as HTML. | Hardened. All API values are escaped. |
| T9 | **Tampering / clickjacking** of the dashboard | B2 | No protective headers. | `X-Frame-Options`, `nosniff`, `Referrer-Policy` set. |
| T10 | **Elevation of privilege:** SQL injection | DB | Not possible. All queries are parameterised. | Unchanged. |
| T11 | **Elevation of privilege:** container escape impact | host | n/a | The Docker image runs as an unprivileged user. |
| T12 | **Spoofing:** extract the key from a stolen Arduino | device | n/a | Not solved. See residual risks. |

## 4. Attacks demonstrated

`security/attack_demo.py` runs each attack against the real Pi reader code. Every run starts
with 3 cars genuinely parked on a 10 space floor, so a correct system ends on 3.

| Attack | Unsigned (original) | Signed | Why the signed run rejects it |
| --- | --- | --- | --- |
| Spoof 7 entries (fill the lot) | 10 cars | 3 cars | not a signed message |
| Spoof 7 exits (hide real cars) | 0 cars | 3 cars | not a signed message |
| Forge with a guessed signature | 3 cars | 3 cars | bad signature |
| Replay one captured entry 7 times | 10 cars | 3 cars | sequence number already used |
| Replay entries recorded in an old session | 10 cars | 3 cars | bad signature (different nonce) |
| Flip a real exit into an entry | 4 cars | 3 cars | bad signature |

Before the range fix (T4), the unsigned numbers were worse: 7 spoofed exits took the floor to
**-4 cars (-40%)**, and 12 spoofed entries took it to **15 of 10 (150%)**. The same thing could
happen with no attacker at all, from one missed entry detection.

## 5. Fixes

### 5.1 Signed sensor messages

Firmware: `ArduinoCode/carCounterSigned/`. Pi: `Raspberry Pi/secure_link.py`.

```
Pi -> Arduino    N,5a5a5a5a5a5a5a5a                  random 64-bit nonce, new for every connection
Arduino -> Pi    Session,5a5a5a5a5a5a5a5a
Arduino -> Pi    CarEnters,1,1,9f3c...               payload, sequence number, tag
                 tag = first 8 bytes of HMAC-SHA256(key, "<nonce>|<seq>|<payload>")
```

The Pi applies a message only if the tag verifies and the sequence number is higher than the
last one accepted.

Design decisions:

- **HMAC-SHA256, not a checksum or a plain hash.** A CRC stops noise, not people. A plain
  `SHA256(key + message)` is open to length extension. HMAC is the standard construction for this.
- **The nonce comes from the Pi.** The Arduino has no clock and no good random source, and its
  counter restarts at 1 after every reset. Because the Pi picks a fresh nonce per connection,
  a message from any earlier session can never verify again, and the Arduino needs no storage.
- **Sequence numbers are signed.** This stops replay inside a session, and gaps reveal dropped
  messages.
- **64-bit truncated tag.** Guessing one needs about 2^63 attempts on average, and each attempt
  is a line at 9600 baud. It keeps messages short enough for the Uno's serial buffer.
- **Constant-time comparison** on the Pi (`hmac.compare_digest`), so the tag cannot be guessed
  one character at a time from timing.
- **No dependencies on the board.** SHA-256 and HMAC are about 150 lines in `parkify_hmac.h`,
  checked against the RFC 4231 test vectors and against Python's `hmac` module. On an Uno the
  signed sketch uses 10.4 KB of flash and 428 bytes of static RAM (the unsigned one: 6.1 KB, 263 bytes).
- **Key handling.** The key lives in `secrets.h` on the board and in `PARKIFY_HMAC_KEY` on the
  Pi. Both are git-ignored. The Pi refuses to start in signed mode with the placeholder key or a
  key shorter than 16 bytes.

Setup on real hardware:

```bash
python3 scripts/generate_sensor_key.py --write     # writes secrets.h, prints the Pi setting
# flash ArduinoCode/carCounterSigned/carCounterSigned.ino with the Arduino IDE
export PARKIFY_HMAC_KEY=<hex printed above>         # on the Pi
python3 "Raspberry Pi/parking_db.py"
```

### 5.2 Range checks in the database

`update_car_count()` now refuses a change that would take a floor below 0 or above capacity,
and `move_car()` only moves a car if the source has one and the destination has room. Before,
`move_car()` from an empty floor still added a car to the destination. This applies in every
mode, signed or not.

### 5.3 Web hardening

The dashboard escapes every value it receives from the API before inserting it into the page.
The API sets `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY` and
`Referrer-Policy: no-referrer`. The API stays read-only: there is no endpoint that changes the count.

### 5.4 Secrets

A Google Maps API key was committed in June 2026 and later removed from the working files, but
it is still readable in the public git history. Removing a secret from the latest commit does
not un-publish it. The fix is to rotate the key in Google Cloud Console, or at least restrict
it to the site's domain with an HTTP referrer restriction and to the Maps JavaScript API only.

## 6. Residual risks

- **Physical key extraction.** Someone who steals the Arduino can read the key from its flash.
  HMAC protects the link, not a captured device. A secure element (for example ATECC608) would
  be the next step, with one key per sensor so one stolen board cannot speak for the others.
- **Denial of service on the link.** An attacker who can write to the line can send `NoSession`
  or a fresh `N,` line to disturb a session, or simply cut the cable. Counts are lost, but none
  can be forged. Nonce replies are rate limited to one per second.
- **Events before a session exists are dropped**, not queued. The firmware reports `NoSession`
  so the Pi re-sends a nonce within about a second.
- **The physical sensor can be fooled.** Holding an object in front of it for 500 ms counts as a
  car. Signing proves a message came from the board, not that a car was there.
- **No confidentiality.** Messages are authenticated, not encrypted. Occupancy is public anyway.
- **No rate limiting or TLS on the API.** It should sit behind a reverse proxy in production.
- **No Content-Security-Policy yet.** The dashboard uses inline script and the API docs page
  loads from a CDN, so a strict policy needs those moved first.
