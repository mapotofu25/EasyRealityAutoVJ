"""Offline grid, section and performance markers shared with ERLIB DJ2106.

File scans use the shipped DJ2106 classifier. Legacy signal-only tools can
still call segments_for_signal without a file or the audio models.
"""
from __future__ import annotations
from app_paths import data_root
from app_paths import storage_join

import io
import json
import os

import numpy as np
from scan_grid import anchor_phase_fix, _grid_and_feats


# ==========================================================================
# 解码
# ==========================================================================
MODEL_ID = "DJ2106"


def decode_audio(path):
    import soundfile as sf
    try:
        with sf.SoundFile(path) as audio:
            sr = audio.samplerate
            sig = np.empty(len(audio), dtype=np.float32)
            offset = 0
            energy = mixed = 0.
            for data in audio.blocks(blocksize=65536, dtype="float32", always_2d=True):
                if not np.isfinite(data).all():
                    raise ValueError("音频包含无效采样")
                mono = data.mean(axis=1)
                sig[offset:offset+len(data)] = mono
                offset += len(data)
                energy += float(np.sum(data*data, dtype=np.float64)) / data.shape[1]
                mixed += float(np.sum(mono*mono, dtype=np.float64))
    except sf.LibsndfileError as exc:
        raise ValueError("格式不支持或文件损坏，请转为 WAV / FLAC") from exc
    if not offset or energy < offset*1e-12:
        raise ValueError("音频为空或静音")
    if mixed < energy*1e-5:
        raise ValueError("声道混合后抵消，请检查相位")
    return sig[:offset], sr, offset / sr


# ==========================================================================
# 分段模式（与 ERLIB 共用同一份设置）
# ==========================================================================
def seg_mode():
    """`structure`（默认）/ `timbre` / `energy`。

    优先级：环境变量 `ERLIB_SEG_MODE` > `%LOCALAPPDATA%\\AutoVJ\\erlib_settings.json`
    的 `seg_mode` > 默认 `structure`。**必须读同一份设置**，否则用户在 ERLIB 里
    切成音色分段后，主程序扫描仍是另一套边界。
    """
    m = (os.environ.get("ERLIB_SEG_MODE") or "").strip().lower()
    if not m:
        try:
            sp = storage_join(str(data_root()), "erlib_settings.json")
            with io.open(sp, "r", encoding="utf-8") as f:
                m = str((json.load(f) or {}).get("seg_mode") or "").strip().lower()
        except Exception:                                        # noqa: BLE001
            m = ""
    return m or "structure"


# ==========================================================================
# 八拍相位反推修正（2026-11-18）
# ==========================================================================


def grid_for_signal(sig, sr, dur, path=""):
    """整曲网格（ERLIB 口径：`use_vdj=False` + 相位反推）。失败返回 {}。"""
    return _grid_and_feats(sig, sr, dur, path=path)[0]


# ==========================================================================
# 段落 / 能量
# ==========================================================================
def segments_for_signal(sig, sr, dur, grid, feats, mode=None, grid_manual=None):
    """返回 `(sections, sections_raw)`；完全照 ERLIB 扫描器。

    `sig/sr` 只有 timbre 模式用得到（`timbre_seg.edges` 要原始波形）。
    `feats` = `beatgrid.grid_from_signal(out_feats=...)` 的产物（`f`/`dur`）。
    `grid_manual` = 用户手改的 BPM/anchor/分段；有就用**生效网格**做段落吸附，
    与旧版 `_one()` 行为一致（ERLIB 没有手动层，传 None 时逐值同源）。
    """
    import sections as S

    mode = (mode or seg_mode()).strip().lower()
    f = (feats or {}).get("f")
    d2 = float((feats or {}).get("dur") or 0.0)
    if f is None or d2 <= 0 or not grid:
        return None, None
    gm = S.grid_from_meta({"grid": grid,
                           "grid_manual": grid_manual or {}}) or None
    _g_for_struct = gm or grid

    sg = None
    from_struct = False
    if mode == "structure":
        try:
            import structure_seg as _sseg
            base = S.auto_segments(f, dur=d2, grid=gm)
            # ★ 2026-11-18：auto_segments 可能折了 anchor（返回的是折后结果）。
            #   必须**立刻**把折后 anchor 写回 grid/gm，再用它做结构边界/吸附；
            #   否则 sections 吸在旧 anchor、grid 写新 anchor ⇒ 差 4 拍。
            _af0 = S.take_folded_anchor()
            if _af0 is not None and isinstance(grid, dict):
                grid["anchor"] = _af0
                try:
                    grid["phrase"] = int((int(grid.get("phrase") or 0) - 4) % 8)
                except (TypeError, ValueError):
                    grid["phrase"] = 0
                gm = S.grid_from_meta(
                    {"grid": grid, "grid_manual": grid_manual or {}}) or gm
                _g_for_struct = gm or grid
            se = _sseg.structure_edges_hybrid(f, d2, _g_for_struct, base)
            if se and len(se) >= 3:
                sg2 = S.segments_from_edges(f, se, dur=d2, grid=gm, post=False)
                lim = max(len(base or []) + 3, int(len(base or []) * 1.4))
                if sg2 and len(sg2) <= lim:
                    sg = sg2
                    from_struct = True
        except Exception:                                        # noqa: BLE001
            sg = None
    elif mode == "timbre":
        try:
            import timbre_seg as _tseg
            te = _tseg.edges(sig, sr, grid, dur=dur)
            if te and len(te) >= 3:
                sg = S.segments_from_edges(f, te, dur=d2, grid=gm)
                from_struct = True
        except Exception:                                        # noqa: BLE001
            sg = None

    if sg is None:
        sg = S.auto_segments(f, dur=d2, grid=gm)

    # 折过锚点 ⇒ 写回网格；phrase 同步 −4（否则 (anchor, phrase) 自相矛盾）
    af = S.take_folded_anchor()
    if af is not None and isinstance(grid, dict):
        grid["anchor"] = af
        try:
            ph = int(grid.get("phrase") or 0)
            grid["phrase"] = int((ph - 4) % 8)
        except (TypeError, ValueError):
            grid["phrase"] = 0

    if from_struct:
        sgr = sg
    else:
        sgr = S.auto_segments(f, dur=d2, grid=None, phrase_grid=gm)
    # ★ 2026-12-06：与 ERLIB 对齐 —— 类型模型训练用的是 raw 八拍段；
    #   显示/推理也统一用 raw，否则 defrag 后的段数与训练时不一致，
    #   同一首歌在 ERLIB / AutoVJ 会得到不同段落。sg 保留兼容入口，
    #   但内容与 sgr 一致。
    try:
        import phrase_struct as _ps
        if sgr:
            sgr = _ps.annotate_sections_model(sgr, f, gm or grid, defrag=False)
            sg = [dict(s) for s in sgr]
        elif sg:
            sg = _ps.annotate_sections_model(sg, f, gm or grid, defrag=False)
    except Exception:                                            # noqa: BLE001
        pass
    return (sg or None), (sgr or None)


def analyze_signal(sig, sr, dur, path="", grid_manual=None):
    """一次算完网格 + 段落；返回可直接并进 `music_meta[path]` 的 dict。"""
    if path:
        from beatgrid import GRID_VER
        from erlib.dj2106.scan16 import analyze
        result = analyze(path, sig, sr, dur)
        grid = result["grid"]
        grid.update(grid_ver=GRID_VER, build_origin="auto")
        marks = result["marks"] or []
        return dict(grid=grid, sections=result["sections"], sections_raw=result["sections_raw"],
                    sections_auto=True, build_up=marks[0] if len(marks) == 1 else marks,
                    build_ups=marks)
    grid, feats = _grid_and_feats(sig, sr, dur, path=path)
    out = {}
    if not grid:
        return out
    out["grid"] = grid
    try:
        sg, sgr = segments_for_signal(sig, sr, dur, grid, feats,
                                      grid_manual=grid_manual)
        if sg:
            out["sections"] = sg
            out["sections_raw"] = sgr
            out["sections_auto"] = True
    except Exception:                                            # noqa: BLE001
        pass
    return out


def merge_scan(previous, analysis):
    """A model prediction never overwrites an explicit edit (including Clear)."""
    row = dict(previous or {})
    row.update(analysis)
    previous = previous or {}
    grid = previous.get("grid")
    origin = grid.get("build_origin") if isinstance(grid, dict) else None
    legacy = origin is None and (previous.get("build_up") or previous.get("build_ups"))
    if origin == "manual" or legacy:
        for key in ("build_up", "build_ups"):
            if key in previous:
                row[key] = previous[key]
            else:
                row.pop(key, None)
        row["grid"] = dict(row.get("grid") or {}, build_origin="manual")
    if previous.get("sections_auto") is False and previous.get("sections"):
        for key in ("sections", "sections_raw", "sections_auto"):
            row[key] = previous.get(key)
    return row
