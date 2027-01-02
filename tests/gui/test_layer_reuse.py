"""Tests for Plan A multi-screen layer reuse (shared layer references, per-screen Z-order, safe detach)."""
from unittest.mock import patch

import pytest
from PySide6.QtCore import QPoint

import output_model as OM
from engine import Layer
from ui_main import MainWindow

pytestmark = pytest.mark.gui


@pytest.fixture
def main_window(qtbot, config_factory):
    # Accepting config_factory isolates AUTO_VJ_DATA_DIR without creating a competing Config writer
    win = MainWindow()
    qtbot.addWidget(win)
    yield win
    try:
        win.close()
    except Exception:
        pass


def _setup_two_screens(win):
    """Enable multi-screen mode with Main + Sub independent screen and 4 distinct layers."""
    bg = Layer("背景自动")
    bg.auto_mode = True
    fx = Layer("氛围前景")
    cue = Layer("码表层")
    cue.is_cuesheet = True
    txt = Layer("副屏文字")
    win.engine.layers[:] = [cue, txt, fx, bg]

    cfg = OM.ensure_output_configs(win.cfg.data)
    main = OM.main_screen(cfg)
    main["layers"] = [cue.lid, fx.lid, bg.lid]
    main["layers_bound"] = True
    sub = OM._new_screen("副屏幕", "independent", 1920, 1080, OM.SCREEN_PALETTE[1])
    sub["layers"] = [txt.lid, fx.lid, bg.lid]
    sub["layers_bound"] = True
    cfg["screens"] = [main, sub]
    win.cfg.data.setdefault("output", {})["multi_enabled"] = True
    win.engine.set_output_config(cfg)
    win.toggle_multi_output(True)
    win._rebuild_multi_blocks(force=True)
    return cfg, main, sub, (bg, fx, cue, txt)


def test_engine_out_layers_by_ids_respects_per_screen_order(qtbot, main_window):
    win = main_window
    cfg, main, sub, (bg, fx, cue, txt) = _setup_two_screens(win)

    # Main screen order: cue -> fx -> bg
    main_layers = win.engine._out_layers_by_ids(main["layers"])
    assert [l.lid for l in main_layers] == [cue.lid, fx.lid, bg.lid]

    # Sub screen custom order: bg -> txt -> fx (different from global engine.layers!)
    sub["layers"] = [bg.lid, txt.lid, fx.lid]
    sub_layers = win.engine._out_layers_by_ids(sub["layers"])
    assert [l.lid for l in sub_layers] == [bg.lid, txt.lid, fx.lid]
    # Shared layer instances are identical objects (zero duplicate decode / strict sync)
    assert sub_layers[0] is main_layers[2]
    assert sub_layers[2] is main_layers[1]


def test_shared_badge_and_reuse_button_and_context_menu(qtbot, main_window):
    win = main_window
    cfg, main, sub, (bg, fx, cue, txt) = _setup_two_screens(win)
    main_sid = main["id"]
    sub_sid = sub["id"]

    # Shared layer detection
    assert [sid for sid, _ in win._layer_screens(bg.lid)] == [main_sid, sub_sid]
    assert [sid for sid, _ in win._layer_screens(cue.lid)] == [main_sid]
    assert [sid for sid, _ in win._layer_screens(txt.lid)] == [sub_sid]

    # Reuse button visible on multi-screen blocks
    sub_panel = win._screen_panels[sub_sid]
    assert not sub_panel.btn_reuse.isHidden()
    assert not win.layers_panel.btn_reuse.isHidden()

    # Shared badge shown only on shared layers (bg, fx), hidden on exclusive layers (cue, txt)
    win._layers_call("refresh_header")
    sub_headers = {win.engine.layers[hdr._layer_idx].lid: hdr for hdr, _ in sub_panel.rows}
    assert not sub_headers[bg.lid]._lbl_shared.isHidden()
    assert "2" in sub_headers[bg.lid]._lbl_shared.text()
    assert sub_headers[txt.lid]._lbl_shared.isHidden()

    # Context menu on shared normal layer in sub screen exposes screen submenu + detach + warning delete
    bg_idx = win.engine.layers.index(bg)
    menu = win.layer_menu(bg_idx, QPoint(0, 0), _no_exec=True, screen_id=sub_sid)
    texts = [a.text() for a in menu.actions() if not a.isSeparator()]
    assert any("显示到屏幕" in t for t in texts)
    assert any("仅从本屏移除" in t for t in texts)
    assert any("影响 2 屏" in t for t in texts)

    # Context menu on cuesheet layer also exposes screen reuse submenu
    cue_idx = win.engine.layers.index(cue)
    cue_menu = win.layer_menu(cue_idx, QPoint(0, 0), _no_exec=True, screen_id=main_sid)
    cue_texts = [a.text() for a in cue_menu.actions() if not a.isSeparator()]
    assert any("显示到屏幕" in t for t in cue_texts)
    assert not any("仅从本屏移除" in t for t in cue_texts)


def test_detach_and_reattach_layer_preserves_other_screen(qtbot, main_window):
    win = main_window
    cfg, main, sub, (bg, fx, cue, txt) = _setup_two_screens(win)
    main_sid, sub_sid = main["id"], sub["id"]

    # Detach fx from sub screen only -> main screen keeps fx, engine still owns fx
    assert win.set_layer_on_screen(fx.lid, sub_sid, False)
    assert fx.lid not in sub["layers"]
    assert fx.lid in main["layers"]
    assert fx in win.engine.layers

    # Re-attach fx to sub screen
    assert win.set_layer_on_screen(fx.lid, sub_sid, True)
    assert fx.lid in sub["layers"]
    assert [sid for sid, _ in win._layer_screens(fx.lid)] == [main_sid, sub_sid]


def test_per_screen_drag_reorders_shared_layer_independently(qtbot, main_window):
    win = main_window
    cfg, main, sub, (bg, fx, cue, txt) = _setup_two_screens(win)
    sub_sid = sub["id"]
    orig_main_order = list(main["layers"])

    # Move shared bg layer before txt on sub screen only
    assert win.move_layer_drag(bg.lid, src_sid=sub_sid, dst_sid=sub_sid,
                               anchor_lid=txt.lid, side="before")
    assert sub["layers"] == [bg.lid, txt.lid, fx.lid]
    # Main screen order must remain completely untouched
    assert main["layers"] == orig_main_order
    # Sub panel displays rows in sub screen's own order
    sub_panel = win._screen_panels[sub_sid]
    shown_lids = [win.engine.layers[hdr._layer_idx].lid for hdr, _ in sub_panel.rows]
    assert shown_lids == [bg.lid, txt.lid, fx.lid]


def test_new_independent_screen_one_click_reuse_main_no_cue(qtbot, main_window):
    win = main_window
    cfg, main, _sub, (bg, fx, cue, txt) = _setup_two_screens(win)
    studio = win.output_studio

    class _FakeDlg:
        def __init__(self, *_a, **_kw):
            pass

        def exec(self):
            from PySide6.QtWidgets import QDialog
            return QDialog.Accepted

        def values(self):
            return {
                "name": "大厅副屏",
                "type": "independent",
                "source_id": "",
                "width": 1920,
                "height": 1080,
                "color": "#1E3CFF",
                "reuse_mode": "main_no_cue",
            }

    with patch("output_studio.ScreenDialog", _FakeDlg):
        studio.add_screen()

    added = [s for s in cfg["screens"] if s.get("name") == "大厅副屏"]
    assert len(added) == 1
    # Contains main's fx & bg, excludes main's cue layer!
    assert added[0]["layers"] == [fx.lid, bg.lid]
    assert cue.lid not in added[0]["layers"]


def test_per_screen_eye_hide_and_solo_are_independent_in_ui_and_renderers(qtbot, main_window):
    from PySide6.QtGui import QColor, QImage
    import gpu_compose_layers as gcl
    from layer_policy import canvas_effect_layers, layer_solo_on_screen, layer_visible_on_screen

    win = main_window
    cfg, main, sub, (bg, fx, cue, txt) = _setup_two_screens(win)
    main_sid, sub_sid = main["id"], sub["id"]

    # Attach dummy solid-color frames so GPU collect & CPU compose actually render each layer
    class _DummyPlayer:
        def __init__(self, rgba):
            img = QImage(32, 32, QImage.Format_ARGB32)
            img.fill(QColor(*rgba))
            self._img = img

        def current(self):
            return self._img

        def close(self):
            pass

    bg.player = _DummyPlayer((200, 0, 0, 255))    # red
    fx.player = _DummyPlayer((0, 200, 0, 255))    # green
    txt.player = _DummyPlayer((0, 0, 200, 255))   # blue

    # 1) Hide shared layer `fx` ONLY on sub screen via sub panel eye button
    fx_idx = win.engine.layers.index(fx)
    sub_panel = win._screen_panels[sub_sid]
    sub_panel._set(fx_idx, "visible", False)

    assert layer_visible_on_screen(main, fx) is True
    assert layer_visible_on_screen(sub, fx) is False
    # Main header eye stays checked, sub header eye is unchecked
    main_hdrs = {win.engine.layers[h._layer_idx].lid: h for h, _ in win.layers_panel.rows}
    sub_hdrs = {win.engine.layers[h._layer_idx].lid: h for h, _ in sub_panel.rows}
    assert main_hdrs[fx.lid]._btn_vis.isChecked() is True
    assert sub_hdrs[fx.lid]._btn_vis.isChecked() is False

    # GPU collect respects per-screen visibility
    snap = {"bass": 0.0, "energy": 0.5}
    main_desc = gcl.collect(win.engine, win.engine._out_layers_by_ids(main["layers"]),
                            snap, 32, 32, screen=main)
    sub_desc = gcl.collect(win.engine, win.engine._out_layers_by_ids(sub["layers"]),
                           snap, 32, 32, screen=sub)
    assert any(d["slot"] == "L:" + fx.lid for d in main_desc)
    assert not any(d["slot"] == "L:" + fx.lid for d in sub_desc)

    # canvas_effect_layers respects per-screen visibility
    assert fx in canvas_effect_layers(win.engine.layers, cfg, main)
    assert fx not in canvas_effect_layers(win.engine.layers, cfg, sub)

    # 2) Solo shared layer `bg` ONLY on main screen -> sub screen still renders txt + bg!
    bg_idx = win.engine.layers.index(bg)
    win.layers_panel._set(bg_idx, "solo", True)
    assert layer_solo_on_screen(main, bg) is True
    assert layer_solo_on_screen(sub, bg) is False
    assert main_hdrs[bg.lid]._btn_solo.isChecked() is True
    assert sub_hdrs[bg.lid]._btn_solo.isChecked() is False

    main_desc2 = gcl.collect(win.engine, win.engine._out_layers_by_ids(main["layers"]),
                             snap, 32, 32, screen=main)
    sub_desc2 = gcl.collect(win.engine, win.engine._out_layers_by_ids(sub["layers"]),
                            snap, 32, 32, screen=sub)
    assert [d["slot"] for d in main_desc2] == ["L:" + bg.lid]
    assert {d["slot"] for d in sub_desc2} == {"L:" + txt.lid, "L:" + bg.lid}

    # CPU compose respects per-screen visibility & solo:
    # Main canvas gets pure red (solo bg); sub canvas gets top layer blue (txt over bg)!
    cv_main = QImage(32, 32, QImage.Format_ARGB32)
    cv_sub = QImage(32, 32, QImage.Format_ARGB32)
    win.engine._compose_to(cv_main, win.engine._out_layers_by_ids(main["layers"]),
                           snap, allow_gpu=False, screen=main)
    win.engine._compose_to(cv_sub, win.engine._out_layers_by_ids(sub["layers"]),
                           snap, allow_gpu=False, screen=sub)
    assert cv_main.pixelColor(16, 16).red() > 180 and cv_main.pixelColor(16, 16).blue() < 20
    assert cv_sub.pixelColor(16, 16).blue() > 180

    # 3) _independent_reuses_main must return False when same layer IDs have different visibility/solo!
    sub["layers"] = list(main["layers"])
    sub["follow_main"] = True
    sub["width"], sub["height"] = main["width"], main["height"]
    assert win.engine._independent_reuses_main(cfg, sub) is False


def _assert_panel_integrity(win, panel, expected_lids, shared_lids):
    """Assert every row in `panel` matches its engine Layer in lid, idx, name, role button, and shared badge."""
    by_lid = {str(l.lid): (i, l) for i, l in enumerate(win.engine.layers)}
    assert len(panel.rows) == len(expected_lids)
    for pos, (hdr, grid) in enumerate(panel.rows):
        lid = str(expected_lids[pos])
        idx, lay = by_lid[lid]
        assert str(getattr(hdr, "_lid", "")) == lid
        assert int(getattr(hdr, "_layer_idx", -1)) == idx
        assert int(getattr(grid, "layer_idx", -1)) == idx
        assert getattr(hdr, "_lay", None) is lay
        assert hdr._name.text() == lay.name
        has_role = getattr(hdr, "_btn_role", None) is not None
        want_role = bool(getattr(lay, "auto_mode", False) and not getattr(lay, "is_kv", False)
                         and not getattr(lay, "is_cuesheet", False))
        assert has_role is want_role, (
            f"Layer {lay.name!r} auto_mode={lay.auto_mode} mismatched role button={has_role}"
        )
        assert (not hdr._lbl_shared.isHidden()) is (lid in shared_lids), (
            f"Layer {lay.name!r} shared badge mismatch: hidden={hdr._lbl_shared.isHidden()}, "
            f"expected_shared={lid in shared_lids}"
        )


def test_reuse_close_reopen_multi_output_preserves_headers_order_and_vis(qtbot, main_window):
    """Regression: reusing layers, reordering/hiding, then closing & reopening multi-output
    must never scramble layer names, role buttons, indices, badges, or per-screen visibility."""
    import output_model as om
    from engine import Layer

    win = main_window
    kv = Layer("Kv 主视觉")
    kv.is_kv = True
    fg = Layer("前景")
    fg.auto_mode = True
    fg.role = "fg"
    bg = Layer("背景")
    bg.auto_mode = True
    bg.role = "bg"
    logo = Layer("DJ LOGO")
    sub_only = Layer("副屏幕素材")
    extra = Layer("图层 10")
    win.engine.layers = [kv, fg, bg, logo, sub_only, extra]
    win.engine.push_layers_to_cfg_now()

    cfg = om.ensure_output_configs(win.cfg.data)
    main = om.main_screen(cfg)
    main["layers"] = [kv.lid, fg.lid, bg.lid, logo.lid]
    main["layers_bound"] = True
    sub = om._new_screen("副屏幕", "independent", 1280, 720, om.SCREEN_PALETTE[1])
    sub["layers"] = [kv.lid, sub_only.lid, logo.lid, fg.lid]
    sub["layers_bound"] = True
    cfg["screens"] = [main, sub]
    win.cfg.save()

    win.toggle_multi_output(True)
    qtbot.wait(30)

    main_sid, sub_sid = main["id"], sub["id"]
    shared = {kv.lid, fg.lid, logo.lid}
    _assert_panel_integrity(win, win.layers_panel, [kv.lid, fg.lid, bg.lid, logo.lid], shared)
    _assert_panel_integrity(win, win._screen_panels[sub_sid], [kv.lid, sub_only.lid, logo.lid, fg.lid], shared)

    # Drag non-shared layer `sub_only` on Sub screen: must NOT shift engine.layers or scramble Main!
    assert win.move_layer_drag(sub_only.lid, src_sid=sub_sid, dst_sid=sub_sid,
                               anchor_lid=logo.lid, side="after")
    qtbot.wait(30)
    _assert_panel_integrity(win, win.layers_panel, [kv.lid, fg.lid, bg.lid, logo.lid], shared)
    _assert_panel_integrity(win, win._screen_panels[sub_sid], [kv.lid, logo.lid, sub_only.lid, fg.lid], shared)

    # Hide DJ LOGO on Main only, Solo fg on Sub only
    logo_idx = win.engine.layers.index(logo)
    fg_idx = win.engine.layers.index(fg)
    win.layers_panel._set(logo_idx, "visible", False)
    win._screen_panels[sub_sid]._set(fg_idx, "solo", True)
    qtbot.wait(20)

    # Close multi-output -> single stage must clear badges & keep exact main names/indices/roles
    win.toggle_multi_output(False)
    qtbot.wait(30)
    assert win.layers_panel.screen_id is None
    assert win.layers_panel.btn_reuse.isHidden()
    _assert_panel_integrity(win, win.layers_panel, [kv.lid, fg.lid, bg.lid, logo.lid], set())

    # Simulate an engine.layers index shift while closed (e.g. extra layer moved before bg/logo)
    win.engine.layers = [kv, fg, extra, bg, logo, sub_only]
    win.engine.push_layers_to_cfg_now()
    win.cfg.save()
    # Calling refresh_header directly must auto-heal stale indices instead of writing wrong names!
    win.layers_panel.refresh_header()
    _assert_panel_integrity(win, win.layers_panel, [kv.lid, fg.lid, bg.lid, logo.lid], set())

    # Reopen multi-output -> both screens must restore exact names, roles, badges, order & per-screen vis/solo!
    win.toggle_multi_output(True)
    qtbot.wait(30)
    sub_panel = win._screen_panels[sub_sid]
    _assert_panel_integrity(win, win.layers_panel, [kv.lid, fg.lid, bg.lid, logo.lid], shared)
    _assert_panel_integrity(win, sub_panel, [kv.lid, logo.lid, sub_only.lid, fg.lid], shared)

    main_hdrs = {getattr(h, "_lid", ""): h for h, _ in win.layers_panel.rows}
    sub_hdrs = {getattr(h, "_lid", ""): h for h, _ in sub_panel.rows}
    assert main_hdrs[logo.lid]._btn_vis.isChecked() is False
    assert sub_hdrs[logo.lid]._btn_vis.isChecked() is True
    assert main_hdrs[fg.lid]._btn_solo.isChecked() is False
    assert sub_hdrs[fg.lid]._btn_solo.isChecked() is True


def test_reuse_survives_app_restart_even_when_kv_not_at_index_zero(qtbot, config_factory):
    """Regression: closing & reopening MainWindow (including when config.json has KV not at
    index 0 so _enforce_kv_top() shifts engine.layers on startup) must never scramble layer headers."""
    import output_model as om
    from engine import Layer
    from ui_main import MainWindow

    win1 = MainWindow()
    qtbot.addWidget(win1)
    try:
        fg = Layer("前景")
        fg.auto_mode = True
        fg.role = "fg"
        bg = Layer("背景")
        bg.auto_mode = True
        bg.role = "bg"
        logo = Layer("DJ LOGO")
        kv = Layer("Kv 主视觉")
        kv.is_kv = True
        sub_only = Layer("副屏幕素材")
        # Deliberately put KV at index 3 (not 0) to exercise _enforce_kv_top() on startup!
        win1.engine.layers = [fg, bg, logo, kv, sub_only]
        win1.engine.push_layers_to_cfg_now()

        cfg = om.ensure_output_configs(win1.cfg.data)
        main = om.main_screen(cfg)
        main["layers"] = [kv.lid, fg.lid, bg.lid, logo.lid]
        main["layers_bound"] = True
        main["layer_vis"] = {logo.lid: False}
        sub = om._new_screen("副屏幕", "independent", 1280, 720, om.SCREEN_PALETTE[1])
        sub["layers"] = [kv.lid, sub_only.lid, logo.lid, fg.lid]
        sub["layers_bound"] = True
        sub["layer_vis"] = {logo.lid: True}
        cfg["screens"] = [main, sub]
        win1.cfg.data.setdefault("output", {})["multi_enabled"] = True
        win1.cfg.save()
        win1.cfg.flush()

        kv_lid, fg_lid, bg_lid, logo_lid, sub_only_lid = (
            kv.lid, fg.lid, bg.lid, logo.lid, sub_only.lid)
        sub_sid = sub["id"]
    finally:
        win1.close()
        qtbot.wait(20)

    # Reopen a brand-new MainWindow reading the persisted config.json
    win2 = MainWindow()
    qtbot.addWidget(win2)
    try:
        qtbot.wait(40)
        assert win2.engine.layers[0].lid == kv_lid
        shared = {kv_lid, fg_lid, logo_lid}
        _assert_panel_integrity(win2, win2.layers_panel, [kv_lid, fg_lid, bg_lid, logo_lid], shared)
        sub_panel2 = win2._screen_panels[sub_sid]
        _assert_panel_integrity(win2, sub_panel2, [kv_lid, sub_only_lid, logo_lid, fg_lid], shared)

        main_hdrs2 = {getattr(h, "_lid", ""): h for h, _ in win2.layers_panel.rows}
        sub_hdrs2 = {getattr(h, "_lid", ""): h for h, _ in sub_panel2.rows}
        assert main_hdrs2[logo_lid]._btn_vis.isChecked() is False
        assert sub_hdrs2[logo_lid]._btn_vis.isChecked() is True
    finally:
        win2.close()
        qtbot.wait(20)


