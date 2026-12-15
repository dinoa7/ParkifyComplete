import importlib.util
import os
import sys

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
PI_DIR = os.path.join(ROOT, 'Raspberry Pi')
sys.path.insert(0, PI_DIR)

import parking_db  # noqa: E402

FLOORS = {1: 10, 2: 15, 3: 20}


@pytest.fixture
def db(tmp_path, monkeypatch):
    """A fresh, initialised database in a temp folder for each test."""
    monkeypatch.setattr(parking_db, 'DB_NAME', str(tmp_path / 'parking.db'))
    parking_db.init_db(floors=3, spaces_per_floor=FLOORS)
    return parking_db


def load_module(name, path):
    """Import a file whose name is not a valid module name (parking-status.py)."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
