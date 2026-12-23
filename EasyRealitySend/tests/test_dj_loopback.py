# -*- coding: utf-8 -*-
"""同机环回：Hub → DjTx → UDP → unpack。"""

import socket
import time

from dj.hub import DjHub
from dj.transport import DjTx, unpack


def test_tx_sends_state_to_dest():
    rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rx.bind(("127.0.0.1", 0))
    rx.settimeout(2.0)
    dest = rx.getsockname()
    h = DjHub("s", "virtualdj")
    h.set_deck(1, playing=True, fader=0.8, bpm=128.0)
    tx = DjTx(port=0, rate_hz=30, dest=dest)
    assert tx.start(h)
    try:
        deadline = time.monotonic() + 2.0
        got = None
        mix = None
        while time.monotonic() < deadline:
            try:
                data, _ = rx.recvfrom(65535)
            except socket.timeout:
                break
            m = unpack(data)
            if m and m["kind"] == "state" and m["payload"]["deck"]["id"] == 1:
                got = m["payload"]["deck"]
            if m and m["kind"] == "mix":
                mix = m["payload"]["mix"]
            if got is not None and mix is not None:
                break
        assert got is not None and mix is not None
        assert got["bpm"] == 128.0
        assert mix["audible"] == [1]
    finally:
        tx.stop()
        rx.close()
