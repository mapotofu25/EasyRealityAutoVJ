import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import imported_lib
from build_up_timing import active_marker, markers
from live_build import candidates, change, edit_current
from scan_core import merge_scan


def sequence(*parts):
    rows = []
    cursor = 0.
    for kind, beats in parts:
        rows.append(dict(type=kind, t0=cursor, t1=cursor + beats / 2))
        cursor += beats / 2
    return rows


@pytest.mark.parametrize("parts,offset", [
    ([("build", 30), ("break", 2)], 0),
    ([("build", 28), ("break", 4)], 0),
    ([("build", 28), ("build", 4)], 0),
    ([("build", 16), ("build", 16)], 0),
    ([("build", 32), ("build", 28), ("break", 4)], 16),
    ([("build", 64)], 16),
    *[([("build", 32), ("break", length)], 0) for length in (2, 4, 8, 16)],
])
def test_grouping(parts, offset):
    rows = sequence(*parts, ("drop", 32))
    assert candidates(rows, .5) == [dict(start=offset, beats=32)]
    items, target = change(dict(beat_len=.5), rows, offset + 15, False)
    assert items == [target]
    grid = dict(beat_len=.5, build_up=items)
    assert active_marker(grid, offset + 16) is None
    assert change(grid, rows, offset + 10, False) == (None, target)
    assert change(grid, rows, offset + 10, True) == ([], target)


def test_short_jump_and_multiple_builds():
    rows = sequence(("build", 32), ("break", 8), ("drop", 64),
                    ("build", 32), ("break", 16), ("drop", 16))
    first, second = candidates(rows, .5)
    assert second["start"] == 52
    assert change(dict(beat_len=.5), rows, 16, False) == ([second], second)
    for sec in (16, 30, 53):
        assert change(dict(beat_len=.5, build_up=[second, first]), rows, sec, True) == ([first], second)
    assert change(dict(beat_len=.5), rows, 68, False) == (None, None)


def test_no_jump_and_invalid_breaks():
    for kind, beats in (("verse", 4), ("break", 12), ("break", 32)):
        assert not candidates(sequence(("build", 32), (kind, beats), ("drop", 32)), .5)
    assert not candidates(sequence(("build", 32)), .5)


def live():
    rows = sequence(("build", 32), ("break", 8), ("drop", 32))
    engine = SimpleNamespace(_sec_info=dict(state="ok", sid=7, observed_at=time.perf_counter()),
                             _sec_last_sec=7., _sec_last_song_id=7, running=True,
                             _sec_list=rows, _song_grid_lookup={7: dict(beat_len=.5)})
    return SimpleNamespace(engine=engine, _grid_path_by_sid={})


def test_local_persists_and_rescan_respects_clear():
    win = live()
    class Config(dict):
        save = Mock()
    win.cfg = Config(music_library=["a"], music_meta={"a": dict(grid={}, song_id=7)})
    win._grid_path_by_sid = {7: "a"}
    edit_current(win)
    row = win.cfg["music_meta"]["a"]
    assert row["build_up"] == dict(start=0, beats=32)
    assert row["grid"]["build_origin"] == "manual"
    edit_current(win, True)
    cleared = win.cfg["music_meta"]["a"]
    assert not markers(merge_scan(cleared, dict(row, grid=dict(build_origin="auto"))))
    assert not imported_lib.performance_marker_count("a", cleared, {7: row["build_up"]}, {})
    assert win.cfg.save.call_count == 2
    win.engine._sec_info["observed_at"] -= 3
    edit_current(win)
    assert win.cfg.save.call_count == 2


def test_imported_reopen(tmp_path, monkeypatch):
    root = str(tmp_path)
    monkeypatch.setattr("config.app_base_dir", lambda: root)
    db = imported_lib.open_meta(root)
    try:
        db.execute("INSERT INTO songs(song_id,grid) VALUES(7,?)",
                   (imported_lib._j(dict(beat_len=.5, anchor=0, src="bt", conf=.9)),))
        db.commit()
    finally:
        db.close()
    win = live()
    edit_current(win)
    assert markers(imported_lib.lookup_grids(root)[7]) == [dict(start=0., beats=32)]
    edit_current(win, True)
    grid = imported_lib.lookup_grids(root)[7]
    assert not markers(grid) and grid["build_origin"] == "manual"
