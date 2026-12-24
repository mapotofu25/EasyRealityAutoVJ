import time

import av
import numpy as np
import pytest

import media_manager as mm

pytestmark = pytest.mark.gui


@pytest.fixture
def clip(tmp_path):
    path = tmp_path / "timeline.mkv"
    with av.open(str(path), "w") as container:
        stream = container.add_stream("ffv1", rate=30)
        stream.width, stream.height, stream.pix_fmt = 160, 90, "bgra"
        for index in range(240):
            pixels = np.empty((90, 160, 4), dtype=np.uint8)
            pixels[:] = (index % 240, 70, 150, 100)
            for packet in stream.encode(av.VideoFrame.from_ndarray(pixels, format="rgba")):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)
    return path


@pytest.mark.parametrize("player_type", [mm.VideoPlayer, mm.AvAlphaPlayer, mm.GpuDxvPlayer])
def test_live_cap_speed_seek_pause_and_loop(clip, player_type, qtbot):
    mm.set_decode_fps_cap(15)
    player = (player_type(str(clip)) if player_type is mm.VideoPlayer
              else player_type(str(clip), av))
    try:
        player.set_active(True)
        qtbot.waitUntil(lambda: player._frames >= 3, timeout=5000)
        for cap, speed in ((15, 1), (0, 1), (15, 1), (5, 1), (0, 1), (15, 2)):
            player.set_speed(speed)
            mm.set_decode_fps_cap(cap)
            qtbot.wait(150)
            start, frames, position = time.perf_counter(), player._frames, player.position()
            # Windows scheduling jitter is a larger share of the window at 2x.
            qtbot.wait(1400 if speed > 1 else 700)
            elapsed = time.perf_counter() - start
            rate = (player._frames - frames) / elapsed
            assert abs(rate - (min(30 * speed, cap) if cap else 30 * speed)) < 5, (cap, speed, rate)
            assert abs((player.position() - position) / elapsed - speed) < .4, (cap, speed, rate)
            if player_type is mm.AvAlphaPlayer:
                assert player.current().hasAlphaChannel()
        player.set_speed(1)
        assert player.seek(1)
        qtbot.waitUntil(lambda: 1 <= player.position() < 1.5, timeout=2000)
        player.set_active(False)
        qtbot.wait(150)
        frames = player._frames
        qtbot.wait(200)
        assert player._frames == frames
        player.set_active(True)
        qtbot.waitUntil(lambda: player._frames > frames, timeout=1000)
        assert player.seek(7.8)
        qtbot.waitUntil(lambda: player.position() < 1, timeout=2500)
        assert not player._ended
    finally:
        player.close()
        mm.set_decode_fps_cap(0)
        qtbot.waitUntil(lambda: (getattr(player, "cap", None) is None
                                and getattr(player, "c", None) is None), timeout=3000)


def h264(path, size, frames=90, **options):
    with av.open(str(path), "w") as container:
        stream = container.add_stream("libx264", rate=30, options=options)
        (stream.width, stream.height), stream.pix_fmt = size, "yuv420p"
        pixels = np.full((size[1], size[0], 3), (200, 40, 90), dtype=np.uint8)
        for index in range(frames):
            for packet in stream.encode(av.VideoFrame.from_ndarray(pixels, format="bgr24")):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)
    return str(path)


@pytest.mark.parametrize("gpu", [False, True])
def test_large_clip_is_scaled_and_survives_decoder_failure(tmp_path, qtbot, monkeypatch, gpu):
    monkeypatch.setattr(mm, "_GPU_PREF", gpu)
    player = mm.VideoPlayer(h264(tmp_path / "large.mp4", (2560, 1440)))
    try:
        player.set_max_size(1280, 1280)
        player.set_active(True)
        qtbot.waitUntil(lambda: player._frames >= 3, timeout=8000)
        image = player.current()
        assert (image.width(), image.height()) == (1280, 720)
        color = image.pixelColor(640, 360)
        assert np.allclose((color.blue(), color.green(), color.red()), (200, 40, 90), atol=6)
        assert player.seek(2)
        qtbot.waitUntil(lambda: 2 <= player.position() < 2.6, timeout=4000)
        qtbot.waitUntil(lambda: player.position() < 1, timeout=4000)

        # A hardware error while playing must continue in software, not freeze.
        capture = player.cap
        decode, failed = capture._next, []
        def fail_once():
            if capture._hw and not failed:
                failed.append(True)
                raise RuntimeError("device lost")
            return decode()
        monkeypatch.setattr(capture, "_next", fail_once)
        frames = player._frames
        qtbot.waitUntil(lambda: player._frames > frames + 5, timeout=5000)
        assert not capture._hw or not failed
    finally:
        player.close()
        qtbot.waitUntil(lambda: player.cap is None, timeout=3000)


def test_gpu_player_hands_over_nv12_resizes_and_returns_memory_when_idle(tmp_path, qtbot, monkeypatch):
    monkeypatch.setattr(mm, "_GPU_PREF", True)
    monkeypatch.setattr(mm, "_GPU_IDLE_SECS", 0.3)
    player = mm.VideoPlayer(h264(tmp_path / "small.mp4", (640, 360)))
    try:
        player.set_max_size(320, 320)
        player.set_active(True)
        qtbot.waitUntil(lambda: player._frames >= 3, timeout=8000)
        if not isinstance(player.cap, mm._AvVideoCapture):
            pytest.skip("no NVDEC on this machine")
        frame = player.current_gpu()
        assert (frame.w, frame.h) == (320, 180)
        assert player.current() is player.current() or player.current_gpu() is not frame
        player.set_max_size(480, 480)
        qtbot.waitUntil(lambda: player.current_gpu().w == 480, timeout=3000)
        player.set_active(False)
        qtbot.waitUntil(lambda: player.cap._decoder is None, timeout=3000)
        frames = player._frames
        player.set_active(True)
        qtbot.waitUntil(lambda: player._frames > frames + 5, timeout=3000)
        assert player.cap._hw
    finally:
        player.close()
        qtbot.waitUntil(lambda: player.cap is None, timeout=3000)


@pytest.mark.parametrize("codec,suffix,pix_fmt", [
    ("mpeg2video", "mkv", "yuv420p"), ("mpeg4", "mp4", "yuv420p"),
    ("mjpeg", "mov", "yuvj420p"), ("libvpx", "webm", "yuv420p")])
def test_gpu_picture_matches_software_for_older_codecs(tmp_path, monkeypatch, codec, suffix, pix_fmt):
    monkeypatch.setattr(mm, "_GPU_PREF", True)
    path = tmp_path / f"clip.{suffix}"
    pixels = np.zeros((360, 640, 3), dtype=np.uint8)
    pixels[:, :320], pixels[180:, 320:] = (200, 40, 40), (40, 90, 220)
    with av.open(str(path), "w") as container:
        stream = container.add_stream(codec, rate=30)
        stream.width, stream.height, stream.pix_fmt, stream.bit_rate = 640, 360, pix_fmt, 8_000_000
        for _ in range(12):
            container.mux(stream.encode(av.VideoFrame.from_ndarray(pixels).reformat(format=pix_fmt)))
        container.mux(stream.encode())
    capture = mm._AvVideoCapture.open(str(path), lambda: (320, 180))
    if capture is None:
        pytest.skip("no NVDEC on this machine")
    try:
        ok, frame = capture.read()
        assert ok and isinstance(frame, mm.Nv12Frame)
        image = frame.to_image()
        for x, y, expected in ((.25, .5, (200, 40, 40)), (.75, .75, (40, 90, 220)), (.75, .25, (0, 0, 0))):
            got = image.pixelColor(int(image.width() * x), int(image.height() * y)).getRgb()[:3]
            assert max(abs(a - b) for a, b in zip(got, expected)) < 12
    finally:
        capture.release()
