import cv2
import numpy as np
import pytest

from engine import Layer
from media_availability import MediaAvailability
from test_missing_media import make_host, media


pytestmark = pytest.mark.gui


def video(path, color):
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 30, (160, 90))
    assert writer.isOpened()
    try:
        for index in range(90):
            frame = np.full((90, 160, 3), color, dtype=np.uint8)
            frame[:8, :8] = index * 2  # Actual changing decoded frames, not a still.
            writer.write(frame)
    finally:
        writer.release()


def test_missing_pool_to_real_frames_then_return_after_complete_loss(tmp_path, qtbot):
    paths = [tmp_path / name for name in ("green.avi", "lost.avi", "blue.avi")]
    video(paths[0], (20, 160, 30))
    video(paths[2], (160, 20, 30))
    clips = [media(path) for path in paths]
    availability = MediaAvailability(clips, interval=.02)
    host = make_host(clips, availability)
    layer = Layer("missing-file playback")
    layer.auto_mode = True
    layer.clips = clips.copy()
    host.layers = [layer]
    players = []
    try:
        qtbot.waitUntil(lambda: all(availability.status(c) is not None for c in clips))
        assert host._switch_layer_to(layer, 0, instant=True)
        green = layer.player
        players.append(green)
        green.set_active(True)
        qtbot.waitUntil(lambda: green._frames >= 3)
        color = green.current().pixelColor(80, 45)
        assert color.green() > 140 and color.blue() < 40
        for _ in range(30):
            assert host._switch_layer_to(layer, 1) is False
            host._do_warm(layer, 1)
        count = green._frames
        qtbot.waitUntil(lambda: green._frames >= count + 3)
        assert layer.player is green and layer.cur == 0

        # Release the Windows decoder handle, then remove its file to model loss.
        # A physical USB unplug is deliberately not performed on production media.
        green.close()
        qtbot.waitUntil(lambda: green.cap is None)
        paths[0].unlink()
        qtbot.waitUntil(lambda: availability.status(clips[0]) is False)
        host._media_watch_at = 0
        host._refresh_auto_layers({"energy": .5})
        assert layer.clips == [clips[2]] and layer.player is not green
        blue = layer.player
        players.append(blue)
        blue.set_active(True)
        qtbot.waitUntil(lambda: blue._frames >= 3)
        color = blue.current().pixelColor(80, 45)
        assert color.blue() > 140 and color.green() < 40

        blue.close()
        qtbot.waitUntil(lambda: blue.cap is None)
        paths[2].unlink()
        qtbot.waitUntil(lambda: availability.status(clips[2]) is False)
        host._media_watch_at = 0
        host._refresh_auto_layers({"energy": .5})
        assert layer.player is None and not layer.clips and not layer.cache
        video(paths[0], (20, 160, 30))
        qtbot.waitUntil(lambda: availability.is_available(clips[0]))
        host._refresh_auto_layers({"energy": .5})
        returned = layer.player
        players.append(returned)
        returned.set_active(True)
        qtbot.waitUntil(lambda: returned._frames >= 3)
        color = returned.current().pixelColor(80, 45)
        assert color.green() > 140 and color.blue() < 40
        assert set(host.library) == {str(path) for path in paths}
    finally:
        availability.close()
        layer.close_all()
        for player in players:
            player.close()
            qtbot.waitUntil(lambda: player.cap is None)
