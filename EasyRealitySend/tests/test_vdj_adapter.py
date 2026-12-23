# -*- coding: utf-8 -*-
"""VirtualDJ 适配器：OSC 收包进 Hub。"""

import time

from dj import osc, vdj_map
from dj.adapters.virtualdj import VirtualDjAdapter
from dj.hub import DjHub


def test_handle_datagram_updates_hub():
    h = DjHub("s", "virtualdj")
    a = VirtualDjAdapter(h, osc_port=1, listen_port=0, start_http=False)
    a.start()
    try:
        a.handle_datagram(osc.encode("/vdj/deck/1/get_songlength", ["255"]))
        a.handle_datagram(osc.encode("/vdj/deck/1/get_bpm", [128.0]))
        assert h.snapshot()["decks"][0]["bpm"] == 128.0
    finally:
        a.stop()


def test_subscribe_addresses_are_built():
    assert vdj_map.build_address("deck 1 get_bpm") == "/vdj/subscribe/deck/1/get_bpm"
    assert vdj_map.build_address("crossfader") == "/vdj/subscribe/crossfader"


def test_status_reports_running():
    h = DjHub("s", "virtualdj")
    a = VirtualDjAdapter(h, osc_port=1, listen_port=0, start_http=False)
    a.start()
    try:
        st = a.status()
        assert st["running"] is True
        assert "osc" in st
    finally:
        a.stop()

def test_infer_playing_from_position():
    h = DjHub("s", "virtualdj")
    a = VirtualDjAdapter(h, osc_port=1, listen_port=0, start_http=False)
    h.set_deck(1, t=100.0, pos=1.0)
    a._infer_playing(100.0)
    h.set_deck(1, t=100.2, pos=1.1)
    a._infer_playing(100.2)
    assert h.snapshot(100.2)["decks"][0]["playing"] is True
    h.set_deck(1, t=101.5, pos=1.1)
    a._infer_playing(101.5)
    assert h.snapshot(101.5)["decks"][0]["playing"] is False

def test_loop_step_and_iter():
    h = DjHub("s", "virtualdj")
    a = VirtualDjAdapter(h, osc_port=1, listen_port=0, start_http=False)
    h.set_loop(1, t=100.0, on=True, beats=8, pos=0.1)
    a._infer_loop_state(100.0)
    h.set_loop(1, t=100.1, on=True, beats=4, pos=0.1, **{"in": 2.248, "out": 4.123})
    a._infer_loop_state(100.1)
    assert h.snapshot(100.1)["decks"][0]["loop"]["step"] == 1
    h.set_loop(1, t=100.2, pos=0.9)
    a._infer_loop_state(100.2)
    h.set_loop(1, t=100.3, pos=0.1)
    a._infer_loop_state(100.3)
    assert h.snapshot(100.3)["decks"][0]["loop"]["iter"] == 1
    h.set_loop(1, t=100.4, on=False)
    a._infer_loop_state(100.4)
    lp = h.snapshot(100.4)["decks"][0]["loop"]
    assert lp["step"] == 0 and lp["iter"] == 0

def test_empty_deck_default_bpm_cleared():
    h = DjHub("s", "virtualdj")
    a = VirtualDjAdapter(h, osc_port=1, listen_port=0, start_http=False)
    h.set_deck(1, t=100.0, bpm=120.0, base_bpm=120.0, loaded=True)
    a._infer_playing(100.0)
    d = h.snapshot(100.0)["decks"][0]
    assert d["bpm"] is None
    assert d["base_bpm"] is None
    assert d["loaded"] is False

def test_empty_deck_placeholder_cleared():
    h = DjHub("s", "virtualdj")
    a = VirtualDjAdapter(h, osc_port=1, listen_port=0, start_http=False)
    h.set_deck(1, t=100.0, loaded=True, bpm=120.0, base_bpm=120.0,
               fader=1.0, trim=0.5, filter=0.5,
               track={"title": "歌曲拖至此处播放"},
               eq={"low": 0.0, "mid": 0.0, "high": 0.0},
               stems={"v": 0.0})
    h.set_loop(1, t=100.0, on=True, beats=8, pos=0.4)
    a._infer_playing(100.0)
    d = h.snapshot(100.0)["decks"][0]
    assert d["loaded"] is False
    assert d["track"]["title"] is None
    assert d["fader"] is None
    assert d["stems"] is None
    assert d["loop"]["on"] is False

def test_adapter_ignores_mixer_fields_until_loaded():
    h = DjHub("s", "virtualdj")
    a = VirtualDjAdapter(h, osc_port=1, listen_port=0, start_http=False)
    a.handle_datagram(osc.encode("/vdj/deck/1/get_bpm", [120.0]), 100.0)
    assert h.snapshot(100.0)["decks"][0]["bpm"] is None
    a.handle_datagram(osc.encode("/vdj/deck/1/get_songlength", ["255"]), 100.1)
    a.handle_datagram(osc.encode("/vdj/deck/1/get_bpm", [128.0]), 100.2)
    assert h.snapshot(100.2)["decks"][0]["bpm"] == 128.0
