# -*- coding: utf-8 -*-
"""统一 DJ 状态 schema、范围与归一化。

设计见 `docs/superpowers/specs/2026-12-07-ersnd-dj-data-design.md`。
这里只做纯数据：不碰 socket、不碰 Qt、不读 VDJ。
"""

SCHEMA = "ersnd.dj/1"
DEFAULT_PORT = 47812
STATE_MAX = 1400
TEXT_MAX = 700
FX_MAX = 500

CAP_KEYS = ("eq", "filter", "fx", "stems", "loop", "art", "level",
            "path", "mix_weight", "trim")


def clamp(v, lo, hi):
    """把 v 夹在 [lo, hi]；None 原样返回。"""
    if v is None:
        return None
    return max(lo, min(hi, v))


def clamp01(v):
    return clamp(v, 0.0, 1.0)


def norm_crossfader(v):
    """0..1 → -1..1（左到右）。"""
    if v is None:
        return None
    return clamp(float(v) * 2.0 - 1.0, -1.0, 1.0)


def norm_eq(raw, center=0.5):
    """把 EQ 原始值按中性点映射到 -1..1。

    center 两侧分别线性映射；center 为 0 或 1 时只保留有效的一侧。
    """
    if raw is None or center is None:
        return None
    raw = float(raw)
    center = float(center)
    if raw >= center:
        span = 1.0 - center
        return 0.0 if span <= 0 else clamp((raw - center) / span, 0.0, 1.0)
    span = center
    return 0.0 if span <= 0 else clamp(-(center - raw) / span, -1.0, 0.0)


def normalize_rate(bpm, base_bpm):
    """有效 BPM / 原曲 BPM；base 无效时返回 None。"""
    try:
        bpm = float(bpm)
        base_bpm = float(base_bpm)
    except (TypeError, ValueError):
        return None
    if base_bpm <= 0:
        return None
    return bpm / base_bpm


def empty_track():
    return {"title": None, "artist": None, "album": None, "genre": None,
            "key": None, "duration": None, "path": None}


def empty_loop():
    return {"on": False, "beats": None, "in": None, "out": None,
            "pos": 0.0, "iter": 0, "step": 0, "slip": False}


def empty_effects():
    return {
        "filter": {"name": None, "active": False, "resonance": None},
        "fx": {"used": 0, "slots": []},
    }


def empty_deck(deck_id):
    return {
        "id": int(deck_id),
        "revision": 0,
        "valid": {k: False for k in ("fader", "filter", "audible", "playing", "pos")},
        "loaded": False,
        "playing": False,
        "audible": False,
        "trim": None,
        "sync": False,
        "track": empty_track(),
        "pos": None,
        "beatpos": None,
        "bpm": None,
        "base_bpm": None,
        "rate": None,
        "eq_mode": None,
        "fader": None,
        "eq": {"low": None, "mid": None, "high": None},
        "stems": None,
        "stems_on": None,
        "stems_pad": None,
        "stems_vol": None,
        "filter": None,
        "loop": empty_loop(),
        "effects": empty_effects(),
        "level": None,
    }


def empty_state(session, app, app_version=""):
    return {
        "schema": SCHEMA,
        "session": str(session),
        "seq": 0,
        "t": 0.0,
        "app": str(app),
        "app_version": str(app_version or ""),
        "source": {
            "mode": "",
            "connected": False,
            "detail": "",
            "channels": {
                "osc": {"ok": False, "age_ms": None},
                "http": {"ok": False, "age_ms": None},
            },
        },
        "mix": {
            "audible": [],
            "weights": {},
            "dominant": None,
            "tempo": {"deck": None, "bpm": None, "synced": False, "decks": []},
        },
        "decks": [empty_deck(i) for i in range(1, 5)],
        "mixer": {"crossfader": 0.5, "crossfader_signed": 0.0},
        "caps": {k: False for k in CAP_KEYS},
    }


def validate(state):
    """返回错误列表；空列表表示通过。"""
    errs = []
    if not isinstance(state, dict):
        return ["state is not an object"]
    if state.get("schema") != SCHEMA:
        errs.append("schema mismatch: %r" % (state.get("schema"),))
    decks = state.get("decks")
    if not isinstance(decks, list) or len(decks) != 4:
        errs.append("decks must have exactly 4 items")
    else:
        ids = [d.get("id") for d in decks]
        if ids != [1, 2, 3, 4]:
            errs.append("decks ids must be 1..4 in order, got %r" % (ids,))
        for d in decks:
            for name in ("low", "mid", "high"):
                v = (d.get("eq") or {}).get(name)
                if v is not None and not (-1.0 <= float(v) <= 1.0):
                    errs.append("deck %s eq.%s out of range" % (d.get("id"), name))
            lp = (d.get("loop") or {}).get("pos")
            if lp is not None and not (0.0 <= float(lp) <= 1.0):
                errs.append("deck %s loop.pos out of range" % (d.get("id"),))
    xf = (state.get("mixer") or {}).get("crossfader")
    if xf is not None and not (0.0 <= float(xf) <= 1.0):
        errs.append("mixer.crossfader out of range: %r" % (xf,))
    return errs
