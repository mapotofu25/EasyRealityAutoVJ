"""Shared result policy for software and accelerated video scans. No GUI dependencies."""
from tags_def import (
    DYNAMIC_FLICKER, DYNAMIC_TAGS, COVERAGE_FULL, COVERAGE_PART,
    COVERAGE_TAGS, COVERAGE_FULL_THRESHOLD,
)


def merge_scan_tags(existing_tags, manual_tags, disabled_tags, *,
                    motion, flicker, coverage):
    """**纯函数**：把「快速重扫」检测出的动态/频闪/铺满度结果合并进自动标签。

    从 `DynTagScanThread.run()` 里抽出来，便于单元测试（原实现与 cfg/线程/self 耦合，
    只能靠起整个 GUI 才能验证）。**无任何副作用**：

    - 绝不读取/写入 `cfg`、文件或 `self`；只按入参计算并返回**新的**列表。
    - 绝不返回、绝不修改 `manual_tags` / `disabled_tags`（这两个是"用户意志"，重扫碰不得）。
    - `existing_tags` 不被就地修改（内部先 `list(existing_tags)` 复制）。

    Args:
        existing_tags: 当前自动标签列表（`MediaItem.tags` 的快照）。
        manual_tags:   用户手动标签（仅用于"不复活"语义的说明，本函数**不读也不用**它，
                       保留参数是为了让调用点语义自明、并便于将来断言）。
        disabled_tags: 被用户取消的自动标签 —— 命中者**不复活**。
        motion:        三档动态词之一；`""`（打不开）⇒ **原样返回**，整个列表不动。
        flicker:       是否频闪（True 时补 `DYNAMIC_FLICKER`）。
        coverage:      铺满度 0~1；None ⇒ 保留原铺满度词不动。

    Returns:
        合并后的新标签列表。

    语义（与旧内联实现逐条等价）：
      1. `motion` 为空 → `return list(existing_tags)`（完全不变，含动态/铺满度/亮度词）。
      2. 先剔除旧动态词，按新 `motion`/`flicker` 补词（命中 `disabled_tags` 的跳过）。
      3. `coverage is not None` → 剔除旧铺满度词，`>= COVERAGE_FULL_THRESHOLD` 补「铺满」
         否则补「局部」（命中 `disabled_tags` 的跳过）；`coverage is None` → 原样保留。
      ⚠ 2026-10-30 用户「大砍刀」：亮度分档（暗基调/中亮度/亮基调）整条删除，
         `brightness` 参数与对应分支一并移除。
    """
    # (1) 打不开：motion=""，保持原标签完全不动（含已有的铺满度/亮度词）。
    if not motion:
        return list(existing_tags)

    dis = set(disabled_tags or [])
    tags = [t for t in existing_tags if t not in DYNAMIC_TAGS]

    # (2) 动态三档 + 频闪（被用户取消的不复活）
    if motion not in dis:
        tags.append(motion)
    if flicker and DYNAMIC_FLICKER not in dis:
        tags.append(DYNAMIC_FLICKER)

    # (3) 铺满度：只有真算出 coverage 才动标签；算不出则保留原铺满度词不动。
    if coverage is not None:
        tags = [t for t in tags if t not in COVERAGE_TAGS]
        word = COVERAGE_FULL if coverage >= COVERAGE_FULL_THRESHOLD else COVERAGE_PART
        if word not in dis:
            tags.append(word)

    return tags


def apply_scan(state, m, res):
    """把工作线程的结果写回素材/配置；只在扫描线程调用。"""
    from tagger import auto_roles
    from dynamic_rating import motion_for_score, score_from_metrics
    from scan_versions import VIDEO_SCAN_VERSION

    # Validate before touching the item or its last usable configuration.
    if not res or len(res) != 4:
        return ("failed", 0, 0)
    kind, metrics, cov, has_alpha = res
    if kind != "video" or not metrics:
        return ("failed", 0, 0)
    missing = int(metrics.get("missing_frames", 0))
    read = int(metrics.get("frames", 0))
    expected = read + missing
    # Keep small isolated decoder gaps, reject losses above one percent.
    if missing * 100 > expected:
        return ("truncated", read, expected)
    role = auto_roles(kind, has_alpha, coverage=cov)
    score = score_from_metrics(metrics, "fg" if role.get("fg") else "bg")
    if score is None:
        return ("failed", read, expected)
    excluded = bool(getattr(m, "excluded", False))
    if excluded:
        tags, score, role = [], None, {"fg": False, "bg": False}
    else:
        tags = merge_scan_tags(
            getattr(m, "tags", []), getattr(m, "manual_tags", []),
            getattr(m, "disabled_tags", []), motion=motion_for_score(score),
            flicker=bool(metrics.get("flicker")), coverage=None if has_alpha else cov)
        if has_alpha:
            tags = [t for t in tags if t not in COVERAGE_TAGS]

    for key, value in (("clip_tags", tags or None), ("clip_score", score),
                       ("clip_roles", None if excluded else dict(role)),
                       ("clip_scanned", True), ("clip_scan_version", VIDEO_SCAN_VERSION)):
        bucket = state.setdefault(key, {})
        if value is None:
            bucket.pop(m.path, None)
        else:
            bucket[m.path] = value
    state.get("clip_unverified", {}).pop(m.path, None)
    m.tags, m.score, m.roles = tags, score, role
    m.scanned = True
    m._has_alpha = bool(has_alpha)
    if missing:
        return ("partial", read, expected)
    return None


def is_scanned(m):
    """该素材是否已完成扫描分析（不是"有没有标签"）。

    ★ 2026-11-25（用户：勾了排除的 logo 也要进代理检测/扫描，但不要打标）：
      excluded 只影响打标/匹配，不再影响"是否扫过"。excluded 视频扫完后
      `scanned=True` 但 `tags` 仍为空，必须靠这个字段区分，否则会被反复补扫。
    老配置没有 `scanned` 字段：有标签或有动态分即视为已扫过。
    """
    try:
        if str(getattr(m, "kind", "")) in ("image", "gif"):
            return True
        if bool(getattr(m, "scanned", False)):
            return True
        if getattr(m, "tags", None):
            return True
        if getattr(m, "score", None) is not None:
            return True
    except Exception:                                          # noqa: BLE001
        return False
    return False


def scan_scope(library, paths=None, force=False):
    """代理检测、手动扫描和增量补扫共用范围；排除匹配的素材仍需分析。"""
    wanted = set(paths) if paths else None
    return [item for item in (library or {}).values()
            if getattr(item, "kind", None) == "video" and
            (getattr(item, "path", None) in wanted if wanted is not None
             else force or not is_scanned(item))]
