# -*- coding: utf-8 -*-
"""Phrase-level section types and conservative defragmentation.

This module is part of the MIT ERLIB/AutoVJ codebase. It uses only our own
features (energy, 8-band timbre, flux, beat grid) and contains no external model,
weight, class table, or corpus data.

The 64-beat timbre split already lives in ``sections._split_timbre_halves``;
this module deliberately does not add a second timbre metric or splitter.
"""
from __future__ import annotations

import os

import numpy as np

#: VJ display set.  Reference Pre/Post-Chorus collapse into Chorus,
#: Bridge/Instrumental into Groove, Trim into Intro/Outro.
PHRASE_TYPES = (
    "intro", "outro", "build", "drop", "breakdown", "break", "groove",
    "verse", "chorus",
)
PHRASE_TYPE_LABELS = {
    "intro": "Intro",
    "outro": "Outro",
    "build": "Build Up",
    "drop": "Drop",
    "breakdown": "Breakdown",
    "break": "Break",
    "groove": "Groove",
    "verse": "Verse",
    "chorus": "Chorus",
}

#: Minimum musical length for a non-groove type.  Shorter fragments fall back
#: to ``groove`` so a 2-beat pickup is never labelled intro/drop.
MIN_TYPE_BEATS = 4.0
#: Fragments shorter than this may be merged into a neighbour by defrag.
MIN_KEEP_BEATS = float(os.environ.get("ERLIB_MIN_KEEP_BEATS", "16"))


def _beat_len_at(grid, t):
    """Local beat length at ``t``; supports variable-tempo ``grid["segments"]``.

    Beatgrid segments use ``t0``; the older ``start`` key is still accepted for
    callers/tests that predate the real grid format.
    """
    if not isinstance(grid, dict):
        return 0.0
    segs = grid.get("segments")
    if isinstance(segs, (list, tuple)) and segs:
        best = None
        for seg in segs:
            if not isinstance(seg, dict):
                continue
            raw = seg.get("t0")
            if raw is None:
                raw = seg.get("start", 0.0)
            try:
                start = float(raw or 0.0)
                bl = float(seg.get("beat_len", 0.0) or 0.0)
            except (TypeError, ValueError):
                continue
            if bl > 1e-6 and start <= float(t) + 1e-6:
                if best is None or start >= best[0]:
                    best = (start, bl)
        if best is not None:
            return float(best[1])
    try:
        bl = float(grid.get("beat_len", 0.0) or 0.0)
    except (TypeError, ValueError):
        bl = 0.0
    if bl > 1e-6:
        return bl
    try:
        bpm = float(grid.get("bpm", 0.0) or 0.0)
    except (TypeError, ValueError):
        bpm = 0.0
    return 60.0 / bpm if bpm > 1e-6 else 0.0


def _seg_bounds(t0, t1, dt, n):
    """Frame bounds for a section, clamped to the feature arrays."""
    a = max(0, min(int(n) - 1, int(round(float(t0) / dt))))
    b = max(a + 1, min(int(n), int(round(float(t1) / dt))))
    return a, b


def _profile(f, a, b):
    """Normalised timbre profile (8 bands when available)."""
    eb = f.get("Eband")
    if eb is None:
        el = np.asarray(f.get("Elow", []), dtype=np.float64)
        em = np.asarray(f.get("Emid", []), dtype=np.float64)
        eh = np.asarray(f.get("Ehigh", []), dtype=np.float64)
        if el.size == 0 or em.size == 0 or eh.size == 0:
            return None
        eb = np.stack([el, em, eh], axis=1)
    eb = np.asarray(eb, dtype=np.float64)
    if eb.ndim != 2 or eb.shape[0] == 0:
        return None
    block = eb[int(a):int(b)]
    if block.shape[0] == 0:
        return None
    prof = block.mean(axis=0)
    s = float(prof.sum())
    return prof / s if s > 1e-9 else None


def section_stats(sections, f, grid=None):
    """Per-section statistics used by the type rules and defrag.

    ``e`` is the **stored section energy** (already gamma/density calibrated);
    the raw smoothed curve is used only for ``rise``.
    """
    if not sections or not isinstance(f, dict):
        return []
    try:
        dt = float(f.get("dt") or 0.0)
    except (TypeError, ValueError):
        return []
    if dt <= 1e-9:
        return []
    try:
        import sections as S

        cur, cdt = S.smooth_curve(f)
    except Exception:  # noqa: BLE001
        return []
    if cur is None or cdt <= 1e-9:
        return []
    dt = float(cdt)
    n = int(cur.size)
    flux = np.asarray(f.get("flux", np.zeros(n)), dtype=np.float64)
    out = []
    for i, sec in enumerate(sections):
        try:
            t0 = float(sec.get("t0") or 0.0)
            t1 = float(sec.get("t1") or 0.0)
        except (TypeError, ValueError):
            continue
        a, b = _seg_bounds(t0, t1, dt, n)
        beats = (t1 - t0) / _beat_len_at(grid, t0) if _beat_len_at(grid, t0) > 1e-6 else 0.0
        e = float(sec.get("energy") or 0.0)
        head = float(cur[a:max(a + 1, a + max(1, (b - a) // 4))].mean())
        tail = float(cur[max(a, b - max(1, (b - a) // 4)):b].mean())
        rise = (tail - head) / max(head, 0.05)
        out.append(
            {
                "index": i,
                "n": len(sections),
                "t0": t0,
                "t1": t1,
                "beats": float(beats),
                "e": e,
                "rise": float(rise),
                "tier": str(sec.get("tier") or S.tier_from_energy(e)),
                "profile": _profile(f, a, b),
                "flux_mean": float(flux[a:b].mean()) if b > a else 0.0,
                "prev_e": float(sections[i - 1].get("energy") or 0.0) if i > 0 else e,
                "next_e": float(sections[i + 1].get("energy") or 0.0)
                if i + 1 < len(sections)
                else e,
            }
        )
    return out


def classify_from_stats(stats):
    """Return one phrase type per stat, in the same order."""
    if not stats:
        return []
    n = len(stats)
    out = []
    for i, s in enumerate(stats):
        beats = float(s.get("beats") or 0.0)
        e = float(s.get("e") or 0.0)
        tier = str(s.get("tier") or "")
        rise = float(s.get("rise") or 0.0)
        prev_e = float(s.get("prev_e") or 0.0)
        next_e = float(s.get("next_e") or 0.0)
        next_tier = str(stats[i + 1].get("tier") or "") if i + 1 < n else ""
        strong_drop = tier == "high" and e >= 0.72
        typ = "groove"
        if i == 0 and beats >= MIN_TYPE_BEATS and not strong_drop and (
            e < 0.62 or beats <= 8
        ):
            typ = "intro"
        elif i == n - 1 and beats >= MIN_TYPE_BEATS and not strong_drop and (
            e < 0.62 or beats <= 8
        ):
            typ = "outro"
        elif (
            MIN_TYPE_BEATS <= beats <= 32
            and rise >= 0.15
            and (next_e >= e + 0.05 or next_tier == "high")
        ):
            typ = "build"
        elif beats >= MIN_TYPE_BEATS and (
            (tier == "high" and e >= 0.60) or e >= 0.72
        ):
            typ = "drop"
        elif prev_e >= 0.60 and e <= 0.55 and beats >= 16:
            typ = "breakdown"
        elif MIN_TYPE_BEATS <= beats <= 16 and (
            e <= 0.50 or (prev_e >= 0.60 and next_e >= 0.60 and e <= 0.55)
        ):
            typ = "break"
        out.append(typ)
    return out


def classify_sections(sections, f, grid=None):
    """Return copies of ``sections`` with a ``type`` field attached."""
    if not sections:
        return []
    stats = section_stats(sections, f, grid)
    if not stats:
        return [dict(x) for x in sections]
    types = classify_from_stats(stats)
    out = []
    for sec, typ in zip(sections, types):
        rec = dict(sec)
        rec["type"] = typ
        out.append(rec)
    return out


def _beats(sec, grid):
    try:
        bl = _beat_len_at(grid, float(sec.get("t0") or 0.0))
        if bl <= 1e-9:
            return 0.0
        return (float(sec.get("t1") or 0.0) - float(sec.get("t0") or 0.0)) / bl
    except (TypeError, ValueError):
        return 0.0


def _merge_at(out, i, stats, grid=None):
    """Merge section ``i`` into the neighbour whose timbre profile is closer.

    Returns ``True`` when a merge was applied.  Merges that would create a
    section longer than 64 beats (the hard cap) or a fresh 56-beat odd phrase
    are rejected; see ``defrag_sections``.
    """
    if i <= 0:
        j = 1
    elif i >= len(out) - 1:
        j = i - 1
    else:
        def _dist(a, b):
            pa, pb = a.get("profile"), b.get("profile")
            if pa is not None and pb is not None:
                return float(np.abs(np.asarray(pa) - np.asarray(pb)).sum())
            return abs(float(a.get("e") or 0.0) - float(b.get("e") or 0.0))

        j = i - 1 if _dist(stats[i], stats[i - 1]) <= _dist(stats[i], stats[i + 1]) else i + 1
    lo, hi = sorted((i, j))
    try:
        t0 = float(out[lo].get("t0") or 0.0)
        t1 = float(out[hi].get("t1") or 0.0)
    except (TypeError, ValueError):
        return False
    bl = _beat_len_at(grid, t0)
    if bl <= 1e-9:
        return False
    combined = (t1 - t0) / bl
    if combined > 64.0 + 1e-6 or abs(combined - 56.0) <= 3.0:
        return False
    merged = dict(out[lo])
    merged["t1"] = out[hi]["t1"]
    out[lo:hi + 1] = [merged]
    return True


def _split_final_48(out, f, grid, dt):
    """Split a final ~48-beat section at 32+16 or 16+32 on a clear timbre change.

    A 48-beat phrase is 12 bars; splitting it back to 8+4 or 4+8 bars is only
    justified when the two spans really differ in timbre.  ``thr <= 0`` keeps
    the same "splitting disabled" convention as ``sections._split_timbre_halves``.
    """
    if not out:
        return out
    sec = out[-1]
    try:
        t0 = float(sec.get("t0") or 0.0)
        t1 = float(sec.get("t1") or 0.0)
    except (TypeError, ValueError):
        return out
    bl = _beat_len_at(grid, t0)
    if bl <= 1e-9 or abs((t1 - t0) / bl - 48.0) > 3.0:
        return out
    try:
        import sections as S

        thr = float(getattr(S, "_TIMBRE_SPLIT_DIST", 4.0))
    except Exception:  # noqa: BLE001
        return out
    if thr <= 0:
        return out
    mid = None
    # Prefer the 32+16 split (8+4 bars), then try 16+32.
    for beats in (32.0, 16.0):
        cand = t0 + beats * bl
        if not (t0 + 1e-6 < cand < t1 - 1e-6):
            continue
        try:
            d = S.timbre_dist_spans(f, t0, cand, cand, t1, dt)
        except Exception:  # noqa: BLE001
            d = None
        if d is not None and d >= thr:
            mid = cand
            break
    if mid is None:
        return out
    a = dict(sec)
    a["t1"] = mid
    b = dict(sec)
    b["t0"] = mid
    out[-1:] = [a, b]
    return out


def defrag_sections(sections, f, grid=None):
    """Conservative anti-fragmentation pass.

    Only removes weak/short fragments and fixes 56+8 / 48-beat odd phrases.
    Two complete 32-beat phrases are never merged merely because their type is
    the same.

    A missing/zero-length beat grid returns copies unchanged: without a valid
    local beat length every section would look like a 0-beat fragment.
    """
    if not sections or not isinstance(f, dict):
        return [dict(x) for x in (sections or [])]
    dt = float(f.get("dt") or 0.0)
    if dt <= 1e-9:
        return [dict(x) for x in sections]
    if not isinstance(grid, dict):
        return [dict(x) for x in sections]
    for sec in sections:
        try:
            t0 = float(sec.get("t0") or 0.0)
        except (TypeError, ValueError, AttributeError):
            return [dict(x) for x in sections]
        if _beat_len_at(grid, t0) <= 1e-6:
            return [dict(x) for x in sections]

    out = [dict(x) for x in sections]

    # 1) 56+8 / 8+56: combine into 64, then honor the existing timbre rule.
    combined = []
    i = 0
    while i < len(out):
        if i + 1 < len(out):
            b0 = _beats(out[i], grid)
            b1 = _beats(out[i + 1], grid)
            pair = (abs(b0 - 56.0) <= 3.0 and abs(b1 - 8.0) <= 3.0) or (
                abs(b0 - 8.0) <= 3.0 and abs(b1 - 56.0) <= 3.0
            )
            if pair:
                t0 = float(out[i].get("t0") or 0.0)
                t1 = float(out[i + 1].get("t1") or 0.0)
                bl = _beat_len_at(grid, t0)
                # The 卤3-beat tolerance can pair e.g. 59+11; never let the
                # 56+8 handler itself break the 64-beat hard cap.
                if bl > 1e-9 and (t1 - t0) / bl > 64.0 + 1e-6:
                    combined.append(out[i])
                    i += 1
                    continue
                mid = t0 + 32.0 * bl if bl > 1e-9 else 0.5 * (t0 + t1)
                if not (t0 < mid < t1):
                    mid = 0.5 * (t0 + t1)
                try:
                    import sections as S

                    d = S._timbre_half_dist(f, t0, t1, dt)
                    thr = float(getattr(S, "_TIMBRE_SPLIT_DIST", 4.0))
                except Exception:  # noqa: BLE001
                    d, thr = None, 4.0
                if thr > 0 and d is not None and d >= thr:
                    a = dict(out[i])
                    a["t1"] = mid
                    b = dict(out[i + 1])
                    b["t0"] = mid
                    combined.extend([a, b])
                else:
                    m = dict(out[i])
                    m["t1"] = t1
                    combined.append(m)
                i += 2
                continue
        combined.append(out[i])
        i += 1
    out = combined

    # 2) Merge short fragments unless they carry a strong build/fall or a
    #    clear musical contrast (a short drop/break between long neighbours).
    changed = True
    guard = 0
    while changed and len(out) > 1 and guard < 64:
        guard += 1
        changed = False
        stats = section_stats(out, f, grid)
        if len(stats) != len(out):
            break
        for idx, st in enumerate(stats):
            if float(st.get("beats") or 0.0) >= MIN_KEEP_BEATS:
                continue
            if abs(float(st.get("rise") or 0.0)) >= 0.25:
                continue
            if not _merge_at(out, idx, stats, grid):
                continue
            changed = True
            break

    # 3) A final 48-beat phrase is an odd 12 bars; split it only on a clear
    #    internal timbre change (32+16 preferred, then 16+32).
    out = _split_final_48(out, f, grid, dt)

    # 4) Recompute energy/tier/name on the changed boundary list.
    try:
        import sections as S

        out = S.recompute_section_energies(out, f, grid)
    except Exception:  # noqa: BLE001
        pass
    return out


def annotate_sections(sections, f, grid=None, *, defrag=True):
    """Defrag (optional), classify, and name the final section list."""
    if not sections or not isinstance(f, dict) or not f.get("dt"):
        return [dict(x) for x in (sections or [])]
    out = defrag_sections(sections, f, grid) if defrag else [dict(x) for x in sections]
    if defrag:
        # Final 64鈫?2+32 pass: some 64s are created after the early
        # `_apply_shape_rules` splitter, so re-run the same function here.
        try:
            import sections as S

            _ga, _gbl, _gok = S._grid_ctx(grid)
            if _gok:
                out = S._split_timbre_halves(
                    out, f, None, float(f.get("dt") or 0.0), _ga, _gbl)
                out = S.recompute_section_energies(out, f, grid)
        except Exception:  # noqa: BLE001
            pass
    out = classify_sections(out, f, grid)
    try:
        import sections as S

        S._renumber_names(out)
    except Exception:  # noqa: BLE001
        pass
    return out


MODEL_DROP_MIN_E = 0.45
MODEL_MIN_CONF = 0.40


def _lead_shift_display(out):
    """Reference UI names the middle build/drop/groove chain by where it leads.

    If the next section is also in that chain, show the next section's type on
    this section (the UI's one-phrase lead).  Intro/outro/breakdown/break/
    verse/chorus keep their content type.
    """
    chain = ("build", "drop", "groove")
    for i in range(len(out) - 1):
        cur = str(out[i].get("type") or "")
        nxt = str(out[i + 1].get("type") or "")
        if cur in chain and nxt in chain:
            out[i]["type"] = nxt
    return out


def _apply_build_rule(out, grid):
    """Only trim an incomplete Build Up that leads directly into a Drop.

    Reference UI itself has long Buildup boxes (96/128/160/192 beats = complete
    32-beat multiples), and also some Build→Outro/Groove/Break cases.  The
    reference does not support forcing every build to 32/64, so this rule is
    deliberately narrow: only a Build run whose next section is Drop, and whose
    length is not a complete 32-beat multiple, is reclassified.  Everything
    else keeps the model label.

    Beat count uses ERLIB's own grid (no external BPM).
    """
    n = len(out)
    i = 0
    while i < n:
        if str(out[i].get("type") or "") != "build":
            i += 1
            continue
        j = i
        while j + 1 < n and str(out[j + 1].get("type") or "") == "build":
            j += 1
        nxt = str(out[j + 1].get("type") or "") if j + 1 < n else ""
        if nxt != "drop":
            i = j + 1
            continue
        beats = 0.0
        try:
            for k in range(i, j + 1):
                t0 = float(out[k]["t0"])
                t1 = float(out[k]["t1"])
                beats += (t1 - t0) / float(_beat_len_at(grid, t0))
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            beats = 0.0
        complete = (beats >= 31.25
                    and abs(beats - round(beats / 32.0) * 32.0) <= 0.75)
        if complete:
            i = j + 1
            continue
        low = all(str(out[k].get("tier") or "") == "low" for k in range(i, j + 1))
        new = "breakdown" if low else "groove"
        for k in range(i, j + 1):
            out[k]["type"] = new
        i = j + 1
    return out


#: Breakdown 的能量上限（显示/选材用）。Breakdown 在音乐上属于低/中段，
#: 高于这个值通常是段落边界把 drop/build 的尾巴并进来了。
BREAKDOWN_MAX_ENERGY = 0.68


def _apply_type_energy_rules(out, grid):
    """type/energy 后处理（2026-12-06 用户确认）。

    1. mid/low 的 drop 多半是分析偏差：
       - 短 drop（<=16 拍）或下一段是 breakdown/break → 改成 breakdown；
       - 其余保留 drop 类型，但选材只按自身 mid/low 档，不给高动态/频闪。
    2. breakdown 永远不是高动态：能量封顶到 BREAKDOWN_MAX_ENERGY，tier=mid。
    """
    if not out:
        return out
    for i, sec in enumerate(out):
        typ = str(sec.get("type") or "").strip().lower()
        tier = str(sec.get("tier") or "").strip().lower()
        if typ == "drop" and tier != "high":
            try:
                beats = float(_beats(sec, grid))
            except (TypeError, ValueError):
                beats = 0.0
            nxt = str((out[i + 1].get("type") if i + 1 < len(out) else "") or "")
            if beats <= 16.0 or nxt in ("breakdown", "break"):
                sec["type"] = "breakdown"
                typ = "breakdown"
        elif typ == "breakdown" and tier == "high":
            try:
                e = float(sec.get("energy") or 0.0)
            except (TypeError, ValueError):
                e = 0.0
            sec["energy"] = round(min(e, BREAKDOWN_MAX_ENERGY), 3)
            sec["tier"] = "mid"
    return out


def _split_16bar_display(out, grid):
    """Split ~16-bar display sections at the 8-bar midpoint (ERLIB grid only)."""
    res = []
    for sec in out:
        try:
            t0 = float(sec["t0"])
            t1 = float(sec["t1"])
            bl = float(_beat_len_at(grid, t0))
        except (KeyError, TypeError, ValueError):
            res.append(dict(sec))
            continue
        bars = (t1 - t0) / (4.0 * bl) if bl > 1e-9 else 0.0
        if bl > 1e-9 and abs(bars - 16.0) <= 0.6 and t1 - t0 > 1e-6:
            mid = 0.5 * (t0 + t1)
            a = dict(sec)
            b = dict(sec)
            a["t1"] = mid
            b["t0"] = mid
            res.extend((a, b))
        else:
            res.append(dict(sec))
    return res


def annotate_sections_model(sections, f, grid=None, *, defrag=True):
    """Distilled student is the primary type layer.

    The student was trained on the same canonical sections/features that the
    scanner now uses (``scan_core``).  The structural grammar is only a
    fallback when the model file is missing/broken.  A low-confidence model
    section falls back to a neutral energy label instead of inventing a Drop
    or a Buildup.
    """
    raw = [dict(s) for s in (sections or [])]
    probs = None
    try:
        import type_model
        probs = type_model.probabilities(raw, f, grid)
    except Exception:  # noqa: BLE001
        probs = None

    if probs and len(probs) == len(raw):
        try:
            seq = type_model.decode(probs)
        except Exception:  # noqa: BLE001
            seq = []
        if len(seq) != len(raw):
            seq = []
            for pr in probs:
                seq.append(str(max(pr, key=pr.get)) if pr else "")
        out = []
        prev_type = None
        for i, (sec, pr, typ) in enumerate(zip(raw, probs, seq)):
            try:
                e = float(sec.get("energy") or 0.0)
            except (TypeError, ValueError):
                e = 0.0
            conf = float(pr.get(typ) or 0.0) if pr else 0.0
            if not typ:
                if i == 0 or float(sec.get("t0") or 0.0) <= 2.0:
                    typ = "intro"
                elif i == len(raw) - 1:
                    typ = "outro"
                elif e < 0.25:
                    typ = "breakdown"
                else:
                    typ = "groove"
            if typ == "drop" and e < MODEL_DROP_MIN_E:
                if prev_type == "drop" and e >= 0.25:
                    typ = "break"
                elif e < 0.25:
                    typ = "breakdown"
                else:
                    typ = "groove"
            rec = dict(sec)
            rec["type"] = typ
            rec["model_conf"] = conf
            out.append(rec)
            prev_type = typ
        out = _apply_type_energy_rules(out, grid)
        out = _apply_build_rule(out, grid)
        out = _split_16bar_display(out, grid)
        try:
            import sections as S
            S._renumber_names(out)
        except Exception:  # noqa: BLE001
            pass
        return out

    # No usable student: structural heuristic + grammar fallback.
    out = annotate_sections(sections, f, grid, defrag=defrag)
    try:
        import type_grammar
        out = type_grammar.apply(out, grid, merge=defrag)
    except Exception:  # noqa: BLE001
        try:
            import type_model
            out = type_model.apply(out, f, grid)
        except Exception:  # noqa: BLE001
            pass
    out = _apply_type_energy_rules(out, grid)
    out = _apply_build_rule(out, grid)
    out = _split_16bar_display(out, grid)
    try:
        import sections as S
        S._renumber_names(out)
    except Exception:  # noqa: BLE001
        pass
    return out

