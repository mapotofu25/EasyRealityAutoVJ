# -*- coding: utf-8 -*-
"""ERLIB macOS 移植：平台适配与「不得改变」的分析口径。

分析代码本身与 Windows exe 的一致性由 `tools/erlib_bytecode_check.py`（逐函数字节码）和
`tools/erlib_parity_check.py`（真实音频导出比对）验证；这里只覆盖移植新增的逻辑和
用户明确要求保持不变的几项（9 类段落、模型文件）。
"""
import hashlib
import json
import os
import subprocess
import sys
import unicodedata
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]

# 与 Windows「ERLIB曲库分析_1.5fix2.exe」内置的模型逐字节相同
MODEL_SHA256 = {
    "assets/models/beat_this/small0_fixed.onnx":
        "59cac635275a86b24be68f081959111b63112d5fceed4fe368298bca228767d8",
    "src/models/type_model6.npz":
        "3bc004b9b0488ed92b4fdc326ba74e8d90929417cd32089a90608834177c67c8",
}


@pytest.mark.parametrize("rel", sorted(MODEL_SHA256))
def test_models_identical_to_windows_exe(rel):
    p = REPO / rel
    if not p.is_file():
        pytest.skip("模型未放入（assets/models 不入库）：%s" % rel)
    assert hashlib.sha256(p.read_bytes()).hexdigest() == MODEL_SHA256[rel]


def test_nine_phrase_types_unchanged():
    import phrase_struct
    assert phrase_struct.PHRASE_TYPES == (
        "intro", "outro", "build", "drop", "breakdown", "break", "groove", "verse", "chorus")


def test_export_names_follow_windows_form(monkeypatch):
    from erlib import transfer
    nfd = unicodedata.normalize("NFD", "ドラマ")                # 濁音：NFD 是两个码位
    assert nfd != unicodedata.normalize("NFC", nfd)
    monkeypatch.setattr(os, "sep", "/")
    s = transfer._portable_names({"rel_path": "Disc 1/%s.flac" % nfd,
                                  "file_name": "%s.flac" % nfd, "title": nfd})
    assert s["rel_path"] == "Disc 1\\ドラマ.flac"
    assert s["file_name"] == "ドラマ.flac"
    assert s["title"] == nfd                                     # 标签原样，不改


def test_export_names_untouched_on_windows(monkeypatch):
    from erlib import transfer
    monkeypatch.setattr(os, "sep", "\\")
    nfd = unicodedata.normalize("NFD", "ドラマ")
    s = {"rel_path": "a/%s" % nfd, "file_name": nfd}
    assert transfer._portable_names(dict(s)) == s


def test_entry_maps_localappdata_on_macos(tmp_path):
    """入口在 macOS 上把 %LOCALAPPDATA% 指到 ~/Library/Application Support（显式设置的不覆盖）。"""
    code = ("import os, runpy, sys; sys.platform = 'darwin'; "
            "runpy.run_path(%r, run_name='erlib_entry_probe'); "
            "print(os.environ['LOCALAPPDATA'])" % str(REPO / "erlib_main.pyw"))
    env = {k: v for k, v in os.environ.items() if k != "LOCALAPPDATA"}
    env["HOME"] = str(tmp_path)
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True,
                         text=True, check=True).stdout.strip()
    assert out == os.path.join(str(tmp_path), "Library", "Application Support")
    env["LOCALAPPDATA"] = str(tmp_path / "explicit")
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True,
                         text=True, check=True).stdout.strip()
    assert out == str(tmp_path / "explicit")


def test_build_up_roundtrip_and_export(tmp_path):
    from erlib.format import LibReader, LibWriter
    from erlib.transfer import export_subset
    work = tmp_path / "w.eravjlib"
    w = LibWriter(str(work), root=str(tmp_path), resume=False, app_ver="test")
    try:
        w.add_song(7, {"file_name": "x.flac", "rel_path": "x.flac", "duration": 100.0,
                       "grid": {"bpm": 128.0}, "fp_id": "abc", "file_md5": "m",
                       "sections_auto": 1}, [("h", 1)])
        assert w.update_build_up(7, [{"start": 10.0, "beats": 32},
                                     {"start": 50.0, "beats": 32}]) == 1
        assert w.update_build_up(999, {"start": 1.0, "beats": 32}) == 0
    finally:
        w.close()
    out = tmp_path / "out.eravjlib"
    export_subset(str(work), str(out), [7])
    with LibReader(str(out)) as r:
        (s,) = list(r.songs())
    assert s["build_up"] == [{"start": 10.0, "beats": 32}, {"start": 50.0, "beats": 32}]
    assert (s["fp_id"], s["file_md5"], s["sections_auto"]) == ("abc", "m", 1)
    assert "src_path" not in s or not s["src_path"]
    json.dumps(s)  # 导出行可序列化（无 bytes 残留）
