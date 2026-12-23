"""A bass dip is part of a Drop. It must not introduce a HUD section."""
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

import sections
from engine import AutoVJEngine
from show_tick import section_countdown, drop_dip_gain


def test_weak_drop_timing_and_seek():
    host = AutoVJEngine.__new__(AutoVJEngine)
    host.running = True
    host._song_grid_lookup = {1: {"beat_len": .5}}
    table = sections.normalize([
        dict(t0=0, t1=16, type="drop", energy=.94, dip_beats=8),
        dict(t0=16, t1=32, type="drop", energy=.94)])
    host._sections_for_sid = lambda sid: table
    host._sec_seen_path = host._sec_path = "song"
    host._sec_applied_idx = -1
    host._sec_reset_n = 0
    host._sec_why = ""
    host.layers = []
    host._apply_section_switch = Mock()
    host._section_log = Mock()
    host._cue_pos_tracker = NS(beat_len=.5)
    for n in range(8):
        for t, gain in [(n / 2, 1), (n / 2 + .25, .3)]:
            snap = dict(dj_active=True, dj_cue=(1, t))
            host._section_tick(snap)
            assert host._dip_gain == pytest.approx(gain)
            assert host._sec_info["material_tier"] == "mid"
            assert not host._sec_info["allow_flash"]
            assert host.beat_drop_epoch() is None
            assert section_countdown(host, snap) == 32 - n
    assert host._apply_section_switch.call_count == 1
    for t in (4., 4.1, 15.9):
        host._section_tick(dict(dj_active=True, dj_cue=(1, t)))
        assert host._dip_gain is None and host.beat_drop_epoch() is not None
        assert host._sec_info["material_tier"] == "high"
    assert host._apply_section_switch.call_count == 2
    assert table[0]["energy"] == .94
    for t, active in [(16, False), (2, True), (4, False), (3, True)]:
        host._section_tick(dict(dj_active=True, dj_cue=(1, t)))
        assert (host._dip_gain is not None) == active
    host._section_tick(dict(dj_active=True, dj_cue=(-1, None)))
    assert host._dip_gain is None


def test_dip_segment_grid_and_invalid_cases():
    grid = dict(beat_len=.5, segments=[dict(t0=2., beat_len=.25)])
    host = NS(running=True, _song_grid_lookup={1: grid})
    row = dict(t0=0, t1=16, type="drop", dip_beats=8)
    assert drop_dip_gain(host, 1, row, 2.875) == pytest.approx(.3)
    assert drop_dip_gain(host, 1, row, 3) is None
    for overrides in (dict(type="build"), dict(dip_beats=0), dict(dip_beats=4)):
        assert drop_dip_gain(host, 1, dict(row, **overrides), 1.) is None
    host.running = False
    assert drop_dip_gain(host, 1, row, 0.) is None
