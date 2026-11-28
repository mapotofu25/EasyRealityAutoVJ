"""Dynamic-analysis contracts: frame differences, optical flow and role classification."""
import cv2
import numpy as np
import pytest

from tagger import Tagger, auto_roles
from tags_def import DYNAMIC_LOW, DYNAMIC_MID, DYNAMIC_HIGH


class Frames:
    def __init__(self, frames):
        self.frames = iter(frames)
        self.released = False

    def isOpened(self):
        return True

    def read(self):
        frame = next(self.frames, None)
        return frame is not None, frame

    def release(self):
        self.released = True


@pytest.mark.parametrize("amplitude,motion,flicker", [
    (0, DYNAMIC_LOW, False), (10, DYNAMIC_MID, False),
    (15, DYNAMIC_MID, False), (16, DYNAMIC_HIGH, True), (255, DYNAMIC_HIGH, True),
])
def test_frame_difference_and_flicker_boundaries(monkeypatch, amplitude, motion, flicker):
    frames = Frames(np.full((180, 320, 3), amplitude if index % 2 else 0, np.uint8)
                    for index in range(40))
    monkeypatch.setattr(cv2, "VideoCapture", lambda *args: frames)
    result = Tagger.analyze_dynamic("fixture.mov", "video", with_coverage=True, with_metrics=True)
    assert result[:3] == (motion, flicker, float(amplitude))
    metrics = result[4]
    assert metrics["frac30"] == (1.0 if amplitude > 30 else 0.0)
    assert metrics["frac45"] == (1.0 if amplitude > 45 else 0.0)
    assert metrics["flash"] == (1.0 if amplitude > 200 else 0.0)
    assert metrics["flow75"] == pytest.approx(0.0, abs=1e-5)
    assert frames.released


def test_static_texture_coverage_and_optical_flow_input_precision(monkeypatch):
    # Non-divisible dimensions exercise fractional area interpolation into the flow image.
    picture = np.random.default_rng(415).integers(0, 256, (181, 323, 3), dtype=np.uint8)
    frames = Frames([picture] * 12)
    monkeypatch.setattr(cv2, "VideoCapture", lambda *args: frames)
    original = cv2.calcOpticalFlowFarneback
    checked = []
    def flow(previous, current, *args):
        assert previous.dtype == current.dtype == np.float32
        assert current.shape == (90, 160)
        assert np.any(current != np.floor(current))
        checked.append(True)
        return original(previous, current, *args)
    monkeypatch.setattr(cv2, "calcOpticalFlowFarneback", flow)
    result = Tagger.analyze_dynamic("texture.mov", "video", with_coverage=True, with_metrics=True)
    assert result[:3] == (DYNAMIC_LOW, False, 0.0)
    assert result[3] == 1.0 and checked
    assert auto_roles("video", False, result[3]) == {"fg": False, "bg": True}
    assert auto_roles("video", True, result[3]) == {"fg": True, "bg": False}


@pytest.mark.parametrize("count", [0, 1, 2])
def test_incomplete_video_does_not_become_successful_analysis(monkeypatch, count):
    frames = Frames([np.zeros((32, 32, 3), np.uint8)] * count)
    monkeypatch.setattr(cv2, "VideoCapture", lambda *args: frames)
    assert Tagger.analyze_dynamic("short.mov", "video", with_metrics=True) == ("", False, -1.0, None, {})
    assert frames.released


def test_scan_frame_limit_and_image_skip(monkeypatch):
    frames = Frames(np.zeros((16, 16, 3), np.uint8) for _ in range(1502))
    monkeypatch.setattr(cv2, "VideoCapture", lambda *args: frames)
    monkeypatch.setattr(cv2, "calcOpticalFlowFarneback", lambda *args: np.zeros((90, 160, 2)))
    result = Tagger.analyze_dynamic("loop.mov", "video")
    assert result == (DYNAMIC_LOW, False, 0.0)
    assert len(list(frames.frames)) == 2 and frames.released
    assert Tagger.analyze_dynamic("still.png", "image") == ("", False, -1.0)


@pytest.mark.parametrize("failure", ["not_opened", "exception", "missing_property"])
def test_decoder_limit_falls_back_without_changing_global_threads(monkeypatch, failure, caplog):
    from tagger import _open_analysis_capture
    rejected, working = Frames([]), Frames([])
    rejected.isOpened = lambda: False
    calls = []
    def capture(*args):
        calls.append(args)
        if len(args) == 1:
            return working
        if failure == "exception":
            raise cv2.error("unsupported decoder parameters")
        return rejected
    monkeypatch.setattr(cv2, "VideoCapture", capture)
    if failure == "missing_property":
        monkeypatch.delattr(cv2, "CAP_PROP_N_THREADS")
    threads = cv2.getNumThreads()
    with caplog.at_level("DEBUG", logger="tagger"):
        assert _open_analysis_capture("fixture.mov") is working
    assert calls[-1] == ("fixture.mov",)
    assert cv2.getNumThreads() == threads
    if failure != "missing_property":
        assert calls[0] == ("fixture.mov", cv2.CAP_FFMPEG, [cv2.CAP_PROP_N_THREADS, 1])
        assert "fixture.mov" in caplog.text
        assert rejected.released == (failure == "not_opened")


@pytest.mark.parametrize("opened", [False, True])
def test_failed_analysis_releases_capture(monkeypatch, opened):
    frames = Frames([])
    frames.isOpened = lambda: opened
    def read():
        raise RuntimeError("read interrupted")
    frames.read = read
    monkeypatch.setattr(cv2, "VideoCapture", lambda *args: frames)
    if opened:
        with pytest.raises(RuntimeError, match="read interrupted"):
            Tagger.analyze_dynamic("broken.mov", "video")
    else:
        assert Tagger.analyze_dynamic("broken.mov", "video")[2] == -1.0
    assert frames.released


@pytest.mark.parametrize("codec,pixel_format,extension", [
    ("libx264", "yuv420p", ".mp4"), ("qtrle", "argb", ".mov"), ("ffv1", "bgra", ".mkv"),
])
def test_real_decoder_budget_preserves_analysis(tmp_path, monkeypatch, codec, pixel_format, extension):
    import tagger
    from tests.test_thumbnail_generation import make_video
    source = tmp_path / ("中文 分析" + extension)
    make_video(source, codec, pixel_format, alpha=True)
    original = source.read_bytes()
    threads = cv2.getNumThreads()
    cap = tagger._open_analysis_capture(str(source))
    try:
        assert cap.isOpened() and cap.get(cv2.CAP_PROP_N_THREADS) == 1
    finally:
        cap.release()
    bounded = Tagger.analyze_dynamic(str(source), "video", with_coverage=True, with_metrics=True)
    monkeypatch.setattr(tagger, "_open_analysis_capture", cv2.VideoCapture)
    default = Tagger.analyze_dynamic(str(source), "video", with_coverage=True, with_metrics=True)
    assert bounded == default and bounded[2] == 0.0
    assert cv2.getNumThreads() == threads
    assert source.read_bytes() == original
