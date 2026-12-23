"""Offline grid primitives shared by the DJ2106 model and AVJ. No scanner imports."""
import numpy as np


def anchor_phase_fix(grid, feats):
    """用**不吸附网格**的分段边界反推八拍相位，必要时把 anchor 挪回对齐位置。

    现场问题（用户）：「八拍线整首偏 4 拍」。真实段落边界落在 ±4 拍外时，说明
    整首网格晚了半句。只在证据一致（边界相位离散度 ≤1 拍、偏移 ≥1.5 拍、
    边界数 ≥6）时生效 —— 与 ERLIB `scanner.scan_one` 的判据逐字一致。
    """
    if not isinstance(grid, dict) or not grid:
        return
    try:
        import sections as _sec
        f = feats.get("f")
        dur = float(feats.get("dur") or 0.0)
        bl = float((grid or {}).get("beat_len") or 0.0)
        an = float((grid or {}).get("anchor") or 0.0)
        if f is None or dur <= 0 or bl <= 0:
            return
        raw = _sec.auto_segments(f, dur=dur, grid=None) or []
        ts = [float(x["t0"]) for x in raw[1:]]
        if len(ts) < 6:
            return
        mods = np.array([((t - an) / bl) % 8.0 for t in ts])
        cand = np.arange(0.0, 8.0, 0.25)

        def _cd(x, c):
            return (x - c + 4.0) % 8.0 - 4.0

        best = min(cand, key=lambda c: float(np.mean(np.abs(_cd(mods, c)))))
        dev = float(np.mean(np.abs(_cd(mods, best))))
        if abs(best) >= 1.5 and dev <= 1.0:
            sh = -int(round(best))
            new = (an + sh * bl) % (8.0 * bl)
            grid["anchor"] = round(float(new), 4)
            grid["phase_fix"] = int(sh)
            base = float(grid.get("base_anchor") or 0.0)
            grid["phrase"] = int(round((new - base) / bl)) % 8
            for sg in (grid.get("segments") or []):
                if isinstance(sg, dict) and "anchor" in sg:
                    sg["anchor"] = round(float(sg["anchor"]) + sh * bl, 4)
    except Exception:                                            # noqa: BLE001
        pass


# ==========================================================================
# 网格
# ==========================================================================
def _grid_and_feats(sig, sr, dur, path=""):
    """整曲网格 + 复用给段落分段的 STFT 特征。失败返回 `({}, {})`。"""
    try:
        import beatgrid as _bg
        feats = {}
        g = _bg.grid_from_signal(sig, sr, None, path=path, dur=dur,
                                 use_vdj=False, out_feats=feats, dj2106=True)
        if g:
            if dur > _bg.GRID_MAXSEC:
                mono, hz = _bg.resample(sig, sr, _bg.SR_TARGET)
                feats = {"f": _bg.features(mono, hz), "dur": len(mono) / hz}
            anchor_phase_fix(g, feats)
        return (g or {}), feats
    except Exception:                                            # noqa: BLE001
        return {}, {}
