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
