"""Authenticated sensor messages between the Arduino and the Raspberry Pi.

Used with ArduinoCode/carCounterSigned. Off by default: it only switches on when
PARKIFY_HMAC_KEY is set, so the original unsigned firmware keeps working.

How a session works
1. On connect the Pi sends a random nonce:        N,<16 hex>
2. The Arduino signs every event with it:         CarEnters,1,<seq>,<tag>
   tag = first 8 bytes of HMAC-SHA256(key, "<nonce>|<seq>|CarEnters,1"), in hex
3. The Pi accepts a message only if the tag is right AND seq is higher than the
   last accepted one. A forged line fails the tag. A recorded line replayed
   later fails the sequence check, or the tag if the session has changed.

See docs/SECURITY.md for the threat model and what this does not protect against.
"""
import hashlib
import hmac
import os
import secrets
import time

TAG_HEX_LEN = 16  #8 bytes of the HMAC, matching PARKIFY_TAG_BYTES in parkify_hmac.h
MIN_KEY_BYTES = 16
RENONCE_INTERVAL = 1.0  #seconds between nonces sent in reply to NoSession
#the key in ArduinoCode/host/demo_key/secrets.h, used by the hardware-free signed demo
DEMO_KEY = b'parkify-demo-key-not-secret-!!!!'


class SensorKeyError(ValueError):
    """Raised for a missing, placeholder or too-short key."""


def load_key(hex_text):
    """Turn the PARKIFY_HMAC_KEY hex string into bytes, refusing unsafe keys."""
    try:
        key = bytes.fromhex(hex_text.strip())
    except ValueError:
        raise SensorKeyError("PARKIFY_HMAC_KEY must be hex, e.g. the output of scripts/generate_sensor_key.py")
    if len(key) < MIN_KEY_BYTES:
        raise SensorKeyError(f"PARKIFY_HMAC_KEY is {len(key)} bytes; need at least {MIN_KEY_BYTES}")
    if key.count(key[0]) == len(key):
        raise SensorKeyError("PARKIFY_HMAC_KEY is the placeholder key from secrets.example.h; generate a real one")
    return key


def sign(key, nonce, seq, payload):
    """The line the firmware sends for one event. Mirrors parkify_sign_message()."""
    text = f"{nonce}|{seq}|{payload}".encode()
    tag = hmac.new(key, text, hashlib.sha256).hexdigest()[:TAG_HEX_LEN]
    return f"{payload},{seq},{tag}"


class SecureLink:
    """Verifies signed lines for one serial connection at a time."""

    def __init__(self, key, clock=time.monotonic, new_nonce=lambda: secrets.token_hex(8)):
        self.key = key
        self._clock = clock
        self._new_nonce = new_nonce
        self.nonce = None
        self.last_seq = 0
        self._last_nonce_sent = None
        #counters so operators (and tests) can see what was rejected and why
        self.stats = {'accepted': 0, 'bad_format': 0, 'bad_tag': 0, 'replayed': 0, 'gaps': 0}

    def start(self, ser):
        """Begin a new session on a freshly opened port."""
        self.nonce = self._new_nonce()
        self.last_seq = 0
        self._last_nonce_sent = self._clock()
        ser.write(f"N,{self.nonce}\n".encode())

    def verify(self, line, ser=None):
        """Return the trusted payload ("CarEnters,1") or None if the line is rejected."""
        if line == 'NoSession':
            #the Arduino restarted and lost its nonce: start a new session, but not
            #more than once a second so a flood of these cannot keep the link busy
            if ser is not None and self._clock() - self._last_nonce_sent >= RENONCE_INTERVAL:
                self.start(ser)
            return None
        if line.startswith('Session,'):
            return None  #acknowledgement only; carries no authority

        parts = line.split(',')
        if len(parts) != 4 or not parts[2].isdigit() or len(parts[3]) != TAG_HEX_LEN:
            self.stats['bad_format'] += 1
            print(f"Rejected (not a signed message): {line[:60]}")
            return None

        payload = f"{parts[0]},{parts[1]}"
        seq = int(parts[2])
        expected = sign(self.key, self.nonce, seq, payload).rsplit(',', 1)[1]
        #compare_digest takes the same time whether the tag is nearly right or not,
        #so an attacker cannot guess it one character at a time
        if not hmac.compare_digest(expected.encode(), parts[3].encode()):
            self.stats['bad_tag'] += 1
            print(f"Rejected (bad signature): {line[:60]}")
            return None
        if seq <= self.last_seq:
            self.stats['replayed'] += 1
            print(f"Rejected (replayed sequence {seq}, last was {self.last_seq}): {payload}")
            return None
        if seq != self.last_seq + 1:
            self.stats['gaps'] += 1
            print(f"Warning: {seq - self.last_seq - 1} message(s) missing before sequence {seq}")
        self.last_seq = seq
        self.stats['accepted'] += 1
        return payload


def from_env():
    """A SecureLink if PARKIFY_HMAC_KEY is set, otherwise None (unsigned mode)."""
    hex_key = os.environ.get('PARKIFY_HMAC_KEY')
    if not hex_key:
        return None
    return SecureLink(load_key(hex_key))
