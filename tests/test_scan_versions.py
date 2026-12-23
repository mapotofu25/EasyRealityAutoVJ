import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest

from analysis_records import apply_audio, apply_video, video_record
from data_schema import split_state
from erlib.format import LibWriter, LibReader
from erlib.transfer import import_into
import imported_lib
import scan_versions as sv


def test_release_scan_labels_and_legacy_results(tmp_path):
    assert sv.MUSIC_SCAN_VERSION == "1.6"
    assert sv.VIDEO_SCAN_VERSION == "1.6"
    state = {"music_library": ["song"], "music_meta": {"song": {"scan_version": "1.6"}},
             "clip_scanned": {"clip": True, "preview": True, "legacy": True},
             "clip_scan_version": {"clip": "1.6", "preview": "1.9"}}
    counts = sv.audit(state, state["clip_scanned"], tmp_path / "absent")
    assert not counts["music"]
    assert counts["video"] == {"newer": 1, "unknown": 1}
    assert state["clip_scan_version"]["preview"] == "1.9"


def test_preview_marker_does_not_hide_future_release(tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    settings = QSettings(str(tmp_path / "markers.ini"), QSettings.Format.IniFormat)
    for key in ("video", "video_unknown", "music"):
        settings.setValue(key, "1.9")
    sv._remember(settings, {})
    assert settings.value("music") == "1.9"
    counts = {"video": {"older": 2, "unknown": 3}}
    assert not sv._pending(counts, settings)
    monkeypatch.setattr(sv, "VIDEO_SCAN_VERSION", "1.7")
    assert sv._pending(counts, settings) == counts


def test_independent_algorithms_and_no_false_positives(tmp_path, monkeypatch):
    state = {"music_library": ["a", "b"], "music_meta": {"a": {"scan_version": "1.6.0"}},
             "clip_scanned": {"v": True}, "clip_scan_version": {"v": "1.6"}}
    def check():
        return sv.audit(state, ["v", "not-scanned"], tmp_path / "absent")
    monkeypatch.setattr("version.APP_VERSION", "9.9")
    monkeypatch.setattr(sv, "VIDEO_SCAN_VERSION", "1.6")
    assert not sv.notice(check())
    monkeypatch.setattr(sv, "MUSIC_SCAN_VERSION", "1.10")
    assert check()["music"] == {"older": 1}
    assert not check()["video"]
    monkeypatch.setattr(sv, "MUSIC_SCAN_VERSION", "1.6")
    monkeypatch.setattr(sv, "VIDEO_SCAN_VERSION", "1.7")
    assert check()["video"] == {"older": 1}
    assert not check()["music"]
    assert not (tmp_path / "absent").exists()


def test_legacy_unknown_future_and_unreadable_database(tmp_path):
    state = {"music_library": ["old", "bad", "new", "empty"],
             "music_meta": {"old": {"title": "old"}, "bad": {"scan_version": []},
                            "new": {"scan_version": "1.10"}},
             "clip_score": {"a": 0}, "clip_tags": {"b": ["high"]},
             "clip_scan_version": {"a": "1.x"}}
    db = tmp_path / "broken"
    db.write_bytes(b"not sqlite" * 30)
    counts = sv.audit(state, ["a", "b", "c"], db)
    assert counts["music"] == {"unknown": 2, "newer": 1}
    assert counts["video"] == {"unknown": 2}
    assert sv.notice(counts)
    assert "scan_version" not in state["music_meta"]["old"]


def test_old_sqlite_read_only_then_migration(tmp_path):
    path = tmp_path / "imported_meta.db"
    with closing(imported_lib.open_meta(str(tmp_path))) as db, db:
        imported_lib.add_song(db, 1, {"title": "legacy"})
        db.execute("ALTER TABLE songs DROP COLUMN scan_version")
    assert sv.audit({}, [], path)["imported"] == {"unknown": 1}
    with closing(sqlite3.connect(path)) as db:
        assert "scan_version" not in {r[1] for r in db.execute("pragma table_info(songs)")}
    with closing(imported_lib.open_meta(str(tmp_path))) as db, db:
        imported_lib.add_song(db, 2, {"scan_version": "1.6"})
        assert db.execute("select title from songs where song_id=1").fetchone() == ("legacy",)
    assert sv.audit({}, [], path)["imported"] == {"unknown": 1}


def test_erlib_upgrade_and_import(tmp_path):
    package = tmp_path / "songs.eravjlib"
    with LibWriter(str(package)) as writer:
        writer.add_song(11, {"file_name": "a.wav"}, [("hash", 2)])
    with closing(sqlite3.connect(package)) as db, db:
        db.execute("ALTER TABLE songs DROP COLUMN scan_version")
    with LibReader(str(package)) as reader:
        assert not next(iter(reader.songs())).get("scan_version")
    with LibWriter(str(package), resume=True) as writer:
        for sid, label in [(12, "1.6"), (13, "1.5")]:
            writer.add_song(sid, {"file_name": str(sid)+".wav", "scan_version": label}, [("h", 1)])
    target = tmp_path / "target"
    target.mkdir()
    import_into(str(package), str(target))
    path = imported_lib.meta_db_path(str(target))
    assert sv.audit({}, [], path)["imported"] == {"unknown": 1, "older": 1}


def test_companions_do_not_inherit_a_previous_release():
    state = {"clip_scanned": {"a": True}, "dyn_tag_ver": 9,
             "clip_scan_version": {"a": "1.6"}, "music_meta": {"s": {"scan_version": "1.6"}}}
    assert split_state(state).shared["clip_scan_version"] == {"a": "1.6"}
    record = video_record(state, "a")
    apply_video(state, "b", record)
    assert state["clip_scan_version"]["b"] == "1.6"
    record.pop("scan_version")
    apply_video(state, "b", record)
    assert "b" not in state["clip_scan_version"]
    apply_audio(state, "s", {"title": "old"}, {})
    assert "scan_version" not in state["music_meta"]["s"]


@pytest.mark.gui
def test_nonmodal_notice_for_known_upgrade(qtbot, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QWidget, QMessageBox
    monkeypatch.setattr("imported_lib.meta_db_path", lambda _: tmp_path / "missing")
    monkeypatch.setattr("app_paths.data_root", lambda: tmp_path)
    win = QWidget()
    qtbot.addWidget(win)
    win.cfg = SimpleNamespace(data={"clip_tags": {"a": ["legacy"]}, "clip_scan_version": {"a": "1.0"}})
    win.library = {"a": SimpleNamespace(kind="video")}
    win.show()
    sv.schedule(win)
    qtbot.waitUntil(lambda: win.findChild(QMessageBox, "scanVersionNotice") is not None)
    box = win.findChild(QMessageBox, "scanVersionNotice")
    assert box.isVisible() and not box.isModal()
    assert sv.VIDEO_SCAN_VERSION in box.text()
    box.accept()


@pytest.mark.parametrize("lang", ["zh", "en"])
def test_notice_respects_first_unknown_and_independent_upgrades(tmp_path, monkeypatch, lang):
    from PySide6.QtCore import QSettings
    import i18n
    monkeypatch.setattr(i18n, "_current", lang)
    monkeypatch.setattr(sv, "VIDEO_SCAN_VERSION", "1.9")
    monkeypatch.setattr(sv, "MUSIC_SCAN_VERSION", "1.6")
    def read(counts):
        settings = QSettings(str(tmp_path / "marker.ini"), QSettings.Format.IniFormat)
        pending = sv._pending(counts, settings)
        text = sv.notice(pending)
        sv._remember(settings, pending)
        return text
    assert not read({"music": {}, "video": {"newer": 2}})
    unknown = {"video": {"unknown": 8}}
    shown = read(unknown)
    assert ("no scan version" if lang == "en" else "\u672a\u8bb0\u5f55") in shown
    assert not read(unknown)
    assert not read({"video": {"older": 1}})
    monkeypatch.setattr("version.APP_VERSION", "99.1")
    assert not read(unknown)
    mixed = {"music": {"older": 1}, "video": {"older": 1, "unknown": 8}}
    monkeypatch.setattr(sv, "VIDEO_SCAN_VERSION", "1.10")
    msg = read(mixed)
    assert "1.10" in msg and "1.6" not in msg and "8" in msg
    assert not read(mixed)
    monkeypatch.setattr(sv, "MUSIC_SCAN_VERSION", "1.7")
    assert "1.7" in read(mixed)
    assert not read(mixed)
    monkeypatch.setattr(sv, "VIDEO_SCAN_VERSION", "1.8")
    assert not read(mixed)
    assert not sv.notice({"video": {"newer": 1}})


@pytest.mark.gui
def test_unknown_notice_once_across_windows(qtbot, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QWidget, QMessageBox
    monkeypatch.setattr("app_paths.data_root", lambda: tmp_path)
    monkeypatch.setattr("imported_lib.meta_db_path", lambda _: tmp_path / "missing")
    windows = []
    delivered = []
    original = sv._remember

    def remember(settings, pending):
        original(settings, pending)
        delivered.append(pending)

    monkeypatch.setattr(sv, "_remember", remember)
    for index in range(2):
        win = QWidget()
        windows.append(win)
        qtbot.addWidget(win)
        win.cfg = SimpleNamespace(data={"clip_scanned": {"a": True}})
        win.library = {"a": SimpleNamespace(kind="video")}
        win.show()
        sv.schedule(win)
        qtbot.waitUntil(lambda: len(delivered) == index + 1)
        box = win.findChild(QMessageBox, "scanVersionNotice")
        if index == 0:
            assert box and box.isVisible() and not box.isModal()
            box.accept()
        else:
            assert box is None
