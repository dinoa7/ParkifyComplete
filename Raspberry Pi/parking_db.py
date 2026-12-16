import sqlite3
import os
import serial
import time
from datetime import datetime

#absolute path so the db lands next to this script regardless of working directory
#PARKIFY_DB and PARKIFY_SERIAL_PORT override the defaults (used by Docker and the tests)
DB_NAME = os.environ.get('PARKIFY_DB', os.path.join(os.path.dirname(__file__), 'parking.db'))
SERIAL_PORT = os.environ.get('PARKIFY_SERIAL_PORT', '/dev/ttyACM0')
BAUD_RATE = 9600


def init_db(floors, spaces_per_floor):
    """Initialize the database with necessary tables for a multi-floor parking system."""
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()

    #create tables if they don't already exist
    c.execute(
        "CREATE TABLE IF NOT EXISTS parking_lot ("
        "id INTEGER PRIMARY KEY, "
        "total_floors INTEGER NOT NULL, "
        "total_cars INTEGER NOT NULL)"
    )

    c.execute(
        "CREATE TABLE IF NOT EXISTS floor_data ("
        "floor_number INTEGER PRIMARY KEY, "
        "total_spaces INTEGER NOT NULL, "
        "occupied_spaces INTEGER NOT NULL)"
    )

    c.execute(
        "CREATE TABLE IF NOT EXISTS parking_events ("
        "id INTEGER PRIMARY KEY, "
        "event_type TEXT, "
        "floor_number INTEGER, "
        "timestamp TIMESTAMP)"
    )

    #seed the lot row and each floor with 0 occupied spaces
    c.execute(
        "INSERT OR REPLACE INTO parking_lot (id, total_floors, total_cars) "
        "VALUES (1, ?, 0)",
        (floors,)
    )

    for floor, spaces in spaces_per_floor.items():
        c.execute(
            "INSERT OR REPLACE INTO floor_data (floor_number, total_spaces, occupied_spaces) "
            "VALUES (?, ?, 0)",
            (floor, spaces)
        )

    conn.commit()
    conn.close()


def update_car_count(floor, change):
    """Update the car count for a specific floor and the total count.

    The count is kept between 0 and the floor's capacity. A change that would
    leave that range is ignored and returns False, so a missed detection or a
    forged message cannot push the lot to -3 cars or 140% full.
    """
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    applied = False

    try:
        c.execute(
            "UPDATE floor_data "
            "SET occupied_spaces = occupied_spaces + ? "
            "WHERE floor_number = ? "
            "AND occupied_spaces + ? BETWEEN 0 AND total_spaces",
            (change, floor, change)
        )

        if c.rowcount == 0:
            print(f"Ignored {'entry' if change > 0 else 'exit'} on floor {floor}: "
                  f"floor is {'full' if change > 0 else 'empty'} or does not exist")
            return False

        c.execute(
            "UPDATE parking_lot "
            "SET total_cars = total_cars + ? "
            "WHERE id = 1",
            (change,)
        )

        #log the event as entry or exit
        event_type = 'entry' if change > 0 else 'exit'
        c.execute(
            "INSERT INTO parking_events (event_type, floor_number, timestamp) "
            "VALUES (?, ?, ?)",
            (event_type, floor, datetime.now().isoformat(sep=' '))
        )

        conn.commit()
        applied = True
        print(f"Car count updated for floor {floor}: {'+1' if change > 0 else '-1'}")
    except sqlite3.Error as e:
        print(f"Database error during update_car_count: {e}")
    finally:
        conn.close()
    return applied


def move_car(from_floor, to_floor):
    """Move a car from one floor to another.

    Does nothing (and returns False) unless the source floor has a car and the
    destination floor has a free space, so the two floors always change together.
    """
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    moved = False

    try:
        c.execute(
            "UPDATE floor_data "
            "SET occupied_spaces = occupied_spaces - 1 "
            "WHERE floor_number = ? AND occupied_spaces > 0",
            (from_floor,)
        )
        took = c.rowcount == 1

        if took:
            c.execute(
                "UPDATE floor_data "
                "SET occupied_spaces = occupied_spaces + 1 "
                "WHERE floor_number = ? AND occupied_spaces < total_spaces",
                (to_floor,)
            )

        if not took or c.rowcount == 0:
            conn.rollback()  #undo the first half if the second could not happen
            print(f"Cannot move car from floor {from_floor} to floor {to_floor}")
            return False

        c.execute(
            "INSERT INTO parking_events (event_type, floor_number, timestamp) "
            "VALUES (?, ?, ?)",
            (f"move_{from_floor}_to_{to_floor}", to_floor, datetime.now().isoformat(sep=' '))
        )

        conn.commit()
        moved = True
        print(f"Car moved from floor {from_floor} to floor {to_floor}")
    except sqlite3.Error as e:
        print(f"Database error during move_car: {e}")
    finally:
        conn.close()
    return moved


def get_parking_status():
    """Retrieve the current status of the parking lot."""
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()

    c.execute(
        "SELECT total_floors, total_cars "
        "FROM parking_lot "
        "WHERE id = 1"
    )
    lot_info = c.fetchone()

    c.execute(
        "SELECT floor_number, total_spaces, occupied_spaces "
        "FROM floor_data "
        "ORDER BY floor_number"
    )
    floor_data = c.fetchall()

    conn.close()

    #build a dict with occupancy percentage per floor
    floor_counts = {}
    for floor, total, occupied in floor_data:
        percentage = (occupied / total) * 100 if total > 0 else 0
        floor_counts[floor] = {
            'occupied': occupied,
            'total': total,
            'percentage': round(percentage, 2)
        }

    return {
        'total_floors': lot_info[0],
        'total_cars': lot_info[1],
        'floor_counts': floor_counts
    }


def handle_message(line):
    """Apply one serial message from the Arduino to the database.

    Expected message format from Arduino: "CarEnters,1" / "CarExits,2" / "Human,1"
    Returns the event type that was applied, or None if the line was ignored.
    Raises ValueError if the sensor id is not a number.
    """
    parts = line.split(',')
    if len(parts) != 2:
        print(f"Invalid input format: {line}")
        return None

    event_type = parts[0]
    sensor_id = int(parts[1])

    if event_type == "CarEnters":
        update_car_count(1, 1)
        print(f"Car entered (Sensor {sensor_id}).")
        return event_type
    elif event_type == "CarExits":
        update_car_count(1, -1)
        print(f"Car exited (Sensor {sensor_id}).")
        return event_type
    #human events are intentionally ignored
    return None


def open_arduino_serial():
    """Open the real Arduino serial port."""
    ser = serial.Serial(SERIAL_PORT, BAUD_RATE, timeout=1)
    time.sleep(2)  #allow connection to stabilize
    return ser


def process_arduino_input(open_serial=open_arduino_serial, link=None):
    """Read serial messages from the Arduino and update the database.

    open_serial returns an object with in_waiting and readline(), like
    serial.Serial. It defaults to the real port; demo mode passes a fake one.
    link is an optional secure_link.SecureLink. When given, only messages with a
    valid signature and a fresh sequence number are applied (signed firmware).
    Outer loop reconnects automatically if the serial connection drops.
    """
    while True:  #outer loop — reconnects on serial failure
        try:
            ser = open_serial()
            print("Connected to Arduino.")
            if link is not None:
                link.start(ser)  #new nonce for every connection
        except serial.SerialException as e:
            print(f"Error connecting to Arduino: {e}. Retrying in 5s...")
            time.sleep(5)
            continue

        while True:  #inner loop — reads messages
            line = ''
            try:
                if ser.in_waiting > 0:
                    #errors='replace' keeps a garbled byte (common right after the
                    #Arduino resets) from stopping the loop
                    line = ser.readline().decode('utf-8', errors='replace').strip()
                    print(f"Received: {line}")
                    if link is not None:
                        line = link.verify(line, ser)  #None if forged or replayed
                    if line is not None:
                        handle_message(line)
                else:
                    time.sleep(0.01)  #avoid spinning a CPU core while the line is idle

            except serial.SerialException as e:
                print(f"Serial error: {e}. Reconnecting...")
                break  #exit inner loop to trigger reconnect
            except ValueError as e:
                print(f"Parse error on '{line}': {e}")
            except Exception as e:
                print(f"Unexpected error: {e}")


def get_recent_events(limit=10):
    """Retrieve recent parking events."""
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()

    c.execute(
        "SELECT event_type, floor_number, timestamp "
        "FROM parking_events "
        "ORDER BY timestamp DESC "
        "LIMIT ?",
        (limit,)
    )

    events = [{'event_type': row[0], 'floor_number': row[1], 'timestamp': row[2]} for row in c.fetchall()]
    conn.close()

    return events


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Parkify Raspberry Pi serial reader")
    parser.add_argument(
        "--demo", nargs="?", const="python", choices=["python", "firmware", "firmware-signed"],
        help="run without hardware: 'python' simulates traffic in Python, "
             "'firmware' runs the real Arduino sketch in the host simulator, "
             "'firmware-signed' does the same with the signed sketch and a public demo key")
    parser.add_argument("--speed", type=float, default=1.0,
                        help="demo speed multiplier (default 1.0)")
    args = parser.parse_args()

    spaces_per_floor = {1: 10, 2: 15, 3: 20}
    init_db(floors=3, spaces_per_floor=spaces_per_floor)
    print("Database initialized.")

    if args.demo:
        from fake_serial import open_demo_serial
        print(f"Demo mode ({args.demo}): no Arduino needed.")
        link = None
        if args.demo == "firmware-signed":
            import secure_link
            link = secure_link.SecureLink(secure_link.DEMO_KEY)
        process_arduino_input(lambda: open_demo_serial(args.demo, args.speed, spaces_per_floor[1]), link)
    else:
        #PARKIFY_HMAC_KEY switches on signature checking for the signed firmware
        link = None
        if os.environ.get('PARKIFY_HMAC_KEY'):
            import secure_link
            link = secure_link.from_env()
            print("Signed mode: only authenticated sensor messages are accepted.")
        print("Waiting for Arduino inputs...")
        process_arduino_input(link=link)
