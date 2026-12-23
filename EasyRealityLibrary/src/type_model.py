# -*- coding: utf-8 -*-
"""Runtime 6-class phrase-type model (numpy-only, no sklearn).

The weights are trained offline from local UI-label research data and shipped
at the user's request.  The MIT source only contains inference code; the model
file is a separate data artifact.  If the file is missing or disabled, callers
keep the heuristic Phase-1 types.

Features must match the training pipeline exactly:
42 base segment features + 14 within-track z-score/percentile features.
"""
from __future__ import annotations

import os
import sys

import numpy as np

MODEL_NAME = "type_model6.npz"
NORM_KEYS = ("e", "cur_mean", "rms_mean", "flux_rel", "low_share", "high_share", "beats")
_MODEL = None
_LOAD_TRIED = False


def _model_paths():
    env = os.environ.get("ERLIB_TYPE_MODEL")
    if env == "0":
        return []
    if env:
        return [env]
    here = os.path.dirname(os.path.abspath(__file__))
    out = [os.path.join(here, "models", MODEL_NAME)]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        out.append(os.path.join(meipass, "models", MODEL_NAME))
    out.append(os.path.join(os.getcwd(), "models", MODEL_NAME))
    return out


def _load():
    global _MODEL, _LOAD_TRIED
    if _LOAD_TRIED:
        return _MODEL
    _LOAD_TRIED = True
    for path in _model_paths():
        if not path or not os.path.isfile(path):
            continue
        try:
            z = np.load(path, allow_pickle=False)
            model = {
                "mean": np.asarray(z["mean"], dtype=np.float64),
                "scale": np.asarray(z["scale"], dtype=np.float64),
                "classes": [str(x) for x in z["classes"]],
                "features": [str(x) for x in z["features"]],
            }
            if "W1" in z.files:
                model.update({
                    "W1": np.asarray(z["W1"], dtype=np.float64),
                    "b1": np.asarray(z["b1"], dtype=np.float64),
                    "W2": np.asarray(z["W2"], dtype=np.float64),
                    "b2": np.asarray(z["b2"], dtype=np.float64),
                })
            else:
                model.update({
                    "coef": np.asarray(z["coef"], dtype=np.float64),
                    "intercept": np.asarray(z["intercept"], dtype=np.float64),
                })
            if "trans" in z.files:
                model["trans"] = np.asarray(z["trans"], dtype=np.float64)
            _MODEL = model
            return _MODEL
        except Exception:  # noqa: BLE001
            _MODEL = None
    return _MODEL


def _bounds(t0, t1, dt, n):
    a = max(0, min(n - 1, int(round(t0 / dt))))
    b = max(a + 1, min(n, int(round(t1 / dt))))
    return a, b


def _profile(eb, a, b):
    block = np.asarray(eb[a:b], dtype=np.float64)
    if block.size == 0:
        return np.zeros(eb.shape[1] if eb.ndim == 2 else 8, dtype=np.float64)
    p = block.mean(axis=0)
    s = float(p.sum())
    return p / s if s > 1e-9 else p


def _tv(p, q):
    return float(0.5 * np.abs(np.asarray(p) - np.asarray(q)).sum())


def _segment_rows(sections, f, grid):
    import phrase_struct as PS
    import sections as S

    dt = float(f["dt"])
    cur, _ = S.smooth_curve(f)
    rms, _ = S.rms_curve(f)
    n = int(cur.size)
    flux = np.asarray(f.get("flux", np.zeros(n)), dtype=np.float64)
    flux_low = np.asarray(f.get("flux_low", np.zeros(n)), dtype=np.float64)
    c_low = np.asarray(f.get("c_low", np.zeros(n)), dtype=np.float64)
    eb = np.asarray(f.get("Eband"), dtype=np.float64)
    el = np.asarray(f["Elow"], dtype=np.float64)
    em = np.asarray(f["Emid"], dtype=np.float64)
    eh = np.asarray(f["Ehigh"], dtype=np.float64)
    med_flux = float(np.median(flux)) + 1e-9
    stats = PS.section_stats(sections, f, grid)
    if len(stats) != len(sections):
        return None
    rows = []
    for i, sec in enumerate(sections):
        st = stats[i]
        t0, t1 = float(sec["t0"]), float(sec["t1"])
        a, b = _bounds(t0, t1, dt, n)
        dur = max(1e-6, t1 - t0)
        beats = float(st.get("beats") or 0.0)
        e = float(sec.get("energy") or 0.0)
        tier = str(sec.get("tier") or "mid")
        prof = st.get("profile")
        if prof is None:
            prof = _profile(eb, a, b)
        elm = float(el[a:b].mean())
        emm = float(em[a:b].mean())
        ehm = float(eh[a:b].mean())
        den = elm + emm + ehm + 1e-9
        low, mid, high = elm / den, emm / den, ehm / den
        h = max(1, (b - a) // 4)
        rise_low = (float(el[b - h:b].mean()) - float(el[a:a + h].mean())) / (
            float(el[a:a + h].mean()) + 1e-9)
        rise_high = (float(eh[b - h:b].mean()) - float(eh[a:a + h].mean())) / (
            float(eh[a:a + h].mean()) + 1e-9)
        rise_flux = (float(flux[b - h:b].mean()) - float(flux[a:a + h].mean())) / (
            float(flux[a:a + h].mean()) + 1e-9)
        prev_prof = stats[i - 1].get("profile") if i > 0 else None
        next_prof = stats[i + 1].get("profile") if i + 1 < len(stats) else None
        dprev = _tv(prof, prev_prof) if prev_prof is not None else 0.0
        dnext = _tv(prof, next_prof) if next_prof is not None else 0.0
        row = {
            "index": i, "n": len(sections), "dur": dur, "beats": beats,
            "e": e, "is_first": int(i == 0), "is_last": int(i == len(sections) - 1),
            "pos": i / max(1, len(sections) - 1),
            "start_frac": t0 / max(1e-6, float(grid.get("dur") or t1)),
            "cur_mean": float(cur[a:b].mean()), "cur_std": float(cur[a:b].std()),
            "cur_min": float(cur[a:b].min()), "cur_max": float(cur[a:b].max()),
            "rms_mean": float(rms[a:b].mean()), "rms_std": float(rms[a:b].std()),
            "flux_rel": float(flux[a:b].mean()) / med_flux,
            "flux_std_rel": float(flux[a:b].std()) / med_flux,
            "flux_low_rel": float(flux_low[a:b].mean()) / med_flux,
            "c_low_mean": float(c_low[a:b].mean()),
            "c_low_std": float(c_low[a:b].std()),
            "low_share": low, "mid_share": mid, "high_share": high,
            "rise": float(st.get("rise") or 0.0),
            "rise_low": rise_low, "rise_high": rise_high, "rise_flux": rise_flux,
            "prev_e": float(st.get("prev_e") or e),
            "next_e": float(st.get("next_e") or e),
            "dprev": dprev, "dnext": dnext,
            "tier_low": int(tier == "low"), "tier_mid": int(tier == "mid"),
            "tier_high": int(tier == "high"),
        }
        for k, v in enumerate(prof):
            row["b%d" % k] = float(v)
        rows.append(row)
    # Within-track normalization, identical to build_norm_features.py.
    for key in NORM_KEYS:
        vals = np.array([float(r.get(key, 0.0) or 0.0) for r in rows])
        mu, sd = float(vals.mean()), float(vals.std())
        for r, x in zip(rows, vals):
            r[key + "_z"] = (float(x) - mu) / (sd + 1e-9)
            r[key + "_pct"] = float((vals <= x).mean())
    # Long-context energy features (must match the UI model's 69-feature list).
    es = [float(r.get("e", 0.0) or 0.0) for r in rows]
    n = len(rows)
    for i, r in enumerate(rows):
        p2 = es[i - 2] if i >= 2 else es[i]
        p3 = es[i - 3] if i >= 3 else es[i]
        n2 = es[i + 2] if i + 2 < n else es[i]
        n3 = es[i + 3] if i + 3 < n else es[i]
        lo, hi = max(0, i - 2), min(n, i + 3)
        win = es[lo:hi] or [es[i]]
        mean = sum(win) / len(win)
        r["e_p2"], r["e_p3"], r["e_n2"], r["e_n3"] = p2, p3, n2, n3
        r["e_local_mean"] = mean
        r["e_local_max"] = max(win)
        r["e_local_min"] = min(win)
        r["e_local_std"] = (sum((x - mean) ** 2 for x in win) / len(win)) ** 0.5
        r["e_n2_delta"] = n2 - es[i]
        r["e_n3_delta"] = n3 - es[i]
        r["e_p2_delta"] = es[i] - p2
        fut = es[i + 1:min(n, i + 4)]
        past = es[max(0, i - 3):i]
        r["e_future3_mean"] = sum(fut) / max(1, len(fut))
        r["e_past3_mean"] = sum(past) / max(1, len(past))
    return rows


def probabilities(sections, f, grid=None):
    """Per-section class probabilities, or None when the model is unavailable.

    This is the distilled UI-label student: our own audio features in, reference
    type probabilities out.  Runtime never reads external metadata or databases.
    """
    if not sections or not isinstance(f, dict) or not f.get("dt"):
        return None
    model = _load()
    if not model:
        return None
    try:
        rows = _segment_rows(sections, f, grid or {})
        if not rows:
            return None
        X = np.array([[float(r.get(k, 0.0) or 0.0) for k in model["features"]]
                      for r in rows], dtype=np.float64)
        xs = (X - model["mean"]) / model["scale"]
        if "W1" in model:
            a = np.maximum(0.0, xs @ model["W1"] + model["b1"])
            z = a @ model["W2"] + model["b2"]
        else:
            z = xs @ model["coef"].T + model["intercept"]
        z -= z.max(axis=1, keepdims=True)
        p = np.exp(z)
        p /= p.sum(axis=1, keepdims=True)
        classes = [str(x) for x in model["classes"]]
        return [dict(zip(classes, (float(x) for x in row))) for row in p]
    except Exception:  # noqa: BLE001
        return None


def decode(probs):
    """Viterbi-smooth per-section probabilities using the learned transitions."""
    if not probs:
        return []
    model = _load()
    classes = [str(x) for x in (model or {}).get("classes") or []]
    if not classes or len(classes) != len(probs[0]):
        return []
    A = (model or {}).get("trans")
    if A is None or A.shape != (len(classes), len(classes)):
        return [classes[max(range(len(classes)), key=lambda j: probs[i].get(classes[j], 0.0))]
                for i in range(len(probs))]
    n, k = len(probs), len(classes)
    lp = np.log(np.maximum(
        np.array([[float(pr.get(c, 0.0)) for c in classes] for pr in probs], dtype=np.float64),
        1e-9))
    la = np.log(np.maximum(A, 1e-9))
    li = np.log(np.ones(k, dtype=np.float64) / k)
    dp = np.empty((n, k))
    back = np.zeros((n, k), dtype=int)
    dp[0] = li + lp[0]
    for i in range(1, n):
        for c in range(k):
            best = dp[i - 1] + la[:, c]
            j = int(np.argmax(best))
            dp[i, c] = best[j] + lp[i, c]
            back[i, c] = j
    seq = [int(np.argmax(dp[-1]))]
    for i in range(n - 1, 0, -1):
        seq.append(int(back[i, seq[-1]]))
    seq.reverse()
    return [classes[i] for i in seq]


def apply(sections, f, grid=None):
    """Return sections with model types; silently keep input on any failure."""
    probs = probabilities(sections, f, grid)
    if not probs:
        return sections
    out = []
    for sec, pr in zip(sections, probs):
        rec = dict(sec)
        if pr:
            rec["type"] = str(max(pr, key=pr.get))
        else:
            rec["type"] = str(sec.get("type") or "groove")
        out.append(rec)
    return out
