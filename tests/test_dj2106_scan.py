import pytest
import scan_core
from scan_versions import audit


@pytest.mark.parametrize("origin,existing,expected", [
    ("auto", [{"start": 3}], [{"start": 8}]),
    ("manual", [], []),
    ("manual", [{"start": 3}], [{"start": 3}]),
    (None, [{"start": 3}], [{"start": 3}]),
])
def test_rerun_respects_manual_edits(origin, existing, expected):
    old = dict(grid={"build_origin": origin}, build_ups=existing, sections_auto=False,
               sections=[{"name": "mine"}])
    new = dict(grid={"build_origin": "auto"}, build_ups=[{"start": 8}],
               build_up={"start": 8}, sections_auto=True, sections=[{"name": "new"}])
    result = scan_core.merge_scan(old, new)
    assert result["build_ups"] == expected
    assert result["sections"] == old["sections"]
    assert result["sections_auto"] is False
    if origin != "auto":
        assert "build_up" not in result
        assert result["grid"]["build_origin"] == "manual"


def test_version_alias_limited_to_music(tmp_path):
    label = "1.6-DJ2106"
    state = dict(music_library=["song"], music_meta={"song": {"scan_version": label}},
                 clip_scanned={"clip": True}, clip_scan_version={"clip": label})
    result = audit(state, ["clip"], tmp_path / "missing.db")
    assert not result["music"]
    assert result["video"]["unknown"] == 1


@pytest.mark.parametrize("origin,old,expected", [
    ("manual", [], []), ("manual", [{"start": 3}], [{"start": 3}]),
    ("auto", [{"start": 3}], [{"start": 8}]), (None, [{"start": 3}], [{"start": 3}]),
])
def test_writer_rescan_retains_custom_markers(tmp_path, origin, old, expected):
    import json
    from erlib.format import LibWriter
    with LibWriter(str(tmp_path / "working.eravjlib")) as writer:
        writer.add_song(42, dict(grid={"build_origin": origin}, build_up=old))
        writer.add_song(42, dict(grid={"build_origin": "auto"}, build_up=[{"start": 8}]))
        saved, grid = writer.conn.execute("SELECT build_up, grid FROM songs WHERE song_id=42").fetchone()
        assert json.loads(saved or "[]") == expected
        assert json.loads(grid)["build_origin"] == ("auto" if origin == "auto" else "manual")
