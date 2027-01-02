"""Offscreen smoke: multi-route Mapping window edits and applies overlay links."""
from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QWidget

import output_model as om
import output_studio as studio


def _img(color):
    im = QImage(32, 16, QImage.Format_RGB32)
    im.fill(QColor(color))
    return im


def _cfg():
    cfg = om.new_config("Test", 32, 16)
    cfg["mode"] = "multi"
    main = cfg["screens"][0]
    main["id"] = "a"
    split = om._new_screen("B", "split", 32, 16, "#ffffff", source_id="a")
    split["id"] = "b"
    split["layers"] = None
    cue = om._new_screen("C", "independent", 32, 16, "#00ff00")
    cue["id"] = "c"
    cue["layers"] = []
    cfg["screens"].extend([split, cue])
    return cfg


def test_overlay_window_edits_and_applies(qtbot):
    cfg = _cfg()
    applied = []
    parent = QWidget()
    qtbot.addWidget(parent)
    parent.preview = SimpleNamespace(thumbs={"a": _img("red"), "c": _img("blue")})
    parent.active_config = lambda: cfg
    parent.apply = lambda: applied.append(True)
    parent._flush_geometry_apply = lambda: None
    dlg = studio.OverlayCanvasWindow(parent)
    qtbot.addWidget(dlg)
    dlg.show()
    qtbot.wait(60)
    assert dlg.board.grab().width() > 0
    dlg.select_screen("c")
    idx = dlg.target.findData("a")
    assert idx > 0
    dlg.target.setCurrentIndex(idx)
    # 窗口副本里目标已更新，但真实配置要等「应用」。
    assert om.overlay_target_id(om.screen_by_id(dlg.cfg, "c")) == "a"
    assert om.overlay_target_id(cfg["screens"][2]) == ""
    dlg.spin["x"].setValue(4)
    dlg.spin["y"].setValue(3)
    dlg.spin["w"].setValue(12)
    dlg.spin["h"].setValue(6)
    dlg.spin["opacity"].setValue(50)
    dlg.spin["z"].setValue(2)
    for key, sp in dlg.crop:
        sp.setValue({"l": 5, "r": 6, "t": 7, "b": 8}[key])
    dlg.rotate.setCurrentIndex(dlg.rotate.findData(90))
    dlg.flip_x.setChecked(True)
    dlg.flip_y.setChecked(True)
    dlg.ov_lock.setChecked(True)
    # 锁定位置只锁 X/Y，尺寸/透明度等仍可编辑。
    assert not dlg.spin["x"].isEnabled() and not dlg.spin["y"].isEnabled()
    assert dlg.spin["w"].isEnabled() and dlg.spin["opacity"].isEnabled()
    assert dlg.rotate.isEnabled() and dlg.flip_x.isEnabled() and dlg.ov_reset.isEnabled()
    dlg.board.grab()
    dlg._apply_changes()
    assert applied
    ov = cfg["screens"][2]["overlay"]
    assert ov == {"to": "a", "x": 4, "y": 3, "w": 12, "h": 6, "opacity": 50,
                  "z": 2, "crop": [5, 7, 6, 8], "rotate": 90,
                  "flip_x": True, "flip_y": True, "locked": True}
    # Reopen and exercise reset-size, reset-all and include=False.
    parent.active_config = lambda: cfg
    dlg2 = studio.OverlayCanvasWindow(parent)
    qtbot.addWidget(dlg2)
    dlg2.show()
    dlg2.select_screen("c")
    assert dlg2.spin["w"].value() == 12 and dlg2.ov_lock.isChecked()
    assert not dlg2.spin["x"].isEnabled() and dlg2.spin["h"].isEnabled()
    dlg2.ov_reset.click()
    assert om.screen_by_id(dlg2.cfg, "c")["overlay"]["w"] == 0
    assert om.screen_by_id(dlg2.cfg, "c")["overlay"]["h"] == 0
    dlg2.ov_reset_all.click()
    st = om.overlay_style(om.screen_by_id(dlg2.cfg, "c"))
    assert st["x"] == 0 and st["y"] == 0 and st["w"] == 0 and st["h"] == 0
    assert st["opacity"] == 100 and st["z"] == 0 and st["crop"] == [0, 0, 0, 0]
    assert st["rotate"] == 0 and not st["flip_x"] and not st["flip_y"] and not st["locked"]
    assert om.overlay_target_id(om.screen_by_id(dlg2.cfg, "c")) == "a"
    dlg2.ov_include.setChecked(False)
    dlg2._apply_changes()
    assert cfg["screens"][2]["include"] is False
    assert cfg["screens"][2]["overlay"]["to"] == "a"
    assert om.overlay_screens(cfg, "a") == []
    cfg2 = _cfg()
    parent.active_config = lambda: cfg2
    dlg2 = studio.OverlayCanvasWindow(parent)
    qtbot.addWidget(dlg2)
    dlg2.select_screen("c")
    dlg2.target.setCurrentIndex(dlg2.target.findData("a"))
    dlg2.reject()
    assert om.overlaid_ids(cfg2) == set()


def test_screen_settings_panel_overlay_options(qtbot):
    cfg = _cfg()
    applied = []
    host = SimpleNamespace(active_config=lambda: cfg,
                           apply=lambda: applied.append(1),
                           layer_names_for=lambda s: [],
                           export_mapping=lambda *a, **k: None,
                           main=SimpleNamespace(engine=SimpleNamespace(layers=[])))
    panel = studio.ScreenSettingsPanel(host)
    qtbot.addWidget(panel)
    panel.show()
    qtbot.wait(30)
    c = cfg["screens"][2]
    panel.set_screen(c, cfg, "multi")
    panel.overlay_to.setCurrentIndex(panel.overlay_to.findData("a"))
    assert c["overlay"]["to"] == "a"
    assert panel._ov_spin["w"].value() == 32 and panel._ov_spin["h"].value() == 16
    panel._ov_spin["x"].setValue(7)
    panel._ov_spin["y"].setValue(5)
    panel._ov_spin["w"].setValue(10)
    panel._ov_spin["h"].setValue(6)
    panel._ov_spin["opacity"].setValue(40)
    panel._ov_spin["z"].setValue(3)
    panel._ov_crop["l"].setValue(10)
    panel.ov_rotate.setCurrentIndex(panel.ov_rotate.findData(90))
    panel.ov_flip_x.setChecked(True)
    ov = c["overlay"]
    assert (ov["x"], ov["y"], ov["w"], ov["h"], ov["opacity"], ov["z"]) == (
        7, 5, 10, 6, 40, 3)
    assert ov["crop"] == [10, 0, 0, 0] and ov["rotate"] == 90 and ov["flip_x"]
    panel.ov_lock.setChecked(True)
    panel.set_screen(c, cfg, "multi")
    assert not panel._ov_spin["x"].isEnabled() and not panel._ov_spin["y"].isEnabled()
    assert panel._ov_spin["w"].isEnabled() and panel.ov_rotate.isEnabled()
    assert panel.ov_reset.isEnabled() and panel.ov_reset_all.isEnabled()
    panel.ov_reset.click()
    assert c["overlay"]["w"] == 0 and c["overlay"]["h"] == 0
    panel.ov_reset_all.click()
    assert c["overlay"] == {
        "to": "a", "x": 0, "y": 0, "w": 0, "h": 0, "opacity": 100,
        "z": 0, "crop": [0, 0, 0, 0], "rotate": 0,
        "flip_x": False, "flip_y": False, "locked": False}
    panel.ov_include.setChecked(False)
    assert c["include"] is False
    assert applied


def test_split_screen_is_available_as_overlay_target_and_source(qtbot):
    cfg = _cfg()
    logo = om._new_screen("logo", "split", 32, 16, "#ffffff", source_id="a")
    logo["id"] = "logo"
    logo["layers"] = None
    cfg["screens"].append(logo)
    applied = []
    parent = QWidget()
    qtbot.addWidget(parent)
    parent.preview = SimpleNamespace(thumbs={}, raw_thumbs={})
    parent.active_config = lambda: cfg
    parent.apply = lambda: applied.append(1)
    parent._flush_geometry_apply = lambda: None
    dlg = studio.OverlayCanvasWindow(parent)
    qtbot.addWidget(dlg)
    dlg.show()
    # Independent C can choose split logo as its overlay target.
    dlg.select_screen("c")
    idx = dlg.target.findData("logo")
    assert idx > 0
    dlg.target.setCurrentIndex(idx)
    assert om.overlay_target_id(om.screen_by_id(dlg.cfg, "c")) == "logo"
    # Split logo can itself choose an overlay target and edit overlay params.
    dlg.select_screen("logo")
    assert dlg.target.isEnabled()
    assert dlg.target.findData("a") > 0
    dlg.target.setCurrentIndex(dlg.target.findData("a"))
    assert om.overlay_target_id(om.screen_by_id(dlg.cfg, "logo")) == "a"
    dlg.spin["x"].setValue(3)
    dlg.spin["opacity"].setValue(70)
    dlg._apply_changes()
    c = om.screen_by_id(cfg, "c")
    logo_cfg = om.screen_by_id(cfg, "logo")
    assert om.overlay_target_id(c) == "logo"
    assert om.overlay_target_id(logo_cfg) == "a"
    assert logo_cfg["overlay"]["x"] == 3 and logo_cfg["overlay"]["opacity"] == 70
    assert [s["id"] for s in om.overlay_screens(cfg, "logo")] == ["c"]
    assert [s["id"] for s in om.overlay_screens(cfg, "a")] == ["logo"]


def test_new_screen_inherits_main_outputs_and_split_can_toggle(qtbot):
    cfg = _cfg()
    cfg["screens"][0]["spout"] = True
    cfg["screens"][0]["ndi"] = True
    s = om._new_screen("叠加", "split", 32, 16, "#ffffff", source_id="a")
    cfg["screens"].append(s)
    studio.OutputStudio._place_new_screen(None, s, cfg)
    assert s["spout"] is True and s["ndi"] is True
    # 切分屏也能在屏幕设置面板里开关 Spout/NDI。
    host = SimpleNamespace(active_config=lambda: cfg,
                           apply=lambda: None,
                           layer_names_for=lambda x: [],
                           export_mapping=lambda *a, **k: None,
                           main=SimpleNamespace(engine=SimpleNamespace(layers=[])))
    panel = studio.ScreenSettingsPanel(host)
    qtbot.addWidget(panel)
    panel.show()
    qtbot.wait(20)
    panel.set_screen(s, cfg, "multi")
    assert panel.chk_spout.isEnabled() and panel.chk_ndi.isEnabled()
    assert panel.chk_spout.isChecked() and panel.chk_ndi.isChecked()
    panel.chk_spout.setChecked(False)
    assert s["spout"] is False and s["ndi"] is True


def test_overlay_board_shows_split_screen_thumb(qtbot):
    cfg = _cfg()
    cfg["screens"].append(om._new_screen("logo", "split", 32, 16, "#ffffff", source_id="a"))
    cfg["screens"][-1]["id"] = "logo"
    cfg["screens"][-1]["layers"] = None
    parent = QWidget()
    qtbot.addWidget(parent)
    parent.preview = SimpleNamespace(
        thumbs={"a": _img("red"), "b": _img("green"), "c": _img("blue"),
                "logo": _img("magenta")},
        raw_thumbs={"a": _img("red"), "c": _img("blue")})
    parent.active_config = lambda: cfg
    parent.apply = lambda: None
    parent._flush_geometry_apply = lambda: None
    dlg = studio.OverlayCanvasWindow(parent)
    qtbot.addWidget(dlg)
    dlg.show()
    qtbot.wait(60)
    img = dlg.board.grab().toImage()
    tile = next(t for t in dlg.board._layout_tiles() if t[1].get("id") == "logo")
    rect, _screen, (ox, oy, sx, sy) = tile
    c = QColor(img.pixelColor(int(rect.center().x()), int(rect.center().y())))
    assert c.red() > 180 and c.blue() > 180 and c.green() < 80


def test_overlay_wh_shows_screen_size_and_follows_source_resolution(qtbot):
    cfg = _cfg()
    parent = QWidget()
    qtbot.addWidget(parent)
    parent.preview = SimpleNamespace(thumbs={}, raw_thumbs={})
    parent.active_config = lambda: cfg
    parent.apply = lambda: None
    parent._flush_geometry_apply = lambda: None
    dlg = studio.OverlayCanvasWindow(parent)
    qtbot.addWidget(dlg)
    dlg.show()
    dlg.select_screen("c")
    dlg.target.setCurrentIndex(dlg.target.findData("a"))
    # 0=跟随屏幕 在界面显示为当前屏幕尺寸，而不是 0（否则点一下 +1 就变 1px 消失）。
    assert dlg.spin["w"].value() == 32 and dlg.spin["h"].value() == 16
    dlg.spin["opacity"].setValue(60)
    ov = om.screen_by_id(dlg.cfg, "c")["overlay"]
    assert ov["w"] == 0 and ov["h"] == 0
    # 被叠加的 DJ 屏自身分辨率变化时，未手改的尺寸自动同步。
    _c = om.screen_by_id(dlg.cfg, "c")
    _c["width"] = 64
    _c["height"] = 36
    dlg.sync_controls()
    assert dlg.spin["w"].value() == 64 and dlg.spin["h"].value() == 36
    # 只改 W：W 固化为 40，H 仍自动跟随。
    dlg.spin["w"].setValue(40)
    ov = om.screen_by_id(dlg.cfg, "c")["overlay"]
    assert ov["w"] == 40 and ov["h"] == 0
    dlg.sync_controls()
    assert dlg.spin["w"].value() == 40 and dlg.spin["h"].value() == 36
    # 恢复源尺寸：重新跟随屏幕，界面显示当前屏幕尺寸。
    dlg.ov_reset.click()
    ov = om.screen_by_id(dlg.cfg, "c")["overlay"]
    assert ov["w"] == 0 and ov["h"] == 0
    assert dlg.spin["w"].value() == 64 and dlg.spin["h"].value() == 36


def test_overlay_apply_commits_typed_spinbox_text(qtbot):
    cfg = _cfg()
    parent = QWidget()
    qtbot.addWidget(parent)
    parent.preview = SimpleNamespace(thumbs={})
    parent.active_config = lambda: cfg
    parent.apply = lambda: None
    parent._flush_geometry_apply = lambda: None
    dlg = studio.OverlayCanvasWindow(parent)
    qtbot.addWidget(dlg)
    dlg.show()
    dlg.select_screen("c")
    dlg.target.setCurrentIndex(dlg.target.findData("a"))
    sp = dlg.spin["w"]
    assert sp.value() == 32
    sp.setFocus()
    sp.lineEdit().selectAll()
    QTest.keyClicks(sp.lineEdit(), "77")
    # 键盘追踪已关闭：点应用前文本还未提交成新值，_apply_changes 必须先 interpretText。
    assert sp.value() == 32
    dlg._apply_changes()
    assert cfg["screens"][2]["overlay"]["w"] == 77


def test_overlay_board_uses_raw_target_thumb_once(qtbot):
    cfg = _cfg()
    cfg["screens"][2]["overlay"] = {
        "to": "a", "x": 0, "y": 0, "w": 8, "h": 4, "opacity": 100}
    parent = QWidget()
    qtbot.addWidget(parent)
    # target composed thumb is blue (old full overlay); raw target is red;
    # raw source dj is blue. Board must paint raw + overlay once, so outside
    # the 8x4 overlay rect stays red and inside is blue.
    parent.preview = SimpleNamespace(
        thumbs={"a": _img("blue"), "c": _img("blue")},
        raw_thumbs={"a": _img("red"), "c": _img("blue")})
    parent.active_config = lambda: cfg
    parent.apply = lambda: None
    parent._flush_geometry_apply = lambda: None
    dlg = studio.OverlayCanvasWindow(parent)
    qtbot.addWidget(dlg)
    dlg.show()
    qtbot.wait(60)
    img = dlg.board.grab().toImage()
    tile = next(t for t in dlg.board._layout_tiles() if t[1].get("id") == "a")
    rect, _screen, (ox, oy, sx, sy) = tile
    outside = QColor(img.pixelColor(int(ox + 20 * sx), int(oy + 10 * sy)))
    inside = QColor(img.pixelColor(int(ox + 2 * sx), int(oy + 2 * sy)))
    assert outside.red() > 200 and outside.blue() < 50
    assert inside.blue() > 200 and inside.red() < 50
