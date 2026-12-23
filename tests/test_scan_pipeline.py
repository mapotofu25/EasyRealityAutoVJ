"""Exercise real file decoding and the automatic scan path through the final frame."""
from contextlib import ExitStack
from zlib import crc32

import cv2
import numpy as np
import pytest

import scan_gpu
import tagger


def _clip(path, width, height, fps, count):
    # FFV1 makes the independent brightness oracle exact. The final white frame
    # is the only global jump. Each coverage window starts black, then brightens.
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"FFV1"), fps, (width, height))
    if not writer.isOpened():
        pytest.skip("This OpenCV build does not include the lossless FFV1 encoder")
    rng = np.random.default_rng(464)
    levels = []
    try:
        for i in range(count):
            cells = rng.integers(18, 38, (22, 37, 3), dtype=np.uint8)
            # Different coverage and moving high-contrast detail, under 1% bright.
            cells[(i * 3) % 22, :5] = rng.integers(210, 256, (5, 3), dtype=np.uint8)
            frame = cv2.resize(cells, (width, height), interpolation=cv2.INTER_NEAREST)
            if i % (10 * (fps // 30)) == 0:
                frame.fill(0)
            if i == count - 1:
                frame.fill(255)
            levels.append(float(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).mean()))
            writer.write(frame)
    finally:
        writer.release()
    return levels


@pytest.mark.parametrize("width,height,fps,count", [
    (1280, 720, 30, 3),    # Shortest accepted clip, one outstanding frame at EOF.
    (1280, 720, 30, 23),   # Partial batch and partial final coverage window.
    (1280, 720, 60, 22),   # White tail is NOT a motion sample, but still a jump.
    (1280, 720, 90, 35),   # Motion reference survives two non-motion frames.
    (1298, 724, 60, 25),   # Non-box resize, last frame also a motion sample.
])
def test_auto_preserves_every_frame_and_exact_metrics(tmp_path, monkeypatch,
                                                       width, height, fps, count):
    path = tmp_path / "scan.avi"
    expected = _clip(path, width, height, fps, count)
    seen = []
    sampled = []
    coverage = tagger._coverage_gray
    reversals = tagger._rapid_reversals

    def observe_gray(gray):
        sampled.append(crc32(np.ascontiguousarray(gray)))
        return coverage(gray)

    monkeypatch.setattr(tagger, "_coverage_gray", observe_gray)

    def observe(brights, rate):
        seen.append(list(brights))
        return reversals(brights, rate)

    monkeypatch.setattr(tagger, "_rapid_reversals", observe)
    analyze = tagger.Tagger.analyze_dynamic
    cpu = analyze(str(path), "video", True, True, acceleration=False)
    assert seen == [expected]
    assert cpu[-1]["frames"] == count
    assert cpu[-1]["missing_frames"] == 0
    assert cpu[-1]["jump_n"] == 1
    assert cpu[-1]["flash"] == (1 / (count - 1) if count >= 8 else 0.)
    cpu_samples = sampled.copy()
    assert len(cpu_samples) >= 2  # starting black and first usable replacement
    seen.clear()
    sampled.clear()

    # CPU fallback is valid without compute support. With GL available, a
    # transparent retry would make a broken queue look like a passing CPU test.
    with ExitStack() as stack:
        try:
            scan_gpu.PixelStats(stack, width, height)
        except (ImportError, RuntimeError):
            compute = False
        else:
            compute = True
    monkeypatch.setattr(scan_gpu, "_retry_after", 0)
    auto = analyze(str(path), "video", True, True, acceleration=lambda: True)
    backend = auto[-1].pop("backend", None)
    if compute:
        assert backend == "cpu-gl"
    assert seen == [expected]
    assert sampled == cpu_samples
    assert auto == cpu
