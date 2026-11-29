"""Immutable DXV frames. PTS is source-video seconds, never song position."""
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
                if isinstance(getattr(player, '_bc_frame', None), BcFrame):
                    players[id(player)] = player
        self.players = list(players.values())
        for player in self.players:
            player.current()  # signal only; decode remains on the background thread
            player.warm_up()

    def waiting(self):
        pending = False
        for player in self.players:
            img = player.current()
            if img is None or isinstance(getattr(player, '_bc_frame', None), BcFrame):
                pending = True
        return pending and time.perf_counter() < self.deadline
