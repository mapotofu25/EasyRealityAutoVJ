# -*- coding: utf-8 -*-
"""Tests for shared song detail dialog base and its ERAVJ/ERLIB adapters."""
import ast
from pathlib import Path

import pytest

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

    # ERLIB 详情页以 Windows「ERLIB曲库分析 1.5fix2」exe 为准（tools/erlib_bytecode_check.py）：
    # 独立实现、带「标记 Build Up 演出段」，不是 HEAD 里继承 SongDetailDialogBase 的版本。
    dlg = ErlibDetailDialog(str(work), 202, root=str(tmp_path))
    qtbot.addWidget(dlg)

    assert dlg.btn_build.isCheckable()
    assert dlg.btn_build.text() == "标记 Build Up 演出段"
    assert dlg.lbl_build.text() == "Build Up 演出段：未标记"
    assert dlg.path == ""
    dlg._on_play()
    assert "找不到" in dlg.lbl_pos.text()

    menu, acts, _idx, _segs, _bpm = dlg._build_seg_menu(65.0)
    assert {"esec", "cut", "edit"} <= set(acts)

    # 手改 BPM 后保存 ⇒ 写进 songs.manual
    _spin = dlg.spin_bpm
    _spin.setValue(140.0)
    answer_boxes(QMessageBox.Ok)
    dlg._save()
    dlg.close()
    with LibReader(str(work)) as reader:
        saved = reader.manual_of(202)
    assert saved is not None and saved["bpm_manual"] == 140.0


@pytest.mark.xfail(strict=True, reason=(
    "Windows ERLIB 1.5fix2 exe 的已知缺陷（本分支按 exe 保留，待用户决定是否修）："
    "_apply_segments → _refresh_grid_preview 把 self._grid 换成含手动分段的预览网格，"
    "_effective_manual 再拿它当「自动分段」比较 ⇒ 判为未改动，多段 BPM 不落盘。"))
def test_erlib_detail_tempo_segments_saved(qtbot, tmp_path, answer_boxes):
    work = tmp_path / "work.eravjlib"
    writer = LibWriter(str(work), root=str(tmp_path), resume=False, app_ver="test")
    try:
        writer.add_song(204, _sample_song(sid=204, name="seg.flac"), [])
    finally:
        writer.close()
    dlg = ErlibDetailDialog(str(work), 204, root=str(tmp_path))
    qtbot.addWidget(dlg)
    dlg._apply_segments([{"t0": 0.0, "bpm": 128.0}, {"t0": 60.0, "bpm": 150.0}])
    answer_boxes(QMessageBox.Ok)
    dlg._save()
    dlg.close()
    with LibReader(str(work)) as reader:
        saved = reader.manual_of(204)
    assert saved is not None and len(saved["segments"]) == 2


def _build_up_of(work, sid):
    with LibReader(str(work)) as reader:
        for s in reader.songs():
            if int(s.get("song_id") or 0) == sid:
                return s.get("build_up")
    raise AssertionError("song %d missing" % sid)


def test_erlib_detail_build_up_marking_persists(qtbot, tmp_path, answer_boxes):
    """Build Up 演出段：按钮 → 在波形上单击放置（吸附八拍）→ 写入工作库 → 随导出包带走。"""
    from PySide6.QtCore import QPoint, Qt
    from erlib.transfer import export_subset

    work = tmp_path / "work.eravjlib"
    writer = LibWriter(str(work), root=str(tmp_path), resume=False, app_ver="test")
    try:
        writer.add_song(303, _sample_song(sid=303, name="bu.flac"), [])
    finally:
        writer.close()
    dlg = ErlibDetailDialog(str(work), 303, root=str(tmp_path))
    qtbot.addWidget(dlg)
    dlg.resize(1200, 640)
    dlg.show()
    qtbot.waitExposed(dlg)
    wave = dlg.wave
    bl = 60.0 / 128.0
    y = wave.height() // 2

    def place(sec):
        qtbot.mouseClick(dlg.btn_build, Qt.MouseButton.LeftButton)
        assert wave.mode() == "buildup"
        qtbot.mouseClick(wave, Qt.MouseButton.LeftButton, pos=QPoint(int(wave._x_of_sec(sec)), y))
        assert wave.mode() != "buildup"
        assert not dlg.btn_build.isChecked()

    place(30.2)
    bu = _build_up_of(work, 303)
    assert isinstance(bu, dict) and bu["beats"] == 32
    k = (bu["start"] - 0.5) / (8 * bl)                 # 吸附在八拍头（anchor=0.5）
    assert abs(k - round(k)) < 1e-6 and abs(bu["start"] - 30.2) <= 4 * bl
    assert dlg.lbl_build.text().startswith("Build Up 演出段：0:")

    place(80.0)                                         # 第二段 ⇒ 存成列表
    bus = _build_up_of(work, 303)
    assert isinstance(bus, list) and [b["beats"] for b in bus] == [32, 32]
    assert "2 个标记" in dlg.lbl_build.text()

    # Esc 取消放置模式，不改数据
    qtbot.mouseClick(dlg.btn_build, Qt.MouseButton.LeftButton)
    assert wave.mode() == "buildup"
    qtbot.keyClick(dlg, Qt.Key.Key_Escape)
    assert wave.mode() != "buildup" and not dlg.btn_build.isChecked()
    assert _build_up_of(work, 303) == bus

    # 双击已标记的段 = 删除该段；剩一段时回到单个 dict
    first = bus[0]["start"] + 4 * bl
    qtbot.mouseDClick(wave, Qt.MouseButton.LeftButton, pos=QPoint(int(wave._x_of_sec(first)), y))
    left = _build_up_of(work, 303)
    assert isinstance(left, dict) and abs(left["start"] - bus[1]["start"]) < 1e-9

    out = tmp_path / "export.eravjlib"
    export_subset(str(work), str(out), [303])
    assert _build_up_of(out, 303) == left
    dlg.close()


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
