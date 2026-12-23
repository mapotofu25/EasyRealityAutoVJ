"""检查冻结包参数，不启动 PyInstaller、不递增版本号。"""
import os
from pathlib import Path
import runpy
import subprocess
import sys
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[1]


def test_dj2106_packaging(monkeypatch):
    class CommandCaptured(Exception):
        pass

    def capture(cmd):
        raise CommandCaptured(cmd)

    monkeypatch.setitem(sys.modules, "build_version", SimpleNamespace(
        bump=lambda: ("test", 0, "test"), zip_name=lambda *_: "test.zip",
    ))
    monkeypatch.setattr(sys, "path", sys.path.copy())
    monkeypatch.setattr(subprocess, "call", capture)
    with pytest.raises(CommandCaptured) as result:
        runpy.run_path(str(ROOT / "tools" / "build_exe.py"))
    cmd = result.value.args[0]

    def options(flag):
        return {cmd[i + 1] for i, value in enumerate(cmd) if value == flag}

    hidden = options("--hidden-import")
    assert {"erlib.auto_build", "erlib.build_classifier", "erlib.drop_dip",
            "erlib.vocal_features", "soundfile", "scan_core"} <= hidden
    assert "onnxruntime" in options("--collect-all")
    files = {}
    for item in options("--add-data"):
        source, dest = item.rsplit(os.pathsep, 1)
        source = Path(source)
        if source.is_dir():
            for path in source.rglob("*"):
                if path.is_file():
                    files[Path(dest) / path.relative_to(source)] = path
        else:
            for path in source.parent.glob(source.name):
                files[Path(dest) / path.name] = path
    for package, count in (("dj809", 7), ("dj2106", 4)):
        folder = ROOT / "src" / "erlib" / package
        models = list(folder.glob("*.npz"))
        assert len(models) >= count
        for model in models:
            assert files[Path("erlib") / package / model.name] == model
        assert "erlib." + package in hidden
        for module in folder.glob("*.py"):
            if module.stem != "__init__":
                assert f"erlib.{package}.{module.stem}" in hidden
    for model in ("type_model6.npz", "type_model9_ui.npz"):
        assert Path("models", model) in files
    for model in ("build_voice_v1.npz", "silero_vad_v6.onnx", "yamnet.onnx", "yamnet_class_map.csv"):
        assert Path("assets/models/build_voice", model) in files
