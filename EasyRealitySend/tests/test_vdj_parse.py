# -*- coding: utf-8 -*-
"""VirtualDJ OSC/HTTP 文本 → 统一字段的映射。"""

from dj import vdj_map
from dj.hub import DjHub


def test_bpm_message_updates_deck():
    h = DjHub("s", "virtualdj")
    assert vdj_map.apply_message(h, "/vdj/deck/1/get_bpm", [128.0], 100.0)
    assert h.snapshot(100.0)["decks"][0]["bpm"] == 128.0


def test_unknown_address_is_ignored():
    h = DjHub("s", "virtualdj")
    assert vdj_map.apply_message(h, "/vdj/nope", [1], 100.0) is False


def test_http_play_sets_playing():
    h = DjHub("s", "virtualdj")
    assert vdj_map.apply_http(h, "deck 1 play", "true", 100.0)
    assert h.snapshot(100.0)["decks"][0]["playing"] is True


def test_crossfader_updates_mixer():
    h = DjHub("s", "virtualdj")
    assert vdj_map.apply_message(h, "/vdj/crossfader", [0.25], 100.0)
    m = h.snapshot(100.0)["mixer"]
    assert m["crossfader"] == 0.25
    assert m["crossfader_signed"] == -0.5


def test_loop_position_maps_to_0_1():
    h = DjHub("s", "virtualdj")
    assert vdj_map.apply_message(h, "/vdj/deck/1/loop_position", [25.0], 100.0)
    assert h.snapshot(100.0)["decks"][0]["loop"]["pos"] == 0.25

def test_get_time_plain_is_remaining():
    h = DjHub("s", "virtualdj")
    assert vdj_map.apply_message(h, "/vdj/deck/1/get_songlength", ["255"], 100.0)
    assert vdj_map.apply_message(h, "/vdj/deck/1/get_time", ["4:11.9"], 100.0)
    assert abs(h.snapshot(100.0)["decks"][0]["pos"] - 3.1) < 1e-6


def test_get_time_elapsed_ms():
    h = DjHub("s", "virtualdj")
    assert vdj_map.apply_message(h, "/vdj/deck/1/get_time/elapsed", ["2073"], 100.0)
    assert abs(h.snapshot(100.0)["decks"][0]["pos"] - 2.073) < 1e-6


def test_songlength_is_seconds():
    h = DjHub("s", "virtualdj")
    assert vdj_map.apply_message(h, "/vdj/deck/1/get_songlength", ["255"], 100.0)
    assert abs(h.snapshot(100.0)["decks"][0]["track"]["duration"] - 255.0) < 1e-6


def test_empty_boolean_is_ignored():
    h = DjHub("s", "virtualdj")
    h.set_deck(1, t=100.0, playing=True)
    assert vdj_map.apply_message(h, "/vdj/deck/1/is_sync", [""], 100.0) is False
    assert h.snapshot(100.0)["decks"][0]["sync"] is False

def test_mute_stem_empty_means_on():
    h = DjHub("s", "virtualdj")
    assert vdj_map.apply_message(h, "/vdj/deck/1/mute_stem/Vocal", [""], 100.0)
    d = h.snapshot(100.0)["decks"][0]
    assert d["stems_on"]["v"] is True


def test_mute_stem_true_means_off():
    h = DjHub("s", "virtualdj")
    assert vdj_map.apply_message(h, "/vdj/deck/1/mute_stem/Vocal", ["1"], 100.0)
    d = h.snapshot(100.0)["decks"][0]
    assert d["stems_on"]["v"] is False

def test_stem_volume_maps_to_dict():
    h = DjHub("s", "virtualdj")
    assert vdj_map.apply_message(h, "/vdj/deck/1/stem/Vocal", ["0.0"], 100.0)
    assert vdj_map.apply_message(h, "/vdj/deck/1/stem/Bass", ["0.75"], 100.0)
    d = h.snapshot(100.0)["decks"][0]
    assert d["stems_vol"]["v"] == 0.0
    assert abs(d["stems_vol"]["b"] - 0.75) < 1e-6

def test_stem_pad_pressed_maps_to_dict():
    h = DjHub("s", "virtualdj")
    assert vdj_map.apply_message(h, "/vdj/deck/1/stem_pad/Vocal", ["1"], 100.0)
    d = h.snapshot(100.0)["decks"][0]
    assert d["stems_pad"]["v"] is True

def test_http_stem_pad_param_equal():
    h = DjHub("s", "virtualdj")
    h.set_deck(1, t=99.0, loaded=True)
    script = "deck 1 param_equal `stem_pad Vocal` 1"
    assert vdj_map.apply_http(h, script, "yes", 100.0)
    d = h.snapshot(100.0)["decks"][0]
    assert d["stems_pad"]["v"] is True


def test_http_stem_volume():
    h = DjHub("s", "virtualdj")
    h.set_deck(1, t=99.0, loaded=True)
    assert vdj_map.apply_http(h, "deck 1 stem Vocal", "0.5", 100.0)
    d = h.snapshot(100.0)["decks"][0]
    assert abs(d["stems_vol"]["v"] - 0.5) < 1e-6

def test_http_get_time_elapsed_track_position():
    h = DjHub("s", "virtualdj")
    assert vdj_map.apply_http(h, "deck 1 get_time elapsed", "198455", 100.0)
    assert abs(h.snapshot(100.0)["decks"][0]["pos"] - 198.455) < 1e-6

def test_http_crossfader():
    h = DjHub("s", "virtualdj")
    assert vdj_map.apply_http(h, "crossfader", "0.25", 100.0)
    assert h.snapshot(100.0)["mixer"]["crossfader"] == 0.25

def test_http_empty_deck_defaults_ignored():
    h = DjHub("s", "virtualdj")
    assert vdj_map.apply_http(h, "deck 1 get_volume", "1", 100.0) is False
    assert vdj_map.apply_http(h, "deck 1 get_bpm", "120", 100.0) is False
    d = h.snapshot(100.0)["decks"][0]
    assert d["fader"] is None
    assert d["bpm"] is None


def test_http_placeholder_title_ignored():
    h = DjHub("s", "virtualdj")
    assert vdj_map.apply_http(
        h, "deck 1 get_title", "歌曲拖至此处播放", 100.0) is False
    assert h.snapshot(100.0)["decks"][0]["track"]["title"] is None
