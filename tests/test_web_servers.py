"""HTTP layers: the original Flask server and the new FastAPI service."""
import importlib
import os
import sys

import pytest
from fastapi.testclient import TestClient

from conftest import PI_DIR, ROOT, load_module


@pytest.fixture
def flask_client(db):
    app = load_module('parking_status', os.path.join(PI_DIR, 'parking-status.py')).app
    return app.test_client()


def test_flask_serves_website_and_json(flask_client, db):
    db.update_car_count(1, 1)
    assert flask_client.get('/').status_code == 200
    s = flask_client.get('/api/parking-status').get_json()
    assert s['total_cars'] == 1 and s['floor_counts']['1']['occupied'] == 1
    assert flask_client.get('/api/recent-events').get_json()[0]['event_type'] == 'entry'


@pytest.fixture
def api(db, monkeypatch):
    monkeypatch.setenv('PARKIFY_INGEST', 'none')
    sys.path.insert(0, os.path.join(ROOT, 'api'))
    import app as api_module
    importlib.reload(api_module)
    with TestClient(api_module.app) as client:
        yield client


def test_api_health(api):
    assert api.get('/health').json() == {'status': 'ok', 'ingest': 'none', 'database_ready': True,
                                         'signed_messages': False}


def test_api_sets_security_headers(api):
    h = api.get('/api/parking-status').headers
    assert h['x-content-type-options'] == 'nosniff'
    assert h['x-frame-options'] == 'DENY'


def test_api_serial_mode_refuses_placeholder_key(monkeypatch, tmp_path):
    import parking_db
    import secure_link
    monkeypatch.setattr(parking_db, 'DB_NAME', str(tmp_path / 'k.db'))
    monkeypatch.setenv('PARKIFY_INGEST', 'serial')
    monkeypatch.setenv('PARKIFY_HMAC_KEY', '00' * 32)
    sys.path.insert(0, os.path.join(ROOT, 'api'))
    import app as api_module
    with pytest.raises(secure_link.SensorKeyError):
        with TestClient(api_module.app):
            pass


def test_api_status_matches_flask_shape(api, db, flask_client):
    db.update_car_count(1, 1)
    db.move_car(1, 3)
    assert api.get('/api/parking-status').json() == flask_client.get('/api/parking-status').get_json()


def test_api_floor_lookup(api, db):
    db.update_car_count(2, 1)
    assert api.get('/api/floors/2').json() == {'occupied': 1, 'total': 15, 'percentage': 6.67}
    assert api.get('/api/floors/9').status_code == 404


def test_api_recent_events_limit_is_validated(api, db):
    for _ in range(5):
        db.update_car_count(1, 1)
    assert len(api.get('/api/recent-events?limit=3').json()) == 3
    assert api.get('/api/recent-events?limit=0').status_code == 422
    assert api.get('/api/recent-events?limit=101').status_code == 422


def test_api_dashboard_and_docs(api):
    assert 'Parkify' in api.get('/').text
    assert api.get('/openapi.json').json()['info']['title'] == 'Parkify API'


def test_api_reports_503_before_database_exists(tmp_path, monkeypatch):
    import parking_db
    monkeypatch.setattr(parking_db, 'DB_NAME', str(tmp_path / 'missing.db'))
    monkeypatch.setenv('PARKIFY_INGEST', 'none')
    sys.path.insert(0, os.path.join(ROOT, 'api'))
    import app as api_module
    with TestClient(api_module.app) as client:
        assert client.get('/health').json()['database_ready'] is False
        assert client.get('/api/parking-status').status_code == 503


def test_api_rejects_unknown_ingest_mode(monkeypatch):
    monkeypatch.setenv('PARKIFY_INGEST', 'bogus')
    sys.path.insert(0, os.path.join(ROOT, 'api'))
    import app as api_module
    with pytest.raises(ValueError):
        with TestClient(api_module.app):
            pass


def test_api_demo_ingest_fills_database(tmp_path, monkeypatch):
    import time
    import parking_db
    monkeypatch.setattr(parking_db, 'DB_NAME', str(tmp_path / 'demo.db'))
    monkeypatch.setenv('PARKIFY_INGEST', 'python')
    monkeypatch.setenv('PARKIFY_SPEED', '100')
    sys.path.insert(0, os.path.join(ROOT, 'api'))
    import app as api_module
    with TestClient(api_module.app) as client:
        deadline = time.time() + 10
        while time.time() < deadline and not client.get('/api/recent-events').json():
            time.sleep(0.1)
        assert client.get('/api/recent-events').json(), 'demo ingest produced no events'
