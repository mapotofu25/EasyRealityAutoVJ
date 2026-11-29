"""Actual codecs, alpha, non-ASCII paths and bounded sampling."""
from pathlib import Path

import av
import numpy as np
import pytest
from PySide6.QtGui import QImage

import thumbnail_generation as generation


def make_video(path, codec, pixel_format, *, alpha=False, blank=False):
    with av.open(str(path), "w") as container:
        stream = container.add_stream(codec, rate=30)
        stream.width, stream.height, stream.pix_fmt = 360, 200, pixel_format
        stream.codec_context.thread_count = 1
        for index in range(60):
            pixels = np.empty((200, 360, 4), dtype=np.uint8)
            pixels[:] = (30, 150, 70, 110 if alpha else 255)
            pixels[:, 180:, :3] = (170, 40, 90)
            if blank and not 5 <= index <= 12:
                pixels[..., :3] = 0
            for packet in stream.encode(av.VideoFrame.from_ndarray(pixels, format="rgba")):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)


class ContainerProbe:
    def __init__(self, container, stats, *, unseekable=False):
        self.container, self.stats, self.unseekable = container, stats, unseekable

    def __getattr__(self, name):
        return getattr(self.container, name)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.stats["threads"] = self.container.streams.video[0].codec_context.thread_count
        self.container.close()
        self.stats["closed"] = True

    def seek(self, *args, **kwargs):
        assert kwargs["any_frame"] is False
        self.stats["seeks"] += 1
        if self.unseekable:
            raise OSError("unseekable fixture")
        return self.container.seek(*args, **kwargs)

    def decode(self, *args, **kwargs):
        for frame in self.container.decode(*args, **kwargs):
            self.stats["frames"] += 1
            yield frame


def instrument(monkeypatch, *, unseekable=False):
    original = av.open
    stats = dict(opens=0, seeks=0, frames=0, closed=False)

    def open_container(*args, **kwargs):
        stats["opens"] += 1
        assert kwargs["metadata_errors"] == "replace"
        return ContainerProbe(original(*args, **kwargs), stats, unseekable=unseekable)

    monkeypatch.setattr(generation.av, "open", open_container)
    return stats


@pytest.mark.parametrize("codec,format,extension,alpha", [
    ("qtrle", "argb", ".mov", True),
    ("ffv1", "bgra", ".mkv", True),
    ("ffv1", "bgra", ".mkv", False),
    ("libx264", "yuv420p", ".mp4", False),
])
def test_real_codecs_preserve_alpha_aspect_and_use_one_container(tmp_path, monkeypatch,
                                                               codec, format, extension, alpha):
    source = tmp_path / ("中文 素材" + extension)
    make_video(source, codec, format, alpha=alpha)
    original = source.read_bytes()
    stats = instrument(monkeypatch)
    jpg, png = str(tmp_path / "out.jpg"), str(tmp_path / "out.png")
    result, duration, has_alpha = generation.save_video_thumbnail(str(source), jpg, png)
    assert has_alpha is alpha
    assert result == (png if alpha else jpg)
    assert duration == pytest.approx(2, abs=.1)
    image = QImage(result)
    assert (image.width(), image.height()) == (320, 178)
    assert image.hasAlphaChannel() is alpha
    if alpha:
        assert image.pixelColor(0, 0).alpha() == pytest.approx(110, abs=1)
    assert stats["opens"] == 1 and stats["seeks"] == 3
    assert stats["closed"] and stats["threads"] == 1
    assert source.read_bytes() == original
    assert not Path(str(source) + ".eravjmeta").exists()


def test_blank_primary_points_use_wider_search(tmp_path, monkeypatch):
    source = tmp_path / "blank-middle.mkv"
    make_video(source, "ffv1", "bgra", blank=True)
    stats = instrument(monkeypatch)
    pixels, _, _ = generation.video_thumbnail(str(source))
    assert float(pixels[..., :3].mean()) > 20
    assert stats["seeks"] == 15
    assert stats["closed"]


def test_broken_seek_falls_back_without_decoding_whole_clip(tmp_path, monkeypatch):
    source = tmp_path / "no-index.mp4"
    make_video(source, "libx264", "yuv420p")
    stats = instrument(monkeypatch, unseekable=True)
    pixels, _, alpha = generation.video_thumbnail(str(source))
    assert not alpha and pixels.shape == (178, 320, 4)
    assert stats["frames"] <= generation.ALPHA_SCAN_FRAMES
    assert stats["closed"]


@pytest.mark.parametrize("pixel_format", ["yuv420p", "yuva420p"])
@pytest.mark.parametrize("color_range", [0, 1, 2])
def test_ycgco_conversion_preserves_colours_alpha_and_padded_planes(pixel_format, color_range):
    frame = av.VideoFrame(34, 18, pixel_format)
    frame.colorspace, frame.color_range = 8, color_range
    # Encode RGB (192, 64, 32) using the YCgCo matrix, not a BT.709 matrix.
    y, cg, co = 88, -24, 80
    if color_range != 2:
        y, cg, co = 16 + y * 219 / 255, cg * 224 / 255, co * 224 / 255
    for plane, value in zip(frame.planes, (round(y), round(cg + 128), round(co + 128), 110)):
        data = np.zeros((plane.height, plane.line_size), dtype=np.uint8)
        data[:, :plane.width] = value
        plane.update(data)
    with pytest.raises(av.error.FFmpegError):
        frame.reformat(width=17, height=9, format="bgra")
    pixels = generation._frame_bgra(frame, 17, 9)
    np.testing.assert_allclose(pixels[0, 0, :3], (32, 64, 192), atol=2)
    assert np.all(pixels[..., 3] == (110 if pixel_format == "yuva420p" else 255))
    if pixel_format == "yuva420p":
        assert generation._frame_has_alpha(frame)
        plane = frame.planes[3]
        data = np.zeros((plane.height, plane.line_size), dtype=np.uint8)
        data[:, :plane.width] = 255
        plane.update(data)
        assert not generation._frame_has_alpha(frame)  # Padding must not count as transparency.


def test_ycgco_alpha_probe_checks_original_resolution():
    frame = av.VideoFrame(640, 360, "yuva420p")
    frame.colorspace = 8
    for plane, value in zip(frame.planes, (126, 128, 128, 255)):
        plane.update(bytes([value]) * plane.buffer_size)
    alpha = np.full((360, frame.planes[3].line_size), 255, dtype=np.uint8)
    alpha[1, 1] = 254  # Disappears when reduced, still requires a transparent PNG.
    frame.planes[3].update(alpha)
    assert generation._frame_bgra(frame, 320, 180)[..., 3].min() == 255
    assert generation._frame_has_alpha(frame)
