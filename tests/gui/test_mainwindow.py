"""The existing real main-window smoke runs in its own Qt/process lifetime."""
import os
from pathlib import Path
import subprocess
import sys

import pytest

pytestmark = [pytest.mark.gui, pytest.mark.slow]


def test_mainwindow_smoke(tmp_path):
    root = Path(__file__).resolve().parents[2]
    environment = os.environ.copy()
    environment["PYTHONUTF8"] = "1"
    log = tmp_path / "mainwindow.log"
    with subprocess.Popen([sys.executable, "-X", "utf8", str(root / "tools/_smoke_mainwindow.py")],
            cwd=root, env=environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0) as process:
        expired = False
        try:
            stdout, stderr = process.communicate(timeout=120)
        except subprocess.TimeoutExpired:
            expired = True
            # Kill only this smoke's process tree, including its GPU workers.
            try:
                if os.name == "nt":
                    subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                                   capture_output=True, timeout=10, check=False)
            finally:
                if process.poll() is None:
                    process.kill()
            stdout, stderr = process.communicate(timeout=10)
        log.write_text(stdout + "\n--- stderr ---\n" + stderr, encoding="utf-8")
        assert not expired, f"Main-window smoke exceeded 120 seconds; {log}"
        assert process.returncode == 0, f"Main-window smoke failed; {log}\n{stdout}\n{stderr}"
    assert "SMOKE_OK" in stdout, f"Main-window smoke did not finish; {log}"
