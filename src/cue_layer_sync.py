# -*- coding: utf-8 -*-
"""码表图层的**绑定解析 / 缓存键 / 行指纹**（**纯逻辑，无 Qt 依赖**）。

背景（2026-11-30 → 2026-12-01 用户需求变化）
--------------------------------------------
2026-11-30 用户报「码表的缩略图和我现在这个图层正在用的码表对不上」。当时误判成
"引擎同一时刻只能装一张表"，于是做了一套「引擎全局生效表 / 本层绑定对不上」的
提示（**已整体删除**，方向错了）。2026-12-01 用户澄清真实需求：

    我要的是每一个图腾的码表单独的…我现在不是有两个码表吗？就是我这两个码表
    分别给两个楼层，然后这两个楼层都要能用。

⇒ **码表绑定是每个图层自己的属性**，引擎每层各装各的表、各推各的片段序列。
本模块只保留与"每层绑定"相关的纯逻辑：

· `norm_path` / `base_name` / `stat_key`：路径与包指纹口径（缩略图/行缓存失效判据）；
· `row_signature`：码表素材行的重建判据（素材集合 + 本层包路径 + 包 mtime/size）；
· `resolve_path` / `resolve_binding` / `migrate_binding`：把图层配置里的绑定解析成
  **磁盘上真实存在的包路径**，并顺带完成老工程迁移（只有 `cuesheet_id` 文件名 ⇒
  补写 `cuesheet_path` 完整路径；更老的"全局唯一码表"字段由 `ui_main` 迁移到第一个
  码表图层）。

⚠ 本模块不得 import Qt / i18n（要能单测，见 `tests/test_cuesheet_layer_binding.py`）。
"""
import os


def norm_path(path):
    """路径比较口径：`abspath` + `normcase`（Windows 大小写/斜杠不敏感）。

    失败（路径为空/非法）时退化成 normcase 原文，绝不再抛。
    """
    s = str(path or "")
    if not s:
        return ""
    try:
        return os.path.normcase(os.path.abspath(s))
    except (OSError, ValueError):
        return os.path.normcase(s)


def base_name(path):
    s = str(path or "").strip()
    if not s:
        return ""
    try:
        return os.path.basename(s)
    except (OSError, ValueError):
        return s


def stat_key(path):
    """(mtime_ns, size)；取不到 → (0, 0)。

    缩略图缓存/行重建的失效判据必须含**包文件的 mtime**：同名 `.ercue` 重新导出后
    包内 `thumbs/cX.png` 可能换了图但 clip_id/文件名不变（只按路径缓存会一直显示旧图）。
    """
    try:
        st = os.stat(str(path))
        return (int(getattr(st, "st_mtime_ns", int(st.st_mtime * 1e9))), int(st.st_size))
    except (OSError, TypeError, ValueError):
        return (0, 0)


def row_signature(paths, engine_path="", mtime_ns=0, size=0):
    """码表图层的素材行指纹：素材路径集合 + 本层已装表路径 + 包 (mtime,size)。

    任何一项变了（换表 / 重新扫描 / 同名包重新导出）指纹就变 ⇒ 行必须重建；
    没变则可以跳过重建（GUI 线程不重复建 QListWidgetItem）。
    """
    try:
        ps = tuple(sorted(norm_path(p) for p in (paths or ()) if p))
    except (TypeError, ValueError):
        ps = ()
    return (ps, norm_path(engine_path), int(mtime_ns or 0), int(size or 0))


def resolve_path(ref, entries, must_exist=True):
    """把「路径 / 文件名 / 码表索引摘要」解析成磁盘上的包路径；解析不出 ⇒ ""。

    `ref` 可以是完整路径，也可以是历史字段 `cuesheet_id` 里存的文件名；
    `entries` 是码表索引摘要列表（`[{"path": ...}, ...]`，可为空）。
    """
    s = str(ref or "").strip()
    if not s:
        return ""
    if os.path.isfile(s):
        return s
    base = base_name(s)
    if base:
        for e in (entries or ()):
            ep = str((e or {}).get("path") or "")
            if not ep:
                continue
            if norm_path(ep) == norm_path(s) or base_name(ep) == base:
                if (not must_exist) or os.path.isfile(ep):
                    return ep
    return ""


def resolve_binding(layer, entries, must_exist=True):
    """把这个图层的配置绑定解析成包路径（**老工程迁移的唯一步骤**）。

    优先级：`cuesheet_path`（新字段，完整路径）→ `cuesheet_id`（历史字段：文件名或路径）
    → 在码表索引里按路径/文件名找。找不到 / 文件不存在 ⇒ ""。
    """
    if layer is None:
        return ""
    p = str(getattr(layer, "cuesheet_path", "") or "").strip()
    if p:
        r = resolve_path(p, entries, must_exist=must_exist)
        if r:
            return r
    cid = str(getattr(layer, "cuesheet_id", "") or "").strip()
    if cid:
        return resolve_path(cid, entries, must_exist=must_exist)
    return ""


def migrate_binding(layer, entries):
    """老工程迁移：把解析出的包路径写回图层（`cuesheet_id` 只有文件名 ⇒ 补 `cuesheet_path`）。

    返回解析到的路径（找不到 ⇒ ""，**不改写任何字段**，不丢原配置）。
    """
    p = resolve_binding(layer, entries)
    if not p or layer is None:
        return ""
    try:
        if str(getattr(layer, "cuesheet_path", "") or "") != p:
            layer.cuesheet_path = p
        if not str(getattr(layer, "cuesheet_id", "") or "").strip():
            layer.cuesheet_id = base_name(p)
        layer.is_cuesheet = True
    except Exception:                                            # noqa: BLE001
        pass
    return p
