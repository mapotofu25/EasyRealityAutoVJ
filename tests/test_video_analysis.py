"""Dynamic-analysis contracts: frame differences, optical flow and role classification."""
import cv2
import numpy as np
import pytest

from tagger import Tagger, auto_roles
from tags_def import DYNAMIC_LOW, DYNAMIC_MID, DYNAMIC_HIGH


class Frames:
    def __init__(self, frames):
        data = list(frames)
        self.count = len(data)
        self.frames = iter(data)
        self.released = False

    def get(self, prop):
        return self.count if prop == cv2.CAP_PROP_FRAME_COUNT else 0.0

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


class FpsFrames(Frames):
    """Frames with a readable frame rate (keep the fixture frame count)."""
    def __init__(self, frames, fps):
        super().__init__(frames)
        self.fps = float(fps)

    def get(self, prop):
        return self.fps if prop == cv2.CAP_PROP_FPS else super().get(prop)


def _strobe_frames(bright=200, hold_on=8, hold_off=22, cycles=3):
    """整帧亮暗周期性剧变、画面结构不动（007.mov 的抽象）：亮场保持 8 帧、黑场 22 帧。

    收尾再补 1 帧亮场 ⇒ 91 帧 / 6 次整帧跳变，与 007.mov 的形状一致。
    """
    frames = []
    for _ in range(cycles):
        frames.extend(np.full((180, 320, 3), bright, np.uint8) for _ in range(hold_on))
        frames.extend(np.zeros((180, 320, 3), np.uint8) for _ in range(hold_off))
    frames.append(np.full((180, 320, 3), bright, np.uint8))
    return frames


def test_global_strobe_keeps_event_flag_and_uses_music_tier(monkeypatch):
    """007.mov：保留全局突变检测，最终分档与音乐使用同一分界线。"""
    frames = FpsFrames(_strobe_frames(), 30.0)
    monkeypatch.setattr(cv2, "VideoCapture", lambda *args: frames)
    result = Tagger.analyze_dynamic("strobe.mov", "video", with_coverage=True, with_metrics=True)
    assert result[0] == DYNAMIC_HIGH
    metrics = result[4]
    assert result[1] is False              # 40 点采样抓不到这种 1Hz 爆闪
    assert metrics["strobe"] is True
    assert metrics["jump_n"] == 6
    assert metrics["jump_rate"] == pytest.approx(2.0)
    from dynamic_rating import score_from_metrics
    # The legacy event detector above reports high. The measured score is
    # between 67 and 72, so the final music-aligned label must be medium.
    assert .67 <= score_from_metrics(metrics, "bg") < .72
    assert Tagger.motion_from_metrics(metrics, "bg") == DYNAMIC_MID


def test_global_strobe_rate_is_time_normalized(monkeypatch):
    """同样的 6 次跳变，5fps 下只有 0.33 次/秒 ⇒ 不算高动态（长素材不因占比低漏判，短素材不因帧多误判）。"""
    frames = FpsFrames(_strobe_frames(), 5.0)
    monkeypatch.setattr(cv2, "VideoCapture", lambda *args: frames)
    result = Tagger.analyze_dynamic("slow_strobe.mov", "video", with_coverage=True, with_metrics=True)
    metrics = result[4]
    assert metrics["jump_n"] == 6
    assert metrics["jump_rate"] == pytest.approx(6.0 / (90 / 5.0))
    assert metrics["strobe"] is False
    assert result[0] == DYNAMIC_LOW
    assert Tagger.motion_from_metrics(metrics, "bg") == DYNAMIC_LOW


def test_slow_pan_and_still_frames_stay_low(monkeypatch):
    """慢摇镜头（每帧平移 1px 的柔和渐变）与静止画面都不该被跳变率升档。"""
    base = np.tile(np.linspace(0, 255, 640, dtype=np.float32), (360, 1))
    base = cv2.GaussianBlur(base, (0, 0), 24)
    still = Frames([cv2.cvtColor(base, cv2.COLOR_GRAY2BGR).astype(np.uint8)] * 30)
    monkeypatch.setattr(cv2, "VideoCapture", lambda *args: still)
    assert Tagger.analyze_dynamic("still.mov", "video") == (DYNAMIC_LOW, False, 0.0)
    pan = Frames(cv2.cvtColor(np.roll(base, -index, axis=1), cv2.COLOR_GRAY2BGR).astype(np.uint8)
                 for index in range(30))
    monkeypatch.setattr(cv2, "VideoCapture", lambda *args: pan)
    motion, flicker, diff = Tagger.analyze_dynamic("pan.mov", "video")
    assert (motion, flicker) == (DYNAMIC_LOW, False)
    assert diff < 5.0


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
    # 2026-12-01：扫描按核数传 `decode_threads`（生产档位 2）；解码线程数只影响读帧
    # 速度，**不改变像素统计** ⇒ 1/2 线程与「不限线程」三种解码必须得到同一结果。
    bounded2 = Tagger.analyze_dynamic(str(source), "video", with_coverage=True,
                                      with_metrics=True, decode_threads=2)
    monkeypatch.setattr(tagger, "_open_analysis_capture",
                        lambda path, threads=1: cv2.VideoCapture(path))
    default = Tagger.analyze_dynamic(str(source), "video", with_coverage=True, with_metrics=True)
    assert bounded == bounded2 == default and bounded[2] == 0.0
    assert cv2.getNumThreads() == threads
    assert source.read_bytes() == original
