"""Standby owns its own transitions, including in projects with old opt-in flags."""
from threading import RLock
from types import SimpleNamespace

import pytest
from PySide6.QtGui import QImage, QPainter

from engine import AutoVJEngine as Engine, Layer
from gpu_compose_layers import collect


def scene():
    img = QImage(64, 36, QImage.Format_RGB32)
    img.fill(0xff123456)
    img.setPixel(9, 7, 0xffabcd12)
    kv = Layer("KV")
    kv.lid = "kv"
    kv.is_kv = kv.build_up_enabled = kv.hide_silent = True
    kv.kv_on = 1.
    kv.player = SimpleNamespace(current=lambda: img)
    host = SimpleNamespace(cfg={"auto": {"intensity": 3}, "mode": {"transition": "glitch"}},
                           _cp_cfg=None, _dj_gain=0., _silent_now_debounced=True,
                           _bu_effect=(11, 0., 1., 0., 0., 1., 0.))
    return host, kv, img


def test_stale_opt_in_removed_on_save_and_ignored_on_load():
    saved = [{"is_kv": True, "build_up_enabled": True}, {"build_up_enabled": False}]
    host = SimpleNamespace(_tick_lock=RLock(), layers=[], cfg={"layers": saved})
    Engine.rebuild_from_cfg(host)
    kv, normal = host.layers
    assert kv.build_up_enabled is None
    kv.build_up_enabled = kv.auto_mode = True
    kv.role = "fg"
    assert "build_up_enabled" not in kv.to_dict()
    assert normal.to_dict()["build_up_enabled"] is False
    assert not Engine.beat_owns(host, kv, epoch=1)


def test_kv_cpu_no_drift_pulse_dj_gain_or_flash():
    h, kv, img = scene()
    out = QImage(img.size(), img.format())
    out.fill(0)
    painter = QPainter(out)
    try:
        Engine._draw_layer(h, painter, kv, img, 64, 36, 1., "fade", 1.5, {}, 10., 14.)
    finally:
        painter.end()
    assert out == img


def test_gpu_kv_no_effect_and_no_stale_transition():
    h, kv, img = scene()
    snap = {"bass": 1., "drop": True}
    desc = Engine._gpu_simple_layers(h, [kv], snap, 64, 36)[0]
    assert (desc["w"], desc["h"], desc["opacity"]) == (64, 36, 1.)
    kv.trans_active = True
    kv.prev_player = kv.player
    layers = collect(h, [kv], snap, 64, 36)
    assert len(layers) == 1 and layers[0]["build_up"] is None
    assert (layers[0]["w"], layers[0]["h"], layers[0]["opacity"]) == (64, 36, 1.)
    from gpu_stage_mgl import SceneStage
    stage = SceneStage()
    try:
        if not stage.ensure():
            pytest.skip("GL unavailable")
        def pixels():
            desc = collect(h, [kv], snap, 64, 36)
            frame = stage.compose(dict(w=64, h=36, alpha=True, layers=desc))
            return bytes(frame.constBits())
        before = pixels()
        h._dj_gain, h._bu_effect, snap["bass"] = 1., None, 0.
        assert pixels() == before
        kv.kv_on = .5
        assert pixels() != before
    finally:
        stage.close()


def test_shared_standby_blocks_dj_and_lut_on_routed_screens_only():
    from colorfx import ColorRenderer
    h, kv, _ = scene()
    kv.kv_on = .2
    h.layers = [kv]
    h._out_cfg = {}
    h.canvas = object()
    h.color_fx = ColorRenderer()
    h.cfg.update(postfx={"enabled": True, "dj_filter_mode": "fixed"},
                 color={"enabled": True, "auto": False, "strength": 1.})
    h._postfx_reset_trails = lambda key: None
    h._cuesheet_on = h._flicker_hibernate = lambda *args: False
    h._kv_for_screen = lambda screen: Engine._kv_for_screen(h, screen)
    assert h._kv_for_screen(dict(type="main", layers=[])) is None
    for i in ("main", "independent"):
        screen = dict(id=i, type=i, layers=["kv"])
        h._canvas_screen = lambda cv: screen
        assert h._kv_for_screen(screen) is kv
        snap = dict(energy=.9, dj_active=True, dj_filter_position=.8)
        assert Engine._prepare_postfx(h, snap) is None
        h._gpu_lut_img = object()
        Engine._apply_color(h, snap, lut_only=True, advance=(i == "main"))
        assert h._gpu_lut_img is None


def test_standby_fade_in_and_out(monkeypatch):
    h, kv, _ = scene()
    kv.clips = [object()]
    kv.kv_on = 0.
    h.cfg["kv"] = dict(in_dur=1., out_dur=1., silent_delay=.25, resume_delay=.25)
    h._params_for = lambda layer: {}
    h._kv_begin = lambda *args: Engine._kv_begin(h, *args)
    h._kv_show = lambda layer: None
    for step, expected in enumerate([0., 0., .5, 1., 1., .5, 0.]):
        monkeypatch.setattr("time.perf_counter", lambda: 100. + step * .5)
        Engine._kv_tick_one(h, kv, {"lv_db": -80. if step < 4 else -5.})
        assert kv.kv_on == expected


@pytest.mark.parametrize("kind", ["cut", "zoom", "glitch", "fade", "unknown"])
def test_kv_own_transition_ignores_show_settings(kind):
    h, kv, _ = scene()
    kv.kv_trans_kind = kind
    kv.trans_active = True
    kv.prev_player = kv.player
    kv.opacity = .8
    for p in [0., .01, .25, .5, .75, 1., .75, .5, .25, 0.]:
        kv.kv_on = p
        layers = collect(h, [kv], {"bass": 1., "drop": True}, 64, 36)
        if p <= .01:
            assert layers == []
            continue
        d, = layers
        assert d["build_up"] is None
        assert d["opacity"] == pytest.approx(.8 * (p if kind in ("fade", "unknown") else 1.))
        z = .7 + .3 * p if kind == "zoom" else 1.
        assert (d["w"], d["h"]) == pytest.approx((64*z, 36*z))
        assert (d["x"] + d["w"]/2, d["y"] + d["h"]/2) == pytest.approx((32, 18))
        assert ("kv_glitch_seed" in d) == (kind == "glitch" and p < 1.)


def test_kv_transition_pixels(monkeypatch):
    import numpy as np
    from gpu_stage_mgl import SceneStage
    h, kv, img = scene()
    stage = SceneStage()
    try:
        if not stage.ensure():
            pytest.skip("GL unavailable")
        clock = SimpleNamespace(perf_counter=lambda: 123.456)
        monkeypatch.setattr("engine.time", clock)
        monkeypatch.setattr("gpu_compose_layers.time", clock)
        for kind in ("glitch", "zoom", "fade", "cut"):
            kv.kv_trans_kind = kind
            kv.kv_on = .5
            layers = collect(h, [kv], {}, 64, 36)
            frame = stage.compose(dict(w=64, h=36, alpha=True, layers=layers))
            ref = QImage(64, 36, QImage.Format_ARGB32_Premultiplied)
            ref.fill(0)
            painter = QPainter(ref)
            try:
                Engine._draw_layer(h, painter, kv, img, 64, 36, .5, kind, 1.5, {}, 10., 14.)
            finally:
                painter.end()
            def alpha(image):
                return np.array([[image.pixelColor(x, y).alpha() for x in range(64)]
                                 for y in range(36)])
            a, b = alpha(frame), alpha(ref)
            assert abs(a - b).max() <= 1, kind
            if kind == "glitch":
                assert 0 < (a == 0).sum() < a.size
    finally:
        stage.close()
