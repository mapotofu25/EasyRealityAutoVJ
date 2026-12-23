"""Check the 30 Hz producer and sender with the same monotonic timeline."""
import pytest

from engine import _next_30hz_tick
from spout_out import _FrameClock


def test_fractional_timer_has_no_extra_frame_every_100_ticks():
    target, now = 0., 100.
    for i in range(18000):
        cost = (.004, .013, .005, .008, .009)[i % 5]
        target, delay = _next_30hz_tick(target, now, now + cost)
        assert delay >= 1
        now += cost + delay / 1000.
        assert abs(now - (100. + (i + 1)/30.)) < .00051
    assert now == pytest.approx(700., abs=.001)


def test_short_stall_recovers_phase_and_long_stall_rebases():
    target, delay = _next_30hz_tick(10., 10., 10.046)
    assert delay == 1
    target, delay = _next_30hz_tick(target, 10.047, 10.053)
    assert delay == 19
    target, delay = _next_30hz_tick(target, 11., 11.005)
    assert target == pytest.approx(11+1/30)
    assert delay == 28
    target, delay = _next_30hz_tick(target, target, target+.5)
    assert delay == 1
    target, delay = _next_30hz_tick(target, target+.001, target+.004)
    assert delay == 29


def test_live_sender_absorbs_single_late_read_without_resending():
    clock = _FrameClock(live=True)
    starts = []
    for frame in range(80):
        available = 10. + frame/30. + (.041 if frame == 16 else .005)
        ready = max(available, starts[-1] if starts else 0.)
        starts.append(ready + clock.delay(ready,30))
    assert starts[0] == pytest.approx(10.055)
    assert all(b-a == pytest.approx(1/30) for a,b in zip(starts,starts[1:]))
    assert clock.delay(15., 60) == pytest.approx(1/60)
    assert clock.delay(20., 0) == 0


def test_previous_pack_read_precedes_new_dma():
    from gpu_stage_mgl import SceneStage
    from types import SimpleNamespace
    events = []
    class Buffer:
        size = 4
        def read_into(self, target):
            events.append("read")
            target[:] = b"abcd"
    class Frame:
        def read_into(self, buf, **options):
            events.append("submit")
    stage = SimpleNamespace(_pack_buffers=[Buffer(), Buffer()], _pack_time=0.,
                            _pack_key=None, _pack_disabled=False)
    target = bytearray(4)
    assert not SceneStage._read_pixels(stage, Frame(), target, "A")
    assert SceneStage._read_pixels(stage, Frame(), target, "A")
    assert events == ["submit", "read", "submit"]
    assert target == b"abcd"


def test_late_upload_has_no_short_send_burst():
    clock = _FrameClock(live=True)
    clock.delay(10., 30)
    clock.last_start = 10.078
    assert clock.delay(10.082,30) == pytest.approx(.021)


def test_keep_only_timely_continuous_jobs():
    from gpu_render_proc import _keep_live_job
    screen = dict(pipeline="main", spout="main", send_fps=30)
    job = dict(submitted=1., screens=[screen])
    assert _keep_live_job(job, 1.037)
    assert not _keep_live_job(job, 1.05)
    for change in (dict(blackout=True),dict(pipeline=None),dict(send_fps=60),dict(spout="")):
        assert not _keep_live_job(dict(job, screens=[dict(screen, **change)]), 1.02)
    assert not _keep_live_job("STOP", 1.02)


def test_live_reprime_only_on_long_pause():
    clock = _FrameClock(live=True)
    clock.delay(10., 30)
    assert clock.delay(11., 30) == pytest.approx(.050)
    assert clock.delay(11.05, 30) == pytest.approx(1/30)
    assert clock.delay(11.5, 30, backlog=True) == 0.
    clock.delay(12., 60)
    assert clock.delay(13., 60) == 0.


@pytest.mark.parametrize("source_alpha", [True, False])
@pytest.mark.parametrize("dest_alpha", [True, False])
def test_wide_copy_matches_qt_with_padded_source(source_alpha, dest_alpha):
    from engine import AutoVJEngine, QColor, QImage, QPainter
    def fmt(alpha):
        return QImage.Format_ARGB32_Premultiplied if alpha else QImage.Format_RGB32
    data = bytearray(80 * 5)
    src = QImage(data, 13, 5, 80, fmt(source_alpha))
    src.fill(QColor(140, 60, 20, 128))
    src.setPixelColor(0, 4, QColor(40, 20, 50, 20))
    dst = QImage(2601, 9, fmt(dest_alpha))
    dst.fill(QColor(21, 71, 51))
    expected = dst.copy()
    painter = QPainter(expected)
    painter.setCompositionMode(QPainter.CompositionMode_Source)
    painter.drawImage(2588, 4, src)
    painter.end()
    assert AutoVJEngine._blit_1to1(dst, 2588, 4, src)
    assert bytes(dst.constBits()) == bytes(expected.constBits())
    assert not AutoVJEngine._blit_1to1(dst, 2589, 4, src)


def test_wide_preview_is_independent_of_output():
    from engine import AutoVJEngine, QColor, QImage
    from types import SimpleNamespace
    frame = QImage(3200, 120, QImage.Format_ARGB32_Premultiplied)
    frame.fill(QColor(50, 70, 110, 128))
    preview = AutoVJEngine._gui_scaled(SimpleNamespace(_gui_max_w=320), frame)
    assert (preview.width(), preview.height()) == (320, 12)
    assert preview.pixel(20, 6) == frame.pixel(200, 60)
    preview.fill(0)
    assert frame.pixel(200, 60) != 0


def test_driver_copy_failure_keeps_previous_frame():
    from gpu_stage_mgl import SceneStage
    from types import SimpleNamespace
    def copy(target):
        target[:] = b"safe"
    buf = SimpleNamespace(size=4, read_into=copy)
    stage = SimpleNamespace(_pack_buffers=[buf, buf], _pack_time=0.,
                            _pack_key=None, _pack_disabled=False,
                            _pack_reader=lambda previous, target: False)
    fbo = SimpleNamespace(read_into=lambda dest, **kwargs: None)
    target = bytearray(4)
    assert not SceneStage._read_pixels(stage, fbo, target, "A")
    assert SceneStage._read_pixels(stage, fbo, target, "A")
    assert target == b"safe" and stage._pack_reader is None


def test_combined_preview_uses_owned_snapshot_and_never_stalls_a_display():
    from engine import AutoVJEngine, QImage
    from types import SimpleNamespace
    from threading import Event
    release = Event()
    frames = []
    def resize(frame):
        assert release.wait(timeout=3)
        return AutoVJEngine._gui_scaled(host, frame)
    def publish(frame, **kw):
        frames.append((frame.width(), frame.pixel(0, 0)))
        return True
    host = SimpleNamespace(_gui_max_w=320, _single_out_full=False, running=True,
                           _display_route_ids=set(), blackout=False, freeze=False,
                           _gui_scaled=resize, _plan_rev_ready=1, _publish_gui_frame=publish,
                           cfg={"perf": {"render_fps": 30}})
    frame = QImage(3200, 120, QImage.Format_RGB32)
    frame.fill(0xff113355)
    emit = AutoVJEngine._publish_combined_preview
    try:
        assert not emit(host, frame)
        first = host._wide_preview
        frame.fill(0xff123456)
        assert not emit(host, frame)
        assert host._wide_preview is first
        release.set()
        first.result(timeout=3)
        import time
        host._wide_preview_time = time.perf_counter()
        assert emit(host, frame)
        assert frames == [(320, 0xff113355)]
        host._single_out_full = True
        assert emit(host, frame)
        assert frames[-1] == (3200, 0xff123456)
    finally:
        release.set()
        host._wide_worker.shutdown()


def test_sdk_block_does_not_cause_back_to_back_publications():
    clock = _FrameClock(live=True)
    clock.delay(10., 30)
    clock.sent(10.05, 10.122)
    assert clock.delay(10.123, 30, backlog=True) == pytest.approx(.55 / 30 - .001)
