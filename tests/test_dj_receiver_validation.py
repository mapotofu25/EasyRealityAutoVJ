"""Synthetic ERSD datagrams, including the two OS-specific oversize cases."""
import base64
import errno
import json
import struct
from unittest.mock import Mock

import pytest

from dj.hub import DjHub
from dj.transport import DjTx, pack
from dj_receiver import Receiver


IP = "127.0.0.1"


def packet(kind, stamp=1., session="s", **payload):
    return pack(kind, 10, stamp, dict(schema="ersnd.dj/1", session=session, **payload))


@pytest.mark.parametrize("field,value", [
    ("eq", "broken"), ("valid", [True]), ("valid", {"playing": "false"}),
    ("eq", {"mid": True}), ("eq", {"low": -1.1}), ("playing", 1),
    ("fader", -0.2), ("rate", float("inf")), ("pos", float("nan")),
    ("filter", 2), ("bpm", {}), ("id", True), ("revision", -1),
    ("art", "not an image"), ("track", {"path": []}), ("loop", [1]),
])
def test_bad_deck_never_replaces_valid_frame(field, value):
    rx = Receiver()
    deck = {"id": 1, "loaded": True, "bpm": 127.0}
    assert rx.ingest(packet("state", deck=deck), IP, 1)
    assert not rx.ingest(packet("state", 2., deck={**deck, field: value}), IP, 1.2)
    assert rx.snapshot(1.2)["decks"][0]["bpm"] == 127.0
    assert rx.ingest(packet("state", 2., deck=dict(deck, bpm=128.0)), IP, 1.3)


@pytest.mark.parametrize("kind,body", [
    ("mix", {"mix": [], "mixer": {}}),
    ("mix", {"mix": {}, "mixer": [0.3]}),
    ("mix", {"mix": {}, "source": {"connected": "true"}}),
    ("mix", {"mix": {"weights": {"1": "loud"}}}),
    ("mix", {"mix": {"audible": [True]}}),
    ("mix", {"mix": {}, "mixer": {"crossfader": 1.25}}),
    ("text", {"deck": 1, "track": {"duration": "unknown"}}),
    ("text", {"deck": 1, "track": {"title": []}}),
    ("text", {"deck": 1, "track": {"path": {}}}),
    ("fx", {"deck": 1, "effects": "invalid"}),
])
def test_invalid_session_change_keeps_owner(kind, body):
    rx = Receiver()
    assert rx.ingest(packet("state", deck={"id": 1, "loaded": True}), IP, 1)
    assert not rx.ingest(packet(kind, session="new", **body), IP, 5)
    assert rx.owner == (IP, "s") and 1 in rx.decks


def test_truncated_and_malformed_text():
    rx = Receiver()
    body = json.dumps(dict(schema="ersnd.dj/1", session="s", deck=1,
                           track={"artist": "\ud800"})).encode()
    header = struct.pack("<4sBBIdH", b"ERSD", 1, 4, 1, 1., len(body))
    for bad in (None, "abc", header, header+body, header+body[:-1], header+bytes(2050)):
        assert not rx.ingest(bad, IP, 1)
    assert rx.owner is None


def test_real_sender_and_mixer_not_confused():
    hub = DjHub("s", "virtualdj")
    hub.set_deck(1, t=4, loaded=True, playing=True, fader=.9, track={"title": "曲目"})
    hub.set_mixer(t=4, crossfader=.75)
    hub.set_source(connected=True)
    snap = hub.snapshot(4)
    rx = Receiver()
    tx = DjTx()
    packets = []
    tx._send = lambda kind, data, now: packets.append(pack(kind, 123, now, data))
    tx._signature(snap)
    tx._send_state(snap, 4)
    tx._send_text(snap, 4)
    tx._send_fx(snap, 4)
    assert all(rx.ingest(p, IP, 4) for p in packets)
    raw = rx.snapshot(4)
    assert raw["decks"][0]["track"]["title"] == "曲目"
    assert raw["mix"]["dominant"] == 1 and raw["mixer"]["crossfader"] == .75
    assert not rx.snapshot(6)["mix"] and not rx.snapshot(6)["mixer"]


def test_windows_oversize_does_not_kill_next_packet():
    rx = Receiver()
    rx.sock = Mock()
    msg = packet("state", deck={"id": 1, "loaded": True})
    windows = OSError("message too long")
    windows.winerror = 10040
    rx.sock.recvfrom.side_effect = [
        windows, OSError(errno.EMSGSIZE, "oversized"),
        (bytes(2049), (IP, 47812)), (msg, (IP, 47812)), BlockingIOError()]
    assert rx.snapshot(1.)["decks"][0]["id"] == 1
    rx.sock.recvfrom.side_effect = OSError(errno.EBADF, "closed")
    with pytest.raises(OSError):
        rx.snapshot(2.)


def test_bad_art_not_applied():
    rx = Receiver()
    assert rx.ingest(packet("state", deck={"id": 1, "revision": 1, "loaded": True}), IP, 1)
    def send(data, count=1, index=0):
        return rx.ingest(packet("art", deck=1, revision=1, count=count, index=index,
                                data=data), IP, 1)
    assert not send("!!")
    assert not send("YWJj")
    assert not send("AAAA", count=17)
    assert "art" not in rx.snapshot(1)["decks"][0]
    data = base64.b64encode(b"\xff\xd8\xff" * 300).decode()
    assert send(data[960:], 2, 1)
    assert send(data[:960], 2, 0)
    assert rx.snapshot(1)["decks"][0]["art"] == base64.b64decode(data)
