"""Small, bounded video sampling; no Qt widgets, cache or source-file writes."""
import logging

import av
import cv2
import numpy as np
from PySide6.QtGui import QImage


ALPHA_PIXFMT_MARKS = ("rgba", "bgra", "yuva", "gbrap", "argb", "abgr", "ya8", "pal8")
ALPHA_SCAN_FRAMES = 24
ALPHA_SCAN_STEP = 4


def sample_fractions():
    # Three spread-out frames normally suffice; retain the wider search for blanks.
    yield (.25, .5, .75)
    yield tuple((index + .5) / 12 for index in range(12))


def _plane_pixels(plane):
    return np.frombuffer(plane, dtype=np.uint8).reshape(plane.height, plane.line_size)[:, :plane.width]


def _frame_bgra(frame, width, height):
    # DXV YCG6/YG10 uses YCgCo (matrix 8), unsupported by current libswscale.
    # Relabelling it BT.709 would decode successfully but produce incorrect colours.
    if frame.colorspace != 8 or frame.format.name not in ("yuv420p", "yuva420p"):
        return frame.reformat(width=width, height=height, format="bgra").to_ndarray()
    y, cg, co = [cv2.resize(_plane_pixels(p), (width, height), interpolation=cv2.INTER_LINEAR)
                 .astype(np.float32) for p in frame.planes[:3]]
    cg -= 128
    co -= 128
    if frame.color_range != 2:  # FFmpeg treats unspecified YUV range as limited.
        y = (y - 16) * (255 / 219)
        cg *= 255 / 224
        co *= 255 / 224
    pixels = np.empty((height, width, 4), dtype=np.uint8)
    pixels[..., :3] = np.clip(np.rint(np.stack((y - cg - co, y + cg, y - cg + co), axis=-1)),
                              0, 255).astype(np.uint8)
    pixels[..., 3] = (cv2.resize(_plane_pixels(frame.planes[3]), (width, height),
                               interpolation=cv2.INTER_LINEAR) if len(frame.planes) == 4 else 255)
    return pixels


def _frame_has_alpha(frame):
    if frame.format.name == "yuva420p":
        return int(_plane_pixels(frame.planes[3]).min()) < 255
    return int(frame.to_ndarray(format="rgba")[..., 3].min()) < 255


def video_thumbnail(path, *, has_alpha=None):
    """Return (320px BGRA pixels, duration_seconds, real_alpha) from one container.

    Alpha-capable formats still receive the full-resolution 24-frame check:
    opaque DXV reports RGBA too. Only thumbnail scoring/conversion is reduced.
    """
    with av.open(path, metadata_errors="replace") as container:
        stream = container.streams.video[0]
        stream.codec_context.thread_count = 1  # Parallel files must not each spawn a CPU-sized pool.
        fps = max(float(stream.average_rate or 30), 1.)
        duration = (float(stream.duration * stream.time_base) if stream.duration is not None
                    else float(container.duration or 0) / av.time_base)
        if duration <= 0:
            duration = float(stream.frames or 0) / fps
        alpha_capable = any(mark in (stream.pix_fmt or "").lower() for mark in ALPHA_PIXFMT_MARKS)
        alpha = bool(has_alpha)
        best, best_score, useful = None, -1., False

        def consider(frame):
            nonlocal best, best_score, useful, alpha
            width = min(320, frame.width)
            height = max(1, round(frame.height * width / frame.width))
            pixels = _frame_bgra(frame, width, height)
            if alpha_capable and int(pixels[..., 3].min()) < 255:
                alpha = True
            visible = pixels[..., 3] > 16
            coverage = float(visible.mean())
            rgb = pixels[..., :3][visible]
            mean = float(rgb.mean()) if rgb.size else 0.
            std = float(rgb.std()) if rgb.size else 0.
            content = coverage > 0 and 4 <= mean <= 251 and std > 2
            score = (coverage * 100 if alpha_capable or has_alpha else min(mean, 255 - mean) * .4) + std
            if best is None or (content, score) > (useful, best_score):
                best, best_score, useful = pixels, score, content

        if has_alpha is None and alpha_capable:
            for index, frame in enumerate(container.decode(video=0)):
                if index == 0:
                    consider(frame)  # Also a bounded fallback for unseekable streams.
                if index % ALPHA_SCAN_STEP == 0:
                    if _frame_has_alpha(frame):
                        alpha = True
                        break
                if index + 1 >= ALPHA_SCAN_FRAMES:
                    break

        if duration > 0 and stream.time_base:
            origin = int(stream.start_time or 0)
            for fractions in sample_fractions():
                for fraction in fractions:
                    target = origin + int(duration * fraction / stream.time_base)
                    try:
                        # qtrle needs keyframe seeking; any_frame=True breaks valid alpha clips.
                        container.seek(target, stream=stream, any_frame=False)
                        for index, frame in enumerate(container.decode(video=0)):
                            if frame.pts is None or frame.pts >= target or index + 1 >= ALPHA_SCAN_FRAMES:
                                consider(frame)
                                break
                    except (av.error.FFmpegError, OSError, ValueError) as exc:
                        logging.getLogger(__name__).debug("Thumbnail seek failed for %s at %.2fs: %s",
                                                         path, duration * fraction, exc)
                if useful:
                    break

        if best is None:
            # Do not sequentially decode an entire long clip when its index is broken.
            try:
                container.seek(int(stream.start_time or 0), stream=stream, any_frame=False)
            except (av.error.FFmpegError, OSError, ValueError):
                logging.getLogger(__name__).debug("Thumbnail stream is not seekable: %s", path)
            for index, frame in enumerate(container.decode(video=0)):
                consider(frame)
                if useful or index + 1 >= ALPHA_SCAN_FRAMES:
                    break
        if best is None:
            raise ValueError(f"No decodable thumbnail frame: {path}")
        return np.ascontiguousarray(best), duration, alpha


def save_video_thumbnail(path, jpg_path, png_path, *, has_alpha=None):
    pixels, duration, alpha = video_thumbnail(path, has_alpha=has_alpha)
    height, width = pixels.shape[:2]
    image = QImage(pixels.data, width, height, pixels.strides[0], QImage.Format_ARGB32)
    target = png_path if alpha else jpg_path
    if not image.save(target, "PNG" if alpha else "JPG", 85):
        raise OSError(f"Cannot save thumbnail for {path}: {target}")
    return target, duration, alpha
