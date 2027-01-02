# -*- coding: utf-8 -*-
"""Regression checks for per-screen layer visibility/solo runtime and lightweight updates."""
from types import SimpleNamespace

from engine import AutoVJEngine
from layer_policy import layer_visible_on_any_screen


def _layer(lid, visible=False):
    return SimpleNamespace(lid=lid, visible=visible, solo=False)


def _plan():
    return {
        "mode": "multi",
        "screens": [
            {"id": "a", "type": "main", "layers": ["L1", "L2"], "layer_vis": {"L1": False}},
            {"id": "b", "type": "independent", "layers": ["L1"], "layer_vis": {"L1": True}},
        ],
    }


def test_layer_visible_on_any_screen_checks_per_screen_overrides():
    lay = _layer("L1", visible=False)
    plan = _plan()
    assert layer_visible_on_any_screen(plan, lay, ["L1", "L2"]) is True
    plan["screens"][1]["layer_vis"]["L1"] = False
    assert layer_visible_on_any_screen(plan, lay, ["L1", "L2"]) is False
    plan["screens"][1]["layers"] = []
    assert layer_visible_on_any_screen(plan, lay, ["L1", "L2"]) is False
    # No screen plan / no screens falls back to the layer's own flag.
    assert layer_visible_on_any_screen(None, _layer("L1", True), ["L1"]) is True


def test_engine_runtime_visible_uses_any_screen_in_multi_and_main_in_single():
    lay = _layer("L1", visible=False)
    host = SimpleNamespace(_out_cfg=_plan(), layers=[lay],
                           cfg={"output": {"multi_enabled": True}})
    assert AutoVJEngine._layer_runtime_visible(host, lay) is True
    host._out_cfg["screens"][1]["layer_vis"]["L1"] = False
    assert AutoVJEngine._layer_runtime_visible(host, lay) is False
    main = {"id": "a", "type": "main", "layers": ["L1"], "layer_vis": {"L1": True}}
    host2 = SimpleNamespace(
        _out_cfg=None, layers=[lay],
        cfg={"output": {"multi_enabled": False,
                        "configs": [{"id": "c1", "screens": [main]}]}},
    )
    assert AutoVJEngine._layer_runtime_visible(host2, lay) is True
    main["layer_vis"]["L1"] = False
    assert AutoVJEngine._layer_runtime_visible(host2, lay) is False


def test_update_screen_layer_state_replaces_only_target_screen():
    plan = _plan()
    host = SimpleNamespace(_out_cfg=plan)
    assert AutoVJEngine.update_screen_layer_state(
        host, "a", layer_vis={"L1": True, "L9": True}, solo_layer="L2") is True
    new_plan = host._out_cfg
    assert new_plan is not plan
    scr_a = new_plan["screens"][0]
    assert scr_a["layer_vis"]["L1"] is True
    assert scr_a["solo_layer"] == "L2"
    assert scr_a["layer_vis"]["L9"] is True
    assert plan["screens"][0]["layer_vis"]["L1"] is False
    assert new_plan["screens"][1] is plan["screens"][1]
    assert AutoVJEngine.update_screen_layer_state(host, "missing", solo_layer="L1") is False
    assert AutoVJEngine.update_screen_layer_state(SimpleNamespace(_out_cfg=None), "a") is False


def test_compose_falls_back_to_main_screen_when_plan_is_off():
    main = {"id": "a", "type": "main", "layers": ["L1"], "layer_vis": {"L1": False},
            "solo_layer": "L1"}
    captured = {}
    host = SimpleNamespace(
        _out_cfg=None,
        cfg={"output": {"multi_enabled": False,
                        "configs": [{"id": "c1", "screens": [main]}]}},
        canvas=object(),
        layers=[],
    )
    host._main_screen_layers = lambda: []
    host._compose_to = lambda canvas, layers, snap, allow_gpu=True, screen=None: captured.update(
        screen=screen)
    AutoVJEngine._compose(host, {})
    assert captured["screen"] is main
