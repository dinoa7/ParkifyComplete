"""End to end: the real carCounter.ino (host build) feeding the real Pi reader."""
import os
import shutil
import subprocess

import pytest

import fake_serial
from test_serial_protocol import ScriptedSerial, run_reader

HOST_DIR = os.path.dirname(fake_serial.FIRMWARE_SIM)

needs_compiler = pytest.mark.skipif(not (shutil.which('make') and shutil.which('g++')),
                                    reason='needs make and g++')


@pytest.fixture(scope='module')
def firmware_sim():
    subprocess.run(['make', '-s', '-C', HOST_DIR, 'firmware_sim'], check=True)
    return fake_serial.FIRMWARE_SIM


@needs_compiler
def test_firmware_output_drives_database_consistently(db, firmware_sim):
    out = subprocess.run([firmware_sim, '--seconds', '300', '--seed', '42', '--capacity', '10'],
                         check=True, capture_output=True, text=True).stdout.splitlines()
    assert out, 'simulator produced no serial output'
    assert set(l.split(',')[0] for l in out) <= {'CarEnters', 'CarExits', 'Human'}

    run_reader(db, ScriptedSerial([l.encode() + b'\r\n' for l in out]))

    enters, exits = out.count('CarEnters,1'), out.count('CarExits,2')
    status = db.get_parking_status()
    assert status['floor_counts'][1]['occupied'] == enters - exits
    assert 0 <= enters - exits <= 10


@needs_compiler
def test_firmware_sim_streams_through_fake_serial(firmware_sim):
    port = fake_serial.FirmwareSim(speed=50)
    try:
        line = b''
        for _ in range(10):
            line = port.readline()
            if line:
                break
        assert line.endswith(b'\r\n')
    finally:
        port.close()
