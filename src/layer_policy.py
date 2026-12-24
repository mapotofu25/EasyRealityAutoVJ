"""Screen ownership and effect scope shared by the renderer and settings."""
from PySide6.QtCore import QRectF

import output_model


def dip_opacity(engine, layer):
    """Apply temporary Break or Drop gains without editing the saved mixer state."""
    gain = getattr(engine, "_dip_gain", None)
    if gain is None or not effect_target(layer) or getattr(layer, "is_cuesheet", False):
        return 1.0
    # Ordinary manual layers also store role="bg" by default.
    if getattr(layer, "auto_mode", False) and getattr(layer, "role", None) == "bg":
        return 0.0
    if getattr(layer, "lock_motion", False):
        return 1.0
    return max(0.0, min(1.0, float(gain)))


def effect_target(layer):
    """Standby KV never participates, even when old projects explicitly opted in."""
    return not getattr(layer, "is_kv", False)


def kv_transition(layer):
    """Only standby's own entry/exit setting can animate it."""
    progress = max(0., min(1., float(getattr(layer, "kv_on", 0.) or 0.)))
    kind = getattr(layer, "kv_trans_kind", "fade")
    return progress, kind if kind in ("fade", "cut", "zoom", "glitch") else "fade"


def glitch_rows(height, seed):
    """Pixel row ranges and offsets shared by QPainter and GPU standby."""
    import random
    rng = random.Random(seed)
    height = max(1, round(height))
    step = max(8, height // 24)
    for y in range(0, height, step):
        offset = rng.randint(-40, 40) if rng.random() < .35 else 0
        yield y, min(step, height - y), offset


def layer_source(plan, screen):
    '''Follow copies and splits to the screen that actually draws the layers.'''
    seen = set()
    while screen and screen.get("type") in ("copy", "split"):
        if id(screen) in seen:
            return None
        seen.add(id(screen))
        screen = output_model.source_screen(plan, screen)
    return screen


def routed_layer_ids(plan, screen, all_ids):
    '''None denotes the main canvas, including single-screen preview.

    A legacy main screen without a binding excludes layers explicitly owned
    by independent screens. An explicit empty binding always stays empty.
    '''
    if screen is None:
        return output_model.main_output_layers(plan, all_ids)
    if screen.get("type") in ("copy", "split"):
        screen = layer_source(plan, screen)
        if screen is None:
            return []
    if screen.get("type") == "main" and screen.get("layers") is None:
        return output_model.main_output_layers(plan, all_ids)
    return output_model.effective_layers(plan, screen, all_ids)


def canvas_effect_layers(layers, plan, screen):
    '''Only layers visible on this canvas may suspend its whole-frame effects.

    Mirror CPU and GPU solo selection within the routed stack. Settings expose
    all routed layers, including temporarily hidden ones, so do not use this
    narrower list for the Build Up checklist or for decoder warmup.
    '''
    ids = [str(getattr(layer, "lid", "")) for layer in layers]
    selected = set(routed_layer_ids(plan, screen, ids))
    stack = [layer for lid, layer in zip(ids, layers) if lid in selected]
    solo = any(getattr(layer, "solo", False) for layer in stack)
    return [layer for layer in stack if getattr(layer, "visible", True)
            and (not solo or getattr(layer, "solo", False))
            and float(getattr(layer, "opacity", 1.0)) > 0.]


def crop_src_rect(image, crop):
    """归一化 `crop=[x, y, w, h]`（0~1）→ 源图像素矩形 `QRectF`；非法/None ⇒ `None`。

    取整与钳位**逐字对齐 Cue 端 `render/compositor._crop_src_rect`**（它当初也是照抄演出端）：
      · `cw/ch` 四舍五入且至少 1 像素；`cx/cy` 钳到 `[0, iw-1]/[0, ih-1]`；
      · 越界时收缩到 `iw-cx` / `ih-cy`（不越出图像）；
      · 任何异常 ⇒ `None`（= 不裁），**绝不抛**（这是热路径）。
    ⚠ 定义在**模块级**而不是方法：`_draw_layer` 可能被无 `self` 的测试直接调用
      （`tools/cue_pixel_diff_guard.py` 就是这样做的）。
    """
    if image is None or image.isNull() or not crop:
        return None
    try:
        if len(crop) != 4:
            return None
        fw, fh = image.width(), image.height()
        cw = max(1, int(round(float(crop[2]) * fw)))
        ch = max(1, int(round(float(crop[3]) * fh)))
        cx = max(0, min(fw - 1, int(round(float(crop[0]) * fw))))
        cy = max(0, min(fh - 1, int(round(float(crop[1]) * fh))))
        cw = min(cw, fw - cx)
        ch = min(ch, fh - cy)
        if cw <= 0 or ch <= 0:
            return None
        return QRectF(cx, cy, cw, ch)
    except (TypeError, ValueError, IndexError):
        return None
