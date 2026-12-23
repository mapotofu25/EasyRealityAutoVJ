"""Frame pacing and ownership regressions independent of an installed SDK."""
import pytest
from PySide6.QtGui import QImage
from spout_out import SpoutOut, _FrameClock


def test_deadlines_do_not_accumulate_producer_jitter():
    clock = _FrameClock()
    for i, jitter in enumerate((0, .006, -.004, .012, -.005)):
        now = 10 + i / 30 + jitter
        assert now + clock.delay(now, 30) == pytest.approx(10 + (i + 1) / 30)


def test_resume_and_rate_change():
    clock = _FrameClock()
    clock.delay(1, 30)
    assert clock.delay(2, 30) == 0
    assert clock.delay(2.01, 30) == pytest.approx(1 / 30 - .01)
    assert clock.delay(2.05, 60) == pytest.approx(1 / 60)
    for disabled in (None, 0, -1, "bad"):
        assert clock.delay(3, disabled) == 0


def test_reused_canvas_keeps_queued_pixels_and_drops_oldest(monkeypatch):
    sender = SpoutOut()
    monkeypatch.setattr(sender, "start", lambda: None)
    canvas = QImage(4, 4, QImage.Format_ARGB32_Premultiplied)
    for v in (1, 2, 3):
        canvas.fill(0xff000000 + v)
        assert sender.send_image(canvas)
    canvas.fill(0)
    assert sender._q.qsize() == 2
    assert sender.stats()["dropped"] == 1
    assert [sender._q.get_nowait()[0].pixel(0, 0) for _ in range(2)] == [
        0xff000002, 0xff000003]
    sender.close()
    assert not sender.send_image(canvas)


def test_show_sampling_follows_output_through_standby(monkeypatch):
    from types import SimpleNamespace
    from engine import AutoVJEngine
    import media_manager

    caps = []
    monkeypatch.setattr(media_manager, "set_decode_fps_cap", caps.append)
    host = SimpleNamespace(
        cfg={"perf": {"render_fps": 30}, "output": {"spout_enabled": True}},
        _out_cfg={}, _silent_standby=True, _effective_fps=None, running=True,
        timer=SimpleNamespace(isActive=lambda: False))
    AutoVJEngine._auto_fps_tick(host)
    assert host._effective_fps == 30
    assert caps[-1] == 30
    host._silent_standby = False
    AutoVJEngine._auto_fps_tick(host)
    assert host._effective_fps is None
    assert caps[-1] == 30
    host.cfg["perf"]["render_fps"] = 60
    AutoVJEngine._auto_fps_tick(host)
    assert caps[-1] == 60


def test_recent_real_send_avoids_full_reprime_despite_accumulated_lateness():
    # Main sender, archived run lastm/21376. The previous send had just
    # completed when the ideal timeline fell over three periods behind.
    clock = _FrameClock(live=True)
    clock.delay(44857.500, 30)
    clock.sent(44857.654199, 44857.655970)
    supply = [44857.69764, 44857.73372, 44857.80075]
    sends = []
    for arrival in supply:
        start = arrival + clock.delay(arrival, 30)
        clock.sent(start, start + .001)
        sends.append(start)
    assert sends[0] == pytest.approx(supply[0], rel=0, abs=1e-8)
    assert sends[1] - sends[0] == pytest.approx(.040)
    # The producer's own long gap is real; don't fill it with repeated frames.
    assert sends[2] == pytest.approx(supply[2], rel=0, abs=1e-8)
    assert sends[2] - sends[1] > .060


@pytest.mark.parametrize("backlog", [False, True])
def test_recovery_after_blocked_sdk_preserves_minimum_spacing(backlog):
    clock = _FrameClock(live=True)
    clock.delay(10., 30)
    clock.sent(10.05, 10.20)
    start = 10.20 + clock.delay(10.20, 30, backlog=backlog)
    assert start - 10.20 >= .55 / 30 - 1e-9
    assert start - 10.20 < 1 / 30
    clock.sent(start, start + .001)
    second = start + .001 + clock.delay(start + .001, 30, backlog=True)
    assert .75 / 30 - 1e-9 <= second - start <= .040 + 1e-9


def test_short_gap_rebuilds_playout_buffer_without_permanent_slowdown():
    clock = _FrameClock(live=True)
    clock.delay(1., 30)
    clock.sent(1.196, 1.197)
    starts = []
    for frame in range(60):
        now = 1.23 + frame / 30.
        if starts:
            now = max(now, starts[-1] + .001)
        start = now + clock.delay(now, 30)
        starts.append(start)
        clock.sent(start, start + .001)
    assert all(.025 - 1e-9 <= b - a <= .040 + 1e-9 for a, b in zip(starts, starts[1:]))
    assert starts[-1] == pytest.approx(1.23 + 59 / 30 + .050)
    assert starts[-1] - starts[-2] == pytest.approx(1 / 30)


@pytest.mark.parametrize("fps", [1, 15, 24, 25, 50, 60, 120])
def test_non_30_live_cadence_unchanged(fps):
    clock = _FrameClock(live=True)
    period = 1 / fps
    assert clock.delay(10., fps) == pytest.approx(min(period, 1 / 30))
    for i in range(1, 8):
        now = 10. + i * period
        assert clock.delay(now, fps) == pytest.approx(min(period, 1 / 30))
    assert clock.delay(25., fps) == 0.


def test_two_missing_periods_cannot_leave_live_sender_dry_forever():
    clock = _FrameClock(live=True)
    t = 1.
    clock.delay(t, 30)
    clock.sent(t + .05, t + .051)
    starts = []
    # Two missed input frames. Later arrivals have the correct rate but
    # are now just beyond the old deadline. No individual gap exceeds 100ms.
    for i in range(50):
        arrival = t + (i + 3) / 30.
        now = max(arrival, starts[-1] + .001) if starts else arrival
        start = now + clock.delay(now, 30, backlog=False)
        starts.append(start)
        clock.sent(start, start + .001)
    assert all(.025 - 1e-9 <= b - a <= .040 + 1e-9 for a, b in zip(starts, starts[1:]))
    assert starts[-1] - arrival == pytest.approx(.040)
    assert starts[-1] - starts[-2] == pytest.approx(1 / 30)


def test_backlog_does_not_build_extra_latency():
    clock = _FrameClock(live=True)
    clock.delay(1, 30)
    clock.sent(1.050, 1.051)
    for i in range(40):
        arrival = 1.1 + i / 30.
        assert clock.delay(arrival, 30, backlog=True) == 0
        clock.sent(arrival, arrival + .001)
