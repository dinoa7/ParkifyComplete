"""Signed sensor messages (Raspberry Pi/secure_link.py) and the attacks they stop.

Each attack test is written from the attacker's side: it does what someone with
access to the serial line could do, then checks the parking count did not move.
"""
import os
import shutil
import subprocess

import pytest

import fake_serial
import secure_link
from secure_link import DEMO_KEY, SecureLink, sign
from test_serial_protocol import ScriptedSerial, floor1, run_reader

NONCE = '0011223344556677'
HOST_DIR = os.path.dirname(fake_serial.FIRMWARE_SIM)


class Port(ScriptedSerial):
    """Scripted serial port that also records what the Pi writes to the Arduino."""

    def __init__(self, lines, **kw):
        super().__init__([l if isinstance(l, bytes) else l.encode() + b'\r\n' for l in lines], **kw)
        self.written = []

    def write(self, data):
        self.written.append(data)
        return len(data)


def make_link(nonce=NONCE):
    return SecureLink(DEMO_KEY, new_nonce=lambda: nonce)


def run_signed(db, lines, link=None):
    link = link or make_link()
    port = Port(lines)
    queue = [port]
    with pytest.raises(BaseException):
        db.process_arduino_input(lambda: queue.pop(0), link)
    return link, port


# ---- normal operation ----

def test_pi_sends_a_nonce_on_connect(db):
    link, port = run_signed(db, [])
    assert port.written == [f'N,{NONCE}\n'.encode()]


def test_valid_signed_messages_are_applied(db):
    link, _ = run_signed(db, [f'Session,{NONCE}',
                              sign(DEMO_KEY, NONCE, 1, 'CarEnters,1'),
                              sign(DEMO_KEY, NONCE, 2, 'CarEnters,1'),
                              sign(DEMO_KEY, NONCE, 3, 'Human,2'),
                              sign(DEMO_KEY, NONCE, 4, 'CarExits,2')])
    assert floor1(db) == 1
    assert link.stats['accepted'] == 4


def test_python_and_firmware_signatures_agree():
    """Fixed vector also asserted against the C++ implementation in test_signed.cpp."""
    assert sign(b'Jefe', 'a1b2c3d4e5f60718', 7, 'CarEnters,1') == 'CarEnters,1,7,2eff98d0b63174ac'


def test_gap_in_sequence_is_accepted_but_counted(db):
    link, _ = run_signed(db, [sign(DEMO_KEY, NONCE, 1, 'CarEnters,1'),
                              sign(DEMO_KEY, NONCE, 5, 'CarEnters,1')])
    assert floor1(db) == 2
    assert link.stats['gaps'] == 1


def test_arduino_restart_gets_a_new_session(db):
    """NoSession from the firmware makes the Pi issue a fresh nonce (rate limited)."""
    now = [0.0]
    nonces = iter(['aaaaaaaaaaaaaaaa', 'bbbbbbbbbbbbbbbb', 'cccccccccccccccc'])
    link = SecureLink(DEMO_KEY, clock=lambda: now[0], new_nonce=lambda: next(nonces))
    port = Port([])
    link.start(port)
    assert link.verify('NoSession', port) is None          # too soon: no new nonce
    assert len(port.written) == 1
    now[0] = 2.0
    assert link.verify('NoSession', port) is None
    assert port.written[-1] == b'N,bbbbbbbbbbbbbbbb\n'
    assert link.verify(sign(DEMO_KEY, 'bbbbbbbbbbbbbbbb', 1, 'CarEnters,1'), port) == 'CarEnters,1'


# ---- attacks ----

def test_attack_forged_unsigned_message_is_rejected(db):
    """Spoofing: the attacker types the plain protocol the old firmware used."""
    link, _ = run_signed(db, ['CarEnters,1'] * 5)
    assert floor1(db) == 0
    assert link.stats['bad_format'] == 5


def test_attack_guessed_signature_is_rejected(db):
    link, _ = run_signed(db, ['CarEnters,1,1,0000000000000000', 'CarEnters,1,1,ffffffffffffffff'])
    assert floor1(db) == 0
    assert link.stats['bad_tag'] == 2


def test_attack_signature_from_wrong_key_is_rejected(db):
    link, _ = run_signed(db, [sign(b'attacker-key-attacker-key-123456', NONCE, 1, 'CarEnters,1')])
    assert floor1(db) == 0 and link.stats['bad_tag'] == 1


def test_attack_tampered_payload_is_rejected(db):
    """The attacker turns a real exit into an entry but cannot fix the tag."""
    real = sign(DEMO_KEY, NONCE, 1, 'CarExits,2')
    tampered = real.replace('CarExits,2', 'CarEnters,1')
    link, _ = run_signed(db, [tampered])
    assert floor1(db) == 0 and link.stats['bad_tag'] == 1


def test_attack_replay_within_session_is_rejected(db):
    """The attacker records one genuine entry and plays it back 20 times."""
    genuine = sign(DEMO_KEY, NONCE, 1, 'CarEnters,1')
    link, _ = run_signed(db, [genuine] + [genuine] * 20)
    assert floor1(db) == 1
    assert link.stats['replayed'] == 20


def test_attack_replay_of_old_message_out_of_order_is_rejected(db):
    first = sign(DEMO_KEY, NONCE, 1, 'CarEnters,1')
    second = sign(DEMO_KEY, NONCE, 2, 'CarEnters,1')
    link, _ = run_signed(db, [first, second, first])
    assert floor1(db) == 2 and link.stats['replayed'] == 1


def test_attack_replay_from_an_earlier_session_is_rejected(db):
    """Messages recorded yesterday carry yesterday's nonce, so the tags no longer match."""
    recorded = [sign(DEMO_KEY, 'ffffffffffffffff', n, 'CarEnters,1') for n in range(1, 6)]
    link, _ = run_signed(db, recorded)
    assert floor1(db) == 0 and link.stats['bad_tag'] == 5


def test_attack_forged_session_line_grants_nothing(db):
    link, _ = run_signed(db, ['Session,ffffffffffffffff',
                              sign(DEMO_KEY, 'ffffffffffffffff', 1, 'CarEnters,1')])
    assert floor1(db) == 0


@pytest.mark.parametrize('line', ['CarEnters,1,x,0000000000000000', 'CarEnters,1,1,short',
                                  'CarEnters,1,-1,0000000000000000', ',,,', 'a,b,c,d,e',
                                  'CarEnters,1,1,' + 'f' * 500])
def test_attack_malformed_signed_lines_are_rejected(db, line):
    link, _ = run_signed(db, [line])
    assert floor1(db) == 0


def test_unsigned_mode_still_accepts_plain_messages(db):
    """Without a key the original firmware keeps working exactly as before."""
    run_reader(db, ScriptedSerial([b'CarEnters,1\r\n']))
    assert floor1(db) == 1


# ---- key handling ----

def test_placeholder_key_is_refused():
    with pytest.raises(secure_link.SensorKeyError):
        secure_link.load_key('00' * 32)


@pytest.mark.parametrize('bad', ['zz', 'abcd', ''])
def test_short_or_invalid_keys_are_refused(bad):
    with pytest.raises(secure_link.SensorKeyError):
        secure_link.load_key(bad)


def test_from_env(monkeypatch):
    monkeypatch.delenv('PARKIFY_HMAC_KEY', raising=False)
    assert secure_link.from_env() is None
    monkeypatch.setenv('PARKIFY_HMAC_KEY', DEMO_KEY.hex())
    assert secure_link.from_env().key == DEMO_KEY


def test_example_secrets_file_holds_only_the_placeholder():
    text = open(os.path.join(HOST_DIR, '..', 'carCounterSigned', 'secrets.example.h')).read()
    body = text.split('PARKIFY_KEY[32] = {')[1].split('}')[0]
    assert set(v.strip() for v in body.split(',')) == {'0x00'}


# ---- the two sketches stay in sync, and the real signed firmware talks to the real Pi code ----

def _detection_code(path):
    text = open(path).read()
    return text[text.index('//distance reading'):]


def test_signed_sketch_has_the_same_detection_logic():
    original = _detection_code(os.path.join(HOST_DIR, '..', 'carCounter.ino'))
    signed = _detection_code(os.path.join(HOST_DIR, '..', 'carCounterSigned', 'carCounterSigned.ino'))
    assert signed.replace('sendEvent(msg);', 'Serial.println(msg);') == original


needs_compiler = pytest.mark.skipif(not (shutil.which('make') and shutil.which('g++')),
                                    reason='needs make and g++')


@pytest.fixture(scope='module')
def sims():
    subprocess.run(['make', '-s', '-C', HOST_DIR, 'firmware_sim', 'firmware_sim_signed'], check=True)
    return fake_serial.FIRMWARE_SIM, fake_serial.FIRMWARE_SIM + '_signed'


def _run(binary, *args):
    return subprocess.run([binary, '--seconds', '300', '--seed', '42', *args],
                          check=True, capture_output=True, text=True).stdout.splitlines()


@needs_compiler
def test_signed_firmware_reports_the_same_events_as_the_original(sims):
    plain = _run(sims[0])
    signed = _run(sims[1], '--nonce', NONCE)
    assert signed[0] == f'Session,{NONCE}'
    assert [','.join(l.split(',')[:2]) for l in signed[1:]] == plain


@needs_compiler
def test_signed_firmware_output_verifies_on_the_pi(db, sims):
    out = _run(sims[1], '--nonce', NONCE)
    link, _ = run_signed(db, out)
    events = [l for l in out if not l.startswith('Session')]
    assert link.stats['accepted'] == len(events) > 0
    assert link.stats['bad_tag'] == link.stats['replayed'] == link.stats['bad_format'] == 0
    enters = sum(l.startswith('CarEnters') for l in events)
    exits = sum(l.startswith('CarExits') for l in events)
    assert floor1(db) == enters - exits


@needs_compiler
def test_signed_firmware_without_nonce_sends_no_events(sims):
    assert set(_run(sims[1])) == {'NoSession'}


@needs_compiler
def test_live_signed_session_through_fake_serial(db, sims):
    """Full handshake over pipes: Pi sends nonce, simulated firmware signs with it."""
    port = fake_serial.FirmwareSim(speed=100, binary=sims[1])
    link = SecureLink(DEMO_KEY)
    try:
        link.start(port)
        accepted = 0
        for _ in range(60):
            line = port.readline().decode().strip()
            if line and link.verify(line, port):
                accepted += 1
            if accepted >= 3:
                break
        assert accepted >= 3
        assert link.stats['bad_tag'] == 0
    finally:
        port.close()
