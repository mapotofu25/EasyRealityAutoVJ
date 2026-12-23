"""Exercise split routing and a Windows spawn round-trip without loading SpoutGL."""
from concurrent.futures import ThreadPoolExecutor
import json
import multiprocessing as mp
import os
from pathlib import Path
from types import SimpleNamespace
import time

import pytest
from PySide6.QtGui import QImage

import split_spout
from spout_out import SpoutOut


def _wait_for(predicate, seconds=12):
    deadline = time.monotonic() + seconds
    while not predicate():
        if time.monotonic() >= deadline:
            raise AssertionError("timed out waiting for the test sender")
        time.sleep(.01)


def _test_worker(conn, name):
    """Spawn imports this module anew. Exchange observations only via the test directory."""
    root = Path(os.environ["AVJ_TEST_SPLIT_SPOOL"])
    sent = 0
    try:
        while True:
            header = conn.recv()
            if header is None:
                return
            fps, w, h, bpl, fmt = header
            pixels = conn.recv_bytes()
            sent += 1
            (root / f"frame-{sent}.json").write_text(json.dumps(
                [name, os.getpid(), mp.get_start_method(), fps, w, h, bpl, fmt, pixels.hex()]))
            if sent == 1:
                (root / "blocked").touch()
                _wait_for((root / "resume").exists, 20)
            stats = dict(sent=sent, size=(w, h), dropped=0, longest_ms=1.25)
            conn.send((None, stats))
    except (EOFError, OSError):
        return
    finally:
        conn.close()
        (root / "stopped").touch()


def _frame(w, h, value):
    image = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
    image.fill(value)
    image.setPixel(w - 1, h - 1, 0xff432187)
    return image


@pytest.mark.parametrize("kind", ["main", "independent", "copy", "combined", "split"])
def test_select_sender_without_starting_it(kind, monkeypatch):
    def unexpected_start(*args, **kwargs):
        pytest.fail("constructing a sender must not start a worker")

    monkeypatch.setattr(split_spout.threading.Thread, "start", unexpected_start)
    sender = split_spout.make_sender("unused", kind)
    try:
        expected = split_spout.SplitSpoutOut if (
            os.name == "nt" and kind == "split" and not mp.current_process().daemon
        ) else SpoutOut
        assert type(sender) is expected
        assert not sender.is_dead()
        assert sender.last_error() is None
        assert sender.stats()["sent"] == 0
        assert {"sent", "size", "dropped", "longest_ms"} <= sender.stats().keys()
    finally:
        sender.close()


def test_daemon_does_not_spawn(monkeypatch):
    monkeypatch.setattr(split_spout, "mp", SimpleNamespace(
        current_process=lambda: SimpleNamespace(daemon=True)))
    sender = split_spout.make_sender("unused", "split")
    try:
        assert type(sender) is SpoutOut
    finally:
        sender.close()


def test_closed_sender_never_restarts():
    sender = split_spout.SplitSpoutOut("unused")
    sender.close()
    sender.close()
    assert sender.is_dead()
    assert not sender.send_image(_frame(3, 2, 0xff345612))
    assert sender.stats()["sent"] == 0


@pytest.mark.skipif(os.name != "nt", reason="Windows split process")
def test_windows_spawn_queues_while_blocked_and_resizes(tmp_path, monkeypatch):
    monkeypatch.setenv("AVJ_TEST_SPLIT_SPOOL", str(tmp_path))
    monkeypatch.setattr(split_spout, "_worker", _test_worker)
    name = f"isolated-{tmp_path.name}"
    sender = split_spout.make_sender(name, "split")
    assert type(sender) is split_spout.SplitSpoutOut
    sender.send_fps = 30
    first = _frame(17, 9, 0xff123467)
    second = _frame(23, 7, 0xffabcd05)
    resume = tmp_path / "resume"
    try:
        assert sender.send_image(first)
        _wait_for((tmp_path / "blocked").exists)
        with ThreadPoolExecutor(max_workers=1) as pool:
            try:
                assert pool.submit(sender.send_image, second).result(timeout=2)
                assert not (tmp_path / "frame-2.json").exists()
            finally:
                resume.touch()
        _wait_for(lambda: sender.stats()["sent"] >= 2)
        stats = sender.stats()
        assert stats["sent"] == 2 and tuple(stats["size"]) == (23, 7)
        assert stats["dropped"] == 0 and stats["longest_ms"] == 1.25
        assert sender.last_error() is None
        for i, frame in enumerate((first, second), 1):
            record = json.loads((tmp_path / f"frame-{i}.json").read_text())
            assert record[1] != os.getpid()
            assert record == [name, record[1], "spawn", 30, frame.width(), frame.height(),
                              frame.bytesPerLine(), frame.format().value,
                              bytes(frame.constBits()).hex()]
    finally:
        resume.touch()
        sender.close()
    _wait_for((tmp_path / "stopped").exists)
    assert sender.is_dead()
    assert not sender.send_image(first)


def test_non_windows_uses_original_sender(monkeypatch):
    monkeypatch.setattr(split_spout, "sys", SimpleNamespace(platform="linux"))
    sender = split_spout.make_sender("unused", "split")
    try:
        assert type(sender) is SpoutOut
    finally:
        sender.close()


@pytest.mark.skipif(os.name != "nt", reason="Windows split process")
def test_overflow_keeps_latest_two_snapshots(tmp_path, monkeypatch):
    monkeypatch.setenv("AVJ_TEST_SPLIT_SPOOL", str(tmp_path))
    monkeypatch.setattr(split_spout, "_worker", _test_worker)
    sender = split_spout.SplitSpoutOut(f"isolated-{tmp_path.name}")
    sender.send_fps = 30
    try:
        assert sender.send_image(_frame(12, 9, 0xff000001))
        _wait_for((tmp_path / "blocked").exists)
        queued = []
        for value in (2, 3, 4):
            image = _frame(12, 9, 0xff000000 + value)
            queued.append(bytes(image.constBits()).hex())
            assert sender.send_image(image)
            image.fill(0)
        assert sender.stats()["dropped"] == 1
        (tmp_path / "resume").touch()
        _wait_for(lambda: sender.stats()["sent"] == 3)
        actual = [json.loads((tmp_path / f"frame-{i}.json").read_text())[-1] for i in (2, 3)]
        assert actual == queued[-2:]
        assert sender.stats()["dropped"] == 1
    finally:
        (tmp_path / "resume").touch()
        sender.close()


@pytest.mark.skipif(os.name != "nt", reason="Windows split process")
def test_close_terminates_blocked_worker(tmp_path, monkeypatch):
    monkeypatch.setenv("AVJ_TEST_SPLIT_SPOOL", str(tmp_path))
    monkeypatch.setattr(split_spout, "_worker", _test_worker)
    sender = split_spout.SplitSpoutOut(f"isolated-{tmp_path.name}")
    sender.send_fps = 30
    try:
        assert sender.send_image(_frame(12, 9, 0xff000001))
        _wait_for((tmp_path / "blocked").exists)
        pid = json.loads((tmp_path / "frame-1.json").read_text())[1]
        sender.close()
        assert sender.is_dead()
        assert all(child.pid != pid for child in mp.active_children())
        assert sender.last_error() is None
    finally:
        (tmp_path / "resume").touch()
        sender.close()
