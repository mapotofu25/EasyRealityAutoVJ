# -*- coding: utf-8 -*-
"""ui_main 拆分兼容性与工作流委托签名回归测试。

验证从 `src/ui_main.py` 拆出 `ui_workers`、`ui_widgets`、`music_workflows`、
`media_workflows` 后：
1. 原 `ui_main` 对外重导出的所有类、函数与常量均与源模块保持同一对象引用；
2. `MainWindow` 保留的全部委托方法与对应控制器方法拥有一致的签名与默认值；
3. 即使绕过 `__init__` 构造半初始化 `MainWindow` 实例（如部分旧单元测试夹具），
   懒构造的工作流控制器也可正常完成方法转发，不触发 `AttributeError`。
"""
import inspect
from types import SimpleNamespace

import media_workflows
import multistage_controller
import music_workflows
import settings_output_controller
import ui_main
import ui_widgets
import ui_workers
from ui_main import MainWindow


def test_ui_main_reexports_match_source_modules():
    """验证 ui_main 对拆出顶层符号的重导出全部指向同一对象。"""
    worker_syms = (
        "MEDIA_FILTER", "MUSIC_EXTS", "MUSIC_FILTER",
        "_ORPHAN_THREADS", "_orphan_thread", "_drop_orphan",
        "_local_song_id", "scan_music_folder",
        "merge_scan_tags", "is_scanned", "pick_unscanned", "passes_lib_filter",
        "LIB_CAT_ALL", "LIB_CAT_SCANNED", "LIB_CAT_EXCLUDED", "LIB_CAT_UNSCANNED",
        "LIB_CAT_MISSING", "LIB_CATEGORY_COUNT", "LIB_CATEGORY_LABELS",
        "lib_status_bucket", "passes_lib_category",
        "count_lib_categories",
        "DynTagScanThread", "ErlibImportThread", "MusicScanThread", "DupCheckThread",
    )
    widget_syms = (
        "_FILTER_TIP", "_LIB_CATEGORY_TIP", "CLEAR_ANALYSIS_TIP", "PP_GEAR_STYLE", "POSTFX_CN",
        "postfx_status_text", "cpu_percent",
        "SettingsPanel", "OutputPanel", "HotkeyDialog", "AboutDialog",
        "ScanOverlayWidget", "_ModalDialogTopFilter", "_SmoothWindowDragFilter",
        "_TaskbarCloseFilter", "_probe_spout_once", "_hud_grid_seg",
        "_BPM_RATE_DEADBAND", "_BPM_RATE_MIN", "_BPM_RATE_MAX", "_BPM_LIB_HOLD_SEC",
        "_FloatingLibraryWindow",
    )
    for name in worker_syms:
        assert hasattr(ui_main, name), f"ui_main missing {name}"
        assert getattr(ui_main, name) is getattr(ui_workers, name)
    for name in widget_syms:
        assert hasattr(ui_main, name), f"ui_main missing {name}"
        assert getattr(ui_main, name) is getattr(ui_widgets, name)


def test_mainwindow_workflow_delegates_match_controller_signatures():
    """验证 MainWindow 上所有转发存根的参数签名与控制器完全一致。"""
    for ctrl_cls in (
        music_workflows.MusicWorkflowController,
        media_workflows.MediaWorkflowController,
        multistage_controller.MultiStageController,
        settings_output_controller.SettingsOutputController,
    ):
        for name, member in inspect.getmembers(ctrl_cls, predicate=inspect.isfunction):
            if name == "__init__":
                continue
            # This new controller-private mutation bypasses the outer refresh and
            # confirmation flow. Do not expose it as a MainWindow entry point.
            if ctrl_cls is media_workflows.MediaWorkflowController and name == "_remove_entry":
                assert not hasattr(MainWindow, name)
                assert str(inspect.signature(member)) == "(self, item, *, reimport=False)"
                continue
            mw_fn = getattr(MainWindow, name, None)
            assert callable(mw_fn), f"MainWindow missing delegate {name}"
            assert inspect.signature(mw_fn) == inspect.signature(member), (
                f"Signature mismatch on {name}: "
                f"{inspect.signature(mw_fn)} vs {inspect.signature(member)}"
            )


def test_mainwindow_partial_instance_lazy_controller_delegation(qapp):
    """绕过 __init__ 的半初始化 MainWindow 实例也能懒创建控制器并正确转发调用。"""
    mw = MainWindow.__new__(MainWindow)
    from PySide6.QtWidgets import QMainWindow
    QMainWindow.__init__(mw)
    mw.library = {
        "a.mp4": SimpleNamespace(path="a.mp4", kind="video", tags=[]),
        "b.mp4": SimpleNamespace(path="b.mp4", kind="video", tags=["高能"]),
        "c.png": SimpleNamespace(path="c.png", kind="image", tags=[]),
    }
    scope = mw._scan_scope_items()
    assert [m.path for m in scope] == ["a.mp4"]
    assert mw.remove_music("") == 0
    assert MainWindow._distribute_by_ratio([1, 1], 400) == [200, 200]


def test_settings_output_controller_msgbox_monkeypatch(monkeypatch):
    """验证拆出的 SettingsOutputController 仍感知 ui_main.QMessageBox 测试替身。"""
    sentinel = object()
    monkeypatch.setattr(ui_main, "QMessageBox", sentinel)
    assert settings_output_controller._msgbox() is sentinel
    assert multistage_controller._msgbox() is sentinel
