from copy import deepcopy
from types import SimpleNamespace

import numpy as np
import pytest

from config import DEFAULTS
from engine import AutoVJEngine
import output_model
import postprocess


def host():
    config = deepcopy(DEFAULTS)
    config["postfx"].update(dj_filter_mode="fixed", dj_filter_right="monochrome",
                            global_level=0, auto_hold_beats=0)
    return SimpleNamespace(cfg=config, _cp_cfg=None, running=True, canvas=object(),
                           _auto_pick_effects=lambda snap: ["bloom"],
                           _canvas_screen=lambda cv: None, _mode_for_screen=lambda sc: "normal",
                           _kv_for_screen=lambda sc: None, _cuesheet_on=lambda sc: False,
                           _postfx_reset_trails=lambda key: None)


def snapshot(position=0.75):
    return dict(dj_active=True, dj_route=("VDJ", 2, 3), dj_filter_position=position,
                dj_has_audio=False, energy=0.9)


@pytest.mark.parametrize("level", [0, 50, 100])
def test_direct_strength_overrides_global_and_manual(level):
    h = host()
    cfg = h.cfg["postfx"]
    cfg["global_level"] = level
    h._auto_pick_effects = lambda snap: ["monochrome"]
    pixels = np.full((3, 7, 3), [0, 80, 220], dtype=np.uint8)
    for mode in ("auto", "manual"):
        cfg["mode"] = mode
        cfg["effects"]["monochrome"].update(on=True, level=70)
        before = deepcopy(cfg)
        plan = AutoVJEngine._prepare_postfx(h, snapshot())
        result, changed = postprocess.postfx_effects_bgr(None, pixels, **plan)
        assert changed
        np.testing.assert_array_equal(result, postprocess.fx_monochrome(pixels, 0.5))
        assert cfg == before
    new_plan = AutoVJEngine._prepare_postfx(h, snapshot(0.5))
    restored, _ = postprocess.postfx_effects_bgr(None, pixels, **new_plan)
    np.testing.assert_array_equal(restored, postprocess.fx_monochrome(pixels, 0.7))


def test_screen_override_and_protection():
    h = host()
    screen = {"type": "independent", "id": "side"}
    h._canvas_screen = lambda cv: screen
    output_model.set_screen_param(screen, "postfx", "dj_filter_right", "zoom_blur", h.cfg)
    h._cp_cfg = output_model.effective_params(h.cfg, screen)
    assert AutoVJEngine._prepare_postfx(h, snapshot(), state_key="side")["filter_override"] == {
        "zoom_blur": 0.5}
    assert h.cfg["postfx"]["dj_filter_right"] == "monochrome"
    for state in (snapshot(None), dict(snapshot(), dj_active=False), dict(snapshot(), dj_route=None)):
        assert AutoVJEngine._prepare_postfx(h, state)["filter_override"] is None
    h.pause_auto = True
    assert AutoVJEngine._prepare_postfx(h, snapshot())["filter_override"] is None
    h.pause_auto = False
    h._mode_for_screen = lambda sc: "manual"
    assert AutoVJEngine._prepare_postfx(h, snapshot())["filter_override"] is None
    h._mode_for_screen = lambda sc: "normal"
    h._kv_for_screen = lambda sc: SimpleNamespace(kv_on=1)
    assert AutoVJEngine._prepare_postfx(h, snapshot()) is None
    h._kv_for_screen = lambda sc: None
    h._cuesheet_on = lambda sc: True
    assert AutoVJEngine._prepare_postfx(h, snapshot()) is None


@pytest.mark.parametrize("count, expected", [(1, 1), (3, 3), (14, 4), (None, 2), (-1, 2)])
def test_user_random_count_respects_available_effects(count, expected):
    h = host()
    h.cfg["postfx"].update(dj_filter_mode="random", dj_filter_count=count,
                            dj_filter_pool=["bloom", "pixelate", "bloom", "spectrum",
                                            "monochrome", "chromatic"])
    first = AutoVJEngine._prepare_postfx(h, snapshot())["filter_override"]
    assert len(first) == expected and "spectrum" not in first
    assert set(first.values()) == {0.5}
    second = AutoVJEngine._prepare_postfx(h, snapshot(1))["filter_override"]
    assert first.keys() == second.keys() and set(second.values()) == {1}


def test_random_pair_reaches_pixels_at_zero_global_level():
    h = host()
    h.cfg["postfx"].update(dj_filter_mode="random", dj_filter_pool=["monochrome", "pixelate"])
    plan = AutoVJEngine._prepare_postfx(h, snapshot())
    pixels = np.random.default_rng(42).integers(0, 256, (90, 160, 3), dtype=np.uint8)
    actual, changed = postprocess.postfx_effects_bgr(None, pixels.copy(), **plan)
    assert changed
    expected = pixels.copy()
    for name in plan["filter_override"]:
        fn = postprocess._FX[name]
        assert not np.array_equal(actual, fn(pixels.copy(), 0.5))
        expected = fn(expected, 0.5)
    np.testing.assert_array_equal(actual, expected)


def test_inherited_random_choice_and_per_screen_disable():
    h = host()
    h.cfg["postfx"].update(dj_filter_mode="random", dj_filter_pool=["chromatic", "bloom"])
    h._frame_i = 5  # HUD refreshes every sixth frame.
    plan = AutoVJEngine._prepare_postfx(h, snapshot())
    value = plan["filter_override"]
    assert dict(postprocess.effect_strengths(plan["postfx_cfg"], plan["mods"],
                plan["effects_override"], value)) == value
    assert value == {"chromatic": 0.5, "bloom": 0.5}
    assert h._postfx_info["fx"] == value
    screen = {"type": "independent", "id": "side"}
    h._canvas_screen = lambda cv: screen
    output_model.set_screen_param(screen, "postfx", "global_level", 100, h.cfg)
    h._cp_cfg = output_model.effective_params(h.cfg, screen)
    assert AutoVJEngine._prepare_postfx(h, snapshot(), state_key="side")["filter_override"] == value
    assert set(h._dj_filter_states) == {"main"}
    output_model.set_screen_param(screen, "postfx", "dj_filter_mode", "off", h.cfg)
    h._cp_cfg = output_model.effective_params(h.cfg, screen)
    assert AutoVJEngine._prepare_postfx(h, snapshot(), state_key="side")["filter_override"] is None
    h._cp_cfg = None
    h._canvas_screen = lambda cv: None
    assert AutoVJEngine._prepare_postfx(h, snapshot())["filter_override"] == value
    h.cfg["postfx"]["enabled"] = False
    assert AutoVJEngine._prepare_postfx(h, snapshot()) is None


@pytest.mark.gui
def test_filter_widget_screen_reload_and_pool(qtbot):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QCheckBox, QDialog
    from dj_filter_widget import DjFilterWidget
    from ui_widgets import POSTFX_CN
    h = host()
    writes = []
    h.store_screen_param = lambda *args: writes.append(args) or True
    widget = DjFilterWidget(h, POSTFX_CN)
    qtbot.addWidget(widget)
    widget.show()
    assert set(POSTFX_CN) == set(postprocess._FX) - {"spectrum"}
    assert len(POSTFX_CN) == 14 and "mirror" in POSTFX_CN
    assert not widget.fixed.isHidden() and widget.pool_button.isHidden()
    right = widget.sides["dj_filter_right"]
    right.setCurrentIndex(right.findData("lens_distortion"))
    assert writes == [("postfx", "dj_filter_right", "lens_distortion")]
    widget.load(dict(h.cfg["postfx"], dj_filter_mode="random", dj_filter_pool=[]))
    assert len(writes) == 1
    assert not widget.pool_button.isHidden() and widget.fixed.isHidden()

    def accept():
        dialog = widget.findChild(QDialog)
        dialog.findChild(QCheckBox, "zoom_blur").setChecked(True)
        dialog.accept()

    QTimer.singleShot(0, accept)
    widget.pool_button.click()
    assert writes[-1] == ("postfx", "dj_filter_pool", ["zoom_blur"])
