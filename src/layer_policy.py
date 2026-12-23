"""Screen ownership and effect scope shared by the renderer and settings."""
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
