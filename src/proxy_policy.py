"""代理规则入口。推荐格式不授予覆盖权限。

proxy_plan 读取元数据后调用 recommend_proxy。用户选择转码后，proxy_convert
在写入前通过 may_replace 判断原片归属和占用。旧项目没有引用标识时沿用路径判断。
"""
import os
import re


def inside_library(path, root):
    if not path or not root:
        return False
    try:
        source, folder = (os.path.normcase(os.path.realpath(os.path.abspath(x)))
                          for x in (path, root))
        return source != folder and os.path.commonpath((source, folder)) == folder
    except (ValueError, OSError, TypeError):
        return False


def may_replace(item, path, root, in_use):
    """Missing historical ownership uses location. Explicit links always win."""
    return (not getattr(item, "_reference_only", False)
            and inside_library(path, root)
            and not os.path.islink(path)
            and not in_use(path))


def _path_key(path):
    # Lexical only: startup must not probe thousands of offline/network files.
    return os.path.normcase(os.path.normpath(path))


def _external_proxy(path):
    # Older releases marked out-of-library originals only in the proxy name.
    # An ordinary in-library proxy could instead mean "busy while encoding".
    if not isinstance(path, str):
        return False
    parts = path.replace("\\", "/").lower().rsplit("/", 3)
    return (len(parts) >= 3 and parts[-3:-1] == ["已转码", "external"]
            and re.fullmatch(r"[0-9a-f]{8}_.+\.mov", parts[-1]) is not None)


def _references(data):
    rows = data.get("proxy_meta")
    paths = data.get("proxy_paths")
    rows = rows if isinstance(rows, dict) else {}
    protected = {_path_key(path) for path, row in rows.items()
                 if isinstance(row, dict) and str(row.get("reference_only")).lower() in ("true", "1")}
    if isinstance(paths, dict):
        for path, proxy in paths.items():
            row = rows.get(path)
            managed = isinstance(row, dict) and row.get("reference_only") is False
            if not managed and _external_proxy(proxy):
                protected.add(_path_key(path))
    return protected


def _mark_source(data, path, reference):
    rows = data.get("proxy_meta")
    if not isinstance(rows, dict):
        rows = data["proxy_meta"] = {}
    if not isinstance(rows.get(path), dict):
        rows[path] = {}
    rows[path]["reference_only"] = reference


def remember_import(data, item):
    """Explicit import decisions override stale historical proxy hints."""
    paths = data.get("proxy_paths")
    rows = data.get("proxy_meta")
    if getattr(item, "_reference_only", False):
        _mark_source(data, item.path, True)
    elif isinstance(paths, dict) and _external_proxy(paths.get(item.path)):
        _mark_source(data, item.path, False)
    elif isinstance(rows, dict) and isinstance(rows.get(item.path), dict):
        rows[item.path].pop("reference_only", None)


def restore_imports(data, library):
    protected = _references(data)
    if protected:
        for path, item in library.items():
            if _path_key(path) in protected:
                item._reference_only = True


def remap_imports(data, mapping):
    """Follow resolved source paths without losing a link on key collisions."""
    moves = {_path_key(old): new for old, new in mapping.items()}
    protected = _references(data)
    for key in ("proxy_paths", "proxy_meta"):
        rows = data.get(key)
        if not isinstance(rows, dict):
            continue
        for path, value in list(rows.items()):
            target = moves.get(_path_key(path))
            if target and target != path:
                # A proxy already attached to the new path takes precedence.
                rows.setdefault(target, value)
                del rows[path]
    for old, target in moves.items():
        if old in protected or _path_key(target) in protected:
            _mark_source(data, target, True)


FIT_W, FIT_H = 1920, 1080
PX_1080 = FIT_W * FIT_H


def _even(v):
    return max(2, int(round(v)) // 2 * 2)


def _target_size(w, h):
    s = min(1.0, FIT_W / float(w or 1), FIT_H / float(h or 1))
    return _even(w * s), _even(h * s)


_NAMES = {"h264": "H.264", "hevc": "HEVC", "vp8": "VP8", "vp9": "VP9", "av1": "AV1",
          "libdav1d": "AV1", "mjpeg": "MJPEG", "prores": "ProRes", "dnxhd": "DNxHD",
          "cfhd": "CineForm", "qtrle": "QuickTime Animation", "hap": "HAP", "png": "PNG",
          "rawvideo": "RAW"}
_LIGHT = ("h264", "hevc", "vp9", "av1", "libdav1d")


def recommend_proxy(m, alpha, gpu=None):
    """只根据媒体属性选择输出格式。已有代理由调用方检查。

    `gpu`：显卡能否直接解码这个素材（`media_manager.nvdec_supports`）；None = 没开 GPU 解码。
    能解的不转，解不了的转 DXV。DXV 不走 NVDEC，由下面的分支判断能不能走 GPU。
    """
    codec, pf = m["codec"], m["pf"]
    old_dxv = codec == "dxv" and m.get("tag") == "DXDI"
    w, h, dur = m["w"], m["h"], m["dur"]
    if w <= 0 or h <= 0:
        return None, "分辨率未知"
    px = w * h
    wide = w / h >= 2.2
    if m.get("hidden_alpha"):
        return None, "透明层在独立数据里，转码会丢失，保留原片"
    if wide and (gpu is not False or alpha or codec == "dxv" and not (
            old_dxv or "yuv" in pf or w % 4 or h % 4)):
        return None, "超宽素材：保持原分辨率，不转码"
    if gpu:
        return None, "显卡可以直接解码"

    # Classify by source dimensions before the codec-specific shortcuts.
    uhd = not wide and max(w, h) >= 3840 and min(w, h) >= 2160
    if wide:
        target, category = "dxv", "显卡不能解码的超宽素材"
        reason = "转 DXV 走 GPU，保持原分辨率。转码文件可能比原片大很多。"
    elif uhd:
        alpha = alpha or pf.startswith(("yuva", "gbrap", "argb", "bgra", "ya"))
        target = "prores" if alpha else "dxv"
        category = "4K 带 Alpha" if alpha else "4K 降 1080p"
        reason = "转为 1080p，降低播放解码负担。转码文件可能比原片大。"
    elif codec == "dxv":
        if "yuva" in pf:
            alpha = True
        if "yuv" in pf and "rgba" not in pf:
            target = "prores" if alpha else "dxv"
            category = "DXV-YUV 带 Alpha" if alpha else "DXV-YUV 格式"
            reason = ("DXV-YUV 带 alpha：只能 CPU 软解，转 ProRes 保透明"
                      if alpha else "DXV-YUV 只能 CPU 软解，转 DXV 走 GPU")
        elif old_dxv:
            # DXV 1/2 的压缩块不是 BC 纹理，播放器只能软解。
            if alpha:
                return None, "旧版 DXV 带 alpha：转 ProRes 后仍用 CPU，保留原片"
            target, category = "dxv", "旧版 DXV 格式"
            reason = "旧版 DXV 只能 CPU 软解，转新版 DXV 走 GPU"
        elif px > PX_1080 * 1.02:
            target = "prores" if alpha else "dxv"
            category = "高分辨率 DXV 带 Alpha" if alpha else "高分辨率 DXV 降 1080p"
            reason = ("转 1080p ProRes 保透明"
                      if alpha else "降至 1080p，降低磁盘码率")
        elif w % 4 or h % 4:
            # ★ 2026-11-12：GpuDxvPlayer 要求宽高是 4 的倍数；2048×858 /
            #   1920×810 / 1920×1070 这类会被拒绝并退回 PyAV 软解。
            #   转成 pad 到 4 倍数的 DXV（尺寸基本不变），重新走 GPU。
            target = "prores" if alpha else "dxv"
            category = "尺寸不是 4 的倍数（带 Alpha）" if alpha else "尺寸不是 4 的倍数"
            reason = ("DXV 尺寸不是 4 的倍数，GPU 会退回 CPU；转 ProRes 保 alpha"
                      if alpha else
                      "DXV 尺寸不是 4 的倍数，GPU 会退回 CPU；pad 到 4 倍数走 GPU")
        else:
            return None, "1080p DXV 已走 GPU"
    elif not codec:
        return None, "编码未知"
    elif alpha:
        # 自带的 DXV 编码器写不出透明，ProRes 又比多数原片更吃 CPU。
        return None, "带透明：转 ProRes 后仍用 CPU，保留原片"
    elif gpu is None and codec in _LIGHT:
        return None, "没开 GPU 解码，4K 以下不转"
    else:
        name = _NAMES.get(codec, codec.upper())
        target = "dxv"
        category = ("显卡不能解码的 %s" if codec in _LIGHT else "%s 格式") % name
        reason = "显卡不能解码，只能用 CPU；转 DXV 走 GPU"

    tw, th = (_even(w), _even(h)) if wide else _target_size(w, h)
    if target == "dxv" and (tw % 4 or th % 4):
        tw = (int(tw) + 3) // 4 * 4
        th = (int(th) + 3) // 4 * 4
        reason += "（代理 %d×%d）" % (tw, th)
    if target == "dxv":
        speed = 0.70 if px > PX_1080 * 1.02 else 0.80
    else:
        speed = 0.31 if px > PX_1080 * 1.02 else 1.20
    eta = dur / max(0.05, speed) + 0.4
    out_mb = dur * (5.0 if target == "dxv" else 34.0) * max(1.0, tw * th / PX_1080)
    return {
        "uhd": uhd,
        # 除原有的几类外，都按 4K 的流程校验帧数和源文件后才替换原片。
        "careful": uhd or wide or old_dxv or codec not in ("dxv", "mjpeg"),
        "source_frames": m.get("frames", 0),
        "codec": codec,
        "pf": pf,
        "w": w, "h": h,
        "tw": tw, "th": th,
        "dur": dur,
        "fps": m["fps"],
        "alpha": bool(alpha),
        "target": target,
        "category": category,
        "reason": reason,
        "eta": eta,
        "out_mb": out_mb,
    }, ""
