#!/usr/bin/env python3
"""Attack-and-fix demonstration for the sensor link.

Runs the same attacks twice against the real Raspberry Pi reader code
(parking_db.process_arduino_input): once in the original unsigned mode and once
with signed messages switched on. Each attack starts from a lot with 3 cars
parked on a 10 space floor and reports where the count ends up.

    python3 security/attack_demo.py

Nothing here needs hardware or network access. It uses a temporary database.
"""
import contextlib
import io
import os
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(ROOT, 'Raspberry Pi'))

import parking_db  # noqa: E402
from secure_link import DEMO_KEY, SecureLink, sign  # noqa: E402

NONCE = '5a5a5a5a5a5a5a5a'      # today's session
OLD_NONCE = '1111111111111111'  # a session the attacker recorded earlier
START = 3                        # cars genuinely parked before the attack


class _Done(BaseException):
    pass


class Wire:
    """A serial line carrying a fixed list of lines; the attacker writes some of them."""

    def __init__(self, lines):
        self.lines = [l.encode() + b'\r\n' for l in lines]

    @property
    def in_waiting(self):
        if not self.lines:
            raise _Done()
        return 1

    def readline(self):
        return self.lines.pop(0)

    def write(self, data):
        return len(data)


def genuine(signed, count, first_seq=1):
    """What the real Arduino sends for `count` cars entering."""
    if signed:
        return [sign(DEMO_KEY, NONCE, first_seq + i, 'CarEnters,1') for i in range(count)]
    return ['CarEnters,1'] * count


# Each attack returns the lines the attacker injects after the genuine traffic.
def spoof_entries(signed):
    return ['CarEnters,1'] * 7


def spoof_exits(signed):
    return ['CarExits,2'] * 7


def forge_with_guessed_tag(signed):
    return [f'CarEnters,1,{START + 1 + i},{i:016x}' for i in range(7)]


def replay_same_session(signed):
    return genuine(signed, 1) * 7


def replay_old_session(signed):
    if signed:
        return [sign(DEMO_KEY, OLD_NONCE, i + 1, 'CarEnters,1') for i in range(7)]
    return ['CarEnters,1'] * 7


def tamper_exit_into_entry(signed):
    if signed:
        real_exit = sign(DEMO_KEY, NONCE, START + 1, 'CarExits,2')
        return [real_exit.replace('CarExits,2', 'CarEnters,1')]
    return ['CarEnters,1']


ATTACKS = [
    ('Spoof 7 entries (fill the lot)', spoof_entries),
    ('Spoof 7 exits (hide real cars)', spoof_exits),
    ('Forge with a guessed signature', forge_with_guessed_tag),
    ('Replay one captured entry 7 times', replay_same_session),
    ('Replay entries recorded in an old session', replay_old_session),
    ('Flip a real exit into an entry', tamper_exit_into_entry),
]


def run(attack, signed):
    parking_db.DB_NAME = os.path.join(tempfile.mkdtemp(), 'parking.db')
    link = SecureLink(DEMO_KEY, new_nonce=lambda: NONCE) if signed else None
    wire = Wire(genuine(signed, START) + attack(signed))
    with contextlib.redirect_stdout(io.StringIO()):
        parking_db.init_db(floors=3, spaces_per_floor={1: 10, 2: 15, 3: 20})
        try:
            parking_db.process_arduino_input(lambda: wire, link)
        except _Done:
            pass
        status = parking_db.get_parking_status()
    return status['floor_counts'][1]['occupied'], (link.stats if link else None)


def main():
    print(f"Each run starts with {START} cars genuinely parked on floor 1 (10 spaces).\n")
    print(f"{'Attack':<44}{'Unsigned':>10}{'Signed':>9}   Rejected because")
    print('-' * 92)
    failed = False
    for name, attack in ATTACKS:
        before, _ = run(attack, signed=False)
        after, stats = run(attack, signed=True)
        why = ', '.join(f"{v} {k.replace('_', ' ')}" for k, v in stats.items()
                        if k in ('bad_format', 'bad_tag', 'replayed') and v)
        print(f"{name:<44}{before:>7} cars{after:>4} cars   {why}")
        failed |= after != START
    print(f"\nA correct system reports {START} cars in every row.")
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
