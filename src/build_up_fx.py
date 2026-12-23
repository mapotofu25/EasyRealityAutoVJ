"""Manual Build Up effects. One live control sample per engine tick for all screens."""
import math
import random

from layer_policy import effect_target, layer_source, routed_layer_ids

# Stable installation keys and shader IDs. Display order must never renumber GPU modes.
DEFAULT_EFFECT = "energy"
FLASH_MODE = 11
DEFAULT_STRENGTH = "standard"
STRENGTHS = (("soft", "柔和"), (DEFAULT_STRENGTH, "标准"), ("strong", "强烈"))


def strength_code(data):
    value = data.get("build_up_strength")
    return value if value in ("soft", "strong") else DEFAULT_STRENGTH


def apply_strength(plan, data):
    """Adjust only amplitude after the shared per-tick sample, including flash.

    Keep the original timing, chosen random effect, phase and layer routing.
    Missing or malformed settings preserve the original envelope exactly.
    """
    if not plan:
        return plan
    level = strength_code(data)
    if level == DEFAULT_STRENGTH:
        return plan
    mode, beat, charge, *tail = plan

    def amplitude(value):
        if level == "soft":
            return value * .55
        return value + .65 * value * (1. - value)

    if mode == FLASH_MODE:
        charge = charge * .55 if level == "soft" else min(1., charge * 1.25)
    else:
        charge = amplitude(charge)
        tail[0] = amplitude(tail[0])
    return (mode, beat, charge, *tail)


_EFFECTS = (
    ("energy", "能量联动", 1),
    ("pulse", "节奏脉冲", 2),
    ("shake", "能量震荡", 3),
    ("focus", "视觉失焦", 4),
    ("rgb", "色彩分离", 5),
    ("prism", "万花镜", 6),
    ("vortex", "旋涡扭转", 7),
    ("pixel", "像素崩解", 8),
    ("tear", "信号撕裂", 9),
    ("tile", "多屏裂变", 10),
)
EFFECTS = tuple((name, label) for name, label, _ in _EFFECTS)
MODES = {name: mode for name, _, mode in _EFFECTS}
OPTIONS = (("random", "随机效果"), ("flash", "经典闪白")) + EFFECTS
RANDOM_OPTIONS = EFFECTS + (("flash", "经典闪白"),)


def random_pool(value=None):
    """Preserve explicit selections, including the former ten-effect pool."""
    if isinstance(value, (list, tuple)):
        pool = tuple(code for code, _ in RANDOM_OPTIONS if code in value)
        if pool:
            return pool
    return ("energy", "pulse", "shake", "prism", "tear", "flash")


def unit(value):
    return min(1., max(0., float(value or 0.)))


def screen_scope(layers, data, selected_id):
    """Use the live UI configuration, including unsent output edits."""
    import output_model as om
    layers = [layer for layer in layers if effect_target(layer)]
    cfg = om.active_config(data)
    multi = bool((data.get("output") or {}).get("multi_enabled"))
    if not cfg:
        return None, None, [] if multi else layers
    ids = [str(layer.lid) for layer in layers]
    screen = source = None
    if multi:
        screen = om.screen_by_id(cfg, str(selected_id or "")) or om.main_screen(cfg)
        source = layer_source(cfg, screen)
        if source is None:
            return screen, None, []
    allowed = set(routed_layer_ids(cfg, source, ids))
    return screen, source, [layer for layer in layers if str(layer.lid) in allowed]


def participates(layer):
    """Only automatic foreground/background layers opt in by default."""
    if not effect_target(layer) or getattr(layer, "lock_motion", False):
        return False
    flag = getattr(layer, "build_up_enabled", None)
    if isinstance(flag, bool):
        return flag
    return (bool(getattr(layer, "auto_mode", False))
            and getattr(layer, "role", None) in ("fg", "bg")
            and not getattr(layer, "is_cuesheet", False))


LOCKED_HINT = "本层已开启「锁定画面」，无法参与 Build Up。请先在图层栏关闭锁定，解锁后恢复原来的选择。"


class BuildUp:
    def __init__(self):
        self.key = None
        self.last = None
        self.beat = None
        self.rng = random.Random()

    def reset(self):
        self.key = self.beat = None

    def choose(self, key, choice, pool=None):
        # Changes to the checklist take effect at the next marker, across all screens.
        event = (key, choice)
        if event != self.key:
            self.key = event
            self.beat = None
            if choice == "random":
                allowed = random_pool(pool)
                self.last = self.rng.choice([m for m in allowed if m != self.last] or allowed)
            else:
                self.last = choice
        return self.last

    def sample(self, key, choice, beat, snap, pool=None):
        if choice != "random" and choice not in MODES:
            self.reset()
            return None
        if not 0 <= beat < 32:
            self.reset()
            return None
        if self.choose(key, choice, pool) == "flash":
            return None
        bass, high, mid, level = (unit(snap.get(k)) for k in ("bass", "high", "mid", "level"))
        attack = .5*bass + .32*high + .18*mid
        if self.beat is None or beat < self.beat-.25 or beat > self.beat+1.5:
            self.beat = beat
            self.phase = beat*.7
            self.previous = attack
            self.peak = self.envelope = 0.
            self.density = unit(float(snap.get("onset_density") or 0.)/8.)
        dt = max(0., beat-self.beat)
        self.beat = beat
        # Measured spectral attacks plus a quiet grid pulse for sparse material.
        delta = unit((attack-self.previous)*5.)
        self.previous = attack
        self.peak = max(delta, self.peak*math.exp(-5.*dt))
        roll = unit(float(snap.get("onset_density") or 0.)/8.)
        self.density += (max(roll, self.peak)-self.density)*(1.-math.exp(-3.*dt))
        gate = unit(max(level, bass, high, mid)*2.5)
        hit = max(self.peak, (.25+.55*bass)*math.exp(-6.*(beat % 1.)))*gate
        live = .50*self.density + .30*high + .20*unit(snap.get("energy"))
        target = unit((.08+.94*(beat/32.)**1.6)*(.52+.78*live)) * (.16+.84*gate)
        if self.envelope == 0.:
            self.envelope = target
        self.envelope += (target-self.envelope)*(1.-math.exp(-7.*dt))
        e = self.envelope*unit(beat/1.15)
        self.phase += dt*(.27+.45*hit+3.6*e*e+1.15*e*self.density)*(.15+.85*gate)
        return (MODES[self.last], beat, e, hit, self.density, gate, self.phase)
