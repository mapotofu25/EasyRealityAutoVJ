# -*- coding: utf-8 -*-
"""djay Pro 6 OSC -> 统一字段的映射与适配器测试。"""

import os
import socket
import time

from dj import osc
from dj.adapters.djay import DjayAdapter
from dj.djay_map import DjayMapper, key_name, meter_level, unescape_text
from dj.hub import DjHub


def _load(m, h, deck=1, t=100.0):
    assert m.apply(h, "/djay/turntable%d/song/loaded" % deck, [1], t)
    assert m.apply(h, "/djay/turntable%d/song/title" % deck, ["Test"], t)
    assert m.apply(h, "/djay/turntable%d/song/duration" % deck, [240], t)


def test_djay_song_and_rate():
    h = DjHub("s", "djay")
    m = DjayMapper()
    _load(m, h)
    assert m.apply(h, "/djay/turntable1/song/bpm", [128.0], 100.1)
    assert m.apply(h, "/djay/turntable1/playback/bpm", [134.4], 100.2)
    assert m.apply(h, "/djay/turntable1/playback/playing", [1], 100.3)
    d = h.snapshot(100.3)["decks"][0]
    assert d["loaded"] is True
    assert d["playing"] is True
    assert d["track"]["title"] == "Test"
    assert d["track"]["duration"] == 240.0
    assert abs(d["rate"] - 1.05) < 1e-6


def test_djay_text_escape_and_key():
    assert unescape_text(r"A\233") == "Aé"
    assert key_name(0) == "C"
    assert key_name(1) == "Am"
    assert key_name(5) == "Bm"
    assert key_name(23) == "G#m"
    h = DjHub("s", "djay")
    m = DjayMapper()
    _load(m, h)
    assert m.apply(h, "/djay/turntable1/song/key", [5], 100.1)
    d = h.snapshot(100.1)["decks"][0]
    assert d["track"]["key"] == "Bm"


def test_djay_mixer_ranges():
    h = DjHub("s", "djay")
    m = DjayMapper()
    assert m.apply(h, "/djay/mixer/crossfader", [0.25], 100.0)
    assert m.apply(h, "/djay/mixer/turntable1/lineFader", [0.75], 100.0)
    assert m.apply(h, "/djay/mixer/turntable1/eq/low", [-0.5], 100.0)
    assert m.apply(h, "/djay/mixer/turntable1/eq/mid", [0.0], 100.0)
    assert m.apply(h, "/djay/mixer/turntable1/eq/high", [0.5], 100.0)
    assert m.apply(h, "/djay/mixer/turntable1/filter/position", [-1.0], 100.0)
    assert m.apply(h, "/djay/mixer/turntable1/meter", [-30.0], 100.0)
    assert m.apply(h, "/djay/mixer/turntable1/filter/type", ["Filter"], 100.0)
    d = h.snapshot(100.0)["decks"][0]
    assert h.snapshot(100.0)["mixer"]["crossfader"] == 0.25
    assert d["fader"] == 0.75
    assert d["eq"] == {"low": -0.5, "mid": 0.0, "high": 0.5}
    assert d["filter"] == 0.0
    assert d["effects"]["filter"]["name"] == "Filter"
    assert abs(d["level"] - 0.5) < 1e-6


def test_djay_loop_position_and_iter():
    h = DjHub("s", "djay")
    m = DjayMapper()
    _load(m, h)
    assert m.apply(h, "/djay/turntable1/loop/beats", [8], 100.1)
    assert m.apply(h, "/djay/turntable1/loop/inTime", [10.0], 100.1)
    assert m.apply(h, "/djay/turntable1/loop/outTime", [12.0], 100.1)
    assert m.apply(h, "/djay/turntable1/playback/time", [10.5], 100.1)
    assert m.apply(h, "/djay/turntable1/loop/active", [1], 100.1)
    lp = h.snapshot(100.1)["decks"][0]["loop"]
    assert lp["on"] is True
    assert lp["beats"] == 8.0
    assert abs(lp["pos"] - 0.25) < 1e-6
    # 跨过 out 回到 in，iter +1
    m.apply(h, "/djay/turntable1/playback/time", [11.9], 100.2)
    m.apply(h, "/djay/turntable1/playback/time", [10.1], 100.3)
    assert h.snapshot(100.3)["decks"][0]["loop"]["iter"] == 1


def test_djay_loop_step():
    h = DjHub("s", "djay")
    m = DjayMapper()
    _load(m, h)
    m.apply(h, "/djay/turntable1/loop/beats", [8], 100.0)
    m.apply(h, "/djay/turntable1/loop/active", [1], 100.0)
    m.apply(h, "/djay/turntable1/loop/beats", [4], 100.1)
    assert h.snapshot(100.1)["decks"][0]["loop"]["step"] == 1


def test_djay_fx_slots():
    h = DjHub("s", "djay")
    m = DjayMapper()
    m.apply(h, "/djay/turntable1/fx/1/type", ["Echo"], 100.0)
    m.apply(h, "/djay/turntable1/fx/1/active", [1], 100.1)
    m.apply(h, "/djay/turntable1/fx/1/dryWet", [0.4], 100.2)
    m.apply(h, "/djay/turntable1/fx/2/type", ["Reverb"], 100.3)
    slots = h.snapshot(100.3)["decks"][0]["effects"]["fx"]["slots"]
    assert [s["slot"] for s in slots] == [1, 2]
    assert slots[0]["name"] == "Echo"
    assert slots[0]["active"] is True
    assert slots[0]["dry_wet"] == 0.4
    assert slots[1]["name"] == "Reverb"


def test_djay_stems():
    h = DjHub("s", "djay")
    m = DjayMapper()
    m.apply(h, "/djay/turntable1/neuralmix/vocals/audibleVolume", [1.0], 100.0)
    m.apply(h, "/djay/turntable1/neuralmix/vocals/level", [0.8], 100.0)
    m.apply(h, "/djay/turntable1/neuralmix/vocals/mute", [0], 100.0)
    m.apply(h, "/djay/turntable1/neuralmix/drums/audibleVolume", [2.0], 100.0)
    m.apply(h, "/djay/turntable1/neuralmix/drums/mute", [1], 100.0)
    d = h.snapshot(100.0)["decks"][0]
    assert abs(d["stems"]["v"] - 0.5) < 1e-6
    assert d["stems_vol"]["v"] == 0.8
    assert d["stems_on"]["v"] is True
    assert d["stems"]["d"] == 1.0
    assert d["stems_on"]["d"] is False


def test_djay_loaded_zero_resets_deck():
    h = DjHub("s", "djay")
    m = DjayMapper()
    _load(m, h)
    m.apply(h, "/djay/turntable1/song/bpm", [128], 100.1)
    assert m.apply(h, "/djay/turntable1/song/loaded", [0], 100.2)
    d = h.snapshot(100.2)["decks"][0]
    assert d["loaded"] is False
    assert d["track"]["title"] is None
    assert d["base_bpm"] is None


def test_djay_unknown_address():
    h = DjHub("s", "djay")
    m = DjayMapper()
    assert m.apply(h, "/vdj/deck/1/get_bpm", [128], 100.0) is False
    assert m.apply(h, "/djay/nope", [1], 100.0) is False


def test_djay_adapter_udp_and_status():
    h = DjHub("s", "djay")
    a = DjayAdapter(h, listen_port=0)
    a.start()
    try:
        tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        tx.sendto(osc.encode("/djay/turntable1/song/loaded", [1]),
                  ("127.0.0.1", a.listen_port))
        tx.sendto(osc.encode("/djay/turntable1/song/title", ["UDP"]),
                  ("127.0.0.1", a.listen_port))
        tx.close()
        deadline = time.time() + 2
        while time.time() < deadline:
            if h.snapshot()["decks"][0]["track"]["title"] == "UDP":
                break
            time.sleep(0.02)
        assert h.snapshot()["decks"][0]["track"]["title"] == "UDP"
        st = a.status()
        assert st["running"] is True
        assert st["osc"]["packets"] >= 1
        assert h.snapshot()["source"]["mode"] == "osc"
    finally:
        a.stop()


def test_djay_adapter_requests_initial_dump():
    h = DjHub("s", "djay")
    a = DjayAdapter(h, listen_port=0)
    a.start()
    rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        rx.bind(("127.0.0.1", 0))
        rx.settimeout(2.0)
        rx.sendto(osc.encode("/djay/turntable1/song/loaded", [1]),
                  ("127.0.0.1", a.listen_port))
        data, _ = rx.recvfrom(4096)
        msgs = osc.decode(data)
        assert msgs and msgs[0][0] == "/djay/request/dumpAll"
    finally:
        rx.close()
        a.stop()


def test_djay_defaults_before_signal():
    h = DjHub("s", "djay")
    a = DjayAdapter(h, listen_port=0)
    a.start()
    try:
        d = h.snapshot()["decks"][0]
        assert d["fader"] == 1.0
        assert d["trim"] is None
        assert d["eq"] == {"low": 0.0, "mid": 0.0, "high": 0.0}
        assert d["filter"] == 0.5
        assert d["stems_on"]["v"] is True
        assert d["stems"]["v"] == 0.5
        assert d["stems_vol"]["v"] == 0.5
    finally:
        a.stop()


def test_djay_does_not_import_vdj_map():
    import dj.adapters.djay as mod
    assert "vdj_map" not in mod.__dict__


def test_djay_full_deck_payload_fits_transport():
    from dj.transport import pack
    h = DjHub("s", "djay")
    m = DjayMapper()
    _load(m, h)
    m.apply(h, "/djay/turntable1/song/bpm", [128.0], 100.1)
    m.apply(h, "/djay/turntable1/playback/bpm", [134.4], 100.2)
    m.apply(h, "/djay/turntable1/loop/active", [1], 100.3)
    m.apply(h, "/djay/turntable1/neuralmix/vocals/audibleVolume", [1.0], 100.3)
    m.apply(h, "/djay/turntable1/neuralmix/vocals/level", [0.8], 100.3)
    m.apply(h, "/djay/turntable1/neuralmix/drums/audibleVolume", [1.0], 100.3)
    m.apply(h, "/djay/turntable1/fx/1/type", ["Echo"], 100.3)
    d = dict(h.snapshot(100.3)["decks"][0])
    d.pop("track", None)
    d.pop("effects", None)
    assert len(pack("state", 1, 0.0, {"deck": d})) < 1450
