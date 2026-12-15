"""Fleet pipeline: MQTT sensors -> ingest -> state -> REST / WebSocket.

Unit tests need nothing extra. The integration tests start a real Mosquitto
broker on a random local port and are skipped if the binary is not installed.
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import time

import pytest

from conftest import ROOT

sys.path.insert(0, os.path.join(ROOT, 'api'))

from fleet.layout import Sensor, build_layout, floor_capacities, parse_topic  # noqa: E402
from fleet.state import FleetState  # noqa: E402
from fleet.store import FleetStore  # noqa: E402

MOSQUITTO = shutil.which('mosquitto') or ('/usr/sbin/mosquitto' if os.path.exists('/usr/sbin/mosquitto') else None)
needs_broker = pytest.mark.skipif(MOSQUITTO is None, reason='needs the mosquitto broker binary')


def ev(seq, event='entry', boot='b1', ts=None):
    return {'event': event, 'seq': seq, 'boot': boot, 'ts': ts if ts is not None else time.time()}


def occupied(state, garage='cottage-grove', floor=1):
    return state.floors[(garage, floor)]['occupied']


# ---- layout ----

def test_layout_has_100_sensors_in_three_garages():
    layout = build_layout()
    assert len(layout['sensors']) == 100
    assert len({s.sensor_id for s in layout['sensors']}) == 100
    assert [g['id'] for g in layout['garages']] == ['cottage-grove', 'tropicana', 'gateway']


def test_floor_capacities_add_up_to_the_garage_total():
    for g in build_layout()['garages']:
        assert sum(f['capacity'] for f in g['floors']) == g['capacity']
    assert floor_capacities(11, 3) == [4, 4, 3]


def test_topics_round_trip():
    s = Sensor('cg-f2-in-1', 'cottage-grove', 2, 'in')
    assert s.event_topic == 'parkify/v1/cottage-grove/2/cg-f2-in-1/event'
    assert parse_topic(s.event_topic) == ('cottage-grove', 2, 'cg-f2-in-1', 'event')
    assert parse_topic(s.status_topic)[3] == 'status'


@pytest.mark.parametrize('topic', ['other/v1/a/1/b/event', 'parkify/v1/a/x/b/event',
                                   'parkify/v1/a/1/b/delete', 'parkify/v1/a/1/b', ''])
def test_foreign_topics_are_ignored(topic):
    assert parse_topic(topic) is None


# ---- state ----

def test_entry_and_exit_change_the_right_floor():
    s = FleetState()
    assert s.apply_event('cottage-grove', 1, 'cg-f1-in-1', ev(1)) == 'applied'
    assert s.apply_event('cottage-grove', 1, 'cg-f1-in-1', ev(2)) == 'applied'
    assert s.apply_event('cottage-grove', 1, 'cg-f1-out-1', ev(1, 'exit')) == 'applied'
    assert occupied(s) == 1
    assert occupied(s, floor=2) == 0


def test_redelivered_message_is_counted_once():
    """MQTT QoS 1 is at-least-once, so the same message can arrive twice."""
    s = FleetState()
    s.apply_event('cottage-grove', 1, 'cg-f1-in-1', ev(1))
    assert s.apply_event('cottage-grove', 1, 'cg-f1-in-1', ev(1)) == 'duplicate'
    assert occupied(s) == 1 and s.counters['duplicate'] == 1


def test_sensor_reboot_starts_a_new_sequence():
    s = FleetState()
    s.apply_event('cottage-grove', 1, 'cg-f1-in-1', ev(5, boot='aaaa'))
    assert s.apply_event('cottage-grove', 1, 'cg-f1-in-1', ev(1, boot='bbbb')) == 'applied'
    assert occupied(s) == 2


def test_gap_in_sequence_is_counted_as_missed():
    s = FleetState()
    s.apply_event('cottage-grove', 1, 'cg-f1-in-1', ev(1))
    s.apply_event('cottage-grove', 1, 'cg-f1-in-1', ev(4))
    assert s.counters['missed'] == 2


def test_sensor_cannot_report_for_another_garage_or_floor():
    s = FleetState()
    assert s.apply_event('tropicana', 1, 'cg-f1-in-1', ev(1)) == 'unknown_sensor'
    assert s.apply_event('cottage-grove', 2, 'cg-f1-in-1', ev(1)) == 'unknown_sensor'
    assert s.apply_event('cottage-grove', 1, 'no-such-sensor', ev(1)) == 'unknown_sensor'
    assert occupied(s) == 0


def test_entry_sensor_cannot_send_exits():
    s = FleetState()
    assert s.apply_event('cottage-grove', 1, 'cg-f1-in-1', ev(1, 'exit')) == 'invalid'


@pytest.mark.parametrize('payload', [None, [], 'entry', {}, {'event': 'entry'},
                                     {'event': 'entry', 'seq': 0, 'boot': 'b'},
                                     {'event': 'entry', 'seq': '1', 'boot': 'b'},
                                     {'event': 'entry', 'seq': True, 'boot': 'b'},
                                     {'event': 'entry', 'seq': 1, 'boot': ''},
                                     {'event': 'entry', 'seq': 1, 'boot': 'x' * 33},
                                     {'event': 'entry', 'seq': 1.5, 'boot': 'b'}])
def test_malformed_payloads_are_rejected(payload):
    s = FleetState()
    assert s.apply_event('cottage-grove', 1, 'cg-f1-in-1', payload) == 'invalid'
    assert occupied(s) == 0


def test_floor_never_leaves_zero_to_capacity():
    s = FleetState()
    assert s.apply_event('gateway', 1, 'gw-f1-out-1', ev(1, 'exit')) == 'out_of_range'
    cap = s.floors[('gateway', 1)]['capacity']
    for i in range(cap):
        assert s.apply_event('gateway', 1, 'gw-f1-in-1', ev(i + 1)) == 'applied'
    assert s.apply_event('gateway', 1, 'gw-f1-in-1', ev(cap + 1)) == 'out_of_range'
    assert occupied(s, 'gateway', 1) == cap


def test_snapshot_and_delta():
    s = FleetState()
    snap = s.snapshot()
    assert snap['type'] == 'snapshot' and len(snap['sensors']) == 100
    assert s.delta(snap['version']) is None
    s.apply_event('tropicana', 3, 'tr-f3-in-2', ev(1))
    s.set_sensor_status('tr-f3-in-2', True)
    d = s.delta(snap['version'])
    assert d['floors'] == [{'garage': 'tropicana', 'floor': 3, 'occupied': 1}]
    assert {'id': 'tr-f3-in-2', 'online': True, 'events': 1} in d['sensors']
    assert d['recent'][0]['sensor'] == 'tr-f3-in-2'
    assert s.delta(d['version']) is None


def test_latency_percentiles_use_the_sensor_timestamp():
    now = [1000.0]
    s = FleetState(clock=lambda: now[0])
    for i in range(100):
        s.apply_event('cottage-grove', 1, 'cg-f1-in-1', ev(i + 1, ts=1000.0 - (i + 1) / 1000))
    lat = s.metrics()['latency_ms']
    assert lat['samples'] == 100 and 49 <= lat['p50'] <= 52 and 95 <= lat['p95'] <= 97


# ---- store ----

def test_store_persists_batches_and_refuses_duplicates(tmp_path):
    store = FleetStore(str(tmp_path / 'fleet.db'))
    s = FleetState()
    for i in range(1, 6):
        s.apply_event('cottage-grove', 1, 'cg-f1-in-1', ev(i))
    events, floors, sensors = s.drain_log()
    assert store.write_batch(events, floors, sensors) == 5
    store.write_batch(events, floors, sensors)  # writing the same batch again adds nothing
    assert store.count_events() == 5
    assert s.drain_log() == ([], [], [])


def test_state_restores_counts_and_sequence_numbers(tmp_path):
    store = FleetStore(str(tmp_path / 'fleet.db'))
    s = FleetState()
    for i in range(1, 4):
        s.apply_event('cottage-grove', 1, 'cg-f1-in-1', ev(i))
    store.write_batch(*s.drain_log())

    restarted = FleetState()
    restarted.restore(*store.load())
    assert occupied(restarted) == 3
    # a message the old process already counted is still recognised as a duplicate
    assert restarted.apply_event('cottage-grove', 1, 'cg-f1-in-1', ev(3)) == 'duplicate'
    assert restarted.apply_event('cottage-grove', 1, 'cg-f1-in-1', ev(4)) == 'applied'


# ---- API with fleet mode off ----

def test_fleet_endpoints_report_503_when_fleet_mode_is_off(db, monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.delenv('PARKIFY_MQTT_HOST', raising=False)
    monkeypatch.setenv('PARKIFY_INGEST', 'none')
    import app as api_module
    with TestClient(api_module.app) as client:
        assert client.get('/api/fleet').status_code == 503
        assert client.get('/fleet').status_code == 200          # the page itself still loads
        assert client.get('/api/parking-status').status_code == 200  # single-garage API unaffected
        with client.websocket_connect('/ws/fleet') as ws:
            assert ws.receive_json()['type'] == 'error'


# ---- integration with a real broker ----

def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


class Broker:
    """A throwaway Mosquitto on a random local port.

    Started as `mosquitto -p PORT` with no config file: in that mode the broker
    listens on localhost only and allows anonymous clients. A config file is
    avoided on purpose, because Ubuntu's AppArmor profile for mosquitto stops
    it reading files outside /etc/mosquitto.
    """

    def __init__(self, tmp_path):
        self.port = free_port()
        self.log = tmp_path / 'mosquitto.log'
        self.proc = None

    def start(self):
        with open(self.log, 'ab') as log:
            self.proc = subprocess.Popen([MOSQUITTO, '-p', str(self.port)], stdout=log, stderr=log)
        for _ in range(200):
            with socket.socket() as s:
                if s.connect_ex(('127.0.0.1', self.port)) == 0:
                    return
            time.sleep(0.05)
        raise RuntimeError('mosquitto did not start: ' + self.log.read_text(errors='replace')[-800:])

    def stop(self):
        if self.proc:
            self.proc.terminate()
            self.proc.wait(timeout=5)
            self.proc = None


@pytest.fixture
def broker(tmp_path):
    b = Broker(tmp_path)
    b.start()
    yield b
    b.stop()


@pytest.fixture
def pipeline(broker, tmp_path):
    from fleet.ingest import FleetIngest
    state = FleetState()
    store = FleetStore(str(tmp_path / 'fleet.db'))
    ingest = FleetIngest(state, '127.0.0.1', broker.port, store, flush_interval=0.05,
                         client_id=f'test-ingest-{broker.port}')
    ingest.start()
    assert ingest.connected.wait(5)
    yield state, store, ingest
    ingest.stop()


def wait_for(condition, timeout=20.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return False


@needs_broker
def test_100_sensors_end_to_end(broker, pipeline):
    from fleet.simulate import Fleet
    state, store, ingest = pipeline
    state.seed(0.4)
    before = sum(f['occupied'] for f in state.floors.values())
    fleet = Fleet('127.0.0.1', broker.port, seed=7)
    try:
        assert fleet.wait_connected() == 100
        assert wait_for(lambda: state.metrics()['sensors_online'] == 100)
        sent = fleet.run(rate=400, duration=2.0)
        assert wait_for(lambda: state.metrics()['received'] == sent)
        m = state.metrics()
        assert m['applied'] == sent and m['duplicate'] == 0 and m['invalid'] == 0 and m['missed'] == 0
        # the ingest's counts match the simulator's own model, floor by floor
        for key, expected in fleet.occupied.items():
            assert state.floors[key]['occupied'] == expected
        assert sum(fleet.occupied.values()) != before or sent == 0
        assert wait_for(lambda: store.count_events() == sent)
    finally:
        fleet.stop()
    assert wait_for(lambda: state.metrics()['sensors_online'] == 0)  # clean shutdown reports offline


@needs_broker
def test_retransmitted_event_is_dropped(broker, pipeline):
    from fleet.simulate import SimSensor
    state, store, _ = pipeline
    sensor = SimSensor(Sensor('cg-f1-in-1', 'cottage-grove', 1, 'in'), '127.0.0.1', broker.port)
    try:
        assert sensor.connected.wait(5)
        sensor.publish_event().wait_for_publish(2)
        for _ in range(5):
            sensor.republish_last().wait_for_publish(2)
        assert wait_for(lambda: state.metrics()['received'] == 6)
        assert occupied(state) == 1 and state.metrics()['duplicate'] == 5
        assert wait_for(lambda: store.count_events() == 1)
    finally:
        sensor.stop()


@needs_broker
def test_last_will_marks_a_dead_sensor_offline(broker, pipeline):
    from fleet.simulate import SimSensor
    state, _, _ = pipeline
    sensor = SimSensor(Sensor('gw-f1-in-1', 'gateway', 1, 'in'), '127.0.0.1', broker.port)
    assert sensor.connected.wait(5)
    assert wait_for(lambda: state.sensors['gw-f1-in-1']['online'])
    sensor.stop(clean=False)  # connection dies with no MQTT DISCONNECT, like a power cut
    assert wait_for(lambda: not state.sensors['gw-f1-in-1']['online'])


@needs_broker
def test_ingest_recovers_after_a_broker_restart(broker, pipeline):
    from fleet.simulate import SimSensor
    state, _, ingest = pipeline
    sensor = SimSensor(Sensor('tr-f1-in-1', 'tropicana', 1, 'in'), '127.0.0.1', broker.port)
    try:
        assert sensor.connected.wait(5)
        sensor.publish_event().wait_for_publish(2)
        assert wait_for(lambda: occupied(state, 'tropicana', 1) == 1)

        broker.stop()
        assert wait_for(lambda: not ingest.connected.is_set())
        broker.start()
        assert wait_for(ingest.connected.is_set, timeout=40)
        assert wait_for(sensor.client.is_connected, timeout=40)

        sensor.publish_event().wait_for_publish(10)
        assert wait_for(lambda: occupied(state, 'tropicana', 1) == 2)
    finally:
        sensor.stop()


@needs_broker
def test_hostile_publishes_do_not_change_counts(broker, pipeline):
    """Anyone who can reach the broker can publish. Bad messages must be harmless."""
    import paho.mqtt.client as mqtt
    state, _, _ = pipeline
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    c.connect('127.0.0.1', broker.port)
    c.loop_start()
    try:
        bad = [('parkify/v1/cottage-grove/1/cg-f1-in-1/event', b'not json'),
               ('parkify/v1/cottage-grove/1/cg-f1-in-1/event', b'\xff\xfe'),
               ('parkify/v1/cottage-grove/1/cg-f1-in-1/event', b'{"event":"entry","seq":1,"boot":"b","pad":"' + b'x' * 600 + b'"}'),
               ('parkify/v1/cottage-grove/1/cg-f1-in-1/event', json.dumps(ev(1, 'exit')).encode()),
               ('parkify/v1/tropicana/1/cg-f1-in-1/event', json.dumps(ev(1)).encode()),
               ('parkify/v1/cottage-grove/1/ghost/event', json.dumps(ev(1)).encode())]
        for topic, payload in bad:
            c.publish(topic, payload, qos=1).wait_for_publish(2)
        assert wait_for(lambda: state.metrics()['received'] == len(bad))
        m = state.metrics()
        assert m['applied'] == 0 and m['invalid'] == 4 and m['unknown_sensor'] == 2
        assert all(f['occupied'] == 0 for f in state.floors.values())
    finally:
        c.loop_stop()
        c.disconnect()


@needs_broker
def test_api_and_websocket_serve_live_fleet_data(broker, db, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from fleet.simulate import SimSensor
    monkeypatch.setenv('PARKIFY_MQTT_HOST', '127.0.0.1')
    monkeypatch.setenv('PARKIFY_MQTT_PORT', str(broker.port))
    monkeypatch.setenv('PARKIFY_FLEET_DB', str(tmp_path / 'api-fleet.db'))
    monkeypatch.setenv('PARKIFY_INGEST', 'none')
    import app as api_module
    with TestClient(api_module.app) as client:
        snap = client.get('/api/fleet').json()
        assert len(snap['garages']) == 3 and len(snap['sensors']) == 100
        start = {g['id']: g['occupied'] for g in snap['garages']}['gateway']
        with client.websocket_connect('/ws/fleet') as ws:
            first = ws.receive_json()
            assert first['type'] == 'snapshot'
            sensor = SimSensor(Sensor('gw-f2-in-1', 'gateway', 2, 'in'), '127.0.0.1', broker.port)
            try:
                assert sensor.connected.wait(5)
                sensor.publish_event().wait_for_publish(2)
                seen = None
                for _ in range(20):
                    msg = ws.receive_json()
                    hits = [e for e in msg.get('recent', []) if e['sensor'] == 'gw-f2-in-1']
                    if hits:
                        seen = msg
                        break
                assert seen is not None and seen['type'] == 'delta'
                assert any(f['garage'] == 'gateway' and f['floor'] == 2 for f in seen['floors'])
            finally:
                sensor.stop()
        after = {g['id']: g['occupied'] for g in client.get('/api/fleet').json()['garages']}['gateway']
        assert after == start + 1
        assert client.get('/api/fleet/metrics').json()['applied'] == 1


@needs_broker
def test_serial_bridge_forwards_arduino_lines(broker, pipeline):
    from fleet.serial_bridge import SerialBridge
    state, _, _ = pipeline
    # MQTT orders messages per client, not across clients, so the exit can overtake
    # the entries. Start with cars on the floor so every order is a valid one.
    state.seed(0.5)
    start = occupied(state)
    bridge = SerialBridge('127.0.0.1', broker.port)
    try:
        assert bridge.wait_connected()
        for line in ['CarEnters,1\r\n', 'CarEnters,1\r\n', 'Human,2\r\n', 'garbage', 'CarExits,2\r\n']:
            bridge.handle_line(line)
        assert bridge.forwarded == 3
        assert wait_for(lambda: state.metrics()['applied'] == 3)
        assert occupied(state) == start + 1
    finally:
        bridge.stop()
