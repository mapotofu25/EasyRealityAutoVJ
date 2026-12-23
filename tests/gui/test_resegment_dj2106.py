"""DJ2106 BPM action and independent performance-marker decisions."""
from copy import deepcopy
import sys
from types import ModuleType
from unittest.mock import Mock

import pytest

from music_detail import MusicDetailDialog, _ResegmentWorker


@pytest.fixture
def analyzer(monkeypatch):
    module = ModuleType("erlib.dj2106.scan16")
    module.analyze = Mock()
    monkeypatch.setitem(sys.modules, module.__name__, module)
    return module.analyze


class _Config(dict):
    def save(self):
        self.saves += 1


def _dialog(qtbot, tmp_path, monkeypatch):
    path = tmp_path / "demo.wav"
    path.write_bytes(b"isolated audio")
    rec = {
        "grid": {"bpm": 123.0, "anchor": .4, "beat_len": 60 / 123,
                 "build_origin": "auto", "private": {"keep": True}},
        "grid_manual": {"anchors": [.7]},
        "duration": 60.0, "build_up": {"start": 12.0, "beats": 32},
        "sections": [{"t0": 0, "t1": 60, "type": "intro", "energy": .25}],
    }
    cfg = _Config(music_meta={str(path): rec})
    cfg.saves = 0
    monkeypatch.setattr("music_detail._lazy_waveform", lambda path: None)
    dialog = MusicDetailDialog(cfg, str(path))
    qtbot.addWidget(dialog)
    return dialog, path, rec


@pytest.mark.parametrize("raw", [[], [{"t0": 0, "t1": 60, "type": "drop", "energy": .81}]])
def test_bpm_action_uses_current_grid_and_keeps_marks(qtbot, tmp_path, monkeypatch, analyzer, raw):
    dialog, path, rec = _dialog(qtbot, tmp_path, monkeypatch)
    marks = [{"start": 2, "beats": 32}, {"start": 24, "beats": 32}]
    dialog._on_build_up_changed(marks)
    dialog.spin_bpm.setValue(137)
    got = [{"t0": 0, "t1": 60, "type": "drop", "tier": "high", "energy": .95}]
    samples = object()
    seen = {}

    def analyze(p, sig, sr, duration, grid):
        seen.update(path=p, samples=sig, rate=sr, duration=duration, grid=deepcopy(grid))
        grid["private"]["keep"] = False
        return dict(grid=grid, sections=got, sections_raw=raw, marks=[{"start": 44, "beats": 32}])

    analyzer.side_effect = analyze
    monkeypatch.setattr(dialog, "_reseg_decode_fn", lambda: lambda p: (samples, 44100, 60.0))
    assert dialog._resegment_by_bpm()
    qtbot.waitUntil(lambda: dialog._resec_worker is None, timeout=10000)
    assert analyzer.call_count == 1
    assert (seen["path"], seen["samples"], seen["rate"], seen["duration"]) == (str(path), samples, 44100, 60)
    assert seen["grid"]["beat_len"] == 60 / 137
    assert seen["grid"]["anchor"] == .7 and seen["grid"]["bpm"] == 137
    assert seen["grid"]["private"]["keep"]
    assert rec["grid"]["private"]["keep"]
    assert rec["sections"] == got and rec["sections_raw"] == (raw or got)
    assert rec["sections_auto"] is True
    assert rec["grid_manual"]["anchors"] == [.7]
    assert rec["grid_manual"]["bpm_manual"] == 137
    assert rec["grid"]["build_origin"] == "manual"
    assert rec["build_ups"] == marks and "build_up" not in rec


def test_marker_edit_and_clear_are_both_explicit(qtbot, tmp_path, monkeypatch):
    dialog, _, rec = _dialog(qtbot, tmp_path, monkeypatch)
    previous = rec["grid"]
    dialog._on_build_up_changed([{"start": 0, "beats": 32}])
    assert previous["build_origin"] == "auto"
    assert rec["build_up"] == rec["build_ups"][0]
    assert rec["grid"]["build_origin"] == "manual"
    rec["grid"]["build_origin"] = "auto"
    dialog._on_build_up_changed([])
    assert not {"build_up", "build_ups"}.intersection(rec)
    assert rec["grid"]["build_origin"] == "manual"
    assert rec["grid"]["bpm"] == 123 and rec["grid"]["private"]["keep"]


@pytest.mark.parametrize("problem", ["digest", "size", "changed", "empty", "failed"])
def test_invalid_result_is_not_published(tmp_path, analyzer, problem):
    path = tmp_path / "source.wav"
    path.write_bytes(b"original")

    def analyze(*args):
        if problem == "changed":
            path.write_bytes(b"different content")
        if problem == "failed":
            raise ValueError("model unavailable")
        return {"sections": [] if problem == "empty" else [{"type": "intro"}], "sections_raw": []}

    analyzer.side_effect = analyze
    worker = _ResegmentWorker(path, 132, 0, decode_fn=lambda _: (object(), 44100, 10),
                              file_md5="0" * 32 if problem == "digest" else None,
                              file_size=9 if problem == "size" else None)
    done, errors = [], []
    worker.done.connect(done.append)
    worker.failed.connect(errors.append)
    worker.run()
    assert not done and len(errors) == 1
    assert analyzer.call_count == (0 if problem in ("digest", "size") else 1)
