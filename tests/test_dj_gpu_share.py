import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from dj_gpu_share import DjGpuShare

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows GPU scheduler")


@pytest.fixture
def launch(tmp_path):
    """Start a harmless program under a name no real DJ software uses."""
    exe = tmp_path / "avj_fake_dj.exe"
    home = Path(sys.base_prefix)
    shutil.copy2(home / "python.exe", exe)
    for dll in [*home.glob("python3*.dll"), *home.glob("vcruntime*.dll")]:
        shutil.copy2(dll, tmp_path)
    # Like real software, it has no graphics during its first moments. Windows
    # rejects a GPU class until then.
    code = "import ctypes, time; time.sleep(.3); ctypes.WinDLL('user32'); time.sleep(60)"
    running = []

    def start():
        running.append(subprocess.Popen([str(exe), "-c", code],
                                        env=dict(os.environ, PYTHONHOME=str(home))))
        return running[-1]
    yield start
    for process in running:
        process.kill()
        process.wait()


def gpu_class(process):
    from dj_gpu_share import _Windows
    win = _Windows()
    handle = win.open(process.pid)
    try:
        return win.gpu_class(handle)
    finally:
        win.close(handle)


def wait_for(process, value):
    end = time.monotonic() + 5
    while gpu_class(process) != value and time.monotonic() < end:
        time.sleep(.02)
    assert gpu_class(process) == value


def test_dj_program_yields_only_while_the_show_runs(launch):
    first = launch()
    assert gpu_class(first) == 2
    share = DjGpuShare(("avj_fake_dj.exe",), interval=.05)
    share.start()
    try:
        wait_for(first, 0)
        second = launch()                   # DJ software restarted during the show
        wait_for(second, 0)
    finally:
        share.stop()
    assert (gpu_class(first), gpu_class(second)) == (2, 2)


def test_class_left_by_a_killed_run_is_put_back(launch):
    from dj_gpu_share import _Windows
    process = launch()
    win = _Windows()
    handle = win.open(process.pid)
    end = time.monotonic() + 5
    while not win.set_gpu_class(handle, 0) and time.monotonic() < end:
        time.sleep(.02)
    win.close(handle)
    assert gpu_class(process) == 0
    share = DjGpuShare(("avj_fake_dj.exe",), interval=.05)
    share.start()
    time.sleep(.3)
    share.stop()
    assert gpu_class(process) == 2
