import postprocess
from engine import AutoVJEngine
from test_dj_postfx import host


def test_low_strength_auto_effects_are_skipped():
    h = host()
    cfg = h.cfg["postfx"]
    cfg.update(mode="auto", auto=True, global_level=2, dj_filter_mode="off")
    h._auto_pick_effects = lambda snap: ["bloom", "chromatic", "softfocus"]
    snap = dict(dj_active=False, energy=0.18)
    plan = AutoVJEngine._prepare_postfx(h, snap)
    assert postprocess.effect_strengths(
        plan["postfx_cfg"], plan["mods"], plan["effects_override"],
        plan["filter_override"]) == []


def test_visible_strength_auto_effects_still_run():
    h = host()
    cfg = h.cfg["postfx"]
    cfg.update(mode="auto", auto=True, global_level=2, dj_filter_mode="off")
    h._auto_pick_effects = lambda snap: ["bloom"]
    plan = AutoVJEngine._prepare_postfx(h, dict(dj_active=False, energy=0.9))
    strengths = postprocess.effect_strengths(
        plan["postfx_cfg"], plan["mods"], plan["effects_override"],
        plan["filter_override"])
    assert [name for name, _ in strengths] == ["bloom"]
