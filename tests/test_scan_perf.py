"""素材扫描（扫描素材/打标）性能契约。

背景（2026-12-01 用户报告「全量扫描打标，扫到后面越扫越慢，现在五百九」）：
全量 614 个视频顺序扫描时，单条目耗时从约 7 秒涨到 20~27 秒。取证结论是两层：
1) **吞吐**：旧实现固定 4 路并发 × 每路 1 个解码线程，16 逻辑核的机器全程只吃
   4~5 个核（用户截图 CPU 49%）；后段 64 个素材是 4K 长片（7.7~8.3MP、781~1114 帧），
   只能一格一格排队 ⇒ 看起来"越扫越慢"。
2) **每项的固定开销**：每 20 项在扫描线程里同步 `cfg.save()`（单次写 ~460KB×4 文件 +
   回读校验，还要和 GUI 抢 `_save_lock`）；每 8 项一次整表 `refresh_grid`（614 行
   全部 setIcon/setText + 逐行 `os.path.exists`）。

这些用例锁住修复后的契约：并发预算按核数算、演出中保持旧档、解码线程数透传到
FFmpeg、落盘按批（不是每条）、网格只重画变化行（存在性走 30 秒缓存）。
"""
import inspect
import threading

import cv2
import numpy as np
import pytest

import tagger
from tagger import Tagger
from tags_def import COVERAGE_TAGS, DYNAMIC_TAGS
from ui_workers import (
    SCAN_MAX_WORKERS,
    SCAN_SAVE_BATCH,
    DynTagScanThread,
    scan_save_due,
    scan_worker_plan,
)
import media_workflows
from media_workflows import MediaWorkflowController


class Frames:
    """最小 cv2.VideoCapture 替身：只实现 analyze_dynamic 用到的几个方法。"""

    def __init__(self, frames):
        self.frames = iter(frames)
        self.released = False

    def isOpened(self):
        return True

    def read(self):
        frame = next(self.frames, None)
        return frame is not None, frame

    def release(self):
        self.released = True


# ---------------------------------------------------------------- 并发预算


@pytest.mark.parametrize("cpu,expected", [
    (1, (1, 1)),
    (2, (1, 1)),
    (3, (1, 1)),
    (4, (2, 1)),
    (8, (3, 2)),
    (12, (5, 2)),
    (16, (7, 2)),
    (64, (8, 2)),
])
def test_scan_worker_plan_uses_idle_cores(cpu, expected):
    """空闲扫描：用 `cpu-2` 个核，16 核机器 7 路 × 2 解码线程（旧实现只有 4 路 × 1）。"""
    assert scan_worker_plan(False, cpu, 614) == expected


@pytest.mark.parametrize("cpu,expected", [
    (1, (1, 1)),
    (2, (1, 1)),
    (3, (1, 1)),
    (4, (2, 2)),
    (8, (2, 2)),
    (16, (2, 2)),
    (64, (2, 2)),
])
def test_scan_worker_plan_keeps_show_behaviour_when_engine_running(cpu, expected):
    """演出中：并发条目数维持旧档 2 路（现场稳定优先），但每路解码线程 2（实测 4K +57%）。

    总解码线程 = 4，远小于逻辑核数；工作线程已降到 BELOW_NORMAL 优先级，
    演出/渲染仍有足够余量。≤3 核的小机器退化成旧档 (1, 1)。
    """
    assert scan_worker_plan(True, cpu, 614) == expected


def test_scan_worker_plan_leaves_cores_for_gui_and_never_oversubscribes():
    workers, threads = scan_worker_plan(False, 16, 614)
    assert workers <= SCAN_MAX_WORKERS
    assert workers * threads <= 16 - 2          # 至少留 2 个核给 GUI/渲染/音频
    assert scan_worker_plan(False, 16, 1) == (1, 2)   # 只有 1 项时不空开线程
    assert scan_worker_plan(False, 16, 0)[0] >= 1


def test_scan_worker_plan_is_pure():
    """纯函数：同样输入同样输出，可单测、不读全局状态。"""
    assert scan_worker_plan(False, 16, 614) == scan_worker_plan(False, 16, 614)


# ---------------------------------------------------------------- 解码线程透传


def test_default_decode_threads_keeps_old_callers_working():
    """`decode_threads` 默认 1 = 旧行为，老调用点（含测试替身）不用改。"""
    assert inspect.signature(Tagger.analyze_dynamic).parameters["decode_threads"].default == 1


def test_decode_threads_reach_ffmpeg(monkeypatch):
    seen = {}

    def fake_capture(*args):
        seen["args"] = args
        return Frames([])

    monkeypatch.setattr(cv2, "VideoCapture", fake_capture)
    tagger._open_analysis_capture("fixture.mov", 3)
    assert list(seen["args"][2]) == [cv2.CAP_PROP_N_THREADS, 3]


def test_decode_threads_are_forwarded_by_analyze_dynamic(monkeypatch):
    frame = np.zeros((180, 320, 3), np.uint8)
    seen = {}

    def fake_open(path, threads=1):
        seen["threads"] = threads
        return Frames([frame] * 6)

    monkeypatch.setattr(tagger, "_open_analysis_capture", fake_open)
    Tagger.analyze_dynamic("fixture.mov", "video", with_coverage=True,
                           with_metrics=True, decode_threads=2)
    assert seen["threads"] == 2


def test_decode_threads_do_not_change_analysis_result(monkeypatch):
    """解码线程数只影响读帧速度，不影响统计结果（同一批帧必须同标签）。"""
    frames = [np.full((180, 320, 3), 40 if i % 2 else 0, np.uint8) for i in range(40)]
    results = []
    for threads in (1, 2, 4):
        monkeypatch.setattr(cv2, "VideoCapture", lambda *a: Frames(iter(frames)))
        results.append(Tagger.analyze_dynamic("fixture.mov", "video", with_coverage=True,
                                              with_metrics=True, decode_threads=threads))
    assert results[0] == results[1] == results[2]


# ---------------------------------------------------------------- 落盘批量


def test_scan_save_batch_policy():
    """614 项 ⇒ 30 次批保存（20/40/.../600）+ 1 次收尾 = 31 次，绝不逐项落盘。"""
    assert SCAN_SAVE_BATCH == 20
    due = [i for i in range(1, 615) if scan_save_due(i)]
    assert due == list(range(20, 615, 20))
    assert len(due) + 1 == 31
    assert not scan_save_due(0) and not scan_save_due(1) and scan_save_due(19) is False


def test_recent_paths_drain_and_clears():
    """进度回调用 `take_recent_paths()` 只取「上一批」路径 —— O(1) 取走，不整表重画。"""
    worker = _FakeWorker()
    for index in range(50):
        with worker._recent_lock:
            worker._recent_paths.append("p%d.mov" % index)
    got = DynTagScanThread.take_recent_paths(worker)
    assert len(got) == 50 and got[0] == "p0.mov" and got[-1] == "p49.mov"
    assert DynTagScanThread.take_recent_paths(worker) == []


def test_recent_paths_are_thread_safe():
    """工作线程 `as_completed` 边写、GUI 线程边取，不能丢路径。"""
    worker = _FakeWorker()
    taken = []

    def produce():
        for index in range(200):
            with worker._recent_lock:
                worker._recent_paths.append("p%d" % index)

    def consume():
        for _ in range(200):
            taken.extend(DynTagScanThread.take_recent_paths(worker))

    threads = [threading.Thread(target=produce), threading.Thread(target=consume)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    taken.extend(DynTagScanThread.take_recent_paths(worker))
    assert sorted(taken, key=lambda name: int(name[1:])) == \
        ["p%d" % index for index in range(200)]


# ---------------------------------------------------------------- 网格刷新（不整表 stat）


class _Win:
    def __init__(self):
        self.exists_calls = []

    def _exists_cached(self, path):
        self.exists_calls.append(path)
        return True


class _FakeWorker:
    """`take_recent_paths` 只碰这两个属性，不需要真 QThread 实例。"""

    def __init__(self):
        self._recent_lock = threading.Lock()
        self._recent_paths = []


class _Item:
    def __init__(self, path="Y:/lib/clip.mov", tags=None, excluded=False):
        self.path = path
        self.name = "clip.mov"
        self.excluded = excluded
        self.roles = {"fg": "", "bg": ""}
        self._tags = list(tags or [])

    def all_tags(self):
        return list(self._tags)


def _guard_media_exists(monkeypatch, no_stat):
    # Patching the shared os.path also intercepts PySide's lazy imports via inspect.
    # Only the media workflow is forbidden from probing files during a refresh.
    from unittest.mock import Mock
    local_os = Mock(wraps=media_workflows.os)
    local_os.path.exists.side_effect = no_stat
    monkeypatch.setattr(media_workflows, "os", local_os)


def test_item_text_uses_cached_existence(monkeypatch):
    controller = object.__new__(MediaWorkflowController)
    controller.win = _Win()
    item = _Item(tags=[DYNAMIC_TAGS[0], "别的标签"])

    def no_stat(_path):
        raise AssertionError("_item_text 不该直接 stat 磁盘（应走 30 秒缓存）")

    _guard_media_exists(monkeypatch, no_stat)
    assert controller._item_text(item) == DYNAMIC_TAGS[0]
    assert controller.win.exists_calls == ["Y:/lib/clip.mov"]


def test_tint_role_uses_cached_existence(monkeypatch):
    controller = object.__new__(MediaWorkflowController)
    controller.win = _Win()

    class Row:
        def setBackground(self, color):
            pass

        def setForeground(self, color):
            pass

    def no_stat(_path):
        raise AssertionError("_tint_role 不该直接 stat 磁盘（全量刷新时每行一次）")

    _guard_media_exists(monkeypatch, no_stat)
    controller._tint_role(Row(), _Item())
    assert controller.win.exists_calls == ["Y:/lib/clip.mov"]


def test_grid_text_tag_whitelist_is_precomputed():
    """每个条目重建 `set(DYNAMIC_TAGS) | set(COVERAGE_TAGS)` 是纯浪费 ⇒ 模块级常量。"""
    assert media_workflows._TEXT_TAGS == frozenset(DYNAMIC_TAGS) | frozenset(COVERAGE_TAGS)
    assert isinstance(media_workflows._TEXT_TAGS, frozenset)
