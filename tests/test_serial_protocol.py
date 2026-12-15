"""Serial messages from the Arduino and the reader loop (parking_db.process_arduino_input)."""
import pytest
import serial

import fake_serial


def floor1(db):
    return db.get_parking_status()['floor_counts'][1]['occupied']


def test_car_enters_adds_a_car(db):
    assert db.handle_message('CarEnters,1') == 'CarEnters'
    assert floor1(db) == 1


def test_car_exits_removes_a_car(db):
    db.handle_message('CarEnters,1')
    assert db.handle_message('CarExits,2') == 'CarExits'
    assert floor1(db) == 0


def test_human_is_ignored(db):
    assert db.handle_message('Human,1') is None
    assert floor1(db) == 0
    assert db.get_recent_events() == []


@pytest.mark.parametrize('line', ['', 'garbage', 'CarEnters', 'CarEnters,1,2'])
def test_malformed_lines_are_ignored(db, line):
    assert db.handle_message(line) is None
    assert floor1(db) == 0


def test_non_numeric_sensor_raises_value_error(db):
    with pytest.raises(ValueError):
        db.handle_message('CarEnters,x')


class _Stop(BaseException):
    """Ends the reader loop in tests (it catches Exception, not BaseException)."""


class ScriptedSerial:
    """Plays back raw byte lines, then raises an error to end the test."""

    def __init__(self, lines, end_with=_Stop):
        self.lines = list(lines)
        self.end_with = end_with

    @property
    def in_waiting(self):
        if not self.lines:
            raise self.end_with('done')
        return 1

    def readline(self):
        return self.lines.pop(0)


def run_reader(db, *opens):
    """Run process_arduino_input over one or more scripted connections."""
    queue = list(opens)
    with pytest.raises(_Stop):
        db.process_arduino_input(lambda: queue.pop(0))


def test_reader_applies_a_stream_of_messages(db):
    run_reader(db, ScriptedSerial([b'CarEnters,1\r\n', b'CarEnters,1\r\n',
                                   b'Human,2\r\n', b'CarExits,2\r\n']))
    assert floor1(db) == 1
    assert [e['event_type'] for e in db.get_recent_events()] == ['exit', 'entry', 'entry']


def test_reader_survives_garbled_bytes(db):
    """Arduino resets can put non UTF-8 bytes on the line. The old code crashed here."""
    run_reader(db, ScriptedSerial([b'\xff\xfe\x00\r\n', b'CarEnters,1\r\n']))
    assert floor1(db) == 1


def test_reader_survives_bad_sensor_id(db):
    run_reader(db, ScriptedSerial([b'CarEnters,abc\r\n', b'CarEnters,1\r\n']))
    assert floor1(db) == 1


def test_reader_reconnects_after_serial_error(db):
    first = ScriptedSerial([b'CarEnters,1\r\n'], end_with=serial.SerialException)
    second = ScriptedSerial([b'CarEnters,1\r\n'])
    run_reader(db, first, second)
    assert floor1(db) == 2


def test_python_traffic_never_goes_negative_or_over_capacity():
    sim = fake_serial.PythonTraffic(capacity=5, seed=3, start=False)
    count = 0
    for _ in range(2000):
        msg = sim.next_event()
        count += {'CarEnters,1': 1, 'CarExits,2': -1}.get(msg, 0)
        assert 0 <= count <= 5


def test_python_traffic_streams_crlf_lines():
    sim = fake_serial.PythonTraffic(speed=50, seed=1)
    try:
        line = sim.readline()
        for _ in range(20):
            if line:
                break
            line = sim.readline()
        assert line.endswith(b'\r\n')
        assert line.decode().strip().split(',')[0] in {'CarEnters', 'CarExits', 'Human'}
    finally:
        sim.close()
