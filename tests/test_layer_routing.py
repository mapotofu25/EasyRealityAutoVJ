"""Effect ownership must match screen composition, in particular legacy layouts."""
from threading import RLock
from types import SimpleNamespace

import pytest
from PySide6.QtGui import QImage

from build_up_fx import screen_scope
from engine import AutoVJEngine, Layer
from gpu_compose_layers import collect


def stage(multi):
    main = dict(id="main", type="main")
    side = dict(id="side", type="independent", layers=["b", "kv", "cue"])
    split = dict(id="split", type="split", source_id="main")
    plan = dict(id="c", screens=[main, side, split])
    cfg = dict(output=dict(configs=[plan], multi_enabled=multi, active_config="c"),
               auto={}, postfx={"enabled": False})
    layers = [Layer(name) for name in ("a", "b", "kv", "cue")]
    image = QImage(16, 16, QImage.Format_RGB32)
    image.fill(0xff123456)
    for layer in layers:
        layer.lid = layer.name
        layer.player = SimpleNamespace(current=lambda: image)
    kv, cue = layers[2:]
    kv.is_kv, kv.kv_on = True, 1.
    cue.is_cuesheet = cue.cs_active = True
    cue.cs_states = [SimpleNamespace(active=True, missing=False, clip_path="track.mov")]
    host = SimpleNamespace(_tick_lock=RLock(), layers=layers, cfg=cfg, _out_cfg=plan if multi else None,
                           _cp_cfg=None, canvas=image, _postfx_reset_trails=lambda key: None)
    for name in ("_consumed_sources", "_out_layers_by_ids", "_pin_kv_order", "_canvas_screen",
                 "_main_screen_layers", "_kv_for_screen", "_cuesheet_on", "_output_layer_ids"):
        setattr(host, name, getattr(AutoVJEngine, name).__get__(host))
    return host, main, side


@pytest.mark.parametrize("multi", [False, True])
def test_main_without_layer_list_excludes_independent_only_layers(multi):
    host, main, side = stage(multi)
    screen = main if multi else None
    assert host._output_layer_ids() == {"a"}
    assert [layer.lid for layer in host._main_screen_layers()] == ["a"]
    for sid in ("main", "split"):
        assert [layer.lid for layer in screen_scope(host.layers, host.cfg, sid)[2]] == ["a"]
    assert host._kv_for_screen(screen) is None and not host._cuesheet_on(screen)
    if multi:
        assert host._kv_for_screen(side) is host.layers[2] and host._cuesheet_on(side)
        assert AutoVJEngine._layer_screen(host, host.layers[2]) is side
        host._preview_route_id = "side"
        assert host._output_layer_ids() == {"a", "b", "kv", "cue"}
    main["layers"] = []
    assert not host._main_screen_layers()
    assert screen_scope(host.layers, host.cfg, "main")[2] == []


def test_single_screen_post_processing_ignores_offscreen_standby():
    host, main, _ = stage(False)
    main["layers"] = ["a"]
    host.cfg["postfx"] = dict(enabled=True, auto=False, mode="fixed")
    host._auto_pick_effects = lambda snap: []
    host.running = True
    assert AutoVJEngine._prepare_postfx(host, {}) is not None


@pytest.mark.parametrize("reason", ["solo", "zero_opacity", "hidden"])
def test_only_visible_standby_can_suppress_effects(reason):
    host, main, side = stage(True)
    main["layers"] = ["a", "kv"]
    a, _, kv, cue = host.layers
    if reason == "solo":
        a.solo = True
        # Solo state on the main screen must not suppress shared KV elsewhere.
        assert host._kv_for_screen(side) is kv
        assert host._cuesheet_on(side)
        gpu = collect(host, host._main_screen_layers(), {}, 16, 16)
        assert [row["slot"] for row in gpu] == ["L:a"]
    elif reason == "zero_opacity":
        kv.opacity = cue.opacity = 0.
    else:
        kv.visible = cue.visible = False
    main["layers"].append("cue")
    assert host._kv_for_screen(main) is None
    assert not host._cuesheet_on(main)
    # Hidden/solo state should not make a target disappear from the checklist.
    assert [l.lid for l in screen_scope(host.layers, host.cfg, "main")[2]] == ["a", "cue"]


def test_flicker_detection_only_sees_visible_routed_clips():
    from tags_def import DYNAMIC_FLICKER
    host, main, side = stage(True)
    clip = SimpleNamespace(path="flash.mov", all_tags=lambda: [DYNAMIC_FLICKER])
    host.layers[1].clips = [clip]
    host.layers[1].cur = 0
    assert AutoVJEngine._current_flicker_path(host, main) == ""
    assert AutoVJEngine._current_flicker_path(host, side) == clip.path
    host.layers[1].visible = False
    assert AutoVJEngine._current_flicker_path(host, side) == ""


def test_copy_cycle_never_presents_all_layers():
    from layer_policy import routed_layer_ids
    host, _, _ = stage(True)
    split = host._out_cfg["screens"][2]
    split["source_id"] = "copy"
    host._out_cfg["screens"].append(dict(type="copy", id="copy", source_id="split"))
    assert screen_scope(host.layers, host.cfg, "split")[2] == []
    assert routed_layer_ids(host._out_cfg, split, ["a", "b"]) == []
