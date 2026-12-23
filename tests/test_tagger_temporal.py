import cv2
import numpy as np
import pytest

import tagger
from tagger import Tagger, auto_roles
from tags_def import DYNAMIC_HIGH, DYNAMIC_LOW, DYNAMIC_MID


def analyze(monkeypatch, frames, fps):
    class Capture:
        def get(self, prop):
            return fps

        def read(self):
            frame = next(frames, None)
            return frame is not None, frame

        def isOpened(self):
            return True

        def release(self):
            pass

    monkeypatch.setattr(tagger, "_open_analysis_capture", lambda *a, **kw: Capture())
    return Tagger.analyze_dynamic("fixture.mov", "video", with_coverage=True, with_metrics=True)


@pytest.mark.parametrize("fps", [30, 60])
def test_native_cadence_detects_strobe_between_sparse_samples(monkeypatch, fps):
    frames = (np.full((90, 160, 3), 240 * ((n // (fps // 10)) % 2), np.uint8)
              for n in range(8 * fps))
    motion, flicker, _, _, metrics = analyze(monkeypatch, frames, fps)
    assert motion == DYNAMIC_HIGH and flicker and metrics["flicker"]
    assert metrics["jump_n"] == 79


def test_motion_timebase_matches_double_frame_rate(monkeypatch):
    noise = np.random.default_rng(52).integers(0, 256, (360, 640), dtype=np.uint8)
    tex = cv2.GaussianBlur(noise, (0, 0), 2)
    tex = cv2.normalize(tex, None, 0, 255, cv2.NORM_MINMAX)
    results = []
    for fps in (30, 60):
        frames = (cv2.cvtColor(np.roll(tex, n * (240 // fps), axis=1), cv2.COLOR_GRAY2BGR)
                  for n in range(2 * fps))
        results.append(analyze(monkeypatch, frames, fps)[4])
    for metric in ("diff", "flow75", "frac30", "act_p90"):
        assert results[0][metric] == pytest.approx(results[1][metric], rel=0.01)
    assert all(Tagger.motion_from_metrics(m, "bg") == DYNAMIC_HIGH for m in results)


def test_edge_spanning_thin_grid_is_overlay_while_dark_texture_is_background():
    grid = np.zeros((360, 640, 3), np.uint8)
    grid[:, ::12] = 255
    grid[::32] = 255
    dark = np.random.default_rng(4).integers(4, 16, grid.shape, dtype=np.uint8)
    assert auto_roles(coverage=Tagger.coverage_score(grid))["fg"]
    assert auto_roles(coverage=Tagger.coverage_score(dark))["bg"]
    assert auto_roles(has_alpha=True, coverage=1.0)["fg"]
    assert auto_roles(coverage=Tagger.coverage_score(grid * 0))["fg"]


@pytest.mark.parametrize("first", [0, 1])
def test_coverage_not_locked_to_dark_phase(monkeypatch, first):
    frames = (np.full((90, 160, 3), ((n + first) % 2) * 255, np.uint8) for n in range(60))
    result = analyze(monkeypatch, frames, 60)
    assert result[1] and result[3] == 1.0


@pytest.mark.parametrize("fps,n", [(60, 60), (120, 3)])
def test_equal_brightness_alternating_motion_survives_sampling(monkeypatch, fps, n):
    image = np.zeros((90, 160, 3), np.uint8)
    image[:, 30:60] = 100
    pair = (image, np.roll(image, 30, axis=1))
    frames = (pair[i % 2] for i in range(n))
    result = analyze(monkeypatch, frames, fps)
    assert result[:3] == (DYNAMIC_HIGH, False, 37.5)
    assert Tagger.motion_from_metrics(result[4], "bg") == DYNAMIC_HIGH


@pytest.mark.parametrize("floor", [0, 7, 8, 9, 16])
def test_thin_lines_over_compressed_black(floor):
    image = np.full((90, 160, 3), floor, np.uint8)
    image[::12] = 255
    assert auto_roles(coverage=Tagger.coverage_score(image))["fg"]


@pytest.mark.parametrize("fps", [24, 30, 60])
def test_slow_breathing_is_not_a_strobe(monkeypatch, fps):
    levels = 130 + 80 * np.sin(np.arange(fps * 5) * 2 * np.pi / fps)
    frames = (np.full((90, 160, 3), v, np.uint8) for v in levels)
    assert not analyze(monkeypatch, frames, fps)[1]


@pytest.mark.parametrize("fps", [30, 60])
def test_small_fast_subject_and_slow_subject_are_distinguished(monkeypatch, fps):
    def loop(speed):
        for n in range(fps * 2):
            frame = np.zeros((360, 640, 3), np.uint8)
            x = 45 + round(n * speed / fps)
            cv2.circle(frame, (x, 180), 20, (255, 255, 255), -1)
            yield frame

    slow = analyze(monkeypatch, loop(18), fps)[4]
    fast = analyze(monkeypatch, loop(210), fps)[4]
    assert not fast["flicker"] and fast["diff"] < 3
    assert Tagger.motion_from_metrics(slow, "fg") == DYNAMIC_LOW
    assert Tagger.motion_from_metrics(fast, "fg") == DYNAMIC_MID
    assert Tagger.motion_from_metrics(fast, "bg") == DYNAMIC_LOW
    assert fast["local_speed"] > slow["local_speed"]


def test_single_cut_does_not_count_as_sustained_local_motion(monkeypatch):
    frames = (np.full((90, 160, 3), 100 * (i >= 30), np.uint8) for i in range(60))
    _, flicker, _, _, metrics = analyze(monkeypatch, frames, 30)
    assert not flicker
    assert Tagger.motion_from_metrics(metrics, "fg") == DYNAMIC_LOW
    assert metrics["local_speed"] == 0
