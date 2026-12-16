"""Database layer used by the Raspberry Pi (Raspberry Pi/parking_db.py)."""


def test_init_creates_empty_floors(db):
    s = db.get_parking_status()
    assert s['total_floors'] == 3
    assert s['total_cars'] == 0
    assert {f: v['total'] for f, v in s['floor_counts'].items()} == {1: 10, 2: 15, 3: 20}
    assert all(v['occupied'] == 0 for v in s['floor_counts'].values())


def test_entry_and_exit_update_floor_and_total(db):
    db.update_car_count(1, 1)
    db.update_car_count(1, 1)
    db.update_car_count(1, -1)
    s = db.get_parking_status()
    assert s['total_cars'] == 1
    assert s['floor_counts'][1] == {'occupied': 1, 'total': 10, 'percentage': 10.0}


def test_percentage_is_rounded(db):
    db.update_car_count(2, 1)
    assert db.get_parking_status()['floor_counts'][2]['percentage'] == 6.67


def test_move_car_between_floors(db):
    db.update_car_count(1, 1)
    db.move_car(1, 2)
    floors = db.get_parking_status()['floor_counts']
    assert floors[1]['occupied'] == 0 and floors[2]['occupied'] == 1


def test_move_from_empty_floor_does_not_go_negative(db):
    db.move_car(1, 2)
    assert db.get_parking_status()['floor_counts'][1]['occupied'] == 0


def test_events_are_logged_newest_first(db):
    db.update_car_count(1, 1)
    db.update_car_count(1, 1)
    db.update_car_count(1, -1)
    db.move_car(1, 2)
    events = db.get_recent_events()
    assert [e['event_type'] for e in events] == ['move_1_to_2', 'exit', 'entry', 'entry']
    assert len(db.get_recent_events(limit=2)) == 2


def test_exit_from_empty_floor_is_ignored(db):
    """Was a bug: the count went to -1."""
    assert db.update_car_count(1, -1) is False
    s = db.get_parking_status()
    assert s['floor_counts'][1]['occupied'] == 0 and s['total_cars'] == 0
    assert db.get_recent_events() == []


def test_entry_to_full_floor_is_ignored(db):
    """Was a bug: 11 cars on a 10 space floor, shown as 110%."""
    for _ in range(10):
        assert db.update_car_count(1, 1) is True
    assert db.update_car_count(1, 1) is False
    s = db.get_parking_status()
    assert s['floor_counts'][1] == {'occupied': 10, 'total': 10, 'percentage': 100.0}
    assert s['total_cars'] == 10


def test_update_on_unknown_floor_is_ignored(db):
    assert db.update_car_count(99, 1) is False
    assert db.get_parking_status()['total_cars'] == 0


def test_move_from_empty_floor_adds_no_phantom_car(db):
    """Was a bug: the destination floor gained a car that never existed."""
    assert db.move_car(1, 2) is False
    floors = db.get_parking_status()['floor_counts']
    assert floors[1]['occupied'] == 0 and floors[2]['occupied'] == 0
    assert db.get_recent_events() == []


def test_move_to_full_floor_leaves_both_floors_unchanged(db):
    for _ in range(10):
        db.update_car_count(1, 1)
    db.update_car_count(2, 1)
    assert db.move_car(2, 1) is False
    floors = db.get_parking_status()['floor_counts']
    assert floors[1]['occupied'] == 10 and floors[2]['occupied'] == 1


def test_timestamp_format_is_unchanged(db):
    """Stored as 'YYYY-MM-DD HH:MM:SS[.ffffff]', the same text the old default adapter wrote."""
    db.update_car_count(1, 1)
    ts = db.get_recent_events()[0]['timestamp']
    assert len(ts) >= 19 and ts[4] == '-' and ts[10] == ' ' and ts[13] == ':'


def test_init_db_is_safe_to_rerun(db):
    db.update_car_count(1, 1)
    db.init_db(floors=3, spaces_per_floor={1: 10, 2: 15, 3: 20})
    assert db.get_parking_status()['total_cars'] == 0
