"""OpenCV 读不了的编码要自动换 PyAV 播放，而不是一直没有画面。"""
import os
import sys
import time

import av
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
import media_manager as mm  # noqa: E402


def test_png_mov_without_alpha_is_shown(tmp_path):
    path = str(tmp_path / "png_rgb.mov")
    picture = np.zeros((120, 160, 3), np.uint8)
    picture[:, :80] = (220, 40, 20)
    picture[:, 80:] = (20, 60, 200)
    with av.open(path, "w") as out:
        stream = out.add_stream("png", rate=30)
        stream.width, stream.height, stream.pix_fmt = 160, 120, "rgb24"
        for _ in range(15):
            out.mux(stream.encode(av.VideoFrame.from_ndarray(picture, format="rgb24")))
        out.mux(stream.encode(None))

    player = mm.VideoPlayer(path)
    try:
        player.set_active(True)
        end = time.time() + 15
        while player.current() is None and time.time() < end:
            time.sleep(0.02)
        image = player.current()
        assert image is not None
        left, right = image.pixelColor(40, 60), image.pixelColor(120, 60)
        assert (left.red(), left.green(), left.blue()) == (220, 40, 20)
        assert (right.red(), right.green(), right.blue()) == (20, 60, 200)
    finally:
        player.close()
