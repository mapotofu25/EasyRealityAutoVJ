"""Avoid uploading hidden pixels without changing which KV pixels are visible."""
from types import SimpleNamespace

import pytest
from PySide6.QtGui import QImage

from gpu_compose_layers import collect


def scene(fmt=QImage.Format_RGB32, **kwargs):
    img = QImage(64, 36, fmt)
    img.fill(0xff102030)
    player = SimpleNamespace(current=lambda: img)
    layers = [SimpleNamespace(lid=str(i), player=player, cur=-1, clips=[])
              for i in range(5)]
    kv = layers[0]
    kv.is_kv = True
    kv.kv_on = 1.0
    kv._kv_reveal_in = 3.0
    vars(kv).update(kwargs)
    return layers


def render(layers):
    host = SimpleNamespace(cfg={"auto": {}, "mode": {}}, _cp_cfg=None)
    return collect(host, layers, {}, 64, 36)


def test_kv_prunes_then_restores_in_order_before_fade():
    layers = scene()
    for left, count in [(3, 1), (1, 1), (.65, 3), (.25, 5), (0, 5)]:
        layers[0]._kv_reveal_in = left
        assert [d["slot"] for d in render(layers)] == ["L:" + str(i) for i in range(count)]
        assert hasattr(layers[-1], "_last_gpu_frame")


@pytest.mark.parametrize("options", [
    {"fmt": QImage.Format_ARGB32_Premultiplied}, {"opacity": .8}, {"kv_on": .99},
    {"kv_trans_active": True}, {"blend": "screen"}, {"_kv_reveal_in": 0},
])
def test_kv_keeps_background_when_not_opaque_or_already_fading(options):
    assert len(render(scene(**options))) == 5


@pytest.mark.parametrize("xf", [{"scale": .75}, {"rot": 10}, {"x": -2}, {"y": 10}])
def test_kv_does_not_hide_exposed_edges(xf):
    layers = scene(cur=0, clips=[object()], clip_xform=lambda idx: xf)
    assert len(render(layers)) == 5


def test_real_gpu_covered_pixels_and_first_visible_frame():
    from gpu_stage_mgl import SceneStage
    stage = SceneStage()
    try:
        if not stage.ensure():
            pytest.skip("GL unavailable")
        layers = scene()
        bg = QImage(64, 36, QImage.Format_RGB32)
        bg.fill(0xffe05010)
        layers[1].player = SimpleNamespace(current=lambda: bg)

        def draw():
            result = stage.compose(dict(w=64, h=36, alpha=True, layers=render(layers)))
            assert result is not None
            return bytes(result.constBits())

        covered = draw()
        layers[0]._kv_reveal_in = .5
        assert draw() == covered
        layers[0]._kv_reveal_in = 0
        assert draw() == covered
        layers[0].kv_on = .9
        assert draw() != covered
    finally:
        stage.close()


@pytest.mark.parametrize("kind", ["zoom", "glitch", "cut"])
def test_partial_standby_never_prunes_background_even_with_stale_flags(kind):
    layers = scene(kv_on=.5, kv_trans_active=False, kv_trans_kind=kind)
    assert len(render(layers)) == len(layers)


def test_standby_respects_custom_center_and_rotated_glitch_fallback():
    xf = dict(scale=.5, x=10., y=-20., rot=15.)
    layers = scene(cur=0, clips=[object()], clip_xform=lambda idx: xf,
                   kv_on=.5, kv_trans_kind="zoom")
    d = render(layers)[0]
    assert d["w"] == pytest.approx(64*.5*.85)
    assert d["x"] + d["w"]/2 == pytest.approx(64*.6)
    assert d["y"] + d["h"]/2 == pytest.approx(36*.3)
    layers[0].kv_trans_kind = "glitch"
    d = render(layers)[0]
    assert d["rot"] == 15 and d["opacity"] == 1 and d["w"] == 32
    assert "kv_glitch_seed" not in d and not d.get("glitch")
