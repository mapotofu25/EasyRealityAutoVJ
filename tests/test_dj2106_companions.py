"""Music companion prediction, manual edit and model-cache regressions."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from analysis_records import apply_audio, audio_record


MARK = {"start": 23, "beats": 32}


def record(row):
    return audio_record({"music_meta": {"a": row}}, "a")


def apply(current, automatic, manual):
    state = {"music_meta": {"a": current}}
    apply_audio(state, "a", automatic, manual)
    return state["music_meta"]["a"]


def test_prediction_not_a_manual_edit():
    row = {"grid": {"build_origin": "auto"}, "build_up": MARK, "build_ups": [MARK]}
    assert record(row) == (row, {})
    assert apply(row, {"grid": {"build_origin": "auto"}}, {"build_ups": []}) == {
        "grid": {"build_origin": "auto"}, "build_ups": []}
    assert apply(row, {"grid": {"build_origin": "manual"}}, {"build_ups": []}) == {
        "grid": {"build_origin": "manual"}, "build_ups": []}


@pytest.mark.parametrize("local", [
    {"grid": {"build_origin": "manual"}},
    {"build_up": MARK},
    {"grid": {"build_origin": "manual"}, "build_ups": [MARK]},
])
def test_prediction_respects_edits_including_clear(local):
    old = deepcopy(local)
    auto = {"grid": {"build_origin": "auto", "beat_len": .5}, "build_ups": [{"start": 45}]}
    result = apply(local, auto, {})
    assert result["grid"] == {"build_origin": "manual", "beat_len": .5}
    assert result.get("build_up") == old.get("build_up")
    assert result.get("build_ups") == old.get("build_ups")
    assert local == old
    automatic, manual = record(result)
    assert manual == ({"build_up": MARK} if "build_up" in old else {"build_ups": old.get("build_ups", [])})
    assert "build_ups" not in automatic and "build_up" not in automatic


@pytest.mark.parametrize("model,force,origin,reuse", [
    ("current", False, "auto", True),
    ("old", False, "auto", False),
    (None, False, "manual", False),
    ("current", True, "manual", False),
    ("old", False, "legacy", False),
])
def test_scanner_cache_and_edits(tmp_path, monkeypatch, model, force, origin, reuse):
    import app_paths
    import audio_companions
    import beatgrid
    import fp
    import scan_core
    import waveform
    from asset_metadata import companion_path
    from erlib import cover, scanner
    path = tmp_path / "track.wav"
    path.write_bytes(b"test")
    companion_path(path).touch()
    monkeypatch.setattr(app_paths, "runtime_root", lambda: tmp_path)
    grid = {"beat_len": .5, "grid_ver": beatgrid.GRID_VER,
            "section_model": scan_core.MODEL_ID if model == "current" else model}
    if origin != "legacy":
        grid["build_origin"] = origin
    cached = {"grid": grid, "song_id": 14, "sections": [{"start": 0}], "old_field": True}
    manual = {"grid_manual": {"bpm": 125}}
    if origin == "legacy":
        manual["build_up"] = MARK
    if origin == "auto":
        manual["build_ups"] = [MARK]  # older writer
    monkeypatch.setattr(audio_companions, "read_result", lambda *_: (
        SimpleNamespace(components={}), cached, manual, [(12, 23)]))
    published = []
    def publish(path, library, automatic, **kwargs):
        published.append((automatic, kwargs["manual"]))
        return "synced"
    monkeypatch.setattr(audio_companions, "publish_result", publish)
    monkeypatch.setattr(scanner, "decode", lambda _: (None, 8000, 3))
    monkeypatch.setattr(scanner, "read_tags", lambda _: ("artist", "title"))
    monkeypatch.setattr(fp, "fingerprint_audio", lambda *_: [(13, 24)])
    monkeypatch.setattr(waveform, "waveform_from_signal", lambda *_: None)
    monkeypatch.setattr(cover, "cover_bytes", lambda *_: None)
    monkeypatch.setattr(scan_core, "analyze_signal", lambda *a, **kw: {
        "grid": {"section_model": scan_core.MODEL_ID, "build_origin": "auto"},
        "sections": [{"start": 1}], "build_up": {"start": 1}, "build_ups": [{"start": 1}]})
    worker = scanner.Scanner()
    worker._force_companion = force
    _, result, hashes, _, _ = worker.scan_one(str(path))
    assert result["manual"] == manual["grid_manual"]
    assert result["grid"]["section_model"] == scan_core.MODEL_ID
    assert bool(worker.stats.get("reused")) == reuse
    if reuse:
        assert hashes == [(12, 23)] and not published
        return
    assert hashes == [(13, 24)] and "old_field" not in result
    automatic, edits = published[0]
    assert edits["grid_manual"] == manual["grid_manual"]
    if origin == "auto":
        assert automatic["build_ups"] == [{"start": 1}]
        assert "build_ups" not in edits
    else:
        assert "build_up" not in automatic and "build_ups" not in automatic
        assert result["grid"]["build_origin"] == "manual"
        if origin == "manual":
            assert not result.get("build_ups") and "build_up" not in result
            assert edits["build_ups"] == []
        else:
            assert result["build_up"] == edits["build_up"] == MARK
