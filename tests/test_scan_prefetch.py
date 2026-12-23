"""Disk prefetch is optional, read-only and serial per rotating volume."""
import builtins
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

import scan_prefetch as prefetch


@pytest.fixture
def clip(tmp_path, monkeypatch):
    monkeypatch.setattr(prefetch, "seek_penalty", lambda path: True)
    monkeypatch.setattr(prefetch, "enough_memory", lambda size: True)
    path = tmp_path / "video.mov"
    path.write_bytes(b"x" * (prefetch._CHUNK * 2) + b"tail")
    return str(path)


class Reads:
    """Observe real unbuffered reads, including close order across worker threads."""

    def __init__(self, monkeypatch, *paths):
        self.opens = []
        self.chunks = []
        self.closed = []
        self.before_read = None
        self.open_error = False
        original = builtins.open

        def tracked(path, mode="r", *args, **kwargs):
            if str(path) not in paths:
                return original(path, mode, *args, **kwargs)
            self.opens.append((str(path), mode, kwargs.get("buffering", args[0] if args else -1)))
            if self.open_error:
                raise OSError("offline")
            stream = original(path, mode, *args, **kwargs)

            class Reader:
                def __enter__(reader):
                    return reader

                def __exit__(reader, *exc):
                    stream.close()
                    self.closed.append(str(path))

                def readinto(reader, target):
                    if self.before_read:
                        self.before_read(str(path))
                    n = stream.readinto(target)
                    if n:
                        self.chunks.append((str(path), n))
                    return n

            return Reader()

        monkeypatch.setattr(builtins, "open", tracked)


@pytest.mark.parametrize("reason", ["ssd", "unknown", "low_memory", "cancelled", "running"])
def test_skip_before_open(clip, monkeypatch, reason):
    log = Reads(monkeypatch, clip)
    drive = {"ssd": False, "unknown": None}.get(reason, True)
    monkeypatch.setattr(prefetch, "seek_penalty", lambda path: drive)
    monkeypatch.setattr(prefetch, "enough_memory", lambda size: reason != "low_memory")
    prefetch.ScanPrefetch().prepare(clip, lambda: reason == "cancelled", lambda: reason != "running")
    assert log.opens == []


@pytest.mark.parametrize("reason", ["cancelled", "running"])
def test_stops_between_chunks(clip, monkeypatch, reason):
    log = Reads(monkeypatch, clip)
    prefetch.ScanPrefetch().prepare(
        clip, lambda: reason == "cancelled" and bool(log.chunks),
        lambda: reason != "running" or not log.chunks)
    assert log.chunks == [(clip, prefetch._CHUNK)]
    assert log.closed == [clip]


def test_read_only_including_partial_last_block(clip, tmp_path, monkeypatch):
    path = tmp_path / "video.mov"
    data = path.read_bytes()
    mtime = path.stat().st_mtime_ns
    log = Reads(monkeypatch, clip)
    prefetch.ScanPrefetch().prepare(clip, lambda: False, lambda: True)
    assert log.opens == [(clip, "rb", 0)]
    assert log.chunks == [(clip, prefetch._CHUNK), (clip, prefetch._CHUNK), (clip, 4)]
    assert log.closed == [clip]
    assert path.read_bytes() == data
    assert path.stat().st_mtime_ns == mtime


@pytest.mark.parametrize("failure", ["open", "read"])
def test_io_error_is_nonfatal_and_releases_drive(clip, tmp_path, monkeypatch, failure):
    other = tmp_path / "other.mov"
    other.write_bytes(b"next")
    log = Reads(monkeypatch, clip, str(other))

    def fail(path):
        raise OSError("read fault")

    log.open_error = failure == "open"
    log.before_read = fail
    worker = prefetch.ScanPrefetch()
    worker.prepare(clip, lambda: False, lambda: True)
    assert log.opens == [(clip, "rb", 0)]
    assert log.closed == ([clip] if failure == "read" else [])
    log.open_error = False
    log.before_read = None
    worker.prepare(str(other), lambda: False, lambda: True)
    assert log.chunks == [(str(other), 4)]


def test_same_drive_workers_do_not_overlap(clip, tmp_path, monkeypatch):
    other = tmp_path / "second.mov"
    other.write_bytes(b"next")
    log = Reads(monkeypatch, clip, str(other))
    entered, release, started, second_read = (Event() for _ in range(4))
    worker = prefetch.ScanPrefetch()

    def hold_first(path):
        if path == clip:
            entered.set()
            if not release.wait(5):
                raise AssertionError("first worker not released")
        else:
            second_read.set()

    def run(path):
        if path != clip:
            started.set()
        worker.prepare(path, lambda: False, lambda: True)

    log.before_read = hold_first
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(run, clip)
        try:
            assert entered.wait(3)
            second = pool.submit(run, str(other))
            assert started.wait(3)
            assert not second_read.wait(.2)
        finally:
            release.set()
        first.result(timeout=5)
        second.result(timeout=5)
    assert log.closed == [clip, str(other)]
    assert log.chunks[-1] == (str(other), 4)


def test_recheck_memory_before_first_read(clip, monkeypatch):
    answers = iter([True, False])
    monkeypatch.setattr(prefetch, "enough_memory", lambda size: next(answers))
    log = Reads(monkeypatch, clip)
    prefetch.ScanPrefetch().prepare(clip, lambda: False, lambda: True)
    assert not log.opens
