import pytest

from energy_log import content_speed_from_snap
from engine import content_speed


def test_double_bpm_sources_are_folded_for_video_speed():
    snap = dict(bpm=287.1, lib_bpm=290.0, bpm_anchor=292.1,
                recognized_song_id=898140748, recognized_rate=1.0)
    speed = content_speed(snap)
    assert speed == pytest.approx(145.0 / 128.0, abs=0.01)
    assert speed < 1.2
    assert content_speed_from_snap(snap) == pytest.approx(speed)


def test_recognized_library_bpm_matches_logged_speed():
    snap = dict(bpm=287.1, lib_bpm=142.0, bpm_anchor=290.4,
                recognized_song_id=241236646, recognized_rate=1.0)
    speed = content_speed(snap)
    assert speed == pytest.approx(142.0 / 128.0)
    assert content_speed_from_snap(snap) == pytest.approx(speed)
