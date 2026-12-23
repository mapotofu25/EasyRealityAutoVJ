"""Run real AVJ music scan coordination with synthetic decoder and storage."""
from types import SimpleNamespace as NS
from unittest.mock import Mock

import numpy as np
import pytest
from PySide6.QtCore import QObject

import beatgrid
from music_workflows import MusicWorkflowController
from ui_workers import MusicScanThread


class Config(dict):
    def save(self):
        pass


@pytest.fixture
def scan(monkeypatch, tmp_path):
    def read(path, **opts):
        if "failed" in path:
            raise OSError("unreadable")
        return np.zeros((64, 2), np.float32), 44100

    monkeypatch.setattr("config.app_base_dir", lambda: str(tmp_path))
    monkeypatch.setattr("ui_workers.data_root", lambda: tmp_path)
    monkeypatch.setattr("beatgrid.load_vdj", lambda: {})
    monkeypatch.setattr("soundfile.read", read)
    monkeypatch.setattr("soundfile.info", lambda path: NS(duration=5.))
    monkeypatch.setattr("fp.FingerprintDB", lambda path: Mock(pending=lambda: 0))
    monkeypatch.setattr("fp.fingerprint_audio", lambda *args: [])
    monkeypatch.setattr("fp.signature_from_hashes", lambda *args: "sig")
    monkeypatch.setattr("fp.file_md5", lambda path: "md5")
    monkeypatch.setattr("cue_fp_pack.reconcile_dupes", lambda *args: {})
    monkeypatch.setattr("music_cover.extract", lambda path: "cover")
    monkeypatch.setattr("waveform.waveform_load", lambda path: True)
    monkeypatch.setattr("scan_core.decode_audio", lambda path: (read(path)[0][:, 0], 44100, 5.))
    monkeypatch.setattr("scan_core.analyze_signal", lambda *args, **kwargs: {
        "grid": {"grid_ver": beatgrid.GRID_VER, "beat_len": .5, "section_model": "DJ2106"},
        "sections": [{"type": "build"}]})
    monkeypatch.setattr(MusicScanThread, "_lower_this_thread", staticmethod(lambda: None))

    def execute(meta, paths=None, force=False):
        win = QObject()
        win.cfg = Config(music_library=list(meta), music_meta=meta)
        worker = MusicScanThread(win, paths, force)
        worker.run()
        return worker.scan_summary
    return execute


def test_full_and_single_scan_only_count_written_songs(scan):
    meta = {
        "two.wav": {"build_ups": [{"start": 5}, {"start": 10}]},
        "old.wav": {"build_up": {"start": 0, "beats": 32}},
        "ordinary.wav": {},
        "failed.wav": {"build_up": {"start": 7}},
    }
    assert scan(meta, force=True) == (3, 2)
    assert scan(meta, ["two.wav"], True) == (1, 1)
    assert scan(meta, ["failed.wav"], True) == (0, 0)


def test_existing_grid_version_without_model_is_refreshed_once(scan, tmp_path):
    song = tmp_path / "legacy.wav"
    song.touch()
    row = dict(fp_id="sig", file_md5="md5", sections=[{"type": "drop"}],
               grid={"grid_ver": beatgrid.GRID_VER, "beat_len": .5})
    meta = {str(song): row}
    assert scan(meta) == (1, 0)
    assert meta[str(song)]["grid"]["section_model"] == "DJ2106"
    assert scan(meta) == (0, 0)


def test_imported_mark_on_skipped_local_song_counts_once(scan, monkeypatch):
    monkeypatch.setattr("imported_lib.lookup_build_ups",
                        lambda base: ({}, {"demo.wav": [{"start": 5}, {"start": 30}]}))
    assert scan({"Demo.wav": {}, "other.wav": {}}, force=True) == (2, 1)


def test_repairs_count_once_cached_song_and_cover_only_excluded(scan, tmp_path):
    song = tmp_path / "both.wav"
    song.touch()
    cached = tmp_path / "cached.wav"
    cached.touch()
    meta = {
        str(song): {"build_up": [{"start": 2}, {"start": 12}]},
        str(cached): {"build_up": {"start": 5}, "fp_id": "ok", "file_md5": "ok", "sections": [{"type": "build"}],
                      "grid": {"grid_ver": beatgrid.GRID_VER, "beat_len": .5, "section_model": "DJ2106"}},
    }
    assert scan(meta) == (1, 1)
    assert meta[str(cached)]["cover"] == "cover"
    assert meta[str(song)]["fp_id"] and meta[str(song)]["grid"]
    assert scan(meta) == (0, 0)


@pytest.mark.parametrize("summary, closing", [((8, 4), False), ((0, 0), False),
                                               (None, False), ((3, 2), True)])
def test_summary_after_refresh_unless_closing_or_aborted(monkeypatch, summary, closing):
    events = []
    panel = NS(progress=Mock(), invalidate_wave_cache=lambda: events.append("invalidate"),
               refresh=lambda: events.append("refresh"))
    win = NS(_music_scan=NS(scan_summary=summary), music_panel=panel, music_dialog=panel,
             _init_recognizer=lambda: events.append("recognizer"), music_bar=Mock(),
             _scan_pending=True, _closing=closing)
    monkeypatch.setattr("music_workflows.QMessageBox.information",
                        lambda parent, title, message: events.append(message))
    MusicWorkflowController(win)._on_music_scan_done()
    assert not win._scan_pending
    if closing:
        assert events == []
        return
    assert events[:3] == ["invalidate", "refresh", "recognizer"]
    if summary is None:
        assert len(events) == 3
    else:
        assert len(events) == 4 and "Build Up" in events[-1]
        assert all(str(n) in events[-1] for n in summary)
