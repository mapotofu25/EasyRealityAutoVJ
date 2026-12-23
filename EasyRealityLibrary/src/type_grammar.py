# -*- coding: utf-8 -*-
"""Energy-region section grammar (our own algorithm; no external runtime data).

The grammar works on ERLIB's 8-bar sections and their own energy/tier values.
It is deliberately conservative: high-energy regions are split into a
pre-drop part and a drop; low regions become intro/breakdown/groove/outro.
It does not read external metadata, databases or model files.
"""
from __future__ import annotations

HIGH_E = 0.70
MID_E = 0.50
LOW_BREAKDOWN = 0.25
DROP_TARGET_BEATS = 64.0
BUILD_CONF = 0.50
MODEL_MARGIN = 0.05


def _beat_len(secs, grid):
    try:
        bl = float((grid or {}).get("beat_len") or 0.0)
    except (TypeError, ValueError):
        bl = 0.0
    if bl <= 0:
        try:
            bpm = float((grid or {}).get("bpm") or 0.0)
        except (TypeError, ValueError):
            bpm = 0.0
        bl = 60.0 / bpm if bpm > 0 else 0.4
    return bl


def _regions(e):
    """High-energy regions, with a short mid tail after a strong drop."""
    n = len(e)
    out = []
    i = 0
    while i < n:
        if e[i] < HIGH_E:
            i += 1
            continue
        j = i
        while j + 1 < n and e[j + 1] >= HIGH_E:
            # 0.96 -> 0.75 is a drop-to-groove step, not one region.
            if e[j] >= 0.85 and (e[j] - e[j + 1]) >= 0.15:
                break
            j += 1
        # A lingering mid section can be the tail of a drop (e.g. 0.89 -> 0.55,
        # next section is a real breakdown).  Do not attach a mid section to a
        # high groove (0.75 -> 0.66, next is still high/mid).
        if (j + 1 < n and MID_E <= e[j + 1] < HIGH_E
                and e[j] >= 0.80
                and (j + 2 >= n or e[j + 2] < 0.35)):
            j += 1
        out.append((i, j))
        i = j + 1
    return out


def _drop_count(beats, a, b):
    """Choose 1 or 2 final high sections, closest to a 64-beat drop."""
    cands = []
    for nn in (1, 2):
        if b - nn + 1 >= a:
            total = sum(beats[b - nn + 1:b + 1])
            cands.append((abs(total - DROP_TARGET_BEATS),
                          0 if beats[b] >= 48 else 1, nn))
    if not cands:
        return 1
    cands.sort()
    return cands[0][2]


def _model_type(sec):
    """High-confidence build/drop from the distilled model, else None."""
    try:
        pb = float(sec.get("p_build") or 0.0)
        pd = float(sec.get("p_drop") or 0.0)
    except (TypeError, ValueError):
        return None
    if pb >= BUILD_CONF and pb >= pd + MODEL_MARGIN:
        return "build"
    if pd >= BUILD_CONF and pd >= pb + MODEL_MARGIN:
        return "drop"
    return None


def label(sections, grid=None):
    """Return one type per section: intro/build/drop/groove/breakdown/break/outro."""
    n = len(sections)
    if not n:
        return []
    beat_len = _beat_len(sections, grid)
    e = [float(s.get("energy") or 0.0) for s in sections]
    beats = [max(1.0, (float(s["t1"]) - float(s["t0"])) / beat_len)
             for s in sections]
    dur = max(float(s["t1"]) for s in sections) or 1.0
    types = [None] * n

    regs = _regions(e)
    if not regs:
        return ["outro"] * n

    # Everything before the first high region: intro.
    for k in range(regs[0][0]):
        types[k] = "intro"

    last_drop_peak = None
    for ri, (a, b) in enumerate(regs):
        # Low gap before this region (the first region's gap is already intro).
        if ri > 0:
            g0 = regs[ri - 1][1] + 1
            for k in range(g0, a):
                types[k] = "breakdown" if e[k] < LOW_BREAKDOWN else "groove"

        peak = max(e[a:b + 1])
        if ri == 0:
            split_n = _drop_count(beats, a, b)
            split = b - split_n + 1
            start_frac = float(sections[a]["t0"]) / dur
            # A long high intro (>=2 sections before the drop) stays Intro;
            # a short high lead-in is a Buildup.
            pre = "intro" if (start_frac < 0.20 and split - a >= 2) else "build"
            for k in range(a, split):
                types[k] = pre
            for k in range(split, b + 1):
                types[k] = "drop"
            last_drop_peak = peak
        elif last_drop_peak is not None and peak < 0.85 * last_drop_peak:
            for k in range(a, b + 1):
                types[k] = "groove"
        else:
            split_n = _drop_count(beats, a, b)
            split = b - split_n + 1
            for k in range(a, split):
                types[k] = "build"
            for k in range(split, b + 1):
                types[k] = "drop"
            last_drop_peak = peak

    # Distilled model gate.  Only high-confidence builds/drops can override
    # the structural grammar; there is deliberately no "every section before a
    # drop is a build" rule.  The student was trained offline on reference
    # UI labels with our own audio features; runtime never reads external data.
    structural = list(types)
    has_model = any("p_build" in s or "p_drop" in s for s in sections)
    if has_model:
        for i, sec in enumerate(sections):
            mt = _model_type(sec)
            if mt == "build":
                if types[i] not in ("outro", "break"):
                    types[i] = "build"
            elif mt == "drop":
                # The model may demote a structural build to a drop, but it
                # must not turn an intro/groove into a drop (false positives).
                if types[i] in ("build", "drop"):
                    types[i] = "drop"
        # Demote only structural builds the model clearly rejects.  A
        # borderline pre-drop build (e.g. 0.43 build / 0.56 drop) is kept;
        # otherwise we would erase real Buildups that the model cannot resolve.
        for i, sec in enumerate(sections):
            if types[i] != "build":
                continue
            pb = float(sec.get("p_build") or 0.0)
            pd = float(sec.get("p_drop") or 0.0)
            if pd >= 0.65:
                types[i] = "drop"
            elif "p_build" in sec and pb < 0.30:
                types[i] = "groove" if e[i] >= LOW_BREAKDOWN else "breakdown"

    # Everything after the last *structural* drop is Break/Outro.  Use the
    # pre-model types so a single false model drop cannot truncate the song.
    # A high outro (common in EDM) must not be mistaken for another buildup/drop.
    # A high section after the last real drop is often a loud outro; ignore
    # "drops" that only start in the final 15% of the track.
    last_drop = -1
    for i, t in enumerate(structural):
        if t == "drop" and float(sections[i]["t0"]) <= 0.85 * dur:
            last_drop = i
    if last_drop >= 0:
        j = last_drop + 1
        if j < n and e[j] < 0.40 and any(e[k] >= 0.50 for k in range(j + 1, n)):
            types[j] = "break"
            j += 1
        for k in range(j, n):
            types[k] = "outro"

    # Fill any unassigned gaps conservatively.
    for i, t in enumerate(types):
        if t is None:
            types[i] = "breakdown" if e[i] < LOW_BREAKDOWN else "groove"
    return types


def _merge_same_type(sections, types, grid):
    """Merge consecutive same-type sections up to 64 beats (display grouping)."""
    beat_len = _beat_len(sections, grid)
    out = []
    meta = []
    for s, t in zip(sections, types):
        beats = max(1.0, (float(s["t1"]) - float(s["t0"])) / beat_len)
        if meta and meta[-1][0] == t and meta[-1][1] + beats <= 64.5:
            prev = out[-1]
            d0 = float(prev["t1"]) - float(prev["t0"])
            d1 = float(s["t1"]) - float(s["t0"])
            prev["t1"] = float(s["t1"])
            prev["energy"] = ((float(prev.get("energy") or 0.0) * d0
                               + float(s.get("energy") or 0.0) * d1)
                              / max(1e-9, d0 + d1))
            meta[-1] = (t, meta[-1][1] + beats)
        else:
            out.append(dict(s))
            out[-1]["type"] = t
            meta.append((t, beats))
    try:
        import sections as S
        for s in out:
            s["tier"] = S.tier_from_energy(float(s.get("energy") or 0.0))
    except Exception:  # noqa: BLE001
        pass
    return out


def apply(sections, grid=None, merge=True):
    """Label sections; optionally merge consecutive same-type runs (<=64 beats)."""
    secs = [dict(s) for s in (sections or [])]
    if not secs:
        return secs
    # Leading 1-2 s trim is not a musical section; extend the first real
    # section back to 0 so the display has no unexplained hole.
    if (len(secs) > 1
            and float(secs[0]["t1"]) - float(secs[0]["t0"]) < 2.0
            and float(secs[0].get("energy") or 0.0) < 0.02):
        secs = secs[1:]
        secs[0]["t0"] = 0.0
    types = label(secs, grid)
    for s, t in zip(secs, types):
        s["type"] = t
    if merge:
        secs = _merge_same_type(secs, types, grid)
    return secs
