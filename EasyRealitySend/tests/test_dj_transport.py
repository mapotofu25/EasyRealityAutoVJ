# -*- coding: utf-8 -*-
"""ERSD UDP 包格式与长度限制。"""

from copy import deepcopy
from unittest.mock import Mock, patch

import pytest

from dj.model import empty_state
from dj.transport import DjTx, FLAG_TEXT, pack, unpack


def test_roundtrip_state():
    pkt = pack("state", 7, 123.5, {"schema": "ersnd.dj/1"})
    m = unpack(pkt)
    assert m["kind"] == "state" and m["seq"] == 7
    assert m["payload"]["schema"] == "ersnd.dj/1"
    assert abs(m["qpc"] - 123.5) < 1e-9


def test_roundtrip_text_and_flag():
    m = unpack(pack("text", 8, 1.0, {"deck": 1, "track": {"title": "T"}}))
    assert m["kind"] == "text" and m["flags"] & FLAG_TEXT


def test_bad_magic_returns_none():
    assert unpack(b"XXXX" + b"\x00" * 20) is None


def test_state_packet_limit():
    with pytest.raises(ValueError):
        pack("state", 1, 1.0, {"x": "a" * 1400})


def test_tx_iteration_preserves_track_and_effects():
    state = empty_state("session", "virtualdj")
    deck = state["decks"][0]
    deck["track"]["title"] = "Test Track"
    deck["effects"]["filter"]["active"] = True
    original = deepcopy(state)

    # Run one real send iteration, capturing serialized packets without opening a socket.
    tx = DjTx(dest=("127.0.0.1", 47812))
    tx._hub = Mock()
    tx._hub.snapshot.return_value = state
    tx._sock = Mock()
    tx._sock.recvfrom.side_effect = BlockingIOError
    with patch("dj.transport._broadcast_targets", return_value=[]) as broadcasts, \
            patch("dj.transport.time.sleep", side_effect=lambda _: tx._stop.set()):
        tx._loop()

    broadcasts.assert_not_called()
    packets = [unpack(call.args[0]) for call in tx._sock.sendto.call_args_list]
    assert [p["kind"] for p in packets] == ["state"] * 4 + ["mix", "text"] + ["fx"] * 4
    assert packets[5]["payload"]["track"] == original["decks"][0]["track"]
    assert packets[6]["payload"]["effects"] == original["decks"][0]["effects"]
    assert state == original
