"""Temporal scoring tests using local synthetic clips only."""
import cv2
import numpy as np
import pytest

import tagger
from dynamic_rating import score_from_metrics
from tagger import Tagger
from test_tagger_temporal import analyze


def test_full_scan_includes_late_motion_and_releases_on_cancel(monkeypatch):
    class Source:
        index = 0
        released = False

        def get(self, prop):
            return 30

        def isOpened(self):
            return True

        def read(self):
            if self.index >= 1510:
                return False, None
            self.index += 1
            value = 255 if self.index > 1500 and self.index % 2 else 0
            return True, np.full((16, 16, 3), value, np.uint8)

        def release(self):
            self.released = True

    monkeypatch.setattr(cv2, "calcOpticalFlowFarneback", lambda *a: np.zeros((90, 160, 2)))
    cap = Source()
    monkeypatch.setattr(tagger, "_open_analysis_capture", lambda *a, **kw: cap)
    result = Tagger.analyze_dynamic("test", "video", True, True)
    assert cap.released and result[4]["frames"] == 1510
    assert result[1] and result[4]["jump_n"] == 10
    cap = Source()
    result = Tagger.analyze_dynamic("test", "video", True, True, cancelled=lambda: cap.index >= 20)
    assert cap.released and cap.index == 24
    assert result == ("", False, -1.0, None, {})


def test_sustained_motion_outranks_short_burst_with_same_peak():
    fixed = dict(diff=2, act_p90=26, flow75=2.2, frac30=.1)
    rates = [.1, .25, .5, .75, 1.]
    scores = [score_from_metrics(dict(fixed, motion_duty=value), "bg") for value in rates]
    assert all(b > a for a, b in zip(scores, scores[1:]))
    assert scores[-1] - scores[0] > .12


def test_repeated_pulses_outweigh_one_burst():
    m = dict(diff=0, jump_n=20, jump_rate=2, motion_duty=0)
    assert score_from_metrics(dict(m, pulse_duty=1), "bg") > score_from_metrics(
        dict(m, pulse_duty=.2), "bg") + .1


def test_dim_structured_background_excludes_black_floor():
    panel = np.tile(np.repeat([3, 9], 20), (180, 8)).astype(np.uint8)
    assert tagger.auto_roles(coverage=tagger._coverage_gray(panel))["bg"]
    assert tagger.auto_roles(coverage=tagger._coverage_gray(np.full_like(panel, 7)))["fg"]


@pytest.mark.parametrize("fps", [24, 25, 30])
def test_duplicate_frames_preserve_coverage_and_score(monkeypatch, fps):
    frames = []
    for i in range(31):
        frame = np.zeros((90, 160, 3), np.uint8)
        if i % 10 == 5:
            frame.fill(145)
        cv2.circle(frame, (20 + i * 3, 35), 20, (200, 200, 200), -1)
        frames.append(frame)
    a = analyze(monkeypatch, iter(frames), fps)
    b = analyze(monkeypatch, (frame for frame in frames for _ in range(2)), 2 * fps)
    assert a[3] == b[3]
    assert score_from_metrics(a[4], "fg") == pytest.approx(score_from_metrics(b[4], "fg"), abs=.03)


def test_short_local_sweep_beats_still_frame_without_full_screen_motion(monkeypatch):
    def frames():
        for i in range(60):
            f = np.zeros((180, 320, 3), np.uint8)
            cv2.circle(f, (20 + 6 * min(i, 22), 60), 7, (80, 80, 80), -1)
            yield f
    metrics = analyze(monkeypatch, frames(), 30)[4]
    assert 0.25 < metrics["local_duty"] < .5
    assert metrics["local_speed"] == 0
    assert .2 < score_from_metrics(metrics, "fg") < .6


@pytest.mark.parametrize("missed,expected_read", [({4}, 9), ({4, 5}, 8), ({4, 5, 6}, 4)])
def test_bounded_retry_before_reported_end(monkeypatch, missed, expected_read):
    class Fault:
        calls = 0

        def get(self, prop):
            return 30 if prop == cv2.CAP_PROP_FPS else 10

        def isOpened(self):
            return True

        def release(self):
            pass

        def read(self):
            i = self.calls
            self.calls += 1
            assert self.calls <= 13
            if i in missed or i >= 10:
                return False, None
            return True, np.full((90, 160, 3), i, np.uint8)

    cap = Fault()
    monkeypatch.setattr(tagger, "_open_analysis_capture", lambda *a, **kw: cap)
    *_, metrics = Tagger.analyze_dynamic("local.mov", "video", True, True)
    assert metrics["frames"] == expected_read
    assert metrics["missing_frames"] == 10 - expected_read
    assert cap.calls == (7 if expected_read == 4 else 13)


def test_sparse_frame_rate_compensation_leaves_normal_rates_alone():
    fixed = dict(diff=15, act_p90=25, frac30=.16, flow75=.8, duration_s=2.)
    scores = [score_from_metrics(dict(fixed, frames=fps * 2), "fg") for fps in (12, 15, 24, 30)]
    assert scores[0] < scores[1] < scores[2] == scores[3]
