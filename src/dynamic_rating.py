"""Continuous video intensity. No library ranks, random offsets or class floors."""
import math

import sections

from tags_def import DYNAMIC_HIGH, DYNAMIC_LOW, DYNAMIC_MID, GLOBAL_JUMP_MIN_COUNT


def _value(metrics, key, default=0.0):
    try:
        x = float(metrics.get(key, default))
    except (ValueError, TypeError, OverflowError):
        return default
    return x if math.isfinite(x) and x >= 0 else default


def _curve(x, half):
    """Smooth saturation. At the reference measurement the response is 0.5."""
    return -math.expm1(-math.log(2) * (x / half))


def components(metrics, role):
    """Independent cues in 0..1. Foreground motion occupies less of the frame."""
    fg = role == "fg"
    # With sparse footage a frame pair spans a longer interval. Correct the
    # affected difference/area cues only. Flow is already in units per 1/30 s.
    # Use partial compensation because occlusion and cuts do not scale linearly.
    duration = _value(metrics, "duration_s")
    fps = _value(metrics, "frames") / duration if duration else 0.
    interval = max(.5, fps / 24.) ** .85 if 0 < fps < 24 else 1.

    def get(key):
        v = _value(metrics, key)
        return v * interval if key in ("diff", "act_p90", "frac30", "flash") else v

    # A moving detail deserves a contribution even on a mostly black canvas.
    flow = _curve(get("flow75"), 1.05)
    if "local_duty" in metrics:
        # Energy of a moving detail scales with the fraction of active frames.
        duty = min(1., get("local_duty"))
        local = (.86 if fg else .44) * _curve(get("active_local_speed"), 1.15) * math.sqrt(duty)
    else:
        local = .86 * _curve(get("local_speed"), 1.18) if fg else 0.0
    # One hard cut is not a beat. Compress sparse events, retain their cadence.
    rate = get("jump_rate") if get("jump_n") >= GLOBAL_JUMP_MIN_COUNT else 0.0
    bursts = (rate / math.hypot(rate, .76)) ** 2
    return {
        "motion": max(flow, local),
        "typical": _curve(get("diff"), 10 if fg else 14),
        "peak": _curve(get("act_p90"), 15 if fg else 20),
        "area": _curve(get("frac30"), .075 if fg else .10),
        "pulse": max(_curve(get("flash"), .14), bursts),
    }


def score_from_metrics(metrics, role):
    if not metrics or _value(metrics, "diff", -1.0) < 0:
        return None
    cues = components(metrics, role)
    # Keep sparse fast subjects visible, but reward corroborating signals.
    support = (.30 * cues["motion"] + .24 * cues["typical"] +
               .20 * cues["peak"] + .14 * cues["area"] + .12 * cues["pulse"])
    # A peak in one cue is stronger evidence if it persists. Keep the timing
    # of discrete flashes separate from the duration of continuous motion.
    duty = min(1., _value(metrics, "motion_duty", 1.))
    pulse_duty = min(1., _value(metrics, "pulse_duty", 1.))
    steady = max(cues["motion"], cues["typical"], cues["peak"], cues["area"])
    # Strong dense changes on every frame also cover alternating patterns
    # that alias at the optical-flow sampling interval.
    strength = .48 + .16 * duty
    if "motion_duty" not in metrics:
        strength = .76
    elif duty > 0:
        strength += .16 * duty * min(cues["typical"], cues["peak"])
    movement = (strength * steady + (1 - strength) * support) * (.72 + .28 * math.sqrt(duty))
    pulse = (.76 * cues["pulse"] + .24 * support) * (.65 + .35 * math.sqrt(pulse_duty))
    return round(max(movement, pulse), 3)


def motion_for_score(score):
    if score is None:
        return ""
    # Use exactly the same boundaries and equality rules as the music engine.
    tier = sections.tier_from_energy(score)
    return {"high": DYNAMIC_HIGH, "mid": DYNAMIC_MID, "low": DYNAMIC_LOW}[tier]
