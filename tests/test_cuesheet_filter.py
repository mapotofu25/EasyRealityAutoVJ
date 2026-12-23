from copy import deepcopy
from types import SimpleNamespace

from config import DEFAULTS
from engine import AutoVJEngine


def _host(layers):
    cfg = deepcopy(DEFAULTS)
    cfg["postfx"].update(enabled=True, mode="fixed", dj_filter_mode="fixed",
                         dj_filter_left="monochrome", dj_filter_right="chromatic",
                         dj_filter_count=1, global_level=30)
    h = SimpleNamespace(
        cfg=cfg, _cp_cfg=None, running=True, canvas=object(), layers=layers,
        _layer_screen=lambda lay: None, _canvas_screen=lambda cv: None,
        _mode_for_screen=lambda sc: "normal", _kv_for_screen=lambda sc: None,
        _postfx_reset_trails=lambda key: None,
        _auto_pick_effects=lambda snap: [])
    h._cuesheet_on = lambda scr, _h=h: AutoVJEngine._cuesheet_on(_h, scr)
    return h


def _snap():
    return dict(dj_active=True, dj_route=("VDJ", 2, 3), dj_filter_position=0.75,
                dj_has_audio=True, energy=0.9)


def _state(active=True, missing=False):
    return SimpleNamespace(active=active, missing=missing, clip_path="clip.mp4")


def test_empty_active_cuesheet_does_not_disable_filter():
    lay = SimpleNamespace(is_cuesheet=True, cs_active=True,
                          cs_states=[_state(active=False)], name="cue")
    host = _host([lay])
    plan = AutoVJEngine._prepare_postfx(host, _snap())
    assert plan is not None
    assert plan["filter_override"] == {"chromatic": 0.5}


def test_active_cuesheet_still_skips_postfx():
    lay = SimpleNamespace(is_cuesheet=True, cs_active=True,
                          cs_states=[_state(active=True)], name="cue")
    host = _host([lay])
    assert AutoVJEngine._cuesheet_on(host, None) == 1.0
    assert AutoVJEngine._prepare_postfx(host, _snap()) is None


def test_cuesheet_with_inactive_flag_does_not_take_over():
    lay = SimpleNamespace(is_cuesheet=True, cs_active=False,
                          cs_states=[_state(active=True)], name="cue")
    host = _host([lay])
    assert AutoVJEngine._cuesheet_on(host, None) == 0.0
    assert AutoVJEngine._prepare_postfx(host, _snap()) is not None
