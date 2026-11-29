"""Exercise dialog clicks through the real storage and background-I/O paths."""
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QMessageBox, QPushButton, QTabWidget

pytestmark = pytest.mark.gui


def click(qtbot, dialog, name):
    button = dialog.findChild(QPushButton, name)
    assert button is not None, name
    assert button.isVisible() and button.isEnabled(), name
    qtbot.mouseClick(button, Qt.LeftButton)


def add_video(dialog, tmp_path):
    from media_manager import MediaItem

    media = tmp_path / "素材" / "clip.mov"
    media.parent.mkdir()
    # These tests verify metadata transport, never media decoding.
    media.write_bytes(b"isolated video content")
    path = str(media)
    dialog.cfg.data["library"] = [path]
    item = MediaItem(path)
    dialog.window.library[path] = item
    return media, item


def test_reuse_updates_live_items_and_survives_reload(data_dialog, qtbot, tmp_path,
                                                     monkeypatch, config_factory):
    from analysis_library import AnalysisLibrary
    from app_paths import runtime_root
    from i18n import T
    from state_store import StateStore

    dialog = data_dialog
    media, item = add_video(dialog, tmp_path)
    path = str(media)
    roles = {"fg": False, "bg": True}
    item.roles, item.excluded, item.manual_tags = roles.copy(), True, ["manual"]
    dialog.cfg.data["clip_roles"] = {path: roles.copy()}
    dialog.cfg.data["clip_excluded"] = {path: True}
    analysis = {"clip_tags": ["dynamic"], "clip_score": .72,
                "clip_scanned": True, "dyn_tag_ver": 9}
    assert AnalysisLibrary(runtime_root()).publish(media, analysis, kind="video",
        algorithm_version="dynamic-9") == "synced"

    def unexpected_decode(*args, **kwargs):
        raise AssertionError("Reusing companion analysis must not decode media")

    monkeypatch.setattr("av.open", unexpected_decode)
    dialog.findChild(QTabWidget, "data_tabs").setCurrentIndex(1)
    assert dialog.findChild(QPushButton, "reuse_analysis").text() == T("载入当前工程伴随分析")
    click(qtbot, dialog, "reuse_analysis")
    assert item.scanned and item.tags == ["dynamic"] and item.score == .72
    assert item.roles == roles and item.excluded and item.manual_tags == ["manual"]
    assert dialog.window.grid_refreshes == dialog.window.tag_refreshes == 1
    assert dialog.table.rowCount() == 1
    assert str(media) == dialog.table.item(0, 0).text()
    assert dialog.table.item(0, 1).text() == T("已同步")
    assert "1" in dialog.result.text()
    assert StateStore(runtime_root()).load()["clip_scanned"][path]
    dialog.cfg.quiesce()
    dialog.cfg.companions.stop()
    reopened = config_factory()
    assert reopened.data["clip_tags"][path] == ["dynamic"]
    assert reopened.data["clip_roles"][path] == roles
    assert reopened.data["clip_excluded"][path]


def test_save_as_and_save_reload_independent_project(data_dialog, qtbot, tmp_path,
                                                    monkeypatch, config_factory):
    from i18n import T
    from project_store import read_project

    dialog = data_dialog
    original_id = dialog.cfg.projects.document["id"]
    default_path = dialog.cfg.projects.default_path
    target = tmp_path / "portable.eravjproject"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(target), ""))
    dialog.cfg.data["layers"] = [{"name": "first", "clips": [], "opacity": .6}]
    click(qtbot, dialog, "save_as")
    document = read_project(target)
    assert document["id"] != original_id
    assert document["source_id"] == original_id
    assert read_project(default_path)["id"] == original_id
    dialog.cfg.data["layers"][0]["name"] = "saved stage"
    click(qtbot, dialog, "save_project")
    assert dialog.result.text() == T("工程已保存。")
    assert read_project(target)["project"]["layers"][0]["name"] == "saved stage"
    dialog.cfg.quiesce()
    dialog.cfg.companions.stop()
    reopened = config_factory()
    assert reopened.projects.document["id"] == document["id"]
    assert reopened.projects.path == target
    assert reopened.data["layers"][0]["name"] == "saved stage"


@pytest.mark.parametrize("mode", ["reference", "collect"])
def test_export_and_import_through_dialog(data_dialog, qtbot, tmp_path, monkeypatch,
                                         answer_boxes, mode):
    from project_transfer import inspect_package

    dialog = data_dialog
    media, _ = add_video(dialog, tmp_path)
    package = tmp_path / f"{mode}.eravjpack"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(package), ""))
    click(qtbot, dialog, f"export_{mode}")
    manifest = inspect_package(package, verify=True)
    assert manifest["complete"] and manifest["mode"] == mode
    assert len(manifest["resources"]) == 1
    assert str(package) in dialog.result.text()

    destination = tmp_path / "received"
    destination.mkdir()
    folders = iter([str(destination), str(media.parent)])
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(package), ""))
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **k: next(folders))
    answer_boxes(QMessageBox.Yes)
    click(qtbot, dialog, "import_package")
    request = dialog.window._data_request
    assert request["kind"] == "import"
    prepared = request["prepared"]
    assert not prepared["missing"]
    imported_media = Path(prepared["state"]["library"][0])
    assert imported_media.read_bytes() == media.read_bytes()
    if mode == "collect":
        assert imported_media.is_relative_to(destination)
    else:
        assert imported_media == media
    assert Path(prepared["generation"]).is_dir()


@pytest.mark.parametrize("approve", [False, True])
def test_missing_dependencies_require_confirmation(data_dialog, qtbot, tmp_path,
                                                   monkeypatch, answer_boxes, approve):
    from project_transfer import inspect_package

    missing = tmp_path / "missing.mov"
    data_dialog.cfg.data["library"] = [str(missing)]
    target = tmp_path / "incomplete.eravjpack"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(target), ""))
    answer_boxes(QMessageBox.Yes if approve else QMessageBox.No)
    click(qtbot, data_dialog, "export_collect")
    assert target.exists() == approve
    if approve:
        manifest = inspect_package(target, verify=True)
        assert not manifest["complete"]
        assert any(item["path"] == str(missing) for item in manifest["missing"])


def test_bad_companion_reports_object_and_error(data_dialog, qtbot, tmp_path):
    from asset_metadata import companion_path

    media, item = add_video(data_dialog, tmp_path)
    companion_path(media).write_bytes(b"not a valid metadata archive")
    data_dialog.findChild(QTabWidget, "data_tabs").setCurrentIndex(1)
    click(qtbot, data_dialog, "reuse_analysis")
    assert not item.scanned
    assert str(media) in data_dialog.result.text()
    assert "zip" in data_dialog.result.text().lower()


def test_switch_commits_before_restart_and_reloads_project(data_dialog, qtbot, tmp_path,
                                                          monkeypatch, answer_boxes,
                                                          config_factory):
    from app_paths import data_root
    from project_lifecycle import finish_request
    from project_store import write_project
    from PySide6.QtCore import QLockFile
    from PySide6.QtWidgets import QApplication

    target = tmp_path / "another.eravjproject"
    document = write_project(target, {"layers": [{"name": "another stage", "clips": []}]}, name="Another")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(target), ""))
    answer_boxes(QMessageBox.Yes)
    click(qtbot, data_dialog, "open_project")
    request = data_dialog.window._data_request
    assert request == {"kind": "open", "path": str(target)}
    cfg = data_dialog.cfg
    cfg.quiesce()
    cfg.companions.stop()
    lock = QLockFile(str(data_root() / "application.lock"))
    assert lock.tryLock(0)
    restarted = []
    monkeypatch.setattr("project_lifecycle.subprocess.Popen", lambda *a, **k: restarted.append((a, k)))
    monkeypatch.setenv("AUTOVJ_AUTO_START", "1")
    monkeypatch.setenv("AUTOVJ_APPLY_OUTPUT", "1")
    finish_request(QApplication.instance(), data_dialog.window, request, lock)
    assert not lock.isLocked()
    assert len(restarted) == 1
    environment = restarted[0][1]["env"]
    assert "AUTOVJ_AUTO_START" not in environment and "AUTOVJ_APPLY_OUTPUT" not in environment
    reopened = config_factory()
    assert reopened.projects.document["id"] == document["id"]
    assert reopened.data["layers"][0]["name"] == "another stage"
