# -*- coding: utf-8 -*-
"""倍频修正（BPM ×½ / ×2）单元测试。

朋友提交（c58e6fe）的原测试挂在被移除的敲拍/混合拍钟（`tap_tempo`）上；本分支
只保留「把自动识别的原始 BPM 折算到常用范围」这一层，因此这里改成：
  * `OctaveCorrection` / `bpm_range` 的纯逻辑（原样保留）
  * 引擎级 `Engine._octave_snapshot` / `Engine.request_octave` 的接入行为
"""
import math
from types import MethodType

import pytest

from tempo_octave import OctaveCorrection, bpm_range


@pytest.mark.parametrize("bpm,expected,factor", [(70, 140, 2), (140, 140, 1), (280, 140, .5),
                                               (200, 100, .5), (220, 110, .5), (190, 190, 1),
                                               (40, 40, 1), (300, 150, .5)])
def test_only_original_half_or_double_is_used(bpm, expected, factor):
    correction = OctaveCorrection()
    assert correction.update(bpm, 100, 180, 0) == expected
    assert correction.factor == factor
    for index in range(50):
        assert correction.update(bpm, 100, 180, index*.1) == expected


@pytest.mark.parametrize("bounds", [(None, 180), (True, 180), (100, math.inf), (math.nan, 180),
                                   (180, 100), (100, 100), (39, 180), (100, 301)])
def test_invalid_saved_ranges_use_safe_defaults(bounds):
    assert bpm_range(*bounds) == (100, 180)


def test_range_edges_are_inclusive_and_small_pitch_changes_do_not_flip_octave():
    correction = OctaveCorrection()
    assert correction.update(200, 100, 200, 0) == 200
    for i in range(1, 30):
        assert correction.update(200 + i % 3, 100, 200, i*.1) >= 200
        assert correction.factor == 1
    # A new octave must persist; a single bad observation cannot halve the show.
    assert correction.update(212, 100, 200, 3) >= 200
    assert correction.pending == .5
    assert correction.update(200, 100, 200, 3.1) == 200
    for i in range(12):
        value = correction.update(212, 100, 200, 4+i*.1)
    assert value == 106 and correction.factor == .5


def test_boundary_buffer_never_exceeds_performance_clock_limits():
    correction = OctaveCorrection()
    assert correction.update(149, 150, 300, 0) == 298
    for i in range(12):
        bpm = correction.update(153, 150, 300, i*.1)
        assert 40 <= bpm <= 300
    assert bpm == 153


# ---- 引擎接入 --------------------------------------------------------------

class _OctaveHost:
    """只带倍频状态的最小宿主：直接借用 `AutoVJEngine` 的两个方法。"""

    def __init__(self, enabled=True, low=100.0, high=180.0):
        from engine import AutoVJEngine
        low, high = bpm_range(low, high)
        self._octave = OctaveCorrection()
        self._octave_cfg = {"enabled": bool(enabled), "low": low, "high": high}
        self._octave_status = {}
        self._octave_snapshot = MethodType(AutoVJEngine._octave_snapshot, self)
        self.request_octave = MethodType(AutoVJEngine.request_octave, self)


def _snap(bpm=280.0, beat_active=True, silent_sec=0.0, **extra):
    snap = {"bpm": bpm, "beat_active": beat_active, "silent_sec": silent_sec,
            "beat_count": 12, "beat_phase": .25}
    snap.update(extra)
    return snap


def test_engine_octave_snapshot_rewrites_bpm_without_touching_audio_snapshot():
    host = _OctaveHost()
    snap = _snap()
    out = host._octave_snapshot(snap)
    # 104 是原始快照：绝不改调用方对象，只返回新的 tick 快照
    assert snap["bpm"] == 280
    assert out["bpm"] == pytest.approx(140)
    assert out["bpm_raw"] == pytest.approx(280)
    assert out["tempo_octave"] == .5
    assert out["tempo_source"] == "octave"
    assert out["beat_count"] == 12 and out["beat_phase"] == .25
    status = host._octave_status
    assert status["enabled"] and status["state"] == "active"
    assert status["raw_bpm"] == pytest.approx(280)
    assert status["effective_bpm"] == pytest.approx(140)
    assert status["factor"] == .5


def test_engine_octave_snapshot_passthrough_when_disabled_or_in_range():
    host = _OctaveHost(enabled=False)
    snap = _snap()
    assert host._octave_snapshot(snap) is snap
    assert host._octave_status["state"] == "off"
    host = _OctaveHost()
    in_range = _snap(bpm=128.0)
    out = host._octave_snapshot(in_range)
    assert out["bpm"] == pytest.approx(128)
    assert out["tempo_octave"] == 1 and out["tempo_source"] == "auto"


def test_engine_octave_snapshot_only_applies_to_unknown_tracks():
    """用户要求：曲库识别到的曲目用预分析 BPM，不做倍频折算。"""
    host = _OctaveHost()
    known = _snap(bpm=280.0, recognized_song_id=2795204168)
    out = host._octave_snapshot(known)
    assert out["bpm"] == pytest.approx(280)          # 原样透传，不折半
    assert host._octave.factor == 1
    assert host._octave_status["state"] == "library"
    assert host._octave_status["song_id"] == 2795204168
    # 曲库曲目结束后换回未知曲目：重新开始折算
    unknown = _snap(bpm=280.0, recognized_song_id=-1)
    out = host._octave_snapshot(unknown)
    assert out["bpm"] == pytest.approx(140)
    assert host._octave_status["state"] == "active"


def test_engine_octave_snapshot_resets_on_silence_and_lost_beats():
    host = _OctaveHost()
    assert host._octave_snapshot(_snap())["bpm"] == pytest.approx(140)
    assert host._octave.factor == .5
    # 长静音（>=2s）：复位，且不再把 0 BPM 写成折算结果
    assert host._octave_snapshot(_snap(bpm=0, silent_sec=5))["bpm"] == 0
    assert host._octave.factor == 1 and host._octave_status["state"] == "waiting"
    # 无鼓点（beat_active=False）：同样复位，保持原始 bpm 不动
    host._octave_snapshot(_snap())
    snap = _snap(bpm=280, beat_active=False)
    assert host._octave_snapshot(snap) is snap
    assert host._octave.factor == 1


def test_engine_octave_pending_state_never_halves_a_show_on_one_bad_window(monkeypatch):
    import engine as engine_mod

    class _Clock:
        """引擎用 `time.perf_counter()` 判断「持续 0.75 秒」；测试里一次性推进。"""

        def __init__(self):
            self.now = 0.0

        def perf_counter(self):
            self.now += .1
            return self.now

    monkeypatch.setattr(engine_mod, "time", _Clock())
    host = _OctaveHost(low=100.0, high=200.0)
    host._octave_snapshot(_snap(bpm=200))
    assert host._octave.factor == 1
    assert host._octave_snapshot(_snap(bpm=212))["bpm"] == pytest.approx(200)
    assert host._octave_status["state"] == "pending"
    for i in range(12):
        out = host._octave_snapshot(_snap(bpm=212))
    assert out["bpm"] == pytest.approx(106) and host._octave.factor == .5


def test_request_octave_clamps_invalid_range_and_resets_when_disabled():
    host = _OctaveHost()
    host.request_octave({"octave_enabled": True, "octave_low": 180, "octave_high": 100})
    assert host._octave_cfg == {"enabled": True, "low": 100.0, "high": 180.0}
    assert host._octave_snapshot(_snap())["bpm"] == pytest.approx(140)
    host.request_octave({"octave_enabled": False, "octave_low": 100, "octave_high": 180})
    assert host._octave_cfg["enabled"] is False
    assert host._octave.factor == 1 and host._octave_status["state"] == "off"
    assert host._octave_snapshot(_snap())["bpm"] == pytest.approx(280)
