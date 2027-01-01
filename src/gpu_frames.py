"""Immutable frames for the GPU renderer. PTS is source-video seconds, never song position."""
from dataclasses import dataclass, replace
import math
import time


@dataclass(frozen=True)
class BcFrame:
    source: str
    epoch: int
    seq: int
    pts: float | None
    source_w: int
    source_h: int
    fmt: int
    data: bytes | memoryview
    display_w: int
    display_h: int
    alpha: bool = True
    crop: tuple | None = None
    flatten: bool = False

    def __post_init__(self):
        if (self.fmt not in (1, 5) or self.source_w <= 0 or self.source_h <= 0
                or self.source_w % 4 or self.source_h % 4
                or max(self.source_w, self.source_h) > 16384
                or min(self.display_w, self.display_h) <= 0
                or max(self.display_w, self.display_h) > 16384):
            raise ValueError('invalid BC frame dimensions/format')
        expected = self.source_w // 4 * (self.source_h // 4) * (8 if self.fmt == 1 else 16)
        if len(self.data) != expected or self.seq < 0 or self.epoch < 0:
            raise ValueError('invalid BC frame payload/sequence')
        if self.pts is not None and not math.isfinite(self.pts):
            raise ValueError('invalid source PTS')
        if self.crop is not None:
            x, y, w, h = self.crop
            if min(x, y) < 0 or min(w, h) <= 0 or x+w > self.display_w or y+h > self.display_h:
                raise ValueError('BC crop outside decoded frame')

    @property
    def key(self):
        return (self.source, self.epoch, self.seq, self.source_w, self.source_h,
                self.fmt, self.display_w, self.display_h, self.crop, self.flatten, self.alpha)

    def width(self):
        return self.crop[2] if self.crop else self.display_w

    def height(self):
        return self.crop[3] if self.crop else self.display_h

    def isNull(self):
        return False

    def hasAlphaChannel(self):
        return self.alpha and not self.flatten

    def copy(self, x, y, w, h):
        if min(x, y) < 0 or min(w, h) <= 0 or x+w > self.width() or y+h > self.height():
            raise ValueError('BC crop requires CPU padding')
        ox, oy = self.crop[:2] if self.crop else (0, 0)
        return replace(self, crop=(ox+x, oy+y, w, h))


@dataclass(frozen=True)
class Nv12Frame:
    """8-bit 4:2:0 picture: w*h luma bytes, then w*h/2 interleaved chroma bytes (UV or CgCo).

    When `ycocg=True` (DXV3 YCG6 / YG10, AVCOL_SPC_YCGCO):
      - `data[:w*h]` is Y; `data[w*h:]` is interleaved `(Cg, Co)` (plane 1, plane 2);
      - optional `alpha` holds full-resolution `w*h` alpha bytes (YG10).
    """
    source: str
    seq: int
    w: int
    h: int
    data: bytes | memoryview
    full_range: bool = False
    crop: tuple | None = None
    ycocg: bool = False
    alpha: bytes | memoryview | None = None
    flatten: bool = False

    def __post_init__(self):
        if (min(self.w, self.h) <= 0 or self.w % 2 or self.h % 2 or max(self.w, self.h) > 16384
                or len(self.data) != self.w * self.h * 3 // 2 or self.seq < 0):
            raise ValueError('invalid NV12 frame')
        if self.alpha is not None and len(self.alpha) != self.w * self.h:
            raise ValueError('invalid NV12 alpha plane size')
        if self.crop is not None:
            x, y, w, h = self.crop
            if min(x, y) < 0 or min(w, h) <= 0 or x+w > self.w or y+h > self.h:
                raise ValueError('NV12 crop outside decoded frame')

    @property
    def key(self):
        return (self.source, self.seq, self.w, self.h, self.full_range, self.crop,
                self.ycocg, self.alpha is not None, self.flatten)

    def width(self):
        return self.crop[2] if self.crop else self.w

    def height(self):
        return self.crop[3] if self.crop else self.h

    def isNull(self):
        return False

    def hasAlphaChannel(self):
        return self.alpha is not None and not self.flatten

    def copy(self, x, y, w, h):
        ox, oy = self.crop[:2] if self.crop else (0, 0)
        return replace(self, crop=(ox+x, oy+y, w, h))

    def to_image(self):
        """QImage for CPU consumers. BT.601 for NV12; exact YCgCo for DXV3 YCG6/YG10."""
        import numpy as np
        from PySide6.QtGui import QImage
        if self.ycocg:
            y_size = self.w * self.h
            buf = np.frombuffer(self.data, np.uint8)
            y = buf[:y_size].reshape(self.h, self.w).astype(np.int16)
            uv = buf[y_size:].reshape(self.h // 2, self.w // 2, 2)
            cg = np.repeat(np.repeat(uv[:, :, 0], 2, axis=0), 2, axis=1).astype(np.int16) - 128
            co = np.repeat(np.repeat(uv[:, :, 1], 2, axis=0), 2, axis=1).astype(np.int16) - 128
            t = y - cg
            bgra = np.empty((self.h, self.w, 4), dtype=np.uint8)
            bgra[:, :, 0] = np.clip(t - co, 0, 255).astype(np.uint8)
            bgra[:, :, 1] = np.clip(y + cg, 0, 255).astype(np.uint8)
            bgra[:, :, 2] = np.clip(t + co, 0, 255).astype(np.uint8)
            if self.alpha is not None and not self.flatten:
                a = np.frombuffer(self.alpha, np.uint8).reshape(self.h, self.w)
                bgra[:, :, 3] = a
                img = QImage(bgra.data, self.w, self.h, self.w * 4, QImage.Format_ARGB32)
                img = img.convertToFormat(QImage.Format_ARGB32_Premultiplied)
            else:
                bgra[:, :, 3] = 255
                img = QImage(bgra.data, self.w, self.h, self.w * 4, QImage.Format_RGB32)
            return img.copy(*self.crop) if self.crop else img.copy()
        import av
        planes = np.frombuffer(self.data, np.uint8).reshape(self.h * 3 // 2, self.w)
        pixels = av.VideoFrame.from_ndarray(planes, format='nv12').reformat(
            format='bgra', src_colorspace='ITU601', dst_colorspace='ITU601',
            src_color_range='JPEG' if self.full_range else 'MPEG',
            dst_color_range='JPEG').to_ndarray()
        img = QImage(pixels.data, self.w, self.h, self.w * 4, QImage.Format_RGB32)
        return img.copy(*self.crop) if self.crop else img.copy()


def current_for_gpu(player):
    method = getattr(player, 'current_gpu', None)
    return method() if method is not None else player.current()


class CpuHandoff:
    """Hold the last GPU output briefly while decoders prepare CPU frames."""
    def __init__(self, layers, reason):
        self.reason = reason
        self.deadline = time.perf_counter() + 0.35
        players = {}
        for layer in layers:
            candidates = [getattr(layer, 'player', None), getattr(layer, 'prev_player', None)]
            candidates.extend((getattr(layer, '_cue_players', None) or {}).values())
            for player in candidates:
                if isinstance(getattr(player, '_bc_frame', None), (BcFrame, Nv12Frame)):
                    players[id(player)] = player
        self.players = list(players.values())
        for player in self.players:
            player.current()  # signal only; decode remains on the background thread
            player.warm_up()

    def waiting(self):
        pending = False
        for player in self.players:
            img = player.current()
            if img is None or isinstance(getattr(player, '_bc_frame', None), (BcFrame, Nv12Frame)):
                pending = True
        return pending and time.perf_counter() < self.deadline
