"""Weak Drop intro: one transient gain for all output canvases."""
from types import SimpleNamespace as NS

import pytest
from PySide6.QtGui import QImage, QPainter

from engine import AutoVJEngine as Engine, Layer, _CueSubLayer
from gpu_compose_layers import collect
from layer_policy import dip_opacity


def make(role, locked=False):
    layer = Layer(role)
    layer.lid = role
    layer.auto_mode = role in ("fg", "bg")
    if layer.auto_mode:
        layer.role = role
    layer.lock_motion = locked
    layer.is_kv = role == "kv"
    layer.is_cuesheet = role == "cue"
    layer.kv_on = 1.
    layer.opacity = .8
    image = QImage(64, 36, QImage.Format_RGB32)
    image.fill(0xffffffff)
    layer.player = NS(current=lambda: image)
    return layer, image


def host():
    return NS(cfg={"auto": {"intensity": 0}, "mode": {"transition": "fade"}},
              _cp_cfg=None, _dj_gain=.5, _dip_gain=.5, _silent_now_debounced=False)


def cpu(h, layer, image):
    out = QImage(image.size(), QImage.Format_ARGB32_Premultiplied)
    out.fill(0)
    painter = QPainter(out)
    try:
        Engine._draw_layer(h, painter, layer, image, 64, 36, 1., "fade", 1., {})
    finally:
        painter.end()
    return out.pixelColor(20, 12).alpha() / 255.


@pytest.mark.parametrize("role,locked,expected", [
    ("bg", True, 0.), ("bg", False, 0.), ("manual", False, .2), ("fg", False, .2),
    ("manual", True, .4), ("fg", True, .4), ("kv", False, .8)])
def test_dip_cpu_and_gpu_paths_restore_original(role, locked, expected):
    h = host()
    lay, img = make(role, locked)
    for gain, target in ((.5, expected), (None, .8 if role == "kv" else .4)):
        h._dip_gain = gain
        assert cpu(h, lay, img) == pytest.approx(target, abs=.01)
        for fn in (collect, Engine._gpu_simple_layers):
            desc = fn(h, [lay], {}, 64, 36)
            assert desc[0]["opacity"] == pytest.approx(target)
        assert lay.opacity == .8 and lay.visible


def test_cue_container_and_cpu_sub_layer_are_independent():
    h = host()
    lay, img = make("cue")
    assert dip_opacity(h, lay) == 1.
    stub = _CueSubLayer(opacity=.8)
    assert cpu(h, stub, img) == pytest.approx(.4, abs=.01)


def test_screens_reuse_same_gain_and_gl_pixels_recover():
    from gpu_stage_mgl import SceneStage
    h = host()
    h._dj_gain = 1.
    bg, _ = make("bg")
    fg, _ = make("fg")
    manual, _ = make("manual")
    stage = SceneStage()
    try:
        if not stage.ensure():
            pytest.skip("GL unavailable")
        for gain in (.25, .75, 0., None):
            h._dip_gain = gain
            for w, layers in ((64, [bg, fg]), (96, [manual])):
                desc = collect(h, layers, {}, w, 36)
                frame = stage.compose(dict(w=w, h=36, alpha=True, layers=desc))
                alpha = frame.pixelColor(w//2, 18).alpha() / 255.
                expected = .8 * gain if gain is not None else (.96 if w == 64 else .8)
                assert alpha == pytest.approx(expected, abs=.015)
    finally:
        stage.close()
