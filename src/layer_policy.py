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


def layer_visible_on_screen(screen, layer):
    """返回某图层在指定屏幕上的最终可见性（支持多屏复用时各屏独立控制小眼睛）。"""
    lid = str(getattr(layer, "lid", "") or "")
    if isinstance(screen, dict) and lid:
        vis_map = screen.get("layer_vis")
        if isinstance(vis_map, dict) and lid in vis_map:
            return bool(vis_map[lid])
    return bool(getattr(layer, "visible", True))


def layer_solo_on_screen(screen, layer):
    """返回某图层在指定屏幕上是否处于 Solo（支持多屏复用时各屏独立 Solo）。"""
    lid = str(getattr(layer, "lid", "") or "")
    if isinstance(screen, dict) and "solo_layer" in screen:
        solo_id = str(screen.get("solo_layer") or "")
        return bool(solo_id and lid and solo_id == lid)
    return bool(getattr(layer, "solo", False))


def screen_has_solo(screen, layers):
    """当前屏幕图层栈内是否存在激活的 Solo 图层。"""
    return any(layer_solo_on_screen(screen, lay) for lay in (layers or ()))


def layer_visible_on_any_screen(plan, layer, all_ids):
    """任一可编辑屏幕（主屏/独立屏）按自己的显隐状态可见即为 True。

    用于播放器活跃判定和码表运行时：图层本体 visible=False 但被复用到
    另一块屏并点亮小眼睛时，解码器和码表仍须继续运行。
    """
    lid = str(getattr(layer, "lid", "") or "")
    screens = [s for s in ((plan or {}).get("screens") or [])
               if isinstance(s, dict) and str(s.get("type") or "") in ("main", "independent")]
    if not screens or not lid:
        return bool(getattr(layer, "visible", True))
    ids = [str(x) for x in (all_ids or ())]
    for scr in screens:
        if lid not in set(routed_layer_ids(plan, scr, ids)):
            continue
        eff = layer_source(plan, scr) or scr
        if layer_visible_on_screen(eff, layer):
            return True
    return False


def screen_layer_state_same(plan, main, screen, all_layers):
    """主屏与目标独立屏是否具有完全一致的图层顺序、逐层可见性与 Solo 状态。"""
    all_ids = [str(getattr(l, "lid", "")) for l in (all_layers or ())]
    m_ids = list(routed_layer_ids(plan, None, all_ids))
    s_ids = list(routed_layer_ids(plan, screen, all_ids))
    if m_ids != s_ids:
        return False
    by_id = {str(getattr(l, "lid", "")): l for l in (all_layers or ())}
    for lid in m_ids:
        lay = by_id.get(lid)
        if lay is None:
            continue
        if layer_visible_on_screen(main, lay) != layer_visible_on_screen(screen, lay):
            return False
        if layer_solo_on_screen(main, lay) != layer_solo_on_screen(screen, lay):
            return False
    return True


def canvas_effect_layers(layers, plan, screen):
    '''Only layers visible on this canvas may suspend its whole-frame effects.

    Mirror CPU and GPU solo selection within the routed stack. Settings expose
    all routed layers, including temporarily hidden ones, so do not use this
    narrower list for the Build Up checklist or for decoder warmup.
    '''
    ids = [str(getattr(layer, "lid", "")) for layer in layers]
    eff_screen = layer_source(plan, screen) if screen is not None else output_model.main_screen(plan)
    selected = set(routed_layer_ids(plan, screen, ids))
    stack = [layer for lid, layer in zip(ids, layers) if lid in selected]
    solo = screen_has_solo(eff_screen, stack)
    return [layer for layer in stack if layer_visible_on_screen(eff_screen, layer)
            and (not solo or layer_solo_on_screen(eff_screen, layer))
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
