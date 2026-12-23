from copy import deepcopy
import threading
import time

import pytest

from analysis_library import AnalysisLibrary
from companion_sync import CompanionSync


def state_for(path, score=.4):
    return {"clip_scanned": {str(path): True}, "clip_tags": {str(path): []},
            "clip_score": {str(path): score}, "dyn_tag_ver": 9}


def wait_for(predicate, timeout=4):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        threading.Event().wait(.01)
    assert predicate(), "Synchronization did not reach the expected state"


def test_stop_before_publish_resumes_without_rescanning_existing_assets(tmp_path, monkeypatch):
    path = tmp_path / "one.mov"
    state = state_for(path)
    calls = []
    monkeypatch.setattr(AnalysisLibrary, "publish", lambda self, path, value, **kw:
                        calls.append((path, value)) or "synced")
    sync = CompanionSync(tmp_path, {})
    sync.submit(state)
    sync.stop()
    assert calls == []
    assert len(sync._journal.load()) == 1
    resumed = CompanionSync(tmp_path, state)
    try:
        wait_for(lambda: not resumed._journal.load())
        assert len(calls) == 1
    finally:
        resumed.stop()
    untouched = CompanionSync(tmp_path, state)
    try:
        untouched.submit(state)
        assert untouched._thread is None
        assert len(calls) == 1
    finally:
        untouched.stop()


@pytest.mark.parametrize("failure", ["pending", "conflict", "error", "cancel"])
def test_failed_or_interrupted_work_survives_until_next_start(tmp_path, monkeypatch, failure):
    state = state_for(tmp_path / "one.mov")
    entered = threading.Event()
    calls = []
    def fail(*args, **kwargs):
        calls.append(failure)
        entered.set()
        if failure == "error":
            raise OSError("read-only destination")
        if failure == "cancel":
            raise InterruptedError("cancelled")
        return failure
    monkeypatch.setattr(AnalysisLibrary, "publish", fail)
    sync = CompanionSync(tmp_path, {})
    try:
        sync.submit(state)
        assert entered.wait(4)
        assert len(sync._journal.load()) == 1
        # Failed tasks wait for an explicit retry or restart, without spinning.
        time.sleep(.1)
        assert len(calls) == 1
    finally:
        sync.stop()
    monkeypatch.setattr(AnalysisLibrary, "publish", lambda *args, **kwargs: "synced")
    resumed = CompanionSync(tmp_path, state)
    try:
        wait_for(lambda: not resumed._journal.load())
    finally:
        resumed.stop()


def test_new_edit_cannot_be_acknowledged_by_older_inflight_task(tmp_path, monkeypatch):
    state = state_for(tmp_path / "one.mov")
    entered, release = threading.Event(), threading.Event()
    scores = []
    def publish(self, path, value, **kwargs):
        scores.append(value["clip_score"])
        if len(scores) == 1:
            entered.set()
            assert release.wait(4)
        return "synced"
    monkeypatch.setattr(AnalysisLibrary, "publish", publish)
    sync = CompanionSync(tmp_path, {})
    try:
        sync.submit(state)
        assert entered.wait(4)
        changed = deepcopy(state)
        changed["clip_score"][str(tmp_path / "one.mov")] = .8
        sync.submit(changed)
        release.set()
        wait_for(lambda: not sync._journal.load())
        assert scores == [.4, .8]
    finally:
        release.set()
        sync.stop()


def test_removed_analysis_does_not_resume_after_restart(tmp_path):
    sync = CompanionSync(tmp_path, {})
    sync.submit(state_for(tmp_path / "one.mov"))
    sync.submit({})
    sync.stop()
    assert sync._journal.load() == {}


def test_music_resume_preserves_manual_settings_and_fingerprints(tmp_path):
    from contextlib import closing
    import sqlite3
    from asset_metadata import companion_path, read_metadata
    from cue_fp_pack import unpack_hashes
    source = tmp_path / "song.flac"
    source.write_bytes(b"source identity only; no audio decoding")
    hashes = [("0123456789abcdef0123", 12)]
    with closing(sqlite3.connect(tmp_path / "fingerprints.db")) as db, db:
        db.execute("CREATE TABLE fingerprints(hash TEXT,song_id INTEGER,offset INTEGER)")
        db.executemany("INSERT INTO fingerprints VALUES (?,123,?)", hashes)
        db.execute("PRAGMA user_version=2")
    state = {"music_meta": {str(source): {"song_id": 123, "title": "test",
              "grid_manual": {"bpm": 123}, "build_ups": [{"start": 12, "beats": 8}]}}}
    sync = CompanionSync(tmp_path, {})
    sync.submit(state)
    sync.stop()
    resumed = CompanionSync(tmp_path, state)
    try:
        wait_for(lambda: not resumed._journal.load())
        metadata = read_metadata(companion_path(source), source)
        assert metadata.json_component("manual.json")["grid_manual"] == {"bpm": 123}
        assert unpack_hashes(metadata.components["fingerprints.bin"]) == hashes
    finally:
        resumed.stop()


def test_queue_reads_do_not_require_write_lock(tmp_path):
    from contextlib import closing
    from companion_queue import CompanionQueue
    queue = CompanionQueue(tmp_path / "journal.sqlite")
    key = ("video", "a.mov")
    queue.update({key: ({"score": 0}, {}, "first")})
    with closing(queue.connect()) as db:
        db.execute("BEGIN IMMEDIATE")
        assert queue.load()[key][2] == "first"
        db.rollback()
    queue.acknowledge(key, "first")
    assert queue.load() == {}
