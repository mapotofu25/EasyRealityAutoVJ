"""AVJ playback contracts for CUE V1 exports."""
import json
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock
import zipfile

import pytest
import cuesheet as cs
from cuesheet_runtime import CueRuntime
from engine import AutoVJEngine
from media_manager import _source_fps
from audio_engine import fp_lock_gate


def test_cold_bind_prefers_package_then_explicit_relink(tmp_path):
    pkg = tmp_path / "show.ercue"
    external = tmp_path / "clip.mp4"
    external.write_bytes(b"external")
    with zipfile.ZipFile(pkg, "w") as z:
        z.writestr("cuesheet.json", json.dumps({"format_version": 1, "tracks": [],
            "media": [{"name": external.name, "clip_id": "c1", "embedded": True}]}))
        z.writestr("media/clip.mp4", b"embedded")
    cs.load(str(pkg), meta_only=True)
    cs.load(str(pkg), resolve_embedded=False)
    assert not Path(str(pkg) + ".media").exists()
    for _ in range(2):
        _, info = cs.load(str(pkg), media_dir=str(tmp_path))
        assert Path(info["present_media"]["c1"]).read_bytes() == b"embedded"
        _, info = cs.load(str(pkg), media_overrides={external.name: str(external)})
        assert info["present_media"]["c1"] == str(external)
    assert external.read_bytes() == b"external"


@pytest.mark.parametrize("bpm", [90, 120, 184.6])
def test_preload_uses_media_seconds_and_does_not_change_the_timeline(bpm):
    sheet = cs.new_sheet("demo")
    track = cs.new_track("Song", "", 26, bpm)
    bl = 60 / bpm
    layer = cs.CompLayer(lyr_id="1", name="test", z=0)
    layer.items.append(cs.CueItem(item_id="a", clip_id="a", at_beats=8/bl,
                                  end_beats=20/bl, src_in_sec=2))
    track.layers.append(layer)
    rt = CueRuntime(sheet, track, {"a": "clip.mp4"})
    assert not list(rt.upcoming(6 / bl))
    state = NS(rt=rt, tick_pos=7 / bl, policy=NS(seek_enabled=lambda item: True))
    pl = Mock()
    host = NS(_cue_item=lambda *_: NS(kind="video"), _cue_get_player=lambda *_: pl)
    lay = NS()
    warm = AutoVJEngine._warm_cue_videos
    warm(host, lay, state, {"clip.mp4"})
    pl.warm_up.assert_not_called()
    warm(host, lay, state, set())
    warm(host, lay, state, set())
    pl.warm_up.assert_called_once()
    pl.seek.assert_called_once_with(2)
    assert not rt.update(7 / bl)[0].active
    assert rt.update(8 / bl)[0].active
    assert not rt.update(20 / bl)[0].active
    state.policy.seek_enabled = lambda item: False
    pl.reset_mock()
    warm(host, NS(), state, set())
    pl.seek.assert_not_called()


@pytest.mark.parametrize("fps", [4, 8, 24, 29.97, 60])
def test_cue_preserves_source_rate(fps):
    assert _source_fps(fps, True) == fps
    assert _source_fps(fps, False) == max(fps, 10)
    assert _source_fps(0, True) == 30


def test_low_vote_candidate_cannot_lock_by_total_alone():
    assert not fp_lock_gate(1, 3, 2000, 0, 0, 1.0)


@pytest.mark.parametrize("source", ["dj", "fp"])
def test_source_bpm_does_not_move_cue_fades(source):
    from config import Config
    from engine import Layer
    e = AutoVJEngine(Config(), NS(), {})
    lay = Layer("timeline")
    e.layers = [lay]
    sheet = cs.new_sheet("timeline")
    track = cs.new_track("demo", "", 26, 120.05)
    layer = cs.CompLayer(lyr_id="1", name="fade", z=0)
    scale = track.identity.bpm / 60
    layer.items.append(cs.CueItem(item_id="a", clip_id="a", at_beats=10 * scale,
                                  end_beats=15 * scale, trans_in_beats=2 * scale,
                                  trans_out_beats=2 * scale))
    track.layers.append(layer)
    sheet.tracks.append(track)
    assert e.set_cue_sheet(sheet, {"a": "logo.png"}, track=track, layer=lay)
    try:
        runs = []
        for bpm in (90, 120, 150, 184.6):
            bl = e._cue_pos_bl = 60 / bpm
            run = []
            for n in range(8 * 30, 16 * 30):
                e.set_cue_position(n / 30 / bl, src=source)
                e._cuesheet_tick({"dj_active": source == "dj"})
                run.append(tuple(round(ps.alpha, 5) for ps in lay.cs_states if ps.active))
            assert not run[0] and not run[-1]
            assert (1.0,) in run and any(row and 0 < row[0] < 1 for row in run)
            runs.append(run)
        assert all(run == runs[0] for run in runs)
    finally:
        e.clear_cue_sheet(layer=lay)
