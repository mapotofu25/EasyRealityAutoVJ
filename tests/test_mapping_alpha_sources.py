"""Single-output mapping must retain per-pixel alpha before placement."""
from types import MethodType, SimpleNamespace

import numpy as np
import pytest
from PySide6.QtGui import QColor, QImage
from engine import AutoVJEngine, _limit_mapping_rgb, _preview_thumb
import output_model as om


@pytest.mark.parametrize("legacy", [None, False, True])
def test_single_plan_keeps_alpha_through_split_preview_and_output(legacy):
    plan = om.new_config("Test", 320, 180)
    main = plan["screens"][0]
    main.update(id="main", spout=True)
    side = om._new_screen("DJ", "independent", 320, 180, "#ff0000")
    side.update(id="dj", include=False, follow_main=False)
    split = om._new_screen("Logo", "split", 320, 180, "#00ff00")
    split.update(id="logo", source_id="dj", uv=[0., 0., 1., 1.])
    plan["screens"].extend([side, split])
    plan["mode"] = "single"
    for screen in plan["screens"]:
        if legacy is None:
            screen.pop("alpha", None)
        else:
            screen["alpha"] = legacy
    stage_targets = []
    host = SimpleNamespace(_out_cfg=plan, _plan_rev=1, layers=[], _alpha_out=False,
                           canvas=QImage(320, 180, QImage.Format_RGB32), _route_frames={},
                           _screen_canvases={}, _combined_canvas=None,
                           _gpu_stage=SimpleNamespace(set_spout_targets=stage_targets.append),
                           _close_legacy_output=lambda: None, _sync_route_senders=lambda: None,
                           _blit_1to1=AutoVJEngine._blit_1to1)
    for key in ("_rs_size", "_canvas_format", "_clear_canvas", "_independent_reuses_main",
                "_route_specs", "_route_frame", "_split_frame", "_build_combined"):
        setattr(host, key, MethodType(getattr(AutoVJEngine, key), host))
    AutoVJEngine._rebuild_output_plan(host)
    assert stage_targets == [{}]  # the main FBO cannot publish the same name as the canvas
    assert all(frame.format() == QImage.Format_ARGB32_Premultiplied
               for frame in [host.canvas, host._combined_canvas, *host._screen_canvases.values()])
    host.canvas.fill(QColor("red"))
    fg = host._screen_canvases["dj"]
    fg.setPixelColor(4, 2, QColor(0, 0, 0, 255))
    fg.setPixelColor(6, 2, QColor(0, 0, 255, 128))
    host._build_combined({})
    out = host._combined_canvas
    assert out.pixelColor(2, 2) == QColor("red")
    assert out.pixelColor(4, 2) == QColor("black")
    assert out.pixelColor(6, 2).getRgb() == (127, 0, 128, 255)
    assert _preview_thumb(host._screen_canvases["logo"], 160).pixelColor(0, 0).alpha() == 0


def test_transparent_source_is_not_replaced_by_unrelated_main_screen():
    plan = om.new_config("Test", 320, 180)
    plan["mode"] = "single"
    main = plan["screens"][0]
    main["layers"] = []
    source = om._new_screen("Logo", "independent", 320, 180, "#000000")
    source.update(layers=["logo"], follow_main=True)
    plan["screens"].append(source)
    assert not AutoVJEngine._independent_reuses_main(None, plan, source, ["logo"])
    main["layers"] = ["logo"]
    assert AutoVJEngine._independent_reuses_main(None, plan, source, ["logo"])


def test_rgb_effect_cannot_leak_through_transparency():
    image = QImage(3, 1, QImage.Format_ARGB32_Premultiplied)
    raw = np.frombuffer(image.bits(), np.uint8).reshape(3, 4)
    raw[:] = [[80, 90, 100, 0], [100, 150, 180, 128], [13, 20, 30, 255]]
    _limit_mapping_rgb({"mode": "single"}, image)
    assert raw.tolist() == [[0, 0, 0, 0], [100, 128, 128, 128], [13, 20, 30, 255]]
