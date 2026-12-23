from types import SimpleNamespace

import numpy as np

from engine import AutoVJEngine
import postprocess


def test_song_guard_blocks_duplicate_switch_after_song_change():
    host = SimpleNamespace(_deferred_sw={"pending": object()})
    snap = {"recognized_song_id": 100}
    assert not AutoVJEngine._song_guard_tick(host, snap, now=10.0)
    assert not AutoVJEngine._song_guard_tick(host, snap, now=10.1)

    snap["recognized_song_id"] = 200
    assert AutoVJEngine._song_guard_tick(host, snap, now=10.2)
    assert host._song_guard_sid == 200
    assert host._song_guard_n == 1
    assert host._deferred_sw == {}
    assert AutoVJEngine._song_guard_tick(host, snap, now=10.9)
    assert not AutoVJEngine._song_guard_tick(host, snap, now=11.0)

    # Brief recognition loss (-1) must not count as another song switch.
    assert not AutoVJEngine._song_guard_tick(host, {"recognized_song_id": -1}, now=11.1)
    assert AutoVJEngine._song_guard_tick(host, {"recognized_song_id": 300}, now=11.2)
    assert host._song_guard_n == 2

    # VirtualDJ route replacement (new deck/track revision) also arms the guard
    # even when the resolved song id has not changed yet.
    route = object()
    assert not AutoVJEngine._song_guard_tick(
        host, {"recognized_song_id": 300, "dj_route": route}, now=12.2)
    assert host._song_guard_route is route
    assert AutoVJEngine._song_guard_tick(
        host, {"recognized_song_id": 300, "dj_route": object()}, now=12.3)
    assert host._song_guard_n == 3


def test_lens_distortion_reuses_map_cache():
    postprocess._LENS_MAPS.clear()
    frame = np.zeros((48, 64, 3), np.uint8)
    a = postprocess.fx_lens_distortion(frame, 0.5)
    b = postprocess.fx_lens_distortion(frame, 0.5)
    assert len(postprocess._LENS_MAPS) == 1
    np.testing.assert_array_equal(a, b)
    postprocess.fx_lens_distortion(frame, 0.6)
    assert len(postprocess._LENS_MAPS) == 2
