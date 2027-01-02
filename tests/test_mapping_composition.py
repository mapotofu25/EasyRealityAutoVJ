"""Synthetic single-output Mapping, without connecting to GPU or network devices."""
from copy import deepcopy
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QColor
from PySide6.QtWidgets import QWidget

from engine import AutoVJEngine
import mapping_render as render
import output_model as om
import output_studio as studio


def image(color, width=32, height=16):
    frame = QImage(width, height, QImage.Format_ARGB32_Premultiplied)
    frame.fill(QColor(color))
    return frame


def setup():
    cfg = om.new_config("Test", 32, 16)
    cfg["mode"] = "single"
    main = cfg["screens"][0]
    main["id"] = "a"
    side = om._new_screen("B", "independent", 32, 16, "#ffffff")
    side["id"] = "b"
    cfg["screens"].append(side)
    frames = {"a": image("#ff0000"), "b": image("#0000ff")}
    host = SimpleNamespace(_out_cfg=cfg, _combined_canvas=image("black"), _plan_rev_ready=1,
                           _blit_1to1=AutoVJEngine._blit_1to1,
                           _route_frame=lambda p, sid, kind: frames.get(sid))
    host._clear_canvas = lambda cv: AutoVJEngine._clear_canvas(host, cv)
    return host, cfg, frames


def tick(host):
    AutoVJEngine._build_combined(host, {})
    return host._combined_canvas


@pytest.mark.parametrize("legacy", [None, "replace", "normal", "screen", "multiply", "add", "auto"])
def test_legacy_layout_and_native_preview_follow_source_alpha(legacy):
    host, cfg, frames = setup()
    top = cfg["screens"][1]
    if legacy:
        top["mapping"] = {"blend": legacy}
    before = deepcopy(cfg)
    for color, expected in [
        (Qt.transparent, QColor("red")),
        (QColor(0, 0, 255, 128), QColor(127, 0, 128)),
        (Qt.black, QColor("black")),
        (Qt.blue, QColor("blue")),
        (Qt.transparent, QColor("red")),
    ]:
        frames["b"].fill(color)
        preview = image(Qt.transparent, 16, 8)
        render.compose(preview, render.compile_layout(cfg)[0], frames, scale=(0.5, 0.5))
        assert tick(host).pixelColor(16, 8) == preview.pixelColor(8, 4) == expected
    assert cfg == before
    frames["b"].fill(Qt.blue)
    cfg["mapping_order"] = ["b", "a"]
    om._ensure_config(cfg, 0, [])
    host._plan_rev_ready += 1
    assert tick(host) == frames["a"]
    assert [s["id"] for s in cfg["screens"]] == ["a", "b"]
    assert [s["id"] for s in om.layout_sources(cfg)] == ["b", "a"]


def test_fast_copy_never_replaces_overlapping_pixels():
    host, cfg, frames = setup()
    cfg["combined_size"] = [64, 16]
    host._combined_canvas = image("black", 64, 16)
    frames["b"].fill(Qt.transparent)
    calls = []
    def copy(dst, x, y, src):
        calls.append(x)
        return AutoVJEngine._blit_1to1(dst, x, y, src)
    host._blit_1to1 = copy
    cfg["screens"][1]["layout"] = [32, 0]
    assert tick(host).pixelColor(34, 8).alpha() == 0
    assert calls == [0, 32]
    calls.clear()
    cfg["screens"][1]["layout"] = [16, 0]
    host._plan_rev_ready += 1
    assert tick(host).pixelColor(20, 8) == QColor("red")
    assert calls == [0]


def test_source_alpha_multiplies_opacity_without_accumulating():
    host, cfg, frames = setup()
    frames["a"].fill(Qt.transparent)
    frames["b"].fill(QColor(0, 0, 255, 128))
    cfg["screens"][1]["mapping"] = {"opacity": 50, "flip_x": True}
    for _ in range(3):
        color = tick(host).pixelColor(18, 8)
        assert color.alpha() == 64 and color.blue() == 255
    frames["b"].fill(Qt.transparent)
    assert tick(host).pixelColor(18, 8).alpha() == 0


@pytest.mark.gui
def test_editor_preview_checkerboard_is_not_baked_into_output(qtbot):
    host, cfg, frames = setup()
    cfg["screens"][1]["mapping"] = {"blend": "screen"}
    parent = QWidget()
    qtbot.addWidget(parent)
    parent.preview = SimpleNamespace(thumbs=frames)
    parent.active_config = lambda: cfg
    parent.apply = lambda: None
    dialog = studio.OutputCanvasWindow(parent)
    dialog.reload()
    dialog.show()
    controls = dialog.controls
    controls.select("b")
    assert not hasattr(controls, "blend") and not hasattr(controls, "black_btn")
    controls.live.setChecked(True)
    dialog.board.fit()

    def preview():
        pix = dialog.board.grab().toImage()
        return pix.pixelColor(pix.width() // 2, pix.height() // 2)

    for color, expected in [(Qt.transparent, QColor("red")),
                            (QColor(0, 0, 255, 128), QColor(127, 0, 128)),
                            (Qt.black, QColor("black"))]:
        frames["b"].fill(color)
        assert preview() == tick(host).pixelColor(16, 8) == expected
    frames["a"].fill(Qt.transparent)
    frames["b"].fill(Qt.transparent)
    assert preview().name() in studio._CheckerTile.PALETTE[studio.theme.current()]
    assert tick(host).pixelColor(16, 8).alpha() == 0
    controls.opacity.setValue(65)
    dialog.btn_apply.click()
    saved = cfg["screens"][1]["mapping"]
    assert saved["opacity"] == 65 and saved["blend"] == "screen"


def test_alpha_and_opacity_do_not_accumulate_when_bottom_frame_is_absent():
    host, cfg, frames = setup()
    cfg["screens"][1]["mapping"] = {"opacity": 50}
    first = tick(host).pixelColor(0, 0)
    assert abs(first.red() - 128) <= 1 and abs(first.blue() - 128) <= 1
    del frames["a"]
    for _ in range(3):
        pixel = tick(host).pixelColor(0, 0)
        assert abs(pixel.alpha() - 128) <= 1
        assert pixel.red() == 0
    cfg["screens"][0]["include"] = False
    host._plan_rev_ready += 1
    for _ in range(2):
        assert tick(host).pixelColor(0, 0) == pixel
    cfg["screens"][1]["mapping"]["opacity"] = 0
    host._plan_rev_ready += 1
    assert tick(host).pixelColor(0, 0).alpha() == 0


def test_hidden_source_reused_without_extra_routing_or_duplicate_fetch():
    host, cfg, frames = setup()
    cfg["screens"][0]["include"] = cfg["screens"][1]["include"] = False
    cfg["mapping_copies"] = [
        dict(type="instance", id="x", source_id="b", layout=[0, 0], mapping={"size": [16, 16]}),
        dict(type="instance", id="y", source_id="b", layout=[16, 0], mapping={"size": [16, 16]}),
    ]
    host._gui_covered = True
    assert "b" not in AutoVJEngine._hidden_screen_ids(host)
    assert om.consumed_sources(cfg) == {"a", "b"}
    calls = []
    host._route_frame = lambda p, sid, kind: calls.append(sid) or frames[sid]
    assert tick(host) == frames["b"]
    assert calls == ["b"]
    cfg["mode"] = "multi"
    assert om.consumed_sources(cfg) == {"a"}
    cfg["screens"].pop()
    om.prune_mapping(cfg)
    assert cfg["mapping_copies"] == []


def test_transform_crop_and_reset_between_placements():
    host, cfg, frames = setup()
    frames["a"].fill(Qt.red)
    for row in range(16):
        for col in range(16):
            frames["a"].setPixelColor(col, row, QColor("green"))
    a, b = cfg["screens"]
    a["mapping"] = {"flip_x": True}
    b["layout"] = [20, 0]
    b["mapping"] = {"size": [12, 16]}
    output = tick(host)
    assert output.pixelColor(4, 1) == QColor("red")
    assert output.pixelColor(18, 14) == QColor("green")
    assert output.pixelColor(24, 1) == QColor("blue")
    a["mapping"] = {"crop": [50, 0, 0, 0]}
    host._plan_rev_ready += 1
    assert tick(host).pixelColor(18, 14) == QColor("red")
    # 90° rotation swaps the footprint (16x32 at 0,0) without stretching;
    # single-route and multi-route share the same mapping renderer.
    cfg["combined_size"] = [32, 32]
    host._combined_canvas = image("black", 32, 32)
    _f = QImage(32, 32, QImage.Format_ARGB32_Premultiplied)
    _f.fill(QColor("black"))
    host._combined_pool = [_f]
    a["layout"] = [0, 0]
    a["mapping"] = {"rotate": 90}
    b["include"] = False
    host._plan_rev_ready += 1
    out = tick(host)
    assert out.pixelColor(4, 4) == QColor("green")
    assert out.pixelColor(12, 12) == QColor("green")
    assert out.pixelColor(4, 28) == QColor("red")
    assert out.pixelColor(12, 28) == QColor("red")
    assert out.pixelColor(20, 16).alpha() == 0


@pytest.mark.gui
def test_editor_stages_applies_and_discards(qtbot):
    host, cfg, frames = setup()
    before = deepcopy(cfg)
    parent = QWidget()
    qtbot.addWidget(parent)
    parent.preview = SimpleNamespace(thumbs=frames)
    parent.active_config = lambda: cfg
    parent.apply = lambda: None
    dialog = studio.OutputCanvasWindow(parent)
    dialog.reload()
    dialog.show()
    controls = dialog.controls
    controls.select("a")
    controls.move_item(-1)
    controls.opacity.setValue(50)
    controls.live.setChecked(True)
    dialog.board.fit()
    preview = dialog.board.grab().toImage()
    center = preview.pixelColor(preview.width() // 2, preview.height() // 2)
    assert abs(center.red() - 128) <= 1 and abs(center.blue() - 128) <= 1
    controls.duplicate()
    controls.xy[0].setValue(8)
    controls.wh[0].setValue(16)
    controls.flip_x.setChecked(True)
    assert cfg == before
    dialog.btn_cancel.click()
    assert cfg == before and not dialog.isVisible()
    dialog.reload()
    dialog.show()
    controls.select("a")
    controls.move_item(-1)
    controls.duplicate()
    controls.lr[1].setValue(40)
    controls.xy[0].setValue(8)
    controls.lock.setChecked(True)
    assert not controls.xy[0].isEnabled()
    dialog.btn_apply.click()
    dup = cfg["mapping_copies"][0]
    assert cfg["mapping_order"] == ["b", "a", dup["id"]]
    assert dup["source_id"] == "a" and dup["layout"] == [8, 0]
    assert dup["mapping"]["crop"] == [0, 0, 40, 0]
    assert "blend" not in dup["mapping"]
    assert tick(host).pixelColor(12, 3) == QColor("red")


@pytest.mark.gui
def test_resize_updates_render_size_badge_and_hud(qtbot):
    seen = []
    parent = SimpleNamespace(layout_screen_badge=lambda: seen.append("badge"),
                             layout_output_hud=lambda: seen.append("hud"))
    preview = studio.OutputPreview(parent)
    qtbot.addWidget(preview)
    preview.show()
    preview.resize(501, 389)
    assert preview._render_size == (501, 389)
    assert seen[-2:] == ["badge", "hud"]


def test_stale_and_duplicate_copy_ids_are_ignored_after_reload():
    _, cfg, _ = setup()
    copy = dict(id="reuse", name="copy", type="instance", source_id="a")
    cfg["mapping_copies"] = [copy, deepcopy(copy), dict(copy, id="b"),
                             dict(copy, id="loop", source_id="reuse"), None]
    cfg["mapping_order"] = ["removed", "reuse", "a"]
    om._ensure_config(cfg, 0, [])
    assert cfg["mapping_order"] == ["reuse", "a", "b"]
    assert cfg["mapping_copies"] == [copy]


def test_split_can_be_below_its_source_and_auto_layout_keeps_lock():
    host, cfg, frames = setup()
    split = om._new_screen("Crop", "split", 16, 16, "#ffffff", source_id="a")
    split.update(id="cut", uv=[.5, 0, 1, 1], mapping_locked=True, layout=[6, 0])
    cfg["screens"].append(split)
    frames["cut"] = image("yellow", 16, 16)
    cfg["mapping_order"] = ["b", "cut", "a"]
    assert tick(host) == frames["a"]
    cfg["screens"][0]["include"] = False
    host._plan_rev_ready += 1
    assert tick(host).pixelColor(9, 1) == QColor("yellow")
    om.auto_layout(cfg)
    assert split["layout"] == [6, 0]


@pytest.mark.gui
def test_export_order_geometry_and_opacity(qtbot, tmp_path):
    import json

    _, cfg, _ = setup()
    cfg["mapping_order"] = ["b", "a"]
    cfg["screens"][0]["mapping"] = {"size": [80, 40], "blend": "screen", "opacity": 71}
    studio.OutputStudio._write_mapping(SimpleNamespace(), cfg, str(tmp_path))
    output = json.loads(next(tmp_path.glob("*.json")).read_text(encoding="utf-8"))
    assert output["version"] == 2
    assert [s["id"] for s in output["screens"]] == ["b", "a"]
    main = output["screens"][-1]
    assert main["pixel_rect"] == [0, 0, 80, 40]
    assert "blend" not in main["mapping"]
    assert main["mapping"]["opacity"] == 71
    assert next(tmp_path.glob("*.png")).stat().st_size > 0
