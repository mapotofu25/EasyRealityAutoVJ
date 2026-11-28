# -*- coding: utf-8 -*-
"""Tests for shared song detail dialog base and its ERAVJ/ERLIB adapters."""
import ast
from pathlib import Path

from PySide6.QtWidgets import QMessageBox

import music_detail
from erlib.detail import ErlibDetailDialog
from erlib.format import LibReader, LibWriter


def _sample_song(sid=101, name="track_a.flac"):
    return {
        "song_id": sid,
        "file_name": name,
        "rel_path": name,
        "title": "Track A",
        "artist": "Tester",
        "duration": 120.0,
        "fp_count": 32,
        "grid": {
            "bpm": 128.0,
            "beat_len": 60.0 / 128.0,
            "anchor": 0.5,
            "src": "bt",
            "dur": 120.0,
            "segments": [
                {"t0": 0.0, "bpm": 128.0, "anchor": 0.5, "beat_len": 60.0 / 128.0},
            ],
        },
        "sections": [
            {"t0": 0.0, "t1": 60.0, "energy": 0.3, "tier": "low", "name": "Intro"},
            {"t0": 60.0, "t1": 120.0, "energy": 0.85, "tier": "high", "name": "Drop"},
        ],
        "sections_raw": [
            {"t0": 0.0, "t1": 60.0, "energy": 0.3, "tier": "low", "name": "Intro"},
            {"t0": 60.0, "t1": 120.0, "energy": 0.85, "tier": "high", "name": "Drop"},
        ],
    }


def test_music_detail_edit_save_and_revert(qtbot, tmp_path, config_factory, answer_boxes):
    cfg = config_factory()
    song_path = str(tmp_path / "demo_song.flac")
    sample = _sample_song()
    cfg["music_meta"] = {
        song_path: {
            "song_id": sample["song_id"],
            "title": sample["title"],
            "artist": sample["artist"],
            "duration": sample["duration"],
            "grid": sample["grid"],
            "sections": sample["sections"],
            "sections_raw": sample["sections_raw"],
        }
    }
    cfg.save()

    info = music_detail.info_text(cfg, song_path)
    dlg = music_detail.MusicDetailDialog(cfg, song_path, info_text=info)
    qtbot.addWidget(dlg)

    assert hasattr(dlg, "btn_build")
    assert dlg._dirty is False
    assert dlg._effective_manual() is None

    dlg.spin_bpm.setValue(140.0)
    assert dlg._dirty is True
    manual = dlg._effective_manual()
    assert manual is not None and manual["bpm_manual"] == 140.0

    answer_boxes(QMessageBox.Ok)
    dlg._save()
    assert dlg._dirty is False
    assert cfg["music_meta"][song_path]["grid_manual"]["bpm_manual"] == 140.0

    dlg._revert()
    assert "grid_manual" not in cfg["music_meta"][song_path]
    assert round(dlg.spin_bpm.value(), 1) == 128.0
    dlg.close()


def test_erlib_detail_inherits_fixes_and_persists(qtbot, tmp_path, answer_boxes):
    work = tmp_path / "work.eravjlib"
    song = _sample_song(sid=202, name="absent_on_disk.flac")
    writer = LibWriter(str(work), root=str(tmp_path), resume=False, app_ver="test")
    try:
        writer.add_song(202, song, [])
    finally:
        writer.close()

    dlg = ErlibDetailDialog(str(work), 202, root=str(tmp_path))
    qtbot.addWidget(dlg)

    assert not hasattr(dlg, "btn_build")
    assert dlg.path == ""
    dlg._on_play()
    assert "找不到" in dlg.lbl_pos.text()

    menu, acts, _idx, _segs, _bpm = dlg._build_seg_menu(65.0)
    assert "rename" in acts and "requant8" in acts
    assert acts["rename"].isEnabled()

    # Cut a second tempo segment and ensure anchor is preserved & manual save survives _grid comparison
    dlg._apply_segments([
        {"t0": 0.0, "bpm": 128.0},
        {"t0": 60.0, "bpm": 150.0},
    ])
    assert all(seg.get("anchor") == 0.5 for seg in dlg.wave.segments())

    answer_boxes(QMessageBox.Ok)
    dlg._save()
    dlg.close()

    with LibReader(str(work)) as reader:
        saved = reader.manual_of(202)
    assert saved is not None
    assert len(saved["segments"]) == 2
    assert saved["segments"][1]["bpm"] == 150.0

    # Save modified energy section directly through ERLIB adapter
    dlg2 = ErlibDetailDialog(str(work), 202, root=str(tmp_path))
    qtbot.addWidget(dlg2)
    assert len(dlg2.wave.segments()) == 2
    new_secs = [
        {"t0": 0.0, "t1": 40.0, "energy": 0.2, "tier": "low", "name": "Intro"},
        {"t0": 40.0, "t1": 120.0, "energy": 0.9, "tier": "high", "name": "Main Drop"},
    ]
    assert dlg2._save_sections_now(new_secs, raw=new_secs) is True
    with LibReader(str(work)) as reader:
        songs = [s for s in reader.songs() if int(s.get("song_id") or 0) == 202]
    assert songs and songs[0]["sections"][1]["name"] == "Main Drop"
    dlg2.close()


def test_song_detail_base_isolation_and_build_scripts():
    repo = Path(__file__).resolve().parents[2]
    base_src = (repo / "src" / "song_detail_base.py").read_text(encoding="utf-8")
    tree = ast.parse(base_src)
    top_imports = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                top_imports.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            top_imports.add(node.module.split(".")[0])

    forbidden = {"av", "cv2", "engine", "ui_main", "panels", "media_manager"}
    assert not (top_imports & forbidden), f"Unexpected top-level imports: {top_imports & forbidden}"

    for build_script in ("tools/build_exe.py", "tools/build_erlib_exe.py"):
        txt = (repo / build_script).read_text(encoding="utf-8")
        assert "song_detail_base" in txt, f"{build_script} missing hidden-import song_detail_base"
