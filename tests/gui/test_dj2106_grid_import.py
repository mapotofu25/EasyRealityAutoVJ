"""Shared local/imported grid trust and DJ2106 library round trips."""
from types import SimpleNamespace
from unittest.mock import Mock

from erlib.format import LibWriter
from erlib.transfer import import_into
import imported_lib as lib


def _grid(**changes):
    grid = dict(src="local", conf=.85, bpm=120., beat_len=.5, anchor=.1, grid_ver=9)
    grid.update(changes)
    return grid


def _package(tmp_path):
    root = tmp_path / "target"
    root.mkdir()
    path = tmp_path / "library.eravjlib"
    sections = [{"t0": 0., "t1": 20., "type": "drop", "energy": .87,
                 "dip_beats": [8, 9], "energy_dips": [[4., 5.]]}]
    grids = {
        1: _grid(section_model="DJ2106"),
        2: _grid(),
        3: _grid(src="bt"),
        4: _grid(src="vdj"),
        5: _grid(conf=.1),
        6: _grid(section_model="DJ2106", conf=.59),
        7: _grid(section_model="DJ2106", beat_len=0),
        8: _grid(section_model="DJ2106", anchor="nan"),
        9: _grid(section_model="DJ2106"),
    }
    with LibWriter(str(path)) as writer:
        for sid, grid in grids.items():
            meta = dict(file_name=f"{sid}.wav", grid=grid, duration=20.,
                        sections=sections, sections_raw=sections,
                        build_up={"start": 1., "beats": 32})
            if sid == 5:
                meta["manual"] = {"bpm_manual": 150., "anchors": [.9]}
            writer.add_song(sid, meta, [(f"hash{sid}", 20)], b"")
    import_into(str(path), str(root), clear_first=True)
    return str(root), sections


def test_grid9_round_trip_does_not_reclassify_legacy_local(tmp_path):
    root, original = _package(tmp_path)
    grids = lib.lookup_grids(root)
    assert set(grids) == {1, 3, 4, 5, 9}
    assert grids[1]["src"] == "local"
    assert grids[5]["beat_len"] == .4 and grids[5]["anchor"] == .9
    sections = lib.lookup_sections(root)
    assert sections[1][0] == original
    assert sections[2][0] == original
    assert sections[2][2]["grid_ver"] == 9


def test_local_grid_precedence_and_explicit_clear(tmp_path, monkeypatch):
    from ui_main import MainWindow
    root, _ = _package(tmp_path)
    monkeypatch.setattr("config.app_base_dir", lambda: root)
    local = {
        "1.wav": dict(song_id=11, grid=_grid(section_model="DJ2106", build_origin="manual")),
        "9.wav": dict(song_id=19, grid=_grid(section_model="DJ2106")),
        "old.wav": dict(song_id=20, grid=_grid()),
        "user.wav": dict(song_id=3, grid=_grid(conf=.1), grid_manual={"bpm_manual": 150.}),
    }
    window = SimpleNamespace(cfg=dict(music_meta=local, music_library=list(local)), engine=Mock())
    MainWindow._inject_song_grids(window)
    grids = window.engine.set_song_grids.call_args.args[0]
    assert set(grids) == {3, 4, 5, 11, 19}
    assert grids[3]["beat_len"] == .4
    assert not grids[11]["build_up"]
    assert grids[19]["build_up"] == {"start": 1., "beats": 32}
    assert 3 not in window.engine.set_song_sections.call_args.args[0]
