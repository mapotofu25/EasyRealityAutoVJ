from copy import deepcopy
from pathlib import Path
import threading

import pytest
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QDialog, QLabel, QPushButton, QWidget

from i18n import set_lang
import media_storage_ui as ui
from state_store import StateStore


pytestmark = pytest.mark.gui


@pytest.fixture
def program(tmp_path, monkeypatch):
    directory = tmp_path / "release"
    directory.mkdir()
    monkeypatch.setattr(ui, "exe_dir", lambda: str(directory))
    yield directory
    set_lang("zh")


def save_button(dialog):
    return dialog.findChild(QPushButton, "saveMediaStorage")


@pytest.mark.parametrize("lang", ["zh", "en"])
def test_first_run_choose_save_reload_and_second_version_does_not_prompt(qtbot, tmp_path, program, monkeypatch, lang):
    set_lang(lang)
    target = tmp_path / "user-media"
    store = StateStore(tmp_path / "state")
    old = tmp_path / "release-v1" / "素材库" / "old.mov"
    old.parent.mkdir(parents=True)
    old.write_bytes(b"existing media")
    state = {"lang": lang, "output": {"library_dir": "", "extension": 9},
        "library": [str(old)], "layers": [{"clips": [str(old)]}],
        "clip_tags": {str(old): ["old tags"]}}
    store.save(state)
    expected = deepcopy(state)
    def interact():
        from PySide6.QtWidgets import QApplication
        window = next(w for w in QApplication.topLevelWidgets() if w.objectName() == "mediaStorageSetup")
        assert window.findChild(QLabel, "legacyMediaStorageWarning") is not None
        assert save_button(window).text() == ("Save and Continue" if lang == "en" else "保存并继续")
        window.path.setText(str(target))
        qtbot.mouseClick(save_button(window), Qt.LeftButton)
    QTimer.singleShot(0, interact)
    assert ui.prepare_startup_library(store, state)
    expected["output"]["library_dir"] = str(target)
    assert state == expected and StateStore(tmp_path / "state").load() == expected
    assert old.read_bytes() == b"existing media"
    # Simulate updating the executable folder while preserving the same data root.
    monkeypatch.setattr(ui, "exe_dir", lambda: str(tmp_path / "release-v2"))
    monkeypatch.setattr(ui.MediaStorageDialog, "exec", lambda self: pytest.fail("second startup asked again"))
    assert ui.prepare_startup_library(StateStore(tmp_path / "state"), expected)


def test_cancel_first_run_does_not_commit_or_create_default_folder(qtbot, tmp_path, program, monkeypatch):
    state = {"output": {"library_dir": ""}, "library": []}
    store = StateStore(tmp_path / "state")
    store.save(state)
    before = deepcopy(state)
    target = tmp_path / "not-created"
    monkeypatch.setattr(ui, "default_library_dir", lambda: str(target))
    monkeypatch.setattr(ui.MediaStorageDialog, "exec", lambda self: self.reject() or QDialog.Rejected)
    assert not ui.prepare_startup_library(store, state)
    assert store.load() == state == before
    assert not target.exists() and not (program / "素材库").exists()


@pytest.mark.parametrize("failure", ["inside", "readonly", "save"])
def test_invalid_or_failed_save_stays_open_with_path_reason_and_original_config(qtbot, tmp_path, program, monkeypatch, failure):
    state = {"output": {"library_dir": ""}}
    store = StateStore(tmp_path / "state")
    store.save(state)
    target = program / "unsafe" if failure == "inside" else tmp_path / "outside"
    def commit(path):
        if failure == "save":
            raise OSError("state disk full")
        pytest.fail("invalid target reached commit")
    if failure == "readonly":
        def deny(*args):
            raise PermissionError("fixture is read only")
        monkeypatch.setattr(ui, "prepare_library_directory", deny)
    dialog = ui.MediaStorageDialog(state, commit)
    qtbot.addWidget(dialog)
    dialog.path.setText(str(target))
    dialog.show()
    qtbot.mouseClick(save_button(dialog), Qt.LeftButton)
    assert dialog.isVisible() and dialog.result() != QDialog.Accepted
    assert dialog.error.text()
    if failure == "inside":
        assert "程序目录之外" in dialog.error.text()
    else:
        assert str(target) in dialog.error.text()
        assert ("read only" if failure == "readonly" else "disk full") in dialog.error.text()
    assert store.load() == state == {"output": {"library_dir": ""}}


def test_directory_validation_and_commit_use_background_thread(qtbot, tmp_path, program, monkeypatch):
    caller = threading.get_ident()
    threads = []
    original = ui.prepare_library_directory
    def validate(*args):
        threads.append(threading.get_ident())
        return original(*args)
    monkeypatch.setattr(ui, "prepare_library_directory", validate)
    dialog = ui.MediaStorageDialog({}, lambda path: threads.append(threading.get_ident()))
    qtbot.addWidget(dialog)
    dialog.path.setText(str(tmp_path / "selected"))
    dialog.show()
    qtbot.mouseClick(save_button(dialog), Qt.LeftButton)
    assert dialog.result() == QDialog.Accepted
    assert len(threads) == 2 and caller not in threads


@pytest.mark.parametrize("strategy", ["copy", "move", "link"])
def test_import_location_survives_deleting_old_program_folder(qtbot, tmp_path, program, strategy):
    import shutil
    from PIL import Image
    from media_import import ImportWorker
    selected = tmp_path / "independent-library"
    source = tmp_path / "source.png"
    Image.new("RGB", (8, 8), "green").save(source)
    def copy_into(path, directory, move):
        destination = Path(directory) / Path(path).name
        shutil.copy2(path, destination)
        if move:
            Path(path).unlink()
        return str(destination)
    # Even a low-level link call with lib_dir must never create that directory.
    worker = ImportWorker([str(source)], strategy, str(selected), copy_fn=copy_into)
    items, failures = [], []
    worker.batch.connect(items.extend)
    worker.failed.connect(failures.append)
    with qtbot.waitSignal(worker.done, timeout=5000):
        worker.start()
    assert worker.wait(1000)
    assert not failures and len(items) == 1
    expected = source if strategy == "link" else selected / source.name
    assert items[0].path == str(expected)
    # Only remove the empty isolated release directory created by this fixture.
    program.rmdir()
    assert expected.is_file()
    assert source.exists() == (strategy != "move")
    assert selected.exists() == (strategy != "link")


def test_proxy_destination_and_legacy_proxy_warning_use_storage_policy(qtbot, tmp_path, program):
    from proxy_convert import _proxy_dst
    selected = tmp_path / "independent-library"
    destination = Path(_proxy_dst(str(tmp_path / "original.mov"), str(selected)))
    assert destination.is_relative_to(selected) and not destination.is_relative_to(program)
    state = {"library": [], "proxy_paths": {"external.mov": str(program / "old-proxy.mov")}}
    dialog = ui.MediaStorageDialog(state, lambda path: None)
    qtbot.addWidget(dialog)
    assert "1" in dialog.findChild(QLabel, "legacyMediaStorageWarning").text()


@pytest.mark.parametrize("lang", ["zh", "en"])
def test_storage_dialog_layout_and_translations(qtbot, tmp_path, program, lang):
    import os
    set_lang(lang)
    dialog = ui.MediaStorageDialog({"library": [str(program / "old.mov")]}, lambda path: None)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    assert dialog.windowTitle() == ("Choose Media Storage Folder" if lang == "en" else "选择素材存储目录")
    for widget in dialog.findChildren(QPushButton) + [dialog.path]:
        assert widget.isVisible() and dialog.rect().contains(widget.geometry())
    # Save actual Qt rendering for review; all images remain in this test workspace.
    folder = Path(os.environ["AUTO_VJ_TEST_WORKSPACE"]) / "screenshots"
    folder.mkdir(exist_ok=True)
    assert dialog.grab().save(str(folder / f"media-storage-{lang}.png"))


def test_copy_import_without_destination_reports_failure_without_touching_source(qtbot, tmp_path):
    from media_import import ImportWorker
    source = tmp_path / "source.mov"
    source.write_bytes(b"keep")
    worker = ImportWorker([str(source)], "copy")
    with qtbot.waitSignal(worker.failed, timeout=3000) as result:
        worker.start()
    assert worker.wait(1000)
    assert "storage directory" in result.args[0]
    assert source.read_bytes() == b"keep"


def test_cancel_during_directory_validation_cannot_commit(qtbot, tmp_path, program, monkeypatch):
    committed = []
    dialog = ui.MediaStorageDialog({}, committed.append)
    qtbot.addWidget(dialog)
    dialog.path.setText(str(tmp_path / "external"))
    monkeypatch.setattr(ui, "run_task", lambda parent, title, operation: operation(None, lambda: True))
    dialog.show()
    qtbot.mouseClick(save_button(dialog), Qt.LeftButton)
    assert not committed and dialog.isVisible()
    assert "取消" in dialog.error.text()


def test_settings_save_failure_rolls_back_original_directory(qtbot, tmp_path, program, monkeypatch):
    original = str(tmp_path / "original-library")
    class Config:
        data = {"output": {"library_dir": original}}
        def __getitem__(self, key):
            return self.data[key]
        def save(self, force=False):
            raise OSError("settings locked")
    window = QWidget()
    qtbot.addWidget(window)
    window.cfg = Config()
    def interact(dialog):
        dialog.path.setText(str(tmp_path / "new-library"))
        dialog.save()
        assert "settings locked" in dialog.error.text()
        dialog.reject()
        return QDialog.Rejected
    monkeypatch.setattr(ui.MediaStorageDialog, "exec", interact)
    assert not ui.ensure_window_library(window, force=True)
    assert window.cfg["output"]["library_dir"] == original


@pytest.mark.parametrize("accept", [False, True])
def test_real_source_startup_requires_location_before_mainwindow(tmp_path, program, accept):
    import os
    import subprocess
    import sys
    root = Path(__file__).resolve().parents[2]
    selected = tmp_path / "selected"
    script = tmp_path / "startup_probe.py"
    script.write_text(f'''
import sys
sys.path.insert(0, {str(root / "src")!r})
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QDialog, QPushButton
import media_storage_ui as storage
storage.exe_dir = lambda: {str(program)!r}
seen = []
original = storage.MediaStorageDialog.exec
def choose(self):
    seen.append("setup")
    if not {accept!r}:
        self.reject()
        return QDialog.Rejected
    self.path.setText({str(selected)!r})
    QTimer.singleShot(0, lambda: self.findChild(QPushButton, "saveMediaStorage").click())
    return original(self)
storage.MediaStorageDialog.exec = choose
if {accept!r}:
    import ui_main
    original_window = ui_main.MainWindow
    def window():
        assert seen == ["setup"]
        result = original_window()
        assert result.cfg["output"]["library_dir"] == {str(selected)!r}
        seen.append("window")
        QTimer.singleShot(600, result.close)
        return result
    ui_main.MainWindow = window
else:
    from types import SimpleNamespace
    def forbidden():
        raise AssertionError("MainWindow started before a directory was selected")
    sys.modules["ui_main"] = SimpleNamespace(MainWindow=forbidden)
import main
try:
    main.main()
except SystemExit as exc:
    assert exc.code in (None, 0), exc.code
assert seen == (["setup", "window"] if {accept!r} else ["setup"]), seen
print("STORAGE_STARTUP_OK", flush=True)
''', encoding="utf-8")
    environment = os.environ.copy()
    for key, name in (("AUTO_VJ_DATA_DIR", "data"), ("LOCALAPPDATA", "local"),
                      ("TEMP", "temp"), ("TMP", "temp")):
        folder = tmp_path / name
        folder.mkdir(exist_ok=True)
        environment[key] = str(folder)
    log = tmp_path / "startup.log"
    try:
        result = subprocess.run([sys.executable, "-u", "-X", "utf8", str(script)], cwd=root,
            env=environment, capture_output=True, text=True, encoding="utf-8", timeout=60,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    except subprocess.TimeoutExpired as exc:
        def text(value):
            return value.decode("utf-8", errors="replace") if isinstance(value, bytes) else value or ""
        log.write_text(text(exc.stdout) + "\n" + text(exc.stderr), encoding="utf-8")
        pytest.fail(f"Source startup timed out; {log}\n{log.read_text(encoding='utf-8')}")
    log.write_text(result.stdout + "\n" + result.stderr, encoding="utf-8")
    assert result.returncode == 0 and "STORAGE_STARTUP_OK" in result.stdout, log.read_text(encoding="utf-8")
    assert selected.exists() is accept
