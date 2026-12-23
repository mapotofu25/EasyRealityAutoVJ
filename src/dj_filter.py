"""Per-source-screen DJ Filter decisions, independent of Qt and the renderer."""
from collections.abc import Iterable
from dataclasses import dataclass
import math
import random


def effect_count(value, maximum):
    return min(maximum, value if type(value) is int and value > 0 else 2)


def filter_pool(value, supported):
    if not isinstance(value, (list, tuple)):
        return ()
    # Only a previously full selection opts into the replacement effect.
    if "spectrum" in value and all(k in value for k in supported if k != "mirror"):
        return tuple(k for k in supported if k != "spectrum")
    return tuple(k for k in value if k != "spectrum")


@dataclass(frozen=True)
class FilterBinding:
    mode: str = "off"
    left: str | None = None
    right: str | None = None
    pool: tuple[str, ...] = ()
    count: int = 2


class FilterController:
    """One instance per independent binding. Copies consume the rendered frame.

    Pass supported effect IDs from the renderer. The caller supplies a route key
    (session, deck, song revision) and only fresh, measured knob positions.
    Missing route or position releases the override. No settings are modified.
    """

    def __init__(self, supported: Iterable[str], *, choose=random.sample):
        self._supported = frozenset(supported)
        self._choose = choose
        self.reset()

    def reset(self):
        self._key = None
        self._center_since = None
        self._picked = None

    def update(self, binding: FilterBinding, *, route, position: float | None,
               now: float, has_audio: bool = False) -> dict[str, float] | None:
        """Return absolute strengths by effect ID or None. now is monotonic seconds."""
        if (route is None or binding.mode not in ("fixed", "random")
                or type(position) not in (int, float) or not 0 <= position <= 1
                or not math.isfinite(now)):
            self.reset()
            return None

        key = (route, binding)
        if key != self._key:
            self.reset()
            self._key = key

        # Release immediately in the neutral band. Only re-arm random selection
        # after a stable return, so jitter cannot shuffle effects within a sweep.
        if 0.495 <= position <= 0.505:
            if self._center_since is None:
                self._center_since = now
            if now - self._center_since >= 0.080:
                self._picked = None
            return None

        self._center_since = None
        if binding.mode == "fixed":
            effects = (binding.left if position < 0.5 else binding.right,)
        else:
            if self._picked is None:
                pool = tuple(dict.fromkeys(name for name in binding.pool
                                           if self._allowed(name, has_audio)))
                if not pool:
                    return None
                self._picked = self._choose(pool, effect_count(binding.count, len(pool)))
            effects = self._picked

        strength = abs(position * 2.0 - 1.0)
        return {name: strength for name in effects if self._allowed(name, has_audio)} or None

    def _allowed(self, effect, has_audio):
        return (isinstance(effect, str) and effect != "spectrum" and effect in self._supported
                and (has_audio or effect != "deform"))


def apply_override(effects: list[tuple[str, float]],
                   override: dict[str, float] | None) -> list[tuple[str, float]]:
    """Apply after postprocess.effect_strengths, preserving order and manual values."""
    if override is None:
        return effects
    result = dict(effects)
    result.update(override)
    return list(result.items())
