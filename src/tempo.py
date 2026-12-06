"""Conservative fast-kick tempo evidence; mirrored in ercue/model/tempo.py."""
import numpy as np


BPM_MIN = 60.0
BPM_MAX = 300.0


def kick_bpm(envelope, dt, *, min_bpm=BPM_MIN, min_peaks=8):
    """Fit a regular strong pulse train; return zero without steady evidence.

    Fast tempo needs actual strong low-frequency onsets, not just a harmonic of
    the autocorrelation. Weak offbeats and irregular fills must not double it.
    """
    e = np.asarray(envelope, dtype=np.float64)
    if e.ndim != 1 or e.size < 16 or not np.isfinite(e).all() or not 0 < dt < .1:
        return 0.0
    e = np.maximum(e - np.median(e), 0.0)
    peaks = np.flatnonzero((e[1:-1] > e[:-2]) & (e[1:-1] >= e[2:])) + 1
    if peaks.size < min_peaks:
        return 0.0
    floor = float(np.percentile(e[peaks], 90)) * .4
    if floor <= 1e-12:
        return 0.0
    peaks = peaks[e[peaks] >= floor]
    # Keep the stronger peak when one kick produces several adjacent maxima.
    selected = []
    for i in peaks:
        if selected and (i - selected[-1]) * dt < .14:
            if e[i] > e[selected[-1]]:
                selected[-1] = i
        else:
            selected.append(i)
    if len(selected) < min_peaks:
        return 0.0
    p = np.asarray(selected)
    denom = e[p - 1] - 2 * e[p] + e[p + 1]
    delta = np.divide(.5 * (e[p - 1] - e[p + 1]), denom,
                      out=np.zeros_like(denom), where=np.abs(denom) > 1e-12)
    ts = (p + np.clip(delta, -.5, .5)) * dt
    gaps = np.diff(ts)
    period = float(np.median(gaps))
    if not 60 / BPM_MAX - dt <= period <= 60 / min_bpm + dt:
        return 0.0
    tol = max(period * .12, dt * 1.5)
    steps = np.maximum(1, np.rint(gaps / period))
    if (np.mean(steps == 1) < .6
            or np.mean(np.abs(gaps - steps * period) <= tol) < .9):
        return 0.0
    beats = np.concatenate(([0.0], np.cumsum(steps)))
    # Fit across the whole window instead of turning a one-frame gap into BPM.
    centered = beats - beats.mean()
    variance = float(np.dot(centered, centered))
    if variance <= 0:
        return 0.0
    period = float(np.dot(centered, ts - ts.mean()) / variance)
    residual = ts - (ts.mean() + centered * period)
    if period <= 0 or np.percentile(np.abs(residual), 90) > tol:
        return 0.0
    bpm = 60 / period
    if not min_bpm - .5 <= bpm <= BPM_MAX + .5:
        return 0.0
    return min(BPM_MAX, max(min_bpm, bpm))


def fast_kick_bpm(envelope, dt):
    """Confirm 200..300 BPM only from at least twelve strong low-frequency hits."""
    return kick_bpm(envelope, dt, min_bpm=200.0, min_peaks=12)


def vote_bpm(values):
    """Keep the actual samples inside the modal bin; do not add half a BPM."""
    vals = np.asarray(values, dtype=np.float64)
    bins = np.arange(BPM_MIN, BPM_MAX + 2, 1.0)
    hist, edges = np.histogram(vals, bins=bins)
    peak = int(np.argmax(hist))
    selected = vals[(vals >= edges[peak]) & (vals < edges[peak + 1])]
    if selected.size == 0:
        return 0.0, 0.0
    return float(np.median(selected)), float(selected.size / vals.size)


def fast_grid_bpm(envelope, dt, candidates, radius=.6, *, min_bpm=200.0, min_beats=12):
    """Confirm dense fast kicks by beat/midbeat contrast and occupied beat slots."""
    e = np.asarray(envelope, dtype=np.float64)
    if e.ndim != 1 or e.size < 16 or not np.isfinite(e).all() or not 0 < dt < .1:
        return 0.0
    e = np.maximum(e - np.median(e), 0)
    if e.max() <= 1e-12:
        return 0.0

    def score(bpm):
        period = 60 / bpm
        n = int(e.size * dt / period) - 1
        if n < min_beats:
            return 0.0
        times = (np.arange(n)[None, :] + np.arange(16)[:, None] / 16) * period
        shifts = np.arange(-max(1, int(round(.12 * period / dt))),
                           max(1, int(round(.12 * period / dt))) + 1)

        def take(at):
            indices = np.rint(at / dt).astype(int)[:, :, None] + shifts
            return e[np.clip(indices, 0, e.size - 1)].max(axis=2)

        on, off = take(times), take(times + period / 2)
        mean = on.mean(axis=1)
        contrast = 1 - off.mean(axis=1) / np.maximum(mean, 1e-12)
        even, odd = on[:, ::2].mean(axis=1), on[:, 1::2].mean(axis=1)
        balance = np.minimum(even, odd) / np.maximum(np.maximum(even, odd), 1e-12)
        floor = np.percentile(on, 90, axis=1)[:, None] * .25
        occupied = np.mean(on > np.maximum(floor, 1e-12), axis=1)
        return float(np.max(np.where((balance >= .55) & (occupied >= .45), contrast, 0)))

    best_bpm, best_score = 0.0, .25
    for candidate in candidates:
        if not min_bpm - .5 <= candidate <= BPM_MAX + .5:
            continue
        for bpm in np.arange(max(min_bpm, candidate - radius), min(BPM_MAX, candidate + radius) + .001, .5):
            value = score(bpm)
            if value > best_score:
                best_bpm, best_score = float(bpm), value
    if best_bpm:
        for bpm in np.arange(max(min_bpm, best_bpm - .5), min(BPM_MAX, best_bpm + .5) + .001, .1):
            value = score(bpm)
            if value > best_score:
                best_bpm, best_score = float(bpm), value
    return best_bpm


FAST_DOUBLE_GUARD_BPM = 240.0
FAST_DOUBLE_GUARD_RATIO = 1.02


def _peak_score(peaks, bpm, tol=.02):
    """Strongest scan-grid score near ``bpm`` (0 when absent)."""
    best = 0.0
    try:
        target = float(bpm)
    except (TypeError, ValueError):
        return 0.0
    for b, score in peaks or ():
        try:
            b, score = float(b), float(score)
        except (TypeError, ValueError):
            continue
        if b > 0 and abs(b - target) <= max(.5, target * float(tol)):
            best = max(best, score)
    return best


def _fast_looks_double_time(fast, peaks):
    """Reject a fast pulse when a stronger supported half-time peak exists.

    144.4 BPM tracks often have kicks on every 8th note; the low-frequency
    pulse then looks like 288.8.  The old fast path returned that value before
    the normal scan candidate check, so Addicted 2 Love showed 288.85 BPM.
    Keep genuine 200..240 BPM tracks (where ``pick_bpm`` may legitimately choose
    half-time), but for >240 prefer the fast result only when its scan peak is
    at least as strong as the half-time peak.
    """
    try:
        fast = float(fast)
    except (TypeError, ValueError):
        return False
    if fast <= FAST_DOUBLE_GUARD_BPM:
        return False
    fast_score = _peak_score(peaks, fast)
    half_score = _peak_score(peaks, fast / 2.0)
    return bool(fast_score > 0 and half_score > 0
                and half_score >= fast_score * FAST_DOUBLE_GUARD_RATIO)


def fast_feature_bpm(features, peaks, meta=None):
    """Use interval evidence first; dense mixes also need a matching half-tempo peak.

    ``meta`` is an optional diagnostic dict.  When the fast candidate is rejected
    as double-time it receives ``{"double_time": <bpm>}`` so the caller can also
    invalidate Beat This' bar-phase anchor.
    """
    e, dt = features["Elow"], features["dt"]

    def _reject(value):
        if not _fast_looks_double_time(value, peaks):
            return False
        if isinstance(meta, dict):
            meta["double_time"] = float(value)
        return True

    direct = fast_kick_bpm(e, dt)
    if direct:
        return 0.0 if _reject(direct) else direct
    candidates = [b for b, score in peaks if 200 <= b <= BPM_MAX
                  and any(abs(2 * half - b) <= 1 and hs >= .7 * score for half, hs in peaks)]
    direct = fast_grid_bpm(e, dt, candidates)
    if direct:
        if _reject(direct):
            return 0.0
        return float(min(candidates, key=lambda b: abs(b - direct)))
    if len(e) * dt < 45 or not candidates:
        return 0.0
    # Breaks and fills can hide a stable fast pulse in a whole-track average.
    width = int(30 / dt)
    votes = [fast_grid_bpm(e[start:start + width], dt, candidates)
             for start in np.linspace(0, len(e) - width, 4).astype(int)]
    good = [v for v in votes if v > 0]
    if len(good) >= 3 and max(good) - min(good) <= 1:
        chosen = float(min(candidates, key=lambda b: abs(b - np.median(good))))
        return 0.0 if _reject(chosen) else chosen
    return 0.0
