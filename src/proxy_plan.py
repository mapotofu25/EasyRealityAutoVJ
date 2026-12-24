# -*- coding: utf-8 -*-
"""扫描前的代理检测：只读元数据，生成转码清单/原因/预计时间。"""
import os

from PySide6.QtCore import QThread, Signal

import av

import media_manager as mm
from proxy_policy import PX_1080, recommend_proxy


def _alpha(it, pf):
    has = getattr(it, "_has_alpha", None)
    if has is not None:
        return bool(has)
    try:
        if os.path.exists(it._thumb_path(".png")):
            return True
        if os.path.exists(it._thumb_path(".jpg")):
            return False
    except Exception:                                          # noqa: BLE001
        pass
    return ("yuva" in (pf or "")) or pf == "argb"


def _meta(it):
    cached = getattr(it, "_proxy_meta", None)
    if cached:
        return cached
    c = av.open(it.path, metadata_errors="replace")
    try:
        st = c.streams.video[0]
        dur = 0.0
        try:
            if st.duration and st.time_base:
                dur = float(st.duration * st.time_base)
        except Exception:                                      # noqa: BLE001
            dur = 0.0
        if dur <= 0:
            try:
                dur = float(c.duration) / 1e6
            except Exception:                                  # noqa: BLE001
                dur = 0.0
        if dur <= 0:
            dur = float(getattr(it, "duration", 0.0) or 0.0)
        fps = 0.0
        try:
            fps = float(st.average_rate or 0.0)
        except Exception:                                      # noqa: BLE001
            fps = 0.0
        m = {
            "codec": st.codec_context.name,
            "frames": int(st.frames or 0),
            "pf": st.codec_context.pix_fmt or "",
            "tag": str(st.codec_context.codec_tag or ""),
            "hidden_alpha": st.metadata.get("alpha_mode") == "1",
            "w": int(st.width or 0),
            "h": int(st.height or 0),
            "dur": max(0.0, dur),
            "fps": max(1.0, fps or 30.0),
        }
        it._proxy_meta = m
        return m
    finally:
        c.close()


def _classify(it):
    if getattr(it, "kind", "") != "video":
        return None, "非视频"
    # ★ 2026-11-25（用户）：勾了“排除打标/匹配”的视频也要参与代理检测；
    #   如果格式需要转码，照样列进转码列表（转完只扫描分析，不打标）。
    pp = getattr(it, "proxy_path", None)
    if pp and os.path.exists(pp):
        return None, "已有代理"
    try:
        m = _meta(it)
    except Exception as e:                                     # noqa: BLE001
        return None, "无法探测：%s" % type(e).__name__
    job, reason = recommend_proxy(m, _alpha(it, m["pf"]),
                                  mm.nvdec_supports(m["codec"], m["pf"], m["w"], m["h"]))
    if job is not None:
        job.update(item=it, path=it.path, excluded=bool(getattr(it, "excluded", False)))
    return job, reason


def build_plan(items, scope_label):
    jobs = []
    groups = {}
    skipped = {}
    ultra = 0
    ultra_items = []
    tag_secs = 0.0
    for it in items:
        try:
            m = _meta(it)
            px = max(1, m["w"] * m["h"])
            tag_secs += max(0.18, 0.34 * (px / float(PX_1080)))
        except Exception:                                      # noqa: BLE001
            tag_secs += 0.34
        job, why = _classify(it)
        if job is None:
            if why:
                skipped[why] = skipped.get(why, 0) + 1
                if why.startswith("超宽素材"):
                    ultra += 1
                    try:
                        ultra_items.append({
                            "path": it.path,
                            "name": os.path.basename(it.path),
                            "w": int(m["w"]),
                            "h": int(m["h"]),
                            "dur": float(m["dur"]),
                            "reason": why,
                        })
                    except Exception:                          # noqa: BLE001
                        pass
            continue
        jobs.append(job)
        key = (job["target"], job["category"])
        g = groups.setdefault(key, {"n": 0, "dur": 0.0, "eta": 0.0,
                                    "out_mb": 0.0, "target": job["target"],
                                    "category": job["category"],
                                    "reason": job["reason"], "items": []})
        g["n"] += 1
        g["dur"] += job["dur"]
        g["eta"] += job["eta"]
        g["out_mb"] += job["out_mb"]
        g["items"].append({
            "name": os.path.basename(str(job["path"])),
            "path": job["path"],
            "w": int(job["w"]), "h": int(job["h"]),
            "tw": int(job["tw"]), "th": int(job["th"]),
            "dur": float(job["dur"]),
        })
    trans_secs = sum(j["eta"] for j in jobs)
    return {
        "scope": scope_label,
        "items": len(items),
        "jobs": jobs,
        "groups": list(groups.values()),
        "skipped": skipped,
        "ultrawide": ultra,
        "ultrawide_items": ultra_items,
        "tag_secs": tag_secs,
        "trans_secs": trans_secs,
        "out_mb": sum(j["out_mb"] for j in jobs),
    }


class ProxyScanWorker(QThread):
    """后台探测（只读 metadata，不解码画面）。"""
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, items, scope_label):
        super().__init__()
        self.items = list(items)
        self.scope_label = scope_label

    def run(self):
        try:
            self.done.emit(build_plan(self.items, self.scope_label))
        except Exception as e:                                 # noqa: BLE001
            self.failed.emit("%s: %s" % (type(e).__name__, str(e)[:160]))


def fmt_secs(s):
    s = max(0.0, float(s or 0.0))
    if s < 60:
        return "%d 秒" % int(round(s))
    return "%.1f 分钟" % (s / 60.0)
