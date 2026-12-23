"""ERCUE 1.6 timeline parity using its two-frame variable-delay GIF fixture."""
from base64 import b64decode
from types import SimpleNamespace

import pytest

from cuesheet import CompLayer, CueItem, MediaRef, new_sheet, new_track
from cuesheet_runtime import CueRuntime
from engine import AutoVJEngine
from media_manager import GifPlayer


GIF = ("R0lGODlhEAAQAIEAAP8AAAAAAAAAAAAAACH/C05FVFNDQVBFMi4wAwEAAAAh+QQACgAAACwAAAAAEAAQ"
       "AAAIHQABCBxIsKDBgwgTKlzIsKHDhxAjSpxIsaLFgQEBACH5BAEUAAEALAAAAAAQABAAgQAA/wAAAAAA"
       "AAAAAAgdAAEIHEiwoMGDCBMqXMiwocOHECNKnEixosWBAQEAOw==")


def runtime(path, *, duration=.3, start=.05, stop=.25, speed=2):
    sheet = new_sheet("Test")
    track = new_track("Song", "Artist", 60, 120)
    item = CueItem(item_id="item", clip_id="clip", at_beats=0, end_beats=10,
                   src_in_sec=start, src_out_sec=stop, speed=speed,
                   trans_in="cut", trans_out="cut")
    layer = CompLayer(lyr_id="layer", name="Test", z=0)
    layer.items.append(item)
    track.layers.append(layer)
    sheet.tracks.append(track)
    sheet.media.append(MediaRef(clip_id="clip", name="fallback.GIF", duration_sec=duration))
    return CueRuntime(sheet, track, media_paths={"clip": str(path)})


@pytest.fixture
def gif(tmp_path):
    path = tmp_path / "sample.GiF"
    path.write_bytes(b64decode(GIF))
    player = GifPlayer(str(path))
    assert len(player.frames) == 2
    return player


@pytest.mark.parametrize("gpu", [False, True])
def test_trimmed_gif_matches_ercue_at_speed_and_after_seek(gif, gpu):
    host = SimpleNamespace(_cue_item=lambda *args: None, _get_player=lambda *args: gif)
    layer = SimpleNamespace()
    rt = runtime(gif.path)
    for t, expected in [(0, .05), (.07, .19), (.1, .05), (1.01, .07), (3.06, .17),
                        (1.07, .19), (3.01, .07), (3.07, .19), (.025, .1)]:
        ps = rt.update(t * 2, rate=1.2)[0]
        assert ps.active and not ps.src_ended
        assert ps.play_sec == pytest.approx(expected)
        assert ps.speed == pytest.approx(2.4)
        frame = AutoVJEngine._cue_frame(host, layer, ps, gpu=gpu)
        assert frame.pixelColor(0, 0).red() == (255 if expected < .1 else 0)
    assert not rt.update(10)[0].active


def test_gif_unequal_durations_and_rewind(gif):
    for t, red in [(0, 255), (.04, 255), (.1, 0), (.299, 0), (.3, 255),
                   (.33, 255), (2.55, 0), (.01, 255)]:
        assert gif.cue_frame_at(t).pixelColor(0, 0).red() == red


@pytest.mark.parametrize("path", ["", "sample.GIF"])
def test_later_cycle_start_and_duration_cap(path):
    rt = runtime(path, start=.65, stop=1, speed=.5)
    ps = rt.update(1.2)[0]
    assert ps.play_sec == pytest.approx(.1) and not ps.src_ended


@pytest.mark.parametrize("stop,expected", [(None, .3), (.25, .25), (1., .3)])
def test_video_still_holds_last_frame(stop, expected):
    rt = runtime("clip.mp4", stop=stop)
    ps = rt.update(2)[0]
    assert ps.src_ended and ps.play_sec == pytest.approx(expected)
    assert not rt.update(.01)[0].src_ended


def test_deck_loop_keeps_gif_moving_inside_trim(gif, monkeypatch):
    host = SimpleNamespace(_cue_item=lambda *a: None, _get_player=lambda *a: gif,
                           _dj_loop_active=True)
    layer = SimpleNamespace()
    ps = runtime(gif.path).update(0)[0]
    import engine
    for t, red in [(0, 255), (.04, 0), (.1, 255), (.16, 0)]:
        monkeypatch.setattr(engine, "time", SimpleNamespace(perf_counter=lambda: t))
        assert AutoVJEngine._cue_frame(host, layer, ps).pixelColor(0, 0).red() == red
    host._dj_loop_active = False
    assert AutoVJEngine._cue_frame(host, layer, ps).pixelColor(0, 0).red() == 255
