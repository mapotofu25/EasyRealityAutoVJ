"""A smoke must isolate inherited roots and inspect the current log layout."""
import importlib.util
from pathlib import Path
import sys

import pytest


@pytest.mark.parametrize("startup_error", [False, True])
def test_isolated_smoke_checks_actual_log_without_touching_other_instances(
        tmp_path, monkeypatch, startup_error):
    spec = importlib.util.spec_from_file_location("release_smoke", Path(__file__).resolve().parents[1] / "tools/smoke_exe.py")
    smoke = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(smoke)
    executable = tmp_path / "EasyRealityAutoVJ.exe"
    executable.write_bytes(b"test fixture")
    monkeypatch.setattr(smoke, "EXE", str(executable))
    monkeypatch.setattr(smoke.tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(smoke.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(smoke, "_reap_dist_instances", lambda: [])
    monkeypatch.setattr(sys, "argv", ["smoke_exe.py", "0", "--isolated"])
    monkeypatch.setenv("AUTO_VJ_DATA_DIR", str(tmp_path / "must-not-use"))
    monkeypatch.setenv("AUTOVJ_AUTO_START", "1")
    children = []

    class Child:
        pid = 123

        def __init__(self, args, *, cwd, env):
            root = Path(env["AUTO_VJ_DATA_DIR"])
            assert root.is_relative_to(tmp_path)
            assert root != tmp_path / "must-not-use"
            assert "AUTOVJ_AUTO_START" not in env
            assert env["TEMP"] == env["TMP"] == env["LOCALAPPDATA"]
            if startup_error:
                log = root / "logs/startup_error.log"
                log.parent.mkdir(parents=True)
                log.write_text("missing packaged module", encoding="utf-8")
            self.stopped = False
            children.append(self)

        def poll(self):
            return None

        def terminate(self):
            self.stopped = True

        def wait(self, timeout):
            return 0

    monkeypatch.setattr(smoke.subprocess, "Popen", Child)

    def unexpected_taskkill(*args, **kwargs):
        raise AssertionError("Isolated smoke must not kill unrelated processes")

    monkeypatch.setattr(smoke.subprocess, "run", unexpected_taskkill)
    assert smoke.main() == (1 if startup_error else 0)
    assert len(children) == 1 and children[0].stopped
