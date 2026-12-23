# -*- coding: utf-8 -*-
"""素材库「分类」筛选的纯逻辑测试（不依赖 GUI）。"""
from types import SimpleNamespace

from tags_def import DYNAMIC_HIGH, DYNAMIC_LOW
from ui_workers import (
    LIB_CAT_ALL,
    LIB_CAT_EXCLUDED,
    LIB_CAT_MISSING,
    LIB_CAT_SCANNED,
    LIB_CAT_UNSCANNED,
    LIB_CATEGORY_LABELS,
    count_lib_categories,
    lib_status_bucket,
    passes_lib_category,
    passes_lib_filter,
)


def item(path, *, kind="video", scanned=True, tags=(), excluded=False):
    tags = list(tags)
    return SimpleNamespace(path=path, kind=kind, scanned=scanned, tags=tags,
                           score=None, excluded=excluded, roles={"fg": False, "bg": False},
                           all_tags=lambda: list(tags))


def test_category_labels_and_indices_are_fixed():
    assert LIB_CATEGORY_LABELS == ("全部", "已扫描", "排除扫描", "未扫描", "文件丢失")
    assert (LIB_CAT_ALL, LIB_CAT_SCANNED, LIB_CAT_EXCLUDED,
            LIB_CAT_UNSCANNED, LIB_CAT_MISSING) == (0, 1, 2, 3, 4)


def test_legacy_passes_lib_filter_keeps_old_indices_for_compatibility():
    low = item("low.mov", tags=[DYNAMIC_LOW])
    high = item("high.mov", tags=[DYNAMIC_HIGH])
    excluded = item("excluded.mov", scanned=False, excluded=True)
    unscanned = item("unscanned.mov", scanned=False)
    for it in (low, high, excluded, unscanned):
        assert passes_lib_filter(it, 0) is True
    assert passes_lib_filter(low, 1) and not passes_lib_filter(high, 1)
    assert passes_lib_filter(high, 3) and not passes_lib_filter(low, 3)
    # 旧动态下拉 5/6：只给旧调用/旧脚本兼容，UI 已不再使用这两个动态索引
    assert passes_lib_filter(excluded, 5) and not passes_lib_filter(low, 5)
    assert passes_lib_filter(unscanned, 6) and not passes_lib_filter(low, 6)
    # 旧 6 只看「is_scanned 为假」：excluded 视频也算（不改旧调用结果）
    assert passes_lib_filter(excluded, 6)


def test_status_bucket_priority_and_scanned_bucket():
    assert lib_status_bucket(item("x.mov"), exists=False) == LIB_CAT_MISSING
    # 文件丢失优先于排除扫描
    assert lib_status_bucket(item("x.mov", excluded=True), exists=False) == LIB_CAT_MISSING
    # 排除扫描优先于已扫描/未扫描
    assert lib_status_bucket(item("x.mov", scanned=True, excluded=True)) == LIB_CAT_EXCLUDED
    assert lib_status_bucket(item("x.mov", scanned=False, excluded=True)) == LIB_CAT_EXCLUDED
    assert lib_status_bucket(item("x.mov", scanned=True)) == LIB_CAT_SCANNED
    assert lib_status_bucket(item("x.mov", scanned=False)) == LIB_CAT_UNSCANNED
    # 图片/GIF 视为已就绪，归入「已扫描」
    assert lib_status_bucket(item("img.png", kind="image", scanned=False)) == LIB_CAT_SCANNED
    assert lib_status_bucket(item("anim.gif", kind="gif", scanned=False)) == LIB_CAT_SCANNED
    # 老配置只有标签、没有 scanned 字段也算已扫描
    assert lib_status_bucket(item("x.mov", tags=[DYNAMIC_LOW], scanned=False)) == LIB_CAT_SCANNED


def test_passes_lib_category_for_all_buckets():
    scanned = item("ready.mov", tags=[DYNAMIC_LOW])
    excluded = item("excluded.mov", scanned=False, excluded=True)
    unscanned = item("unscanned.mov", scanned=False)
    missing = item("missing.mov", scanned=True)
    assert passes_lib_category(scanned, LIB_CAT_ALL)
    assert passes_lib_category(scanned, LIB_CAT_SCANNED, exists=True)
    assert not passes_lib_category(excluded, LIB_CAT_SCANNED, exists=True)
    assert not passes_lib_category(unscanned, LIB_CAT_SCANNED, exists=True)
    assert not passes_lib_category(missing, LIB_CAT_SCANNED, exists=False)
    assert passes_lib_category(excluded, LIB_CAT_EXCLUDED, exists=True)
    assert not passes_lib_category(missing, LIB_CAT_EXCLUDED, exists=False)
    assert passes_lib_category(unscanned, LIB_CAT_UNSCANNED, exists=True)
    assert not passes_lib_category(scanned, LIB_CAT_UNSCANNED, exists=True)
    assert passes_lib_category(missing, LIB_CAT_MISSING, exists=False)
    assert not passes_lib_category(scanned, LIB_CAT_MISSING, exists=True)


def test_count_lib_categories_reports_all_five_buckets():
    ready = item("ready.mov", tags=[DYNAMIC_LOW])
    excluded = item("excluded.mov", scanned=False, excluded=True)
    unscanned = item("unscanned.mov", scanned=False)
    missing = item("missing.mov", tags=[DYNAMIC_LOW], excluded=True)
    image = item("image.png", kind="image", scanned=False, tags=[])
    missing_unscanned = item("missing2.mov", scanned=False)
    library = {it.path: it for it in
               (ready, excluded, unscanned, missing, image, missing_unscanned)}
    existing = {ready.path, excluded.path, unscanned.path, image.path}
    calls = []

    def exists(path):
        calls.append(path)
        return path in existing

    counts = count_lib_categories(library, exists)
    # 全部 6；已扫描 2（ready + image）；排除扫描 1（missing 归文件丢失）；未扫描 1；
    # 文件丢失 2（missing 优先于排除扫描，missing_unscanned 计入文件丢失）
    assert counts == (6, 2, 1, 1, 2)
    assert sum(counts[1:]) == counts[0]
    assert len(counts) == len(LIB_CATEGORY_LABELS)
    assert sorted(calls) == sorted(it.path for it in library.values())


def test_count_lib_categories_accepts_iterable_and_no_exists_fn():
    ready = item("a.mov", tags=[DYNAMIC_LOW])
    excluded = item("b.mov", excluded=True)
    assert count_lib_categories([ready, excluded], lambda p: True) == (2, 1, 1, 0, 0)
    assert count_lib_categories([ready], None) == (1, 1, 0, 0, 0)
