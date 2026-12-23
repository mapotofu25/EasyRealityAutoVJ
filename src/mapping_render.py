"""Shared single-output Mapping compositor for native frames and scaled previews."""
from dataclasses import dataclass
import time

from PySide6.QtCore import QRectF
from PySide6.QtGui import QPainter

import output_model as OM


@dataclass(frozen=True)
class Placement:
    source: str
    rect: tuple
    overlaps: bool
    opacity: int
    crop: tuple
    rotate: int
    flip_x: bool
    flip_y: bool

    @property
    def plain(self):
        return not (any(self.crop) or self.rotate or self.flip_x or self.flip_y)


def compile_layout(cfg):
    """Only copy directly if there are no lower pixels to composite with."""
    items = []
    for screen in OM.layout_sources(cfg):
        style = OM.mapping_style(screen)
        if not style["opacity"]:
            continue
        rect = OM.screen_rect(cfg, screen)
        x, y, w, h = rect
        overlap = any(x < left + width and x + w > left and y < top + height and y + h > top
                      for left, top, width, height in (item.rect for item in items))
        items.append(Placement(OM.mapping_source_id(screen), rect, overlap, style["opacity"],
                               tuple(style["crop"]), style["rotate"],
                               style["flip_x"], style["flip_y"]))
    # Even a full-size frame can have holes. Never blend with a previous tick.
    return items, True


def draw(p, item, image):
    x, y, w, h = item.rect
    p.setCompositionMode(QPainter.CompositionMode_SourceOver)
    p.setOpacity(item.opacity / 100)
    if item.plain and image.width() == w and image.height() == h:
        p.drawImage(x, y, image)
        return
    left, top, right, bottom = item.crop
    iw, ih = image.width() / 100, image.height() / 100
    src = QRectF(left * iw, top * ih, (100 - left - right) * iw, (100 - top - bottom) * ih)
    p.save()
    p.translate(x + w / 2, y + h / 2)
    p.rotate(item.rotate)
    p.scale(-1 if item.flip_x else 1, -1 if item.flip_y else 1)
    if item.rotate % 180:
        w, h = h, w
    p.drawImage(QRectF(-w / 2, -h / 2, w, h), image, src)
    p.restore()


def compose(canvas, items, frames, *, blit=None, scale=None):
    """Paint into an already initialized image. Engine blit and yielding stay off the GUI path."""
    p = None
    try:
        for i, item in enumerate(items):
            if i and not blit:
                time.sleep(0)
            frame = frames.get(item.source)
            if frame is None or frame.isNull():
                continue
            x, y, w, h = item.rect
            if (p is None and blit and not scale and not item.overlaps
                    and item.opacity == 100 and item.plain
                    and frame.width() == w and frame.height() == h and blit(canvas, x, y, frame)):
                continue
            if p is None:
                p = QPainter(canvas)
                p.setRenderHint(QPainter.SmoothPixmapTransform)
                if scale:
                    p.scale(*scale)
            draw(p, item, frame)
    finally:
        if p is not None:
            p.end()
