# -*- coding: utf-8 -*-
"""素材导入与管理：扫描、缩略图缓存、视频/GIF/图片播放器"""
from app_paths import storage_join
import os
import queue
import time
import random
import threading
import _thread
import logging
import uuid
from frame_sampling import FrameSampler
from gpu_frames import Nv12Frame
from thumbnail_generation import (ALPHA_PIXFMT_MARKS as _ALPHA_PIXFMT_MARKS,
                                  ALPHA_SCAN_FRAMES as _ALPHA_SCAN_FRAMES,
                                  ALPHA_SCAN_STEP as _ALPHA_SCAN_STEP,
                                  sample_fractions, save_video_thumbnail)
from thumbnail_jobs import generate_thumbnails
import numpy as np

from PySide6.QtCore import Qt, QThread, Signal, QSize, QTimer
from PySide6.QtGui import QImage, QPixmap, QIcon
from PySide6.QtWidgets import (QListWidget, QListWidgetItem, QMenu, QStyledItemDelegate)

import cv2

# ⚠ OpenCV 默认按 **CPU 核数** 开内部线程池（本机 16 / 4 核机器 4）。
# 解码后的 resize / cvtColor / 导入缩略图 都会用它，于是它会把 CPU 铺满 ——
# 在 4 核机器上就是「VJ 软件把 CPU 吃光、跟 VDJ 抢核」的直接原因之一。
# 实测（tools/cpu_profile.py）：OpenCV 线程池独占约 1.6 个核；限制线程后那部分
# 几乎消失，而单帧解码吞吐没有可测量的下降（解 DXV 的 DXT 解压主要在 FFmpeg
# 自己的解码器里，不靠 OpenCV 的线程池）。
# ★ 2026-11-08：默认从 2 降到 **1**。3 路 1080p 视频并发实测：
#   1/2/4 线程 = 162% / 173% / 196% 单核，帧率均 30fps；后处理单线程略慢
#   （10.45ms vs 10.15ms/帧），但总 CPU 更低。想改回去：AUTO_VJ_CV_THREADS=2。
# 想改回去：环境变量 AUTO_VJ_CV_THREADS=0 表示恢复 OpenCV 默认。
try:
    _want = int(os.environ.get("AUTO_VJ_CV_THREADS", "1"))
    if _want > 0:
        cv2.setNumThreads(_want)
except Exception:
    pass

# ★ 2026-11-08（v25 闪退：cv2.pyd 0xc0000005）：安全视频解码模式。
#   ★ 2026-11-09 用户要求：**去掉「安全视频解码」开关**。
#   原实现（v26）让普通视频默认走 PyAV 以规避 cv2 的 native 崩溃，代价 3 路约 +1.8 核；
#   用户选择用 CPU 换速度 ⇒ 普通视频恢复 OpenCV `VideoCapture`（下面 make_player 的分支）。
#   ⚠ 带 alpha 的视频仍然必须走 PyAV（OpenCV 会丢 alpha），那条分支保留。
#   ★ 2026-12-23 用户要求「能让 GPU 干的都给 GPU」：打开「GPU 解码」时，显卡能解的
#     普通视频改走 NVDEC（`_AvVideoCapture`），OpenCV 只接显卡解不了的编码。


VIDEO_EXT = (".mp4", ".mov", ".webm", ".avi", ".mkv")
GIF_EXT = (".gif",)
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".bmp", ".webp")

# ★ 2026-11-11（用户：CPU 占用 30%+）：解码 1080p→720p 用 INTER_AREA 实测
#   7~10ms/帧/路（3-4 通道），INTER_LINEAR 只要 2ms 左右，0.67× 缩放下画质
#   几乎没有可见差别。默认 LINEAR；想回到 AREA 设 AUTO_VJ_RESIZE_AREA=1。
_RESIZE_INTERP = cv2.INTER_LINEAR
try:
    if os.environ.get("AUTO_VJ_RESIZE_AREA", "0") == "1":
        _RESIZE_INTERP = cv2.INTER_AREA
except Exception:                                              # noqa: BLE001
    pass


# ★ 2026-11-11（现场：多屏预览卡 / CPU 13 核）：解码器原来一律按**素材帧率**
#   出帧（30fps），而多屏合成/预览实际只消费 ~10fps ⇒ 2/3 的解码 CPU 是白烧的，
#   还把 GIL/内存带宽抢走，反过来拖慢引擎和 GUI。
#   这里提供一个全局上限；`0` = 不限制（保持旧行为）。引擎会在运行中按实际
#   合成帧率动态设置（见 engine._auto_fps_tick），给输出留 3~5fps 余量。
DECODE_FPS_CAP = 0.0
try:
    DECODE_FPS_CAP = float(os.environ.get("AUTOVJ_DECODE_FPS", "0") or 0)
except (TypeError, ValueError):
    DECODE_FPS_CAP = 0.0


def set_decode_fps_cap(fps):
    """设置解码器出帧上限（0=不限制）。线程安全：只写一个 float，GIL 原子。"""
    global DECODE_FPS_CAP
    try:
        DECODE_FPS_CAP = max(0.0, float(fps or 0.0))
    except (TypeError, ValueError):
        pass


def _qimage_owned(arr, w, h, qfmt):
    """用 numpy 像素缓冲区建 QImage，**不再整幅 copy**。

    ★ 2026-11-11（用户：多屏播放音乐时预览很卡）：解码线程原来每帧
      `QImage(arr.data, ...).copy()`，720p 一次 3.7MB、1080p 8.3MB 的 memcpy，
      4 路解码每秒 120 次 ⇒ GIL 被这些拷贝切得很碎，GUI/识别线程都跟着抖。
      QImage 不持有外部缓冲区的所有权，所以把 numpy 数组挂到 `img._buf` 上，
      让 QImage 活着期间数组不会被 GC 回收；解码器下一帧会换一个新数组，
      旧帧内容不会被原地改写（消费端拿到的仍是当时的完整帧）。
    """
    img = QImage(arr.data, int(w), int(h), 4 * int(w), qfmt)
    try:
        img._buf = arr
    except Exception:                                          # noqa: BLE001
        return img.copy()
    return img


_SOFT_CACHE = {}
_SOFT_CACHE_ORDER = []
_SOFT_CACHE_BUILDING = set()
_SOFT_CACHE_BYTES = [0]
_SOFT_CACHE_MAX_BYTES = 2100 * 1024 * 1024
_SOFT_CACHE_LOCK = threading.Lock()
_SOFT_CACHE_BUILD_LOCK = threading.Lock()
_SOFT_CACHE_MAX_FRAMES = 240


def _soft_cache_key(path, max_w, max_h, qfmt):
    return (os.path.normcase(str(path)), int(max_w or 0), int(max_h or 0), str(qfmt))


def _soft_cache_lookup(path, max_w, max_h, qfmt):
    key = _soft_cache_key(path, max_w, max_h, qfmt)
    with _SOFT_CACHE_LOCK:
        frames = _SOFT_CACHE.get(key)
        if frames is not None and key in _SOFT_CACHE_ORDER:
            _SOFT_CACHE_ORDER.remove(key)
            _SOFT_CACHE_ORDER.append(key)
        return frames


def _soft_cache_start(path, max_w, max_h, qfmt, out_alpha):
    # Prefetching 1080p frames on a background thread contended with the
    # engine's frame copies during playback; the single-pass PyAV path is
    # light enough without it.
    return
    key = _soft_cache_key(path, max_w, max_h, qfmt)
    with _SOFT_CACHE_LOCK:
        if key in _SOFT_CACHE or key in _SOFT_CACHE_BUILDING:
            return
        _SOFT_CACHE_BUILDING.add(key)
    threading.Thread(target=_soft_cache_build,
                     args=(key, str(path), int(max_w or 0), int(max_h or 0),
                           qfmt, bool(out_alpha)),
                     daemon=True, name="autovj-softcache").start()


def _soft_cache_build(key, path, max_w, max_h, qfmt, out_alpha):
    frames = []
    total = 0
    try:
        with _SOFT_CACHE_BUILD_LOCK:
            with _SOFT_CACHE_LOCK:
                if key in _SOFT_CACHE:
                    return
            try:
                cap = cv2.VideoCapture(path)
                if not cap.isOpened():
                    return
                try:
                    count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
                    dur = float(cap.get(cv2.CAP_PROP_POS_MSEC) or 0.0)
                    fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0) or 25.0
                    dur = count / fps if count > 0 else 0.0
                    if count <= 0 or count > _SOFT_CACHE_MAX_FRAMES or dur > 12.0:
                        return
                    while len(frames) < _SOFT_CACHE_MAX_FRAMES:
                        ok, bgr = cap.read()
                        if not ok or bgr is None:
                            break
                        h, w = bgr.shape[:2]
                        if max_w and max_h:
                            s = min(max_w / float(w), max_h / float(h))
                            if s < 1.0:
                                bgr = cv2.resize(bgr, (max(1, int(w * s)), max(1, int(h * s))),
                                                 interpolation=_RESIZE_INTERP)
                                h, w = bgr.shape[:2]
                        bgra = cv2.cvtColor(bgr, cv2.COLOR_BGR2BGRA)
                        img = _qimage_owned(bgra, w, h, qfmt)
                        if out_alpha:
                            img = premultiply_for_compose(img)
                        frames.append(img)
                        total += int(w) * int(h) * 4
                finally:
                    try:
                        cap.release()
                    except Exception:                          # noqa: BLE001
                        pass
            except Exception:                                  # noqa: BLE001
                return
            n = len(frames)
            if n < 2:
                return
            with _SOFT_CACHE_LOCK:
                while (_SOFT_CACHE_ORDER
                       and _SOFT_CACHE_BYTES[0] + total > _SOFT_CACHE_MAX_BYTES):
                    old = _SOFT_CACHE_ORDER.pop(0)
                    old_frames = _SOFT_CACHE.pop(old, None)
                    if old_frames:
                        _SOFT_CACHE_BYTES[0] -= int(old_frames[0].width()) * int(old_frames[0].height()) * 4 * len(old_frames)
                if total <= _SOFT_CACHE_MAX_BYTES:
                    _SOFT_CACHE[key] = frames
                    _SOFT_CACHE_ORDER.append(key)
                    _SOFT_CACHE_BYTES[0] += total
    finally:
        with _SOFT_CACHE_LOCK:
            _SOFT_CACHE_BUILDING.discard(key)


def premultiply_for_compose(img):
    """把「直通 alpha」的 ARGB32 帧转成预乘格式；其它格式原样返回。

    ★★★ 2026-11-25（用户：开 NDI+Spout / 多屏都掉到 20 帧）：
      引擎画布已改为 `Format_ARGB32_Premultiplied`（见 `engine._canvas_format`）。
      Qt 把**直通 ARGB32 源图**画到预乘画布时，会在每一次 drawImage 内部逐像素
      做一次 premultiply —— 实测 1080p 单层多花 **~1.2ms/帧**，6 层就是 ~7ms。
      这里在**解码线程**里先转一次（Qt 的 SIMD 转换，1080p ≈1.2ms），渲染线程
      只画预乘源图（6 层 6.3ms vs 直通源 13.5ms）。

      ⚠ 必须只在解码/加载线程调用；渲染线程里对每帧视频调用等于没省。
    """
    try:
        if img is not None and not img.isNull() \
                and img.format() == QImage.Format_ARGB32:
            return img.convertToFormat(QImage.Format_ARGB32_Premultiplied)
    except Exception:                                          # noqa: BLE001
        pass
    return img


from config import app_base_dir
THUMB_DIR = storage_join(app_base_dir(), "thumbs")
os.makedirs(THUMB_DIR, exist_ok=True)


def kind_of(path: str) -> str:
    e = path.lower()
    if e.endswith(VIDEO_EXT):
        return "video"
    if e.endswith(GIF_EXT):
        return "gif"
    if e.endswith(IMAGE_EXT):
        return "image"
    return ""


def _is_proxy_path(path: str) -> bool:
    """代理目录 `已转码` 里的文件不能再被导入/扫描成新素材。"""
    try:
        parts = os.path.normpath(path).split(os.sep)
        return "已转码" in parts
    except Exception:                                          # noqa: BLE001
        return False


def scan_folder(folder: str):
    """递归扫描文件夹，返回素材路径列表。子文件夹名作为标签。"""
    out = []
    for root, _dirs, files in os.walk(folder):
        for f in files:
            p = os.path.join(root, f)
            if kind_of(p) and not _is_proxy_path(p):
                out.append(p)
    return out


def tag_of(path: str) -> str:
    """父文件夹名作为标签（PRD：文件夹即标签）"""
    return os.path.basename(os.path.dirname(path))


# ============================================================================
# ASCCI 安全路径的临时副本管理（防泄漏）
#
# 背景：OpenCV 在 Windows 读不了非 ASCII 路径，非 ASCII 素材会被复制到 Temp 的
# `autovj_*` 副本再读。旧实现**只写不删**——实测 Temp 里堆积 239 个 `.mov` 副本、
# 共 35GB，是明确的磁盘泄漏。
#
# 本模块的三道防线（均为**演出安全**设计：清理只在「绝无素材在播」的时刻发生）：
#   (d) 复用：副本名 = autovj_<md5(源路径)12>_<size>_<mtime>.ext —— 同源同内容
#       命中即复用、不再复制（同时省掉重复的大文件拷贝开销，并避免「同名换内容」
#       却命中旧副本的隐患）。
#   (a) 退出删：本进程产生并被登记到 `_TMP_COPIES` 的副本，在进程正常退出时删除。
#   (c) 启动清孤儿：崩溃/强杀（taskkill 不走 atexit）遗留的孤儿副本，由
#       `cleanup_stale_ascii_copies()` 在下次启动时按 TTL + 「被占用则跳过」回收。
# ============================================================================
_TMP_COPIES = set()          # 本进程产生（或复用）的副本路径，供退出时清理
_COPY_PREFIX = "autovj_"


def _register_tmp_copy(p):
    _TMP_COPIES.add(p)


def _cleanup_registered_copies():
    """进程退出时删除本进程登记过的副本。

    ⚠ 只删「本进程登记表」里的路径 —— 绝不扫目录乱删（避免误删另一实例/上次遗留
      仍在用的副本）。删除失败（文件被占用 / 已被删）一律**静默跳过**，绝不抛出、
      绝不重试，保证退出路径永不因清理而崩。
    """
    for p in list(_TMP_COPIES):
        try:
            if os.path.exists(p):
                os.remove(p)
        except OSError:
            pass
    _TMP_COPIES.clear()


def _pid_alive(pid):
    """该 pid 的进程还活着吗？（Windows/POSIX 通用，异常一律当"活着"以免误删）"""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return True
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True                      # 存在但没权限 ⇒ 活着
    except OSError as e:
        # Windows: os.kill(pid,0) 对不存在的进程会抛 OSError(errno=22/EINVAL)
        return getattr(e, "errno", None) not in (22, 2)
    except Exception:
        return True


def _tmp_pid_of(name):
    """从 `xxx.tmp12345` 这种原子写中间名里取出 pid；取不到返回 None。"""
    try:
        base = os.path.basename(name)
        if ".tmp" not in base:
            return None
        tail = base.rsplit(".tmp", 1)[1]
        return int(tail)
    except Exception:
        return None


def cleanup_stale_ascii_copies(ttl_hours=6.0, logger=None, directory=None):
    """启动期回收「上次崩溃/强杀遗留」的孤儿 ASCII 副本。

    只在**启动早期**调用（此时规范上无素材在播，删文件安全）。判定：
      · 只处理 `<directory>/autovj_*` 且 **是文件**（跳过目录 —— 目录是测试残留，
        不归本函数管，避免误删）。
      · mtime 早于 `ttl_hours` 的才删（默认 24h；刚生成、可能正被别的实例/线程
        使用的副本不动）。
      · 删除用 try/except：Windows 下删除「被打开的文件」会抛 PermissionError，
        此时**优雅跳过**（这其实是天然保护——正在被解码器读的副本不会被删掉）。
      · 已在**本进程登记表**里的副本跳过（那是本次要用的，交给退出清理）。

    Args:
        ttl_hours: 副本 mtime 早于「现在 - ttl_hours」才视为孤儿。
        logger: 可选 callable(str) 记日志；None 时静默。
        directory: 扫描目录；None ⇒ `tempfile.gettempdir()`（生产用法）。
                   显式传入主要为测试隔离（避免测试误扫真实 Temp）。

    Returns:
        (removed, skipped_locked, kept_recent) 三元组，便于测试断言。
    """
    import time as _time
    removed = 0
    skipped_locked = 0
    kept_recent = 0
    try:
        import tempfile
        import glob as _glob
        now = _time.time()
        cutoff = now - ttl_hours * 3600.0
        bases = []
        if directory is not None:
            bases.append(directory)
        else:
            # 旧副本在系统 Temp；新版本按“源盘根/_ascii_cache”分散存放 ⇒ 两处都要清。
            bases.append(tempfile.gettempdir())
            bases.append(os.path.join(tempfile.gettempdir(), _ASCII_CACHE_DIRNAME))
            try:
                import string
                for _d in string.ascii_uppercase:
                    _root = "%s:\\" % _d
                    if not os.path.isdir(_root):
                        continue
                    bases.append(os.path.join(_root, _ASCII_CACHE_DIRNAME))
            except Exception:                                  # noqa: BLE001
                pass
        seen_dirs = set()
        for base in bases:
            try:
                _b = os.path.normcase(os.path.abspath(base))
                if _b in seen_dirs:
                    continue
                seen_dirs.add(_b)
                pattern = os.path.join(base, _COPY_PREFIX + "*")
                for p in _glob.glob(pattern):
                    try:
                        if not os.path.isfile(p):        # 跳过目录（测试残留不归这里管）
                            continue
                        if p in _TMP_COPIES:             # 本进程在用的，不碰
                            continue
                        try:
                            mtime = os.path.getmtime(p)
                        except OSError:
                            continue
                        # ★ 原子写的中间文件 `xxx.tmp<pid>`：进程都不在了 ⇒ 立刻删（不等 TTL）。
                        #   这类是"复制到一半被杀"的残留，按 TTL 等 6 小时纯属浪费空间。
                        _tp = _tmp_pid_of(p)
                        if _tp is not None and not _pid_alive(_tp):
                            try:
                                os.remove(p)
                                removed += 1
                                continue
                            except OSError:
                                skipped_locked += 1
                                continue
                        if mtime > cutoff:
                            kept_recent += 1             # 太新：可能是别的实例刚建的，保留
                            continue
                        try:
                            os.remove(p)
                            removed += 1
                        except OSError:
                            skipped_locked += 1          # 被占用/无权限：优雅跳过
                    except Exception:
                        continue
            except Exception:                                  # noqa: BLE001
                continue
    except Exception:
        pass
    if logger is not None:
        try:
            logger("临时副本清理：删除 %d，跳过(占用) %d，保留(较新) %d"
                   % (removed, skipped_locked, kept_recent))
        except Exception:
            pass
    return removed, skipped_locked, kept_recent


_ASCII_CACHE_DIRNAME = "_ascii_cache"
#: 缓存总量上限（team-lead 定的：10 GB / 200 个，超出按 mtime 淘汰最旧）
ASCII_CACHE_MAX_BYTES = 10 * 1024 ** 3
ASCII_CACHE_MAX_ITEMS = 200
_LAST_LINK_CALLS = 0      # 统计用（判据要 os.link 次数 / copy2 次数）
_LAST_COPY_CALLS = 0


def _mark_windows_hidden(p):
    try:
        import ctypes
        ctypes.windll.kernel32.SetFileAttributesW(str(p), 0x02)   # FILE_ATTRIBUTE_HIDDEN
    except Exception:
        pass


def ascii_cache_dir(path, create=True):
    """ASCII 副本目录：**源文件所在盘**的 `_ascii_cache`（同卷才能硬链接）。

    顺序：`<盘符>:/_ascii_cache` → `<源目录>/_ascii_cache` → 系统临时目录。
    放源盘的理由：① 不挤系统盘；② 同卷可直接 `os.link` 硬链接，几乎零成本零空间。
    """
    import tempfile
    cands = []
    try:
        drive = os.path.splitdrive(os.path.abspath(path))[0]
        if drive:
            cands.append(os.path.join(drive + os.sep, _ASCII_CACHE_DIRNAME))
    except Exception:
        pass
    try:
        cands.append(os.path.join(os.path.dirname(os.path.abspath(path)),
                                  _ASCII_CACHE_DIRNAME))
    except Exception:
        pass
    cands.append(os.path.join(tempfile.gettempdir(), _ASCII_CACHE_DIRNAME))
    for d in cands:
        try:
            if create:
                os.makedirs(d, exist_ok=True)
                _mark_windows_hidden(d)
            if os.path.isdir(d):
                return d
        except Exception:
            continue
    return tempfile.gettempdir()


def enforce_ascii_cache_limits(directory=None, max_bytes=ASCII_CACHE_MAX_BYTES,
                               max_items=ASCII_CACHE_MAX_ITEMS):
    """③ 缓存总量上限：超过 max_bytes 或 max_items ⇒ 按 mtime 淘汰最旧的。

    返回 (removed, freed_bytes)。本进程正在用的（`_TMP_COPIES`）不删。
    """
    removed = 0
    freed = 0
    try:
        d = directory or ascii_cache_dir("", create=False)
        if not d or not os.path.isdir(d):
            return 0, 0
        items = []
        total = 0
        for name in os.listdir(d):
            if not name.startswith(_COPY_PREFIX):
                continue
            fp = os.path.join(d, name)
            try:
                if not os.path.isfile(fp):
                    continue
                st = os.stat(fp)
            except OSError:
                continue
            if fp in _TMP_COPIES:
                continue
            items.append((st.st_mtime, st.st_size, fp))
            total += st.st_size
        if total <= max_bytes and len(items) <= max_items:
            return 0, 0
        items.sort(key=lambda x: x[0])       # 最旧优先
        for _mt, sz, fp in items:
            if total <= max_bytes and len(items) - removed <= max_items:
                break
            try:
                os.remove(fp)
                removed += 1
                freed += sz
                total -= sz
            except OSError:
                continue
    except Exception:
        pass
    return removed, freed


def _ascii_safe_path(path):
    """OpenCV 在 Windows 读不了非 ASCII 路径：含中文等字符时复制到临时 ASCII 副本。

    ⚠ 防泄漏（见文件头说明）：副本名带「源路径哈希 + 文件大小 + mtime」——
      命中即代表**同源同内容**，直接复用、不再复制；产生的副本登记到
      `_TMP_COPIES`，进程退出时删除；崩溃遗留由 `cleanup_stale_ascii_copies` 兜底。
    纯 ASCII 路径**不复制**，原样返回。
    """
    try:
        path.encode("ascii")
        return path
    except UnicodeEncodeError:
        pass
    global _LAST_LINK_CALLS, _LAST_COPY_CALLS
    try:
        import hashlib
        import shutil
        ext = os.path.splitext(path)[1]
        h = hashlib.md5(path.encode("utf-8")).hexdigest()[:12]
        # 副本名带 size+mtime：命中即「同源 + 同内容」，既防「同名换内容」命中旧副本，
        # 也让哈希碰撞在语义上无害（同 size+mtime 的异物复用副本内容等价）。
        try:
            st = os.stat(path)
            sig = "%d_%d" % (st.st_size, int(st.st_mtime))
        except OSError:
            sig = "0_0"
        # ★ 副本放**源文件所在盘**（不是 C://Temp）：同卷可硬链接、不挤系统盘
        cache = ascii_cache_dir(path)
        tmp = os.path.join(cache, f"{_COPY_PREFIX}{h}_{sig}{ext}")
        _register_tmp_copy(tmp)
        if os.path.exists(tmp):
            return tmp                       # 复用已有副本（不复制也不链接）
        # ① 同卷 ⇒ 硬链接（零拷贝零空间）。失败（跨卷/文件系统不支持）再退回复制。
        try:
            os.link(path, tmp)
            _LAST_LINK_CALLS += 1
            enforce_ascii_cache_limits(cache)
            return tmp
        except OSError:
            pass
        # 原子写：先写唯一临时名再 rename，避免并发下读到「半个副本」。
        # （rename 原子；若两线程竞争，先到者 rename 成功，后者 OSError 后走复用分支。）
        tmp_w = tmp + ".tmp%d" % os.getpid()
        try:
            shutil.copy2(path, tmp_w)
            _LAST_COPY_CALLS += 1
            os.replace(tmp_w, tmp)
            enforce_ascii_cache_limits(cache)     # ③ 每次新增后检查总量上限
        except OSError:
            try:
                if os.path.exists(tmp_w):
                    os.remove(tmp_w)
            except OSError:
                pass
            if not os.path.exists(tmp):
                raise
        return tmp
    except Exception:
        return path


import atexit as _atexit                                          # noqa: E402
_atexit.register(_cleanup_registered_copies)


class MediaItem:

    def __init__(self, path: str):
        self.path = path
        self.name = os.path.basename(path)
        self.kind = kind_of(path)
        self.tag = tag_of(path)
        self.duration = 0.0
        try:
            self.mtime = os.path.getmtime(path)
        except OSError:
            self.mtime = 0
        self.thumb = self._thumb_path()
        self._icons = {}
        self._pix = {}
        # ★ 2026-11-06（拖行高闪退）：图标/像素缓存按 (w,h) 做键，**行高每变 1px 就多一条**。
        #   拖动时能攒几百条（每条一张缩放后的图）⇒ 内存猛涨 + 反复分配。
        #   这里封顶：超过上限就整体丢弃（下一帧按需重建，代价只有几毫秒）。
        self._CACHE_MAX = 128
        # 每素材独立的大小/位置（图片摆位用，默认铺满）
        self.img_scale = 1.0
        self.img_x = 0.0
        self.img_y = 0.0
        self.img_rot = 0.0
        # 智能打标：内容 tag + 多重角色（前景/背景）
        self.tags = []                       # [中文tag, ...] 自动（视觉扫描）
        self.manual_tags = []                # [中文tag, ...] 手动（永不覆盖）
        self.disabled_tags = []              # [中文tag, ...] 被用户取消的自动标签（重扫不复活）
        self.roles = {"fg": False, "bg": False}   # 多重角色：前景/背景
        self.excluded = False                # 排除自动打标/匹配（logo 等固定素材）
        self.scanned = False                 # ★ 已扫描分析（excluded 视频也会置 True；不代表有标签）
        # ★ 2026-10-30（用户「给素材打分 0-1」）：动态分，None = 还没扫过。
        #   三档只决定进哪个池，这个分决定池里挑谁（`match_engine.match_clips`）。
        self.score = None
        self._has_alpha = None               # 视频 alpha 探测缓存（None=未探测，避免每次切换重复打开文件）
        self._codec = None                   # 视频编码名缓存（后台普查填；决定能否走 GPU 解码）
        self._is_dxv = None                  # 是否 DXV（同上）
        # 显式引用与当前代理分开记录。代理丢失时也不能覆盖引用的原片。
        self._reference_only = False
        self.proxy_path = None

    def playback_path(self):
        """实际播放文件：有代理用代理，否则原文件。"""
        p = getattr(self, "proxy_path", None)
        return p if (p and os.path.exists(p)) else self.path

    def all_tags(self):
        """生效标签 = (自动 + 手动) - 被取消的自动，去重（显示/筛选用）

        频闪独立于画面动态分。演出禁闪由选材阶段执行。
        """
        # Compare values, not list identities: the tag editor also mutates
        # lists in place. Return a private list to every caller.
        key = (tuple(self.tags), tuple(self.manual_tags), tuple(self.disabled_tags or ()))
        cached = getattr(self, "_effective_tags", None)
        if cached is not None and cached[0] == key:
            return list(cached[1])
        dis = set(key[2])
        seen, out = set(), []
        automatic = key[0]
        if key[1]:
            from tags_def import DYNAMIC_LOW, DYNAMIC_MID, DYNAMIC_HIGH
            motion = {DYNAMIC_LOW, DYNAMIC_MID, DYNAMIC_HIGH}
            if (set(key[1]) - dis) & motion:
                automatic = tuple(t for t in automatic if t not in motion)
        for t in automatic + key[1]:
            if t and t not in dis and t not in seen:
                seen.add(t); out.append(t)
        self._effective_tags = (key, tuple(out))
        return out

    def _thumb_path(self, ext=None):
        from thumbnail_cache import cache_path
        if ext is None:
            # 图片/GIF 用 PNG 以保留透明通道（预览区要画棋盘格）
            ext = ".png" if self.kind in ("image", "gif") else ".jpg"
        return str(cache_path(self.path, self.mtime, THUMB_DIR, ext))

    def ensure_thumbnail(self):
        """取中间帧，避免黑帧；已缓存则直接返回。
        带 alpha 的视频用 PyAV 取帧存 PNG（保留透明，预览画棋盘格）；
        旧版生成的 JPG 缩略图丢 alpha，探测到 alpha 后会被自动替换。
        图片用 Qt 读取，视频直接用 PyAV 读取中文路径；OpenCV 仅作失败兜底。

        ⚠⚠ **主线程上只准读缓存，不准生成、也不准探测 alpha**（2026-09-26 现场卡死的根因）：
        本函数会被 `icon()` / `pixmap()` 调用，而图层行填充与素材墙都在**主线程**走这条路。
        里面的 `_av_probe_alpha` 要**顺序解最多 24 帧**，生成缩略图要开容器 + 取帧 + 写盘 ——
        164 个素材放在主线程上就是几十秒到几分钟 → 窗口"未响应"（标题栏变灰）。
        缺图 / 待探测的素材统一交给后台（`ThumbBackfillWorker` / `AlphaMigrationWorker`），
        主线程先返回现有缓存或空串，等后台完成后由 `refresh_grid` 刷新。
        """
        on_main = threading.current_thread() is threading.main_thread()
        if not on_main:
            try:
                self.resolve_thumb(validate=True)
            except OSError as exc:
                logging.getLogger(__name__).warning("Cannot repair thumbnail cache for %s: %s", self.path, exc)
                return ""
        if (self.kind == "video" and not on_main and not getattr(self, "_thumbnail_companion_checked", False)
                and not os.path.exists(self.thumb) and not os.path.exists(self._thumb_path(".png"))):
            from thumbnail_cache import restore_companion
            self._thumbnail_companion_checked = True
            restored = restore_companion(self.path, app_base_dir())
            if restored:
                self.thumb = str(restored)
                self._av_no_alpha = restored.suffix == ".jpg"
                return self.thumb
        if self.kind == "video":
            png = self._thumb_path(".png")
            if os.path.exists(png):          # PNG 优先：alpha 视频的正确缩略图
                self.thumb = png
                return self.thumb
            if os.path.exists(self.thumb):
                # JPG 已存在：非 alpha 视频命中缓存直接返回；仅首次探测一次 alpha
                # ⚠ 主线程**不做**这个探测（要解最多 24 帧，太慢）—— 先直接用 JPG，
                #   alpha 的判定交给后台的 AlphaMigrationWorker。
                if getattr(self, "_av_no_alpha", False) or on_main:
                    return self.thumb
                avmod, has = _av_probe_alpha(self.path)
                if not has:
                    self._av_no_alpha = True     # 实例缓存：普通视频别再探测/重生成
                    return self.thumb
                # 旧版 JPG 其实带 alpha：作废并生成 PNG
                old = self.thumb
                if self._make_av_thumb(avmod, png):
                    self.thumb = png
                    if os.path.exists(old):
                        try:
                            os.remove(old)
                        except OSError:
                            pass
                    return self.thumb
                return self.thumb if os.path.exists(self.thumb) else ""
        elif os.path.exists(self.thumb):
            return self.thumb
        try:
            if on_main:
                return ""          # ⚠ 主线程不生成缩略图（开容器/取帧/写盘都慢），交给后台补扫
            if self.kind == "image":
                img = QImage(self.path)
                if not img.isNull():
                    if img.width() > 320:
                        img = img.scaledToWidth(320, Qt.SmoothTransformation)
                    img.save(self.thumb, "PNG")     # PNG 保留透明通道
                return self.thumb if os.path.exists(self.thumb) else ""
            if self.kind == "gif":
                from PySide6.QtGui import QImageReader
                rd = QImageReader(self.path)
                rd.setAutoTransform(True)
                for i in range(3):          # 跳过前几帧，避免黑帧
                    img = rd.read()
                    if img.isNull():
                        break
                if not img.isNull():
                    if img.width() > 320:
                        img = img.scaledToWidth(320, Qt.SmoothTransformation)
                    img.save(self.thumb, "PNG")
                return self.thumb if os.path.exists(self.thumb) else ""
            if self.kind == "video":
                try:
                    self.thumb, self.duration, has = save_video_thumbnail(
                        self.path, self.thumb, png, has_alpha=self._has_alpha)
                    self._has_alpha = has
                    self._av_no_alpha = not has
                    return self.thumb
                except Exception:
                    logging.getLogger(__name__).exception("PyAV thumbnail failed for %s", self.path)
                    if self._has_alpha:
                        return ""  # Never replace a known transparent thumbnail with an opaque JPEG.
                src = _ascii_safe_path(self.path)
                self._av_no_alpha = True
                cap = cv2.VideoCapture(src)
                try:
                    self.duration = cap.get(cv2.CAP_PROP_FRAME_COUNT) / max(cap.get(cv2.CAP_PROP_FPS), 1)
                    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
                    frame = self._pick_video_frame(cap, n)
                finally:
                    cap.release()
                if frame is not None:
                    cv2.imwrite(self.thumb, frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
        except Exception as e:
            print("thumb fail", self.path, e)
        return self.thumb if os.path.exists(self.thumb) else ""

    @staticmethod
    def _pick_video_frame(cap, n):
        """采样多帧，选内容最丰富的一帧（避开纯黑/纯白/过场黑帧）。
        评分 = 像素标准差（内容对比度），纯黑/纯白帧 std≈0 会被自然避开；
        全被过滤时回退选 std 最大的一帧。"""
        if n <= 0:
            return None
        best, best_score, fallback, fb_score = None, -1.0, None, -1.0
        for fractions in sample_fractions():
            for idx in dict.fromkeys(min(n - 1, int(n * part)) for part in fractions):
                cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, idx))
                ok, f = cap.read()
                if not ok or f is None:
                    continue
                if f.shape[1] > 320:
                    f = cv2.resize(f, (320, max(1, round(f.shape[0] * 320 / f.shape[1]))))
                mean = float(f.mean())
                std = float(f.std())
                if std > fb_score:
                    fb_score, fallback = std, f
                if mean < 4 or mean > 251:
                    continue
                score = std + min(mean, 255.0 - mean) * 0.4
                if score > best_score:
                    best_score, best = score, f
            if best is not None and fb_score > 2:
                break
        return best if best is not None else fallback

    def _make_av_thumb(self, avmod, png_path):
        """Legacy alpha migration uses the same bounded sampler as new imports."""
        try:
            _, self.duration, _ = save_video_thumbnail(self.path, self.thumb, png_path, has_alpha=True)
            return True
        except Exception:
            logging.getLogger(__name__).exception("Alpha thumbnail failed for %s", self.path)
            return False

    #: 缩略图存在性缓存：path -> (ts, 结果)。每次点选屏会查上百次，
    #: 缓存 5 秒足够（转码完成后的新缩略图最多 5 秒内可见）。
    _THUMB_CACHE = {}
    _THUMB_TTL = 5.0

    def _exists_cached(self, path):
        import time as _t
        if not path:
            return False
        now = _t.monotonic()
        hit = MediaItem._THUMB_CACHE.get(path)
        if hit is not None and now - hit[0] < MediaItem._THUMB_TTL:
            return hit[1]
        ok = os.path.exists(path)
        if len(MediaItem._THUMB_CACHE) > 4096:
            MediaItem._THUMB_CACHE.clear()
        MediaItem._THUMB_CACHE[path] = (now, ok)
        return ok

    def resolve_thumb(self, *, validate=False):
        """返回**磁盘上确实存在**的缩略图路径（没有则 None），并顺手修正 self.thumb。

        ⚠ 不能只信 `self.thumb`：实例刚建时它是按默认扩展名猜的
        （图片/GIF → .png，视频 → .jpg），但**带 alpha 的视频缩略图是 PNG**
        （要保留透明通道）。于是 alpha 视频的真实图是 `xxx.png`，而 `self.thumb`
        指着 `xxx.jpg` → 「文件不存在」→ 格子里只有文字没有图。
        实测用户素材库：164 个里 49 个 alpha .mov 就是这种情况（用户报「部分素材的图不见了」）。
        """
        # Workers validate actual pixels; GUI callers only look up existing cache files.
        found = None
        for path in dict.fromkeys((self.thumb, self._thumb_path(".png"), self._thumb_path(".jpg"))):
            if not path or not (os.path.isfile(path) if validate else self._exists_cached(path)):
                continue
            if validate and QImage(path).isNull():
                os.remove(path)  # Only derived thumbnail cache files, never source media.
                self._THUMB_CACHE.pop(path, None)
                self._thumbnail_companion_checked = False
                logging.getLogger(__name__).warning("Removed unreadable thumbnail %s for %s", path, self.path)
                continue
            if not validate:
                self.thumb = path
                return path
            found = found or path
        if found:
            self.thumb = found
        return found

    def icon(self, w=0, h=0) -> QIcon:
        """缩略图图标（带进程内缓存）：同一尺寸只读盘/缩放一次"""
        key = (int(w), int(h))
        ic = self._icons.get(key)
        if ic is not None:
            return ic
        if w and h:
            pm = self.pixmap(w, h)
            ic = QIcon(pm) if (pm is not None and not pm.isNull()) else QIcon()
        else:
            self.ensure_thumbnail()
            path = self.resolve_thumb()
            ic = QIcon(path) if path else QIcon()
        if len(self._icons) >= self._CACHE_MAX:      # 见 `_CACHE_MAX` 的注释
            self._icons.clear()
        if not ic.isNull():
            self._icons[key] = ic
        return ic

    def pixmap(self, w, h):
        """按尺寸缩放后的缩略图（带进程内缓存）；带 alpha 的素材合成到棋盘格底上"""
        key = (int(w), int(h))
        pm = self._pix.get(key)
        if pm is not None:
            return pm
        self.ensure_thumbnail()
        path = self.resolve_thumb()
        src = QPixmap(path) if path else QPixmap()
        if src.isNull():
            pm = QPixmap()
        else:
            scaled = src.scaled(int(w), int(h), Qt.KeepAspectRatio, Qt.SmoothTransformation)
            if scaled.hasAlphaChannel():
                pm = checkerboard(scaled.width(), scaled.height())
                from PySide6.QtGui import QPainter
                p = QPainter(pm)
                p.drawPixmap(0, 0, scaled)
                p.end()
            else:
                pm = scaled
        if len(self._pix) >= self._CACHE_MAX:
            self._pix.clear()
        if not pm.isNull():
            self._pix[key] = pm
        return pm

    def icon_cached(self, w=0, h=0) -> QIcon:
        """只用**已存在**的缩略图生成图标；没有就给空图标——绝不在 GUI 线程里解码。

        大批量导入时 `refresh_grid` 会给每个素材要图标，如果走 `icon()`→`ensure_thumbnail()`
        就会在主线程逐个解码（上千个 4K/DXV 素材 = 界面直接卡死）。缩略图统一由后台
        `ThumbWorker` / `ThumbBackfillWorker` 生成，生成完再 `drop_icon_cache()` +
        `refresh_grid(icons_only=True)` 补上。
        """
        key = ("cached", int(w), int(h))
        ic = self._icons.get(key)
        if ic is not None:
            return ic
        pm = QPixmap()
        try:
            path = self.resolve_thumb()      # 会同时认 .jpg 和 .png（alpha 视频是 PNG）
            if path:
                src = QPixmap(path)
                if not src.isNull():
                    pm = (src.scaled(int(w), int(h), Qt.KeepAspectRatio,
                                     Qt.SmoothTransformation) if (w and h) else src)
                    # 透明素材（PNG / alpha 视频）在格子里也要看到棋盘格底，
                    # 与图层行的缩略图（pixmap()）保持一致 —— 否则透明区域直接露面板底色，
                    # 用户会以为「棋盘格底没了」。
                    if pm.hasAlphaChannel():
                        base = checkerboard(pm.width(), pm.height())
                        from PySide6.QtGui import QPainter
                        _p = QPainter(base)
                        _p.drawPixmap(0, 0, pm)
                        _p.end()
                        pm = base
        except Exception:
            pm = QPixmap()
        ic = QIcon(pm) if not pm.isNull() else QIcon()
        if len(self._icons) >= self._CACHE_MAX:
            self._icons.clear()
        if not ic.isNull():
            self._icons[key] = ic
        return ic

    def drop_icon_cache(self):
        """缩略图生成、替换或清理后，同时丢弃图标与路径存在性缓存。"""
        self._icons.clear()
        self._pix.clear()
        for path in (self.thumb, self._thumb_path(".png"), self._thumb_path(".jpg")):
            self._THUMB_CACHE.pop(path, None)


# Keep the public import location used by the UI and older tools.
from media_import import ImportWorker


# ---------------- 缩略图后台生成 ----------------
class ThumbWorker(QThread):
    progress = Signal(int, int)   # done, total
    ready = Signal(str)
    done = Signal()

    def __init__(self, items):
        super().__init__()
        self.items = items

    def run(self):
        for i, (it, success) in enumerate(generate_thumbnails(self.items, self.isInterruptionRequested)):
            if self.isInterruptionRequested():
                return
            if success:
                self.ready.emit(it.path)
            self.progress.emit(i + 1, len(self.items))
        if not self.isInterruptionRequested():
            self.done.emit()


class ThumbBackfillWorker(QThread):
    """给**缺缩略图**的素材后台补生成（启动时 / 清理缓存后 / 导入中断后）。

    为什么需要它：缩略图改成「后台预生成 + GUI 只用现成图标」之后（`icon_cached`），
    没有再「谁要看就现场解码」的兜底了 —— 于是凡是没有缩略图文件的素材
    （导入中途崩溃、清过缓存、手动拷进来的库）就**永远显示不出图**，
    界面上只剩一串标签文字（用户反馈「部分素材的图不见了」）。
    这里补上统一的后台补扫链路：先筛出缺图的，再有界并发生成。
    """
    progress = Signal(int, int)   # done, total（total 是「缺图数」，不是素材总数）
    ready = Signal(str)
    done = Signal(int)            # 实际补生成的数量

    def __init__(self, items, should_pause=None):
        super().__init__()
        self.items = list(items)
        self.completed_paths = []
        self.should_pause = should_pause

    def run(self):
        todo = []
        for it in self.items:
            if self.isInterruptionRequested():
                return
            try:
                if it.resolve_thumb(validate=True):  # 损坏的缓存也需要补图
                    continue
                from app_paths import data_root
                from thumbnail_cache import restore_legacy_cache
                restored = restore_legacy_cache(it.path, it.mtime, app_base_dir(), data_root() / "thumbs")
                if restored:
                    it.thumb = str(restored)
                    self.completed_paths.append(it.path)
                    self.ready.emit(it.path)
                    continue
            except Exception:
                logging.getLogger(__name__).exception("Cannot inspect thumbnail for %s", it.path)
            todo.append(it)
        total = len(todo)
        self.progress.emit(0, total)
        jobs = generate_thumbnails(todo, self.isInterruptionRequested, paused=self.should_pause)
        for i, (it, success) in enumerate(jobs):
            if self.isInterruptionRequested():
                return
            if success:
                self.completed_paths.append(it.path)
                self.ready.emit(it.path)
            self.progress.emit(i + 1, total)
        if not self.isInterruptionRequested():
            self.done.emit(len(self.completed_paths))


def _start_decoder_thread(target, name=None):
    """启动解码线程，**不等它跑起来**（2026-09-26 卡顿修复）。

    为什么不用 `threading.Thread(...).start()`：
    它会执行 `self._started.wait()` —— 等新线程被调度并且**拿到 GIL** 才返回。
    而这条路径跑在**渲染线程**上（切素材那一刻 `_switch_layer_to`，以及预热 `_do_warm`），
    现场实测偶发**卡 3 秒以上** → 窗口被 Windows 判成"无响应"（CPU 却只有 13%，
    因为它是在等、不是在算）。看门狗抓到的栈：

        _switch_layer_to → _get_player → create_video_player → __init__
        → threading.py:982 in start          ← 停在这里

    而且用户实测：**关掉「GPU 解码」就不卡、一开就卡**（只有 GpuDxvPlayer 这条路径
    会在解码线程里建 GL 上下文）。

    `_thread.start_new_thread` 创建完 OS 线程立即返回（实测 0.014ms，对比 `start()` 的
    0.06~0.3ms 且不含等待），语义上等同原来的 `daemon=True`：不注册到 `threading._active`、
    不阻止解释器退出、退出时同样被强杀。解码线程本来就是 daemon，行为不变。
    """
    def _run():
        # ⚠ `_thread.start_new_thread` 起的线程**不在** `threading._active` 里，
        # 所以 `current_thread()` 会**新建一个 `_DummyThread`**，而它的 `_delete` 是空实现
        # ——**永不被回收**。后果：每建一个解码线程泄漏一个小对象，且 `threading.enumerate()`
        # 每次都要遍历这些僵尸（看门狗每次卡顿都要枚举一遍）。
        # 所以设完名字后自己把它摘掉（线程退出时在 finally 里 pop）。
        tid = None
        if name:
            try:
                tid = threading.get_ident()
                threading.current_thread().name = name
            except Exception:                                     # noqa: BLE001
                tid = None
        try:
            target()
        finally:
            if tid is not None:
                try:
                    threading._active.pop(tid, None)              # noqa: SLF001
                except Exception:                                 # noqa: BLE001
                    pass
    try:
        _thread.start_new_thread(_run, ())
    except Exception:                                                 # noqa: BLE001
        # 极端情况下（线程资源耗尽）退化成原来的写法，至少还能跑
        threading.Thread(target=_run, daemon=True).start()


# ---------------- 播放器 ----------------
# ============================================================================
# 解码器自愈 / 卡帧看门狗的统一约定（三个播放器共用）
# ----------------------------------------------------------------------------
# 用户报：「运行时素材突然卡在某一帧，直到下一个切进来才恢复」。
# 2026-10-01 复核发现**上一轮只修了 GpuDxvPlayer 一条路径**
# （tools/_fix_freeze.py 的锚点只匹配到它），VideoPlayer / AvAlphaPlayer
# 的 `_loop` 里 `_open()` 失败一次就 `return`、线程永久死亡 —— 这才是主凶。
# 详见 `_卡帧诊断.md`。
# ============================================================================
_REOPEN_BACKOFF_MAX = 2.0      # 重开退避上限（秒）
_REOPEN_BACKOFF_BASE = 0.15    # 首轮退避（原 0.25；缩短以减小可见冻帧）
_STALL_SECS = 1.5              # 活跃播放器超过这么久没有新帧 ⇒ 判定"卡帧"


class _DecoderHealth:
    """解码器健康度：产帧计数 + 卡帧判据。

    为什么要它（`_卡帧诊断.md` R5）：三个播放器**都没有任何"已死/卡帧"的可观测判据**，
    引擎只能一直显示最后一帧 —— 于是 R1~R4 的每一个小故障都会变成"永久冻帧"。
    """

    def _mark_frame(self):
        """每产出一帧调用一次（看门狗心跳）。

        ⚠ 全部用 `getattr` 兜底：本方法跑在**解码线程**上，一旦抛异常就等于把
          解码线程打死 —— 那正是我们要修的病。所以它绝不能因为"少了个字段"而炸
          （测试里有用 `__new__` 绕过 `__init__` 构造播放器的用法）。
        """
        self._frames = getattr(self, "_frames", 0) + 1
        self._last_t = time.perf_counter()

    def _set_active(self, a):
        """统一活跃开关：只在 **False→True 跳变**时打戳 `_active_since`。

        ⚠ 引擎每 tick 会对缓存里每个播放器都调一次 `set_active()`（绝大多数是"值没变"），
          所以这里**不能**无条件打戳，否则"连续活跃时间"永远归零、真卡帧永远判不出来。
        ⚠ 全部用 `getattr` 兜底：`_active_since` 可能未初始化（测试里 `__new__` 构造的用法）。
        """
        a = bool(a)
        if a and not getattr(self, "_active", False):
            self._active_since = time.perf_counter()
            self._sample_reset = True
        self._active = a

    def stalled(self, secs=_STALL_SECS):
        """活跃播放器是否卡帧（★ 只统计**连续活跃**的时间）。

        判据基准 `base = max(最后一帧时刻 _last_t, 本次变活跃时刻 _active_since)`：
          · 不活跃期间（预热中 / 被切走挂在缓存里）**不累积**停滞；
          · 刚被激活的播放器必须拿满完整 `secs` 连续活跃才可能被判卡帧。

        现场根因（2026-10-01，用户报"播放中卡在某一帧"）：旧判据从 `_last_t` 起算，
        把"它合法地不活跃"的那段时间也算进去 ⇒ 每次切素材（16 拍一次）一激活就发现
        "6~30s 没出帧" ⇒ 立刻砸掉重建（开容器 70~690ms）⇒ 这段时间画面停住 ——
        **卡帧是看门狗自己造的**。实测修复前用真实配置跑 120s：20/20 次重建的
        `active_age` 都 ≈0.0s（全是误杀）。

        ⚠ 还没出过首帧时给 `secs*4` 的宽限（正常慢启动 70~690ms 不能被误判成卡死）。
        """
        if getattr(self, "_ended", False):
            return True
        now = time.perf_counter()
        last = getattr(self, "_last_t", 0.0)
        active_since = getattr(self, "_active_since", 0.0)
        base = last if last > active_since else active_since
        if not base:
            born = getattr(self, "_born", None)
            if born is None:
                self._born = born = now
            return (now - born) > secs * 4
        return (now - base) > secs

    def health(self):
        now = time.perf_counter()
        t = getattr(self, "_last_t", 0.0)
        a = getattr(self, "_active_since", 0.0)
        return {"ended": getattr(self, "_ended", False),
                "frames": getattr(self, "_frames", 0),
                "age": (now - t) if t else None,
                "active_age": (now - a) if a else None,   # 距上次"变活跃"的时间（诊断用）
                "active": bool(getattr(self, "_active", False)),
                "reason": getattr(self, "gave_up_reason", "")}

    def _init_health(self):
        """在 __init__ 里调用。"""
        self._frames = 0                    # 产出帧总数（可观测判据）
        self._last_t = 0.0                  # 最后一次产帧时刻
        self._born = time.perf_counter()    # 对象创建时刻
        self._active_since = 0.0            # 最近一次"变活跃"（False→True）的时刻
        self._ended = False                 # 解码循环已彻底退出（★ 比 _dead 准确）
        self.gave_up_reason = ""
        self._sampler = FrameSampler()
        self._sample_reset = True

    def _should_present(self):
        if self._sample_reset:
            self._sampler.reset()
            self._sample_reset = False
        return self._sampler.present(max(1.0, self.fps), DECODE_FPS_CAP,
                                     max(0.1, float(self.speed)))


def _source_fps(value, cue=False):
    """Cued playback follows source timestamps, even below the normal VJ floor."""
    fps = float(value or 0)
    if not 0 < fps < float("inf"):
        return 30.0 if cue else 10.0
    return max(1.0 if cue else 10.0, fps)


class _Pacer:
    """解码线程的**绝对时间表**节拍器：长期平均速率精确等于 `1/(interval/speed)`。

    为什么必须绝对时间表（2026-10-18 用户："视频和音乐时间越久越对不齐"）：
      旧写法 `wait = interval/speed - (perf_counter() - t0)`，而 `t0` 只包住
      "读一帧 + 转格式"这一段，**循环自身的开销**（seek 检查、活跃判断、属性读取）
      落在 `t0` 之外 ⇒ 每轮真实耗时 = interval + 开销。
      实测（10 秒窗口，真素材）：
        · `VideoPlayer`(H.264) 设 1.00 实跑 **0.9833**
        · `AvAlphaPlayer`(带 alpha mov) 设 1.00 实跑 **0.9798**
      1.7~2% 听着不大，但 **5 分钟就落后 5~6 秒** —— 正是"越久越对不齐"。
      ⇒ 改成 `next_t += interval/speed`、每轮只睡 `next_t - now`：开销被吸收进等待里，
        长期平均严格 1.0（实测改成 1.0002）。

    ⚠ 解码跟不上时（落后超过 4 个 interval）⇒ **重新对齐到当前时刻**，不追不雪崩：
      追会把等待变成负数 ⇒ 满速空转、CPU 打满、画面反而更烂。
    """
    __slots__ = ("_next",)

    def __init__(self):
        self._next = 0.0

    def reset(self):
        self._next = time.perf_counter()

    def wait(self, interval, speed=1.0):
        try:
            iv = float(interval) / (float(speed) or 1.0)
        except (TypeError, ValueError):
            return
        if iv <= 0.0:
            return
        now = time.perf_counter()
        if self._next <= 0.0 or now - self._next > iv * 4.0:
            self._next = now + iv            # 首次 / 严重落后 ⇒ 重新对齐
            return
        self._next += iv
        d = self._next - time.perf_counter()
        if d > 0.0:
            time.sleep(d)


# OpenCV 取帧时在解码线程里把整幅画面转成 BGR：1080p 约 7ms，4K 约 37ms（4K60 必掉帧），
# 而且 H.264 不走显卡。「GPU 解码」打开时改由 NVDEC 解码并直接缩到画布大小，帧以 NV12
# 交给渲染进程的着色器转颜色；两段 4K60 的 CPU 从 2.7 核降到约 0.1 核（RTX 3070 Ti 实测）。
_LARGE_SOURCE_PIXELS = 1920 * 1200
_GPU_DECODERS = {"h264": "h264_cuvid", "hevc": "hevc_cuvid", "vp9": "vp9_cuvid",
                 "libdav1d": "av1_cuvid", "av1": "av1_cuvid",
                 "vp8": "vp8_cuvid", "mjpeg": "mjpeg_cuvid", "vc1": "vc1_cuvid",
                 "mpeg1video": "mpeg1_cuvid", "mpeg2video": "mpeg2_cuvid", "mpeg4": "mpeg4_cuvid"}
# 这几种让 NVDEC 顺带缩放会得到错误画面 ⇒ 按原尺寸取出，缩放留给合成着色器。
_GPU_FULL_SIZE = ("mpeg1video", "mpeg2video", "mpeg4", "vc1")
_GPU_PIXEL_FORMATS = ("yuv420p", "yuvj420p", "yuv420p10le")
_nvdec_caps = {}           # (编码, 像素格式, 宽, 高) → 驱动答复
_GPU_IDLE_SECS = 20.0      # 每个硬解器占 100~200MB 显存，闲置这么久就先还回去


def _nvdec_candidate(codec, pix_fmt, w, h):
    return codec in _GPU_DECODERS and pix_fmt in _GPU_PIXEL_FORMATS and not (w | h) & 1


def nvdec_supports(codec, pix_fmt, w, h):
    """显卡能否解码这种素材；没开「GPU 解码」时返回 None。

    型号之间差别大（10 位 H.264、AV1、尺寸上限），所以直接问驱动，不维护型号表。
    首次约 80 ms，结果缓存；只在后台线程调用。
    """
    if not gpu_decode_enabled():
        return None
    if not _nvdec_candidate(codec, pix_fmt, w, h):
        return False
    key = (codec, pix_fmt, w, h)
    if key not in _nvdec_caps:
        import av
        from av.codec.hwaccel import HWAccel
        try:
            dec = av.CodecContext.create(_GPU_DECODERS[codec], "r", hwaccel=HWAccel(
                "cuda", allow_software_fallback=False, is_hw_owned=True))
            dec.width, dec.height, dec.pix_fmt = w, h, pix_fmt
            dec.open()
            _nvdec_caps[key] = True
        except ValueError:                 # 驱动明确答复不支持
            _nvdec_caps[key] = False
        except Exception as exc:                               # noqa: BLE001
            logging.info("查询显卡解码能力失败：%s", type(exc).__name__)
            return False                   # 可能只是暂时失败，不缓存
    return _nvdec_caps[key]


class _AvVideoCapture:
    """PyAV 读取器，提供 `VideoPlayer._loop` 用到的 cv2.VideoCapture 接口。

    `retrieve()` 给出已缩到 `limit()` 以内的画面：硬解是 `Nv12Frame`，软解是 BGRA 数组。
    软解只用于大于 1080p 的素材，以及硬解中途失败之后。
    """

    def __init__(self, path, limit):
        import av
        self._c = av.open(path, metadata_errors="replace")
        self._limit = limit
        self._source = uuid.uuid4().hex
        self._seq = 0
        self._frame = None
        self._frames = None
        self._skip_until = None        # 只能落到关键帧 ⇒ 前向补齐的目标位置（秒）
        self._hw = False               # 走硬解（解码器本身按需创建，见 _next）
        self._decoder = None
        self._size = None
        try:
            self._st = self._c.streams.video[0]
            self._start = self._st.start_time or 0
            self._tb = float(self._st.time_base)
            self._st.thread_type = "AUTO"
            _cap_decode_threads(self._st)
        except Exception:
            self._c.close()
            raise

    @classmethod
    def open(cls, path, limit, any_size=False):
        """素材能硬解，或大于 1080p 且 PyAV 能正确处理时返回读取器；否则返回 None（由 OpenCV 播放）。

        `any_size`：OpenCV 已经确认读不了这个素材 ⇒ 不论大小都用 PyAV 软解。
        """
        try:
            cap = cls(path, limit)
        except Exception as exc:                               # noqa: BLE001
            logging.warning("PyAV 打不开视频，改用 OpenCV：%s", type(exc).__name__)
            return None
        ctx = cap._st.codec_context
        w, h = ctx.width or 0, ctx.height or 0
        cap._hw = gpu_decode_enabled() and _nvdec_candidate(ctx.name, ctx.pix_fmt, w, h)
        if cap._hw:
            try:
                cap._hw = cap._next()
            except Exception as exc:                           # noqa: BLE001
                logging.info("素材不能硬解，改用软解：%s", type(exc).__name__)
                cap._hw = False
        if not cap._hw:
            cap.park()
            if w * h <= _LARGE_SOURCE_PIXELS and not any_size:
                cap.release()
                return None
        # 带旋转标记的素材 OpenCV 会自动转正，PyAV 不会；首帧解不出来的也交回 OpenCV。
        if not cls._upright(path):
            cap.release()
            logging.warning("视频带旋转标记或首帧无法解码，改用 OpenCV")
            return None
        cap._rewind(0.0)
        return cap

    @staticmethod
    def _upright(path):
        """软解首帧（单独开容器，看完即关，不留下软解器的线程和内存）。"""
        import av
        try:
            with av.open(path, metadata_errors="replace") as container:
                container.streams.video[0].codec_context.thread_count = 1
                return not next(container.decode(video=0)).rotation
        except Exception:                                      # noqa: BLE001
            return False

    def _target(self):
        """硬解输出尺寸：按 limit() 等比缩小并取偶数（NV12 的要求），不放大。"""
        w, h = self._st.codec_context.width, self._st.codec_context.height
        if self._st.codec_context.name in _GPU_FULL_SIZE:
            return w, h
        mw, mh = self._limit()
        sc = min(1.0, mw / w, mh / h) if mw and mh else 1.0
        return max(2, round(w * sc / 2) * 2), max(2, round(h * sc / 2) * 2)

    def _open_decoder(self, size):
        import av
        from av.codec.hwaccel import HWAccel
        ctx = self._st.codec_context
        # is_hw_owned：帧留在显存里，只有真正要显示的那几帧才下载；所有解码器共用一个 CUDA 环境。
        dec = av.CodecContext.create(_GPU_DECODERS[ctx.name], "r", hwaccel=HWAccel(
            "cuda", allow_software_fallback=False, is_hw_owned=True))
        dec.extradata = ctx.extradata
        dec.width, dec.height = ctx.width, ctx.height
        dec.pix_fmt = ctx.pix_fmt      # 不写的话驱动按 4:4:4 探测，直接报不支持
        if size != (ctx.width, ctx.height):
            dec.options = {"resize": "%dx%d" % size}
        self._decoder, self._size = dec, size

    def park(self):
        """归还硬解器占用的显存；下次取帧自动重建，从最近的关键帧继续。"""
        if self._decoder is not None:
            sec = self._position()
            self._decoder = None
            self._rewind(sec)
            self._skip_until = None

    def _position(self):
        if self._skip_until is not None:
            return self._skip_until
        return (self._seconds(self._frame) if self._frame is not None else None) or 0.0

    def _rewind(self, sec):
        self._c.seek(int(round(sec / self._tb)) + self._start, stream=self._st, backward=True)
        if self._decoder is not None and self._decoder.is_open:
            self._decoder.flush_buffers()
        self._frames = None
        self._frame = None
        self._skip_until = sec if sec > 0.0 else None

    def _seconds(self, frame):
        return None if frame.pts is None else (frame.pts - self._start) * self._tb

    def grab(self):
        try:
            return self._next()
        except Exception as exc:                               # noqa: BLE001
            if not self._hw:
                logging.warning("视频解码出错：%s", type(exc).__name__)
                self._frame = None
                return False
            # 硬解中途失败（显存不足、驱动重置）⇒ 从当前位置换软解继续，不中断画面。
            logging.warning("硬解出错，改用软解：%s", type(exc).__name__)
            return self._fall_back()

    def _fall_back(self):
        sec = self._position()
        self._hw = False
        self._decoder = None
        self._rewind(sec)
        return self._next()

    def _decode_gpu(self):
        for packet in self._c.demux(self._st):
            yield from self._decoder.decode(packet)

    def _next(self):
        if self._hw:
            size = self._target()
            if self._decoder is None:
                self._open_decoder(size)
            elif size != self._size:                           # 画布尺寸变了
                sec = self._position()
                self._open_decoder(size)
                self._rewind(sec)
        if self._frames is None:
            self._frames = self._decode_gpu() if self._hw else self._c.decode(self._st)
        for frame in self._frames:
            if self._skip_until is not None:
                sec = self._seconds(frame)
                if sec is not None and sec < self._skip_until - 1e-6:
                    continue
                self._skip_until = None
            self._frame = frame
            return True
        self._frame = None
        return False

    def retrieve(self):
        if self._frame is None:
            return False, None
        if not self._hw:
            return True, self._bgra(self._frame)
        try:
            return True, self._nv12(self._frame)
        except Exception as exc:                               # noqa: BLE001
            logging.warning("硬解帧下载出错，改用软解：%s", type(exc).__name__)
            return self.retrieve() if self._fall_back() else (False, None)

    def _nv12(self, frame):
        full_range = int(frame.color_range) == 2
        frame = frame.reformat(format="nv12")                  # 从显存下载；10 位的同时转 8 位
        w, h = frame.width, frame.height
        data = np.empty((h * 3 // 2, w), np.uint8)
        row = 0
        for plane in frame.planes:
            rows = np.frombuffer(plane, np.uint8).reshape(-1, plane.line_size)
            data[row:row + plane.height] = rows[:plane.height, :w]
            row += plane.height
        self._seq += 1
        return Nv12Frame(self._source, self._seq, w, h, data.data.cast("B"), full_range)

    def _bgra(self, frame):
        w, h = frame.width, frame.height
        mw, mh = self._limit()
        sc = min(1.0, mw / w, mh / h) if mw and mh else 1.0
        # 固定用 601 矩阵：OpenCV 不看素材的色彩标记，一律按 601 转换，这里保持同样的颜色。
        return frame.reformat(
            max(1, int(w * sc)), max(1, int(h * sc)), "bgra", interpolation="AREA",
            src_colorspace="ITU601", dst_colorspace="ITU601").to_ndarray()

    def read(self):
        return self.retrieve() if self.grab() else (False, None)

    def set(self, prop, value):
        if prop == cv2.CAP_PROP_POS_MSEC:
            self._rewind(max(0.0, float(value) / 1000.0))
        elif prop == cv2.CAP_PROP_POS_FRAMES and value == 0:
            self._rewind(0.0)
        else:
            return False
        return True

    def get(self, prop):
        if prop == cv2.CAP_PROP_FPS:
            return float(self._st.average_rate or 0)
        if prop == cv2.CAP_PROP_POS_MSEC and self._frame is not None:
            sec = self._seconds(self._frame)
            if sec is not None:
                return sec * 1000.0
        return 0.0

    def release(self):
        self._frame = self._frames = self._decoder = None
        self._c.close()


class VideoPlayer(_DecoderHealth):
    """视频循环播放线程，提供最新帧；非活跃时挂起省 CPU。

    「GPU 解码」打开且显卡能解的编码走 `_AvVideoCapture`（NVDEC），其余走 OpenCV。

    **容器必须在解码线程里打开**：`cv2.VideoCapture(path)` 对 4K/DXV 素材要 60~250ms，
    放在构造函数里 = 在**渲染线程**同步等这么久（60fps 下就是 4~15 帧卡顿）。
    实测：切换素材时卡几帧，硬切/淡入都一样 —— 就是这一步造成的，与过渡方式无关。
    现在构造只起线程立即返回，`current()` 在首帧就绪前返回 None，
    引擎侧本来就有「取不到就用上一帧」的兜底，所以画面不会黑、渲染也不会被堵住。
    """

    def __init__(self, path, *, cue=False):
        self._cue_timing = cue
        self.path = path
        self.cap = None        # 由解码线程打开
        self.fps = 30.0        # 打开容器后才拿到真实帧率
        self.speed = 1.0
        self._img = None        # QImage 或 Nv12Frame
        self._converted = None  # (Nv12Frame, 转好的 QImage)
        self._active = False    # 默认不活跃：打开不立即解码首帧（预加载/缓存中的解码器不抢 CPU）；
                                # 只有 _tick_locked 把「当前/过渡中的 player」置 active 才真正解码。
        self._warm = 0          # >0 = 预热请求：不活跃时也解出首帧（见 warm_up）
        self._lock = False
        self._dead = False
        self._max_w = 0        # 解码缩放上限（长边超过则缩到画布 1.5 倍，省 CPU/内存）
        self._max_h = 0
        self._t = None                  # 不再持有 Thread 对象（见 _start_decoder_thread 的说明）
        # ---- 码表（cue）用的两个只读扩展：定位与读数（普通图层完全不用） ----
        # `_pts`      当前**已发布帧**的素材内秒数（与 `_img` 同源；没有帧时为 None）
        # `_seek_req` 待处理的定位请求（秒）：渲染线程写入、解码线程消费
        self._pts = None
        self._seek_req = None
        self._opencv_failed = False     # OpenCV 打不开或一帧都读不出 ⇒ 改用 PyAV
        self._init_health()             # 产帧计数 / 卡帧判据（见 _DecoderHealth）
        _start_decoder_thread(self._loop, name="autovj-dec")

    def seek(self, sec) -> bool:
        """请求「下一次 `current()` 定位到 `sec`」（**解码线程执行**）。

        只投递请求：不阻塞、不改 `_active/speed/_warmed`、**不重开容器**。
        `cv2.set(CAP_PROP_POS_MSEC)` 的定位是**精确**的（实测落点误差 2~9ms），
        所以这里不需要手工前向补齐（PyAV 路径才需要，见 `AvAlphaPlayer.seek`）。

        返回 True = 请求已受理；False = 参数非法（调用方据此降级，画面保持旧帧）。
        """
        try:
            t = float(sec)
        except (TypeError, ValueError):
            return False
        if t < 0.0 or t != t:            # 负数 / NaN
            return False
        self._seek_req = t
        return True

    def position(self):
        """当前**实际显示的那一帧**的素材内秒数（与 `current()` 同源，O(1) 只读）。

        首帧还没出来 / 该后端不报位置 ⇒ `None`（调用方据此**跳过**漂移判断，不报错）。
        """
        return self._pts

    def set_max_size(self, w, h):
        """设置解码目标尺寸上限（画布分辨率 ×1.5 余量）：4K/5K 素材在解码线程里
        缩小后再转 QImage/拷贝，避免每帧对超大帧做 cvtColor+copy+QPainter 缩放。"""
        self._max_w = max(0, int(w))
        self._max_h = max(0, int(h))

    def set_speed(self, s: float):
        self.speed = float(max(0.1, min(3.0, s)))

    def set_active(self, a: bool):
        self._set_active(a)

    def warm_up(self):
        """预热：提前在解码线程里「开容器 + 解出首帧」。

        实测（tools/switch_latency.py，6 个最大素材）：从构造到首帧可用要
        **70~690ms（中位 115ms ≈ 60fps 下 7 帧）**，这段时间引擎只能继续显示上一帧
        —— 用户看到的「切素材卡几帧」就是它（与硬切/淡入无关）。
        在切换前一秒左右预热，真正切到时 current() 立刻有画面，切换零延迟。
        预热只解一帧，之后回到不活跃挂起状态（不烧 CPU）。"""
        self._warm = 1

    def _open(self):
        """打开容器（只在解码线程里调用）。失败返回 None。"""
        def limit():
            return self._max_w, self._max_h

        cap = _AvVideoCapture.open(self.path, limit, self._opencv_failed)
        opened = cap is not None
        if not opened:
            cap = cv2.VideoCapture(self.path)
            opened = cap.isOpened()
            if not opened and not self._opencv_failed:         # 如 PNG 编码的 MOV
                cap.release()
                self._opencv_failed = True
                cap = _AvVideoCapture.open(self.path, limit, True)
                if cap is None:
                    return None
                opened = True
        if not opened:
            try:
                cap.release()
            except Exception:
                pass
            return None
        # 不读 CAP_PROP_FRAME_COUNT——它对某些容器(.mov/.mkv)会触发全文件扫描；
        # 本类循环播放用 POS_FRAMES 归零，用不到帧数。
        self.fps = _source_fps(cap.get(cv2.CAP_PROP_FPS), self._cue_timing)
        return cap

    def _loop(self):
        """解码主循环（**自愈**，2026-10-01 重写）。

        ⚠⚠ 老实现的致命问题（用户报「素材突然卡在某一帧」的主凶）：
          `self.cap = self._open(); if self.cap is None: return` ——
          **打开失败一次，解码线程就永久退出**；此时对象还活着、`current()` 一直返回
          最后一帧图像 ⇒ 引擎看起来"在播"，实际画面冻死，直到下一个素材切进来。
        ⇒ 现在：打开失败**退避重试**；读失败累计到阈值就**跳出重开容器**；
          只有「从来没出过帧 + 连续 `_REOPEN_MAX` 轮失败」才真放弃
          （出过帧的素材**永不放弃** —— 瞬时抖动不该让素材永久黑掉）。
        """
        tries = 0
        ever = False                       # ★ 是否产出过帧
        while not self._dead:
            try:
                self.cap = self._open()
            except Exception:                                  # noqa: BLE001
                self.cap = None
            if self.cap is None:
                tries += 1
                if (not ever) and tries >= _REOPEN_MAX:
                    self._ended = True
                    self.gave_up_reason = "连续 %d 次打开失败" % tries
                    _log_decoder_giveup(self.path, self.gave_up_reason)
                    return
                time.sleep(min(_REOPEN_BACKOFF_MAX, _REOPEN_BACKOFF_BASE * tries))
                continue
            if self._dead:                 # 打开期间就被关掉了
                self._release()
                return
            interval = 1.0 / self.fps
            self._sample_reset = True
            # ★ 绝对时间表节拍器（见 `_Pacer`）—— 旧写法每轮白丢 ~1.7% 速率
            pacer = _Pacer()
            pacer.reset()
            fail = 0
            idle_since = None
            try:
                while not self._dead and self.cap is not None:
                    if not self._active:
                        if self._warm <= 0:
                            if idle_since is None:
                                idle_since = time.perf_counter()
                            elif (isinstance(self.cap, _AvVideoCapture)
                                    and time.perf_counter() - idle_since > _GPU_IDLE_SECS):
                                self.cap.park()
                            time.sleep(0.05)
                            if self._cue_timing:
                                pacer.reset()
                            continue
                        self._warm -= 1  # 预热：不活跃也只解这一帧，解完回到挂起
                    idle_since = None
                    # ★ cue 定位：请求由**解码线程**消费（绝不在渲染线程等，见 seek() 说明）
                    req = self._seek_req
                    if req is not None:
                        self._seek_req = None
                        self._sample_reset = True
                        try:
                            self.cap.set(cv2.CAP_PROP_POS_MSEC, float(req) * 1000.0)
                        except Exception:                      # noqa: BLE001
                            pass
                    t0 = time.perf_counter()
                    present = self._should_present()
                    ok = self.cap.grab()
                    if ok and not present:
                        pacer.wait(interval, self.speed)
                        continue
                    ok, frame = self.cap.retrieve() if ok else (False, None)
                    if not ok or frame is None:
                        fail += 1
                        try:
                            self.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)  # 片尾回卷
                            self._sample_reset = True
                        except Exception:                      # noqa: BLE001
                            pass
                        ok, frame = self.cap.read()
                        if not ok or frame is None:
                            # ★ 连续读失败 ⇒ 容器坏了，跳出重开。
                            #   ⚠ 老实现这里是 `time.sleep(0.05); continue` **无限空转**，
                            #     画面永远停在最后一帧（正是用户看到的现象）。
                            if fail >= 20:
                                break
                            time.sleep(0.03)
                            continue
                    fail = 0
                    if frame is not None:
                        if isinstance(frame, Nv12Frame) or frame.shape[2] == 4:
                            rgb = frame                # _AvVideoCapture：已缩放好的 NV12 / BGRA
                        else:
                            if self._max_w and self._max_h:
                                fh, fw = frame.shape[:2]
                                sc = min(self._max_w / fw, self._max_h / fh)
                                if sc < 1.0:
                                    frame = cv2.resize(
                                        frame, (max(1, int(fw * sc)), max(1, int(fh * sc))),
                                        interpolation=_RESIZE_INTERP)
                            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2BGRA)
                        # ★ 2026-11-08：输出 BGRA/RGB32，而不是 RGB888。
                        #   QPainter 对 RGB888 源每帧都要在合成时做一次格式转换：
                        #   实测 1080p 3 层 14.2ms vs RGB32 4.2ms（3.4 倍）。
                        #   解码线程多做一次 BGR→BGRA（本来就要 BGR→RGB）几乎免费，
                        #   却把每帧的合成成本砍掉一大截。
                        if isinstance(rgb, Nv12Frame):
                            self._img = rgb            # 颜色转换留给渲染进程的着色器
                        elif os.environ.get("AUTO_VJ_RGB888") == "1":
                            h, w = rgb.shape[:2]
                            rgb = cv2.cvtColor(rgb, cv2.COLOR_BGRA2RGB)
                            img = QImage(rgb.data, w, h, 3 * w, QImage.Format_RGB888)
                            self._img = img.copy()
                        else:
                            h, w = rgb.shape[:2]
                            self._img = _qimage_owned(rgb, w, h, QImage.Format_RGB32)
                        # ★ pts 与 _img 同源（position() 只读它；取不到就给 None）
                        try:
                            self._pts = float(
                                self.cap.get(cv2.CAP_PROP_POS_MSEC)) / 1000.0
                        except Exception:                  # noqa: BLE001
                            self._pts = None
                        self._mark_frame()             # ★ 看门狗心跳
                        ever = True
                    pacer.wait(interval, self.speed)
            finally:
                self._release()
            if self._dead:
                break
            tries = 0 if ever else tries + 1   # ★ 出过帧 ⇒ 计数清零，不放弃
            self._opencv_failed = self._opencv_failed or not ever
            if (not ever) and tries >= _REOPEN_MAX:
                self._ended = True
                self.gave_up_reason = "连续 %d 轮取不到帧" % tries
                _log_decoder_giveup(self.path, self.gave_up_reason)
                break
            time.sleep(min(_REOPEN_BACKOFF_MAX, _REOPEN_BACKOFF_BASE * tries))
        self._release()
    def _release(self):
        """解码器只在解码线程内释放，避免跨线程 release 崩溃"""
        if self.cap is not None:
            try:
                self.cap.release()
            except Exception:
                pass
            self.cap = None

    def current(self) -> QImage:
        """给 CPU 合成/预览用的 QImage；NV12 帧在这里才转换，同一帧只转一次。"""
        img = self._img
        if not isinstance(img, Nv12Frame):
            return img
        done = self._converted
        if done is None or done[0] is not img:
            done = self._converted = (img, img.to_image())
        return done[1]

    def current_gpu(self):
        """给 GPU 合成用：QImage 或 Nv12Frame，不做任何像素转换。"""
        return self._img

    def close(self):
        """线程安全：只置退出标志，解码线程（daemon）自行退出并释放。

        ⚠ 绝不 join：实测 close() 阻塞调用线程 **10~106ms（中位 43ms ≈ 2.6 帧）**，
        而它在**渲染线程**里被调用（缓存驱逐 / 图层重建）—— 也是「切素材卡几帧」的来源。
        容器还没打开完就关闭时，解码线程打开后会立刻自行释放。"""
        self._dead = True


# 预热 PyAV：首次 `import av` 约 65ms，若等到切到 alpha 素材时才导入，这 65ms 会
# 卡在渲染线程上（切换卡顿）。放在模块导入期付掉 —— 模块是在启动建窗口前导入的。
try:
    import av as _av_warm  # noqa: F401
except Exception:
    pass


# ---------------- alpha 视频支持（PyAV） ----------------
# OpenCV 的 FFmpeg 后端不支持 rgba 输出（DXV/ProRes4444 等 alpha 编码会被压成 3 通道），
# 带 alpha 的视频改用 PyAV 解码；普通视频仍走 OpenCV。

# deep 探测的采样范围：顺序解码最多 24 帧、每 4 帧查一次 alpha（命中即判定，不必解完）


def _av_probe_alpha(path, deep=True):
    """检测视频是否**真的会用到** alpha。返回 (av模块或None, has_alpha)。

    ⚠ 两层判断，缺一不可：

    1) `av.open` **必须带 `metadata_errors="replace"`**。素材库里 105/164 个 .mov 的元数据
       是 GBK，不带这个参数会抛 UnicodeDecodeError —— 探测直接失败、返回「无 alpha」，
       这些素材于是长期走 cv2（**透明通道一直是丢的**）。

    2) **只看 `pix_fmt` 不够**：DXV 的解码器一律输出 `rgba`，而 DXT1 素材的 alpha 通道
       全是 255 —— 只看像素格式会把整个 DXV 素材库都判成「带 alpha」，于是让 28 个
       完全不透明的素材白白走 PyAV + ARGB32 这条更贵的路（实测审计：30 个判为带 alpha 的
       素材里有 28 个其实不带）。所以 pix_fmt 说有 alpha 时，**再解码若干帧确认 alpha
       真的不是全 255**（deep=True）—— 只查第一帧不够，透明可能只出现在中段。

    保守原则：解不出帧就返回「无 alpha」，维持改动前的行为，绝不凭空改变画面。
    """
    try:
        import av
    except Exception:
        return None, False
    try:
        c = av.open(path, metadata_errors="replace")
        try:
            st = c.streams.video[0]
            pf = (st.pix_fmt or "").lower()
            if not any(m in pf for m in _ALPHA_PIXFMT_MARKS):
                return av, False
            if not deep:
                return av, True
            try:
                k = 0
                for fr in c.decode(video=0):
                    if k % _ALPHA_SCAN_STEP == 0:          # 查第 1、5、9 … 帧
                        arr = fr.to_ndarray(format="rgba")
                        if (arr.ndim == 3 and arr.shape[2] >= 4
                                and int(arr[:, :, 3].min()) < 255):
                            return av, True                # 发现真透明 → 立即收工
                    k += 1
                    if k >= _ALPHA_SCAN_FRAMES:
                        break
                return av, False
            except Exception:
                return av, False
        finally:
            c.close()
    except Exception:
        return av, False


class AvAlphaPlayer(_DecoderHealth):
    """带 alpha 视频的循环播放（PyAV 解码，输出 ARGB32 QImage），接口与 VideoPlayer 一致。

    与 VideoPlayer 同样：**容器在解码线程里打开**（`av.open` 对大素材也要几十到几百毫秒），
    构造立即返回，不做任何 I/O。
    """

    def __init__(self, path, avmod, out_alpha=True, *, cue=False):
        self._cue_timing = cue
        self.path = path
        self._av = avmod
        self.out_alpha = bool(out_alpha)
        self._qfmt = QImage.Format_ARGB32 if self.out_alpha else QImage.Format_RGB32
        self.c = None          # 由解码线程打开
        self.st = None
        self.fps = 30.0
        # ---- 码表（cue）用的两个只读扩展（普通图层完全不用） ----
        self._pts = None            # 已发布帧的素材内秒数（与 _img 同源）
        self._seek_req = None       # 待处理定位请求（渲染线程写、解码线程消费）
        self._skip_until = None     # PyAV 只能落到关键帧 ⇒ 前向补齐的目标位置（秒）
        # 不读 st.frames（PyAV 统计帧数可能触发扫描，切换卡顿；循环播放用不到）
        self.speed = 1.0
        self._img = None
        self._active = False    # 默认不活跃：打开不立即解码首帧（预加载/缓存不抢 CPU）
        self._warm = 0          # >0 = 预热请求（不活跃时也解首帧，见 warm_up）
        self._dead = False
        self._max_w = 0
        self._max_h = 0
        self._t = None                  # 不再持有 Thread 对象（见 _start_decoder_thread 的说明）
        self._init_health()             # 产帧计数 / 卡帧判据（见 _DecoderHealth）
        _start_decoder_thread(self._loop, name="autovj-dec")

    def _open(self):
        """打开容器（只在解码线程里调用）。

        ⚠ `metadata_errors="replace"` 不能省：105/164 个 .mov 的元数据是 GBK，
        不带它 `av.open` 会抛 UnicodeDecodeError → 这个素材永远打不开（画面黑/停）。
        """
        c = self._av.open(self.path, metadata_errors="replace")
        st = c.streams.video[0]
        _cap_decode_threads(st)
        self.fps = _source_fps(st.average_rate or 30.0, self._cue_timing)
        return c, st

    def set_max_size(self, w, h):
        self._max_w = max(0, int(w))
        self._max_h = max(0, int(h))

    def set_speed(self, s: float):
        self.speed = float(max(0.1, min(3.0, s)))

    def set_active(self, a: bool):
        self._set_active(a)

    def warm_up(self):
        """预热：提前在解码线程里打开容器并解出首帧（切到时立即有画面）。
        实测 alpha 素材从构造到首帧 70~75ms ≈ 4~5 帧，预热后切换不再等。"""
        self._warm = 1

    def seek(self, sec) -> bool:
        """请求「下一次 `current()` 定位到 `sec`」（**解码线程执行**）。

        ⚠ PyAV 的 `container.seek()` **只落到前一个关键帧**（实测落点误差 P50 0.17~1.7s、
          max 2.4s）⇒ 必须**继续解到 `pts >= sec`**（`_skip_until` 就是这条边界）。
          只 seek 不补齐 = 画面停在上一段，对卡点码表是致命的。
        只投递请求；不阻塞、不改 `_active/speed/_warmed`、**不重开容器**。
        """
        try:
            t = float(sec)
        except (TypeError, ValueError):
            return False
        if t < 0.0 or t != t:
            return False
        self._seek_req = t
        return True

    def position(self):
        """当前**实际显示的那一帧**的素材内秒数（与 `current()` 同源，O(1) 只读）。

        取不到 pts（部分容器不报）⇒ `None`，调用方据此跳过漂移判断。
        """
        return self._pts

    def _iter_frames(self):
        # 正常素材每趟 demux 都应产出帧；连续空趟通常意味着容器/句柄已失效。
        # 不能无条件 decode→seek，否则坏素材会在解码线程里无限忙转，绕过外层自愈。
        empty = 0
        while not self._dead:
            produced = 0
            try:
                for frame in self.c.decode(video=0):
                    if self._dead:
                        return
                    produced += 1
                    yield frame
            except Exception:
                pass
            if self._dead:
                return
            empty = 0 if produced else empty + 1
            if empty >= _SOFT_EMPTY_BACKOFF_AFTER:
                time.sleep(min(0.2, 0.02 * empty))
            if empty >= _SOFT_EMPTY_GIVEUP:
                _log_decoder_giveup(self.path, "Alpha 连续 %d 趟无帧" % empty)
                return
            # 循环：回到开头（seek 失败则重开容器）
            self._sample_reset = True
            try:
                self.c.seek(0)
            except Exception:
                try:
                    self.c.close()
                except Exception:
                    pass
                # ⚠⚠ 这里原来**没有 try**：重开容器一旦抛异常（文件被删/盘拔了/句柄失效），
                #   异常会一路穿过生成器、穿过 `_loop` 的 `except StopIteration`，
                #   **直接打死解码线程** ⇒ 画面永久冻在最后一帧（正是用户报的现象）。
                #   现在失败就结束这个生成器，让 `_loop` 去退避重开。
                try:
                    self.c = self._av.open(self.path, metadata_errors="replace")
                    self.st = self.c.streams.video[0]
                    _cap_decode_threads(self.st)
                except Exception:                              # noqa: BLE001
                    return

    def _loop(self):
        """alpha 素材解码主循环（**自愈**，2026-10-01 重写；与 VideoPlayer 同构）。

        ⚠⚠ 老实现的三条永久死亡路径：
          ① `self.c, self.st = self._open()` 失败就 `return` ⇒ 线程永久退出；
          ② `_iter_frames` 里重开容器抛异常会**穿透**到 `_loop`（只捕获 StopIteration）；
          ③ 帧转换 `except Exception: pass` ⇒ 一直转换失败也永远不重开、不报错。
          三条的结果都是同一个：**对象活着、画面冻在最后一帧**。
        """
        tries = 0
        ever = False                       # ★ 是否产出过帧
        while not self._dead:
            try:
                self.c, self.st = self._open()
            except Exception:                                  # noqa: BLE001
                self.c = None
            if self.c is None:
                tries += 1
                if (not ever) and tries >= _REOPEN_MAX:
                    self._ended = True
                    self.gave_up_reason = "连续 %d 次打开失败" % tries
                    _log_decoder_giveup(self.path, self.gave_up_reason)
                    return
                time.sleep(min(_REOPEN_BACKOFF_MAX, _REOPEN_BACKOFF_BASE * tries))
                continue
            if self._dead:                 # 打开期间就被关掉了
                try:
                    self.c.close()
                except Exception:                              # noqa: BLE001
                    pass
                self.c = None
                return
            interval = 1.0 / self.fps
            self._sample_reset = True
            # ★ 绝对时间表节拍器（见 `_Pacer`）—— 旧写法每轮白丢 ~1.7% 速率
            pacer = _Pacer()
            pacer.reset()
            frames = self._iter_frames()
            fail = 0
            while not self._dead:
                if not self._active:
                    if self._warm <= 0:
                        time.sleep(0.05)
                        if self._cue_timing:
                            pacer.reset()
                        continue
                    self._warm -= 1      # 预热：不活跃也只解这一帧
                # ★ cue 定位：PyAV seek 只落到关键帧 ⇒ 置 `_skip_until`，由下面"前向补齐"
                req = self._seek_req
                if req is not None:
                    self._seek_req = None
                    self._sample_reset = True
                    try:
                        tb = float(self.st.time_base)
                        # ★★ 2026-11-17（用户：码表在 1:50 没画面）——**必须带 `stream`**：
                        #   `Container.seek(offset)` 在不给 `stream=` 时把 offset 当作
                        #   **AV_TIME_BASE 微秒**；这里却按 `st.time_base`（本文件 1/15360）
                        #   换算 ⇒ 实际落点只有目标的 1/15360（110.5s 落到 1.67s），
                        #   随后 `_skip_until` 要前向解几千帧才到目标。策略层等不到落地
                        #   就再次 seek（1.2s 冷却）⇒ **永远追不上**，`dmax` 卡在 90~120s。
                        #   直接给 `stream=self.st` ⇒ offset 单位就是该流的 time_base。
                        self.c.seek(int(round(float(req) / tb)), stream=self.st,
                                    backward=True)
                        self._skip_until = float(req)
                        frames = self._iter_frames()     # seek 之后重新取生成器
                    except Exception:                    # noqa: BLE001
                        self._skip_until = None
                t0 = time.perf_counter()
                try:
                    frame = next(frames)
                except StopIteration:
                    break                      # ★ 生成器收工 ⇒ 跳出重开容器
                except Exception:                                 # noqa: BLE001
                    fail += 1
                    if fail >= 20:
                        break
                    time.sleep(0.03)
                    continue
                # ★ 前向补齐：seek 落在关键帧上，目标帧之前的帧必须**丢弃继续解**
                fsec = None
                try:
                    _pts = getattr(frame, "pts", None)
                    if _pts is not None:
                        fsec = float(_pts) * float(self.st.time_base)
                except Exception:                          # noqa: BLE001
                    fsec = None
                if self._skip_until is not None and fsec is not None:
                    if fsec < self._skip_until - 1e-6:
                        continue                            # 还没到目标帧：丢弃、继续解
                    self._skip_until = None
                if not self._should_present():
                    pacer.wait(interval, self.speed)
                    continue
                ok = False
                try:
                    arr = frame.to_ndarray(format="bgra")   # BGRA，与 engine._np_view 一致
                    h, w = arr.shape[:2]
                    if self._max_w and self._max_h:
                        sc = min(self._max_w / w, self._max_h / h)
                        if sc < 1.0:
                            arr = cv2.resize(
                                arr, (max(1, int(w * sc)), max(1, int(h * sc))),
                                interpolation=_RESIZE_INTERP)
                            h, w = arr.shape[:2]
                    self._img = _qimage_owned(arr, w, h, self._qfmt)
                    if self.out_alpha:
                        # ★ 解码线程里预乘一次（渲染线程每帧就不用再转，见
                        #   `premultiply_for_compose` 的性能说明）
                        self._img = premultiply_for_compose(self._img)
                    self._pts = fsec                      # ★ 与 _img 同源（可 None）
                    ok = True
                except Exception:                              # noqa: BLE001
                    ok = False
                if ok:
                    fail = 0
                    self._mark_frame()             # ★ 看门狗心跳
                    ever = True
                else:
                    # ★ 转换一直失败也算"卡帧"：累计到阈值要能重开，
                    #   不能像老实现那样 `pass` 掉永远空转
                    fail += 1
                    if fail >= 20:
                        break
                pacer.wait(interval, self.speed)
            # 本轮结束：释放容器（解码器只在解码线程内释放，避免跨线程崩溃）
            try:
                self.c.close()
            except Exception:                                  # noqa: BLE001
                pass
            self.c = None
            if self._dead:
                break
            tries = 0 if ever else tries + 1   # ★ 出过帧 ⇒ 计数清零，不放弃
            if (not ever) and tries >= _REOPEN_MAX:
                self._ended = True
                self.gave_up_reason = "连续 %d 轮取不到帧" % tries
                _log_decoder_giveup(self.path, self.gave_up_reason)
                break
            time.sleep(min(_REOPEN_BACKOFF_MAX, _REOPEN_BACKOFF_BASE * tries))
    def current(self) -> QImage:
        return self._img

    def close(self):
        """只置退出标志，解码线程（daemon）自行释放；**不 join**（渲染线程里调用会卡 10~100ms）。"""
        self._dead = True


def _probe_alpha_async(item):
    """后台补探测 alpha（渲染线程不能等 av.open）。

    缩略图就是「alpha 的持久化探测结果」；只有缩略图还没生成（刚导入/补图还没跑完）才需要
    真探测。以前在这里同步 `av.open` —— 实测一个大素材要 70ms ≈ 4 帧，卡在切换那一下。
    现在先按「无 alpha」用起来（绝不卡切换），探测放后台；确为 alpha 时把标记改成 True
    并置 `_alpha_recheck`，引擎下次取该素材的解码器时会丢掉旧的 OpenCV 解码器重开（走 PyAV）。"""
    if getattr(item, "_alpha_probing", False):
        return
    item._alpha_probing = True

    def job():
        try:
            _, has = _av_probe_alpha(item.path)
            if has:
                item._has_alpha = True
                item._alpha_recheck = True
        except Exception:
            pass
        finally:
            item._alpha_probing = False

    _start_decoder_thread(job)


def _probe_codec_async(item):
    """后台探测视频编码名（决定能不能走 GPU 解码）。

    为什么需要：判断「是不是 DXV」只能 `av.open`，而它对 4K 素材要几十毫秒 ——
    绝不能在渲染线程（切素材那一下）做。这里后台填 `item._codec` / `item._is_dxv`，
    填好后下次切到这个素材就能走 GPU；没填好时先用原路径，不影响播放。

    ⚠ `av.open` 必须带 `metadata_errors="replace"`：素材库里 **105/164** 个 .mov 的元数据
    是 GBK，不带它会抛 UnicodeDecodeError（`AvAlphaPlayer._open` 正是如此，
    这些素材于是被一路当成「无 alpha」走了 cv2）。
    """
    if getattr(item, "_codec_probing", False):
        return
    item._codec_probing = True

    def job():
        try:
            import av
            c = av.open(item.path, metadata_errors="replace")
            try:
                item._codec = c.streams.video[0].codec_context.name
            finally:
                c.close()
            item._is_dxv = (item._codec == "dxv")
            if item._is_dxv:
                item._codec_recheck = True
        except Exception:
            item._codec = ""          # 失败也落个值，别让它无限重试
            item._is_dxv = False
        finally:
            item._codec_probing = False

    _start_decoder_thread(job)


class CodecProbeWorker(QThread):
    """启动后把素材库的编码名普查一遍（后台、不卡界面）。

    GPU 解码只接管 DXV，而「是不是 DXV」必须先 `av.open` —— 普查一次填进 MediaItem，
    之后每次切素材都是零成本判断（164 个素材约 2~4 秒）。
    """
    done = Signal(int)
    progress = Signal(int, int)

    def __init__(self, items, should_pause=None):
        super().__init__()
        self.items = list(items)
        self.should_pause = should_pause

    def run(self):
        n = 0
        total = len(self.items)
        step = max(1, total // 100)
        self.progress.emit(0, total)
        for idx, it in enumerate(self.items, 1):
            while self.should_pause is not None and self.should_pause():
                if self.isInterruptionRequested():
                    return
                time.sleep(0.2)
            if self.isInterruptionRequested():
                return
            if getattr(it, "_codec", None) is not None:
                if idx % step == 0 or idx == total:
                    self.progress.emit(idx, total)
                continue
            try:
                import av
                c = av.open(it.path, metadata_errors="replace")
                try:
                    it._codec = c.streams.video[0].codec_context.name
                finally:
                    c.close()
                it._is_dxv = (it._codec == "dxv")
                n += 1
            except Exception:
                it._codec = ""
                it._is_dxv = False
            if idx % step == 0 or idx == total:
                self.progress.emit(idx, total)
        self.done.emit(n)


def codec_cache_path():
    from app_paths import data_root
    return storage_join(str(data_root()), "codec_cache.json")


def load_codec_cache(library, path=None):
    """Restore cached codec/is_dxv for files whose mtime+size still match."""
    import json
    p = path or codec_cache_path()
    try:
        with open(p, "r", encoding="utf-8") as fh:
            entries = json.load(fh)
        results = entries.get("items") if isinstance(entries, dict) else None
        if not isinstance(results, dict):
            return 0
    except Exception:
        return 0
    restored = 0
    for item_path, item in (library or {}).items():
        if getattr(item, "_codec", None) is not None:
            continue
        rec = results.get(item_path)
        if not isinstance(rec, dict):
            continue
        try:
            st = os.stat(item_path)
            if int(rec.get("mtime_ns", -1)) != int(st.st_mtime_ns):
                continue
            if int(rec.get("size", -1)) != int(st.st_size):
                continue
            item._codec = str(rec.get("codec", ""))
            item._is_dxv = bool(rec.get("is_dxv", False))
            item._codec_recheck = False
            restored += 1
        except Exception:
            continue
    return restored


def save_codec_cache(library, path=None):
    """Persist probed codec metadata so the next launch skips rescanning."""
    import json
    p = path or codec_cache_path()
    items = {}
    for item_path, item in (library or {}).items():
        codec = getattr(item, "_codec", None)
        if codec is None:
            continue
        try:
            st = os.stat(item_path)
        except Exception:
            continue
        items[str(item_path)] = {
            "mtime_ns": int(st.st_mtime_ns),
            "size": int(st.st_size),
            "codec": str(codec),
            "is_dxv": bool(getattr(item, "_is_dxv", False)),
        }
    if not items:
        return False
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"version": 1, "items": items}, fh, ensure_ascii=False)
        os.replace(tmp, p)
        return True
    except Exception:
        return False


def _png_to_jpg(png_path, jpg_path):
    """缩略图 PNG → JPG（给「其实整段不透明」的旧缩略图用）。

    直接读现有 PNG 转存，**不重新解码视频** —— 快，也不会引入新的取帧差异。
    """
    try:
        from PySide6.QtGui import QPainter
        img = QImage(png_path)
        if img.isNull():
            return False
        if img.hasAlphaChannel():
            flat = QImage(img.size(), QImage.Format_RGB32)
            flat.fill(Qt.black)
            p = QPainter(flat)
            p.drawImage(0, 0, img)
            p.end()
            img = flat
        return bool(img.save(jpg_path, "JPEG", 85))
    except Exception:
        return False


class AlphaMigrationWorker(QThread):
    """一次性校正全库的 alpha 判定与缩略图（修好 `av.open` GBK bug 的收尾）。

    背景（2026-09-25 定位，`tools/_alpha_audit.py` 审计）：
      · `av.open` 没带 `metadata_errors` → 105/164 个 .mov 的探测直接抛异常 → 一律被判
        「无 alpha」→ **真带 alpha 的素材透明通道一直是丢的**；
      · 旧判定又只看 pix_fmt，而 DXV 一律输出 rgba → **25 个整段不透明的素材被误判成
        「有 alpha」**，白白走更贵的 PyAV + ARGB32 路径。
    探测修好之后，磁盘上的旧缩略图仍带着旧结论，所以这里重判一遍，并让**缩略图扩展名
    与结论一致**（PNG ⇔ 真带 alpha）—— 这样之后每次启动还是零成本判定（看扩展名即可）。

    跑在后台线程（每个素材最多解 24 帧，全库约 1~3 分钟），绝不卡界面。
    """
    progress = Signal(int, int)      # done, total
    done = Signal(int, int)          # 改成带 alpha 的个数、改成不带 alpha 的个数

    def __init__(self, items):
        super().__init__()
        self.items = list(items)

    def run(self):
        n_alpha = n_plain = 0
        total = len(self.items)
        self.progress.emit(0, total)
        for i, it in enumerate(self.items):
            if self.isInterruptionRequested():
                return
            try:
                if it.kind == "video":
                    avmod, has = _av_probe_alpha(it.path)
                    png, jpg = it._thumb_path(".png"), it._thumb_path(".jpg")
                    has_png, has_jpg = os.path.exists(png), os.path.exists(jpg)
                    changed = False
                    if has and not has_png:
                        # 真带 alpha 却只有 JPG / 没有缩略图 → 重建 PNG 缩略图
                        if avmod is not None and it._make_av_thumb(avmod, png):
                            it.thumb = png
                            if has_jpg:
                                try:
                                    os.remove(jpg)
                                except OSError:
                                    pass
                            n_alpha += 1
                            changed = True
                    elif (not has) and has_png:
                        # 误判成 alpha：PNG 缩略图降成 JPG（不重新解码）
                        if _png_to_jpg(png, jpg):
                            try:
                                os.remove(png)
                            except OSError:
                                pass
                            it.thumb = jpg
                            n_plain += 1
                            changed = True
                        else:
                            it.thumb = png
                    it._has_alpha = bool(has)
                    it._av_no_alpha = (not has)
                    if changed:
                        # 图标缓存由主线程在迁移完成后统一丢弃（跨线程碰 QPixmap/QIcon 会崩）
                        pass
                    if has:
                        it._alpha_recheck = True      # 让引擎丢掉按旧判定建的解码器
            except Exception:
                pass
            self.progress.emit(i + 1, total)
        self.done.emit(n_alpha, n_plain)


# ---------------------------------------------------------------- 解码线程上限
# FFmpeg 的 DXV 解码走「切片多线程」，而切片线程的开销在大画面上**大于收益**：
# 实测（2026-09-25，60 帧 × 2 轮，process_time 累加）
#   1080p DXT5：16 线程 12.05ms CPU/帧 → 4 线程 9.80ms
#   4K   DXT5：16 线程 38.67ms CPU/帧 → 4 线程 12.89ms（省 67%）
#   5280 超宽 ： 8 线程 29.17ms → 4 线程 30.21ms（差别不大，但 1 线程更差）
# 而每个解码线程有 33ms 的预算（30fps），根本不需要「2.7ms 的低延迟」。
# 环境变量 AUTO_VJ_DEC_THREADS 可覆盖（0 = 不限制，恢复旧行为）。
def _decode_thread_limit():
    try:
        v = int(os.environ.get("AUTO_VJ_DEC_THREADS", "0") or 0)
    except Exception:
        v = 0
    if v > 0:
        return v
    return min(4, os.cpu_count() or 4)


def _cap_decode_threads(stream):
    """给 PyAV 的流设解码线程上限。失败静默 —— 绝不能因此影响播放。"""
    n = _decode_thread_limit()
    if n <= 0:
        return
    try:
        stream.codec_context.thread_count = n
    except Exception:
        pass


# ---------------------------------------------------------------- GPU 解码（实验）
# DXV3 的帧内就是 DXT1/DXT5（= BC1/BC3）压缩块，而 GPU 原生支持 BC 纹理 —— 把压缩块
# 原样上传成压缩纹理，采样时由显卡硬件解压，CPU 不再参与解压（Resolume Arena 同款思路）。
# 实测 CPU ms/帧（含回读，2026-09-25 三轮回测，详见 GPU解码实现与实测.txt）：
#   DXT5-1080p    3.91  vs 软解 9.27（省 58%）
#   DXT5-超宽5280 8.07  vs 软解 30.21（省 73%）
#   DXT1-4K       9.64  vs 软解 13.54（省 29%）
#   DXT1-1080p    2.86  vs 软解 2.34（**反而略亏** —— BC1 对 FFmpeg 本来就便宜，
#                 而回读 glReadPixels 要花钱）⇒ 所以 DXT1 只在 ≥3.0 Mpx 才启用。
# ⚠ 这仍是「半程 GPU」：解压+缩放在 GPU 上完成，但整幅 RGBA 还要回读给 QPainter 合成。
_GPU_PREF = False
_GPU_DISABLED = ""        # 全局不可用原因（DLL 缺失 / GL 建不起来）；非空则不再尝试
_GPU_STATUS = None        # (可用, 说明) 缓存，供设置界面显示


def set_gpu_decode(on):
    """设置里「GPU 解码（实验）」的总闸；默认关。"""
    global _GPU_PREF
    _GPU_PREF = bool(on)


def gpu_decode_enabled():
    """环境变量 AUTO_VJ_GPU=1/0 优先（调试用），否则看设置开关。"""
    v = os.environ.get("AUTO_VJ_GPU")
    if v not in (None, ""):
        return v not in ("0", "false", "False", "no")
    return _GPU_PREF


def _gpu_dxt1_min_px():
    """DXT1 走 GPU 的最小像素数（低于此值回退软解）。

    ⚠ 这个门槛**曾经是 3.0 Mpx，是错的**（2026-09-26 重测后下调到 1.0 Mpx）。
    当初定 3.0 Mpx 的依据是「DXT1-1080p 实测多花 46%」——但那次测量有两个问题：
      ① 对照错了：拿 **cv2 软解（0.50 核）** 当基准，可 DXV 素材一旦不走 GPU，
         走的是 `GpuDxvPlayer._soft_frames`（**PyAV**），实测 **0.57~0.76 核**；
      ② 把冷启动（开容器 + 建 GL 上下文 + 编译着色器）算进了稳态。
    按**现场同一条路径**重测（预热 1.5 秒、交替 3 轮取中位数，`tools/_dxt1_recheck.py`）：
      DXT1-1080p（2.07 Mpx）：GPU **0.185~0.229** 核 vs 软解 **0.567~0.755** 核
      ⇒ **GPU 反而省 63~70%**。
    后果很实际：用户现场的层 2 / 层 3 正好都在播 DXT1-1080p，被这道门槛赶去软解，
    每个线程烧 0.95 核 → 整机 55% CPU、界面"无响应"。
    现在只保留一个很低的兜底（1.0 Mpx，即约 720p 以下才挡），因为回读成本与源分辨率无关，
    源太小的时候 GPU 的相对开销才会明显。
    """
    try:
        return max(0, int(os.environ.get("AUTO_VJ_GPU_DXT1_MIN_PX", "1000000")))
    except Exception:
        return 1000000


def gpu_status():
    """(是否可用, 说明)。给设置界面显示用。

    缓存只用于**避免反复建 GL 上下文**，但绝不能让界面撒谎（R4）：每次调用都实时核对
    `GLWorker.available()` —— 工作线程事后降级/挂死时立即改报不可用，并写明原因。
    """
    global _GPU_DISABLED, _GPU_STATUS
    if _GPU_STATUS is not None:
        if _GPU_STATUS[0]:
            try:
                import glctx
                wk = glctx.GLWorker.get()
                if not wk.available():
                    return (False, wk.last_message() or "GL 工作线程已停用，已转软解")
            except Exception:
                pass
        return _GPU_STATUS
    def _fail(msg):
        global _GPU_STATUS
        _GPU_STATUS = (False, msg)
        return _GPU_STATUS
    try:
        import dxvnative
        if not dxvnative.available():
            return _fail("dxvnative 不可用：%s" % (dxvnative.LAST_ERROR or "未知"))
    except Exception as e:                                            # noqa: BLE001
        return _fail("依赖导入失败：%s" % str(e)[:80])
    try:
        import glctx
        glctx.preinit()
        worker = glctx.GLWorker.get()
        if not worker.ensure():
            # ⚠ **不要**把瞬时状态写进全局 `_GPU_DISABLED`：那会自动堵住后面所有
            #   播放器的 GPU 路径（用户就是在设置里开关一次 GPU 之后再也回不到 GPU）。
            return _fail("GL 工作线程暂不可用：%s" % (worker.last_error or "未知"))
    except Exception as e:                                            # noqa: BLE001
        # 同上：初始化异常也只作显示，不做全局封杀（下次探测可能就好了）
        return _fail("GL 初始化异常：%s" % str(e)[:80])
    _GPU_STATUS = (True, "GPU 解码可用")
    return _GPU_STATUS


# ---- 解码生成器的"空转退避"（2026-10-01 现场：CPU 从 2 核悄悄涨到满核）----
#   ⚠ 三个取帧生成器都是 `while True: 解码一趟 → _rewind() → 再解码`。只要某趟
#     **一个帧都没产出**（decode 抛异常 / demux 全是坏包 / frame_blocks 全返回 None），
#     而 `_rewind()` 又成功（能 seek 回片头），这个 while 就**没有任何 sleep**
#     ⇒ 白占一个核 + 反复重开容器（磁盘狂读），且**永不自愈**。
#     现场实测：正在软解的线程 12 秒内从 2 个涨到 18 个、CPU 一路到 100%。
#   ⇒ 连续空转就退避，连续空转太多就判定"这个素材解不出来"、收工（释放容器）。
_SOFT_EMPTY_BACKOFF_AFTER = 3      # 连续空转几趟后开始 sleep
_SOFT_EMPTY_GIVEUP = 30            # 连续空转这么多趟 ⇒ 放弃这个素材
# 解码线程连续"打不开容器 / 拿不到帧"这么多次 ⇒ 才真的收工（期间退避重试，见 `_loop`）。
# 用户 2026-10-01 报「素材会突然卡住不动，直到下一个切进来才恢复」就是因为它原来**一次
# 失败就永久死亡**；现在会自愈重开，只有连续失败这么多次才放弃。
_REOPEN_MAX = 6


_CUE_GPU_SKIP_LOGGED = [False]          # 只打一次（别每次切素材刷屏）


def _log_cue_gpu_skip(path):
    """记一行：**cue 场景的 DXV 不走 GPU**（因为 GPU 路径的帧生成器没暴露 pts）。

    为什么只有一次：这是"设计如此"的提示，不是错误；每次切素材都刷会盖住真问题。
    走 `stallwatch.log_line`（与 `_log_decoder_giveup` 同一条通路），best-effort 不抛。
    """
    if _CUE_GPU_SKIP_LOGGED[0]:
        return
    _CUE_GPU_SKIP_LOGGED[0] = True
    try:
        import stallwatch
        stallwatch.log_line("cue 场景的 DXV 使用软解播放器（GPU 路径未暴露 pts）：%s"
                            % os.path.basename(str(path or "")))
    except Exception:                                              # noqa: BLE001
        pass


def _log_decoder_giveup(path, why):
    """解码器放弃时记一行（best-effort，绝不抛）。"""
    try:
        import stallwatch
        stallwatch.log_line("!! 解码器放弃：%s（%s）—— 已停止该路解码，避免空转烧 CPU"
                            % (os.path.basename(str(path or "")), why))
    except Exception:                                              # noqa: BLE001
        pass


class GpuDxvPlayer(_DecoderHealth):
    """DXV3 素材的 GPU 解码播放器（实验）。接口与 AvAlphaPlayer 完全一致，可直接替换。

    **内部全自动降级**：容器打开后若发现不是 DXV3 / 帧头不受支持（DXV2-LZF、YCG6）/
    分辨率不是 4 的倍数 / GL 上下文建不起来 → 就在**同一个解码线程**里切回 PyAV 软解
    （与 AvAlphaPlayer 同构）。任何失败都不影响播放 —— 演出软件绝不允许黑屏。
    诊断：`.gpu`（是否走了 GPU）、`.reason`（原因）。

    `out_alpha` 必须与「按现状这个素材会不会输出 alpha 通道」一致（即 MediaItem._has_alpha）：
    带 alpha 的给 `Format_ARGB32`，否则给 `Format_RGB32`（同样 BGRA 字节序、但
    `hasAlphaChannel()` 为 False）。这样引擎里那条「关闭保留素材 alpha 时把透明区填黑」
    的分支（`engine._draw_layer`）行为与改动前完全一致 —— 不会凭空多出每帧转换，
    也不会让本来就丢着 alpha 的素材突然变透明。
    """

    def __init__(self, path, avmod, out_alpha=True, *, cue=False):
        self._cue_timing = cue
        self.path = path
        self._av = avmod
        self.out_alpha = bool(out_alpha)
        self._qfmt = QImage.Format_ARGB32 if self.out_alpha else QImage.Format_RGB32
        self.c = None              # 由解码线程打开
        self.st = None
        self.fps = 30.0
        self.speed = 1.0
        self._img = None
        self._active = False       # 默认不活跃（预加载/缓存中的解码器不抢 CPU）
        self._warm = 0             # >0 = 预热请求（不活跃时也解首帧）
        self._dead = False
        self._max_w = 0
        self._max_h = 0
        self._src_w = 0
        self._src_h = 0
        self._fmt = 0
        self._bc_frame = None
        self._bc_source = uuid.uuid4().hex
        self._bc_epoch = 0
        self._bc_seq = 0
        self._gpu_consumer_until = 0.0
        # cue（码表）需要与其它播放器一致的定位/读数接口。GPU 路径直接从
        # demux 包的 pts 取时间；软解路径从解码帧的 pts 取。
        self._pts = None
        self._seek_req = None
        self._skip_until = None
        self.gpu = False           # 诊断：**当前**是否真的走 GPU
        self.gpu_want = False      # ★ 素材允许走 GPU（即使此刻工作线程没就绪）
                                   #   ⇒ 用 `_gpu_frames()` 进自愈路径，别用 `_soft_frames`
        self.reason = "未探测"      # 诊断：走 / 不走 GPU 的原因
        # ★ DXV 的 **YUV 变体**（`yuv420p`/`yuva420p`）PyAV 18.1.0 **无法转 numpy**
        #   （`to_ndarray`/`reformat` 全部 OSError -129，native 也不支持 yuva420p），
        #   软解必须改走 OpenCV（自带 FFmpeg，能正确解出并转 BGR）。
        #   见 `tools/_probe_yuv_convert.py` / `tools/_probe_fix_options.py`。
        self._soft_cv = False       # True = 软解用 `_cv_frames()`（OpenCV）
        self._cap = None            # OpenCV 的 VideoCapture（只在解码线程内建/放）
        self._t = None                  # 不再持有 Thread 对象（见 _start_decoder_thread 的说明）
        self._init_health()             # 产帧计数 / 卡帧判据（见 _DecoderHealth）
        _start_decoder_thread(self._loop, name="autovj-dec")

    # ---------------- 与 VideoPlayer / AvAlphaPlayer 一致的接口 ----------------
    def set_max_size(self, w, h):
        self._max_w = max(0, int(w))
        self._max_h = max(0, int(h))
        try:
            if (getattr(self, "_soft_cv", False) and self._max_w and self._max_h
                    and not self._dead):
                _soft_cache_start(self.path, self._max_w, self._max_h,
                                  self._qfmt, bool(self.out_alpha))
        except Exception:                                      # noqa: BLE001
            pass

    def set_speed(self, s: float):
        self.speed = float(max(0.1, min(3.0, s)))

    def set_active(self, a: bool):
        self._set_active(a)

    def warm_up(self):
        """预热：提前在解码线程里开容器 + 判路径 + 解出首帧（切到时立即有画面）。"""
        self._warm = 1

    def seek(self, sec) -> bool:
        """Request a seek for the next demux step (cue / external control).

        DXV is intra-frame only, so a container seek lands on the requested
        frame; the demux loop still guards with ``_skip_until`` for safety.
        """
        try:
            t = float(sec)
        except (TypeError, ValueError):
            return False
        if t < 0.0 or t != t:
            return False
        self._seek_req = t
        return True

    def position(self):
        """素材内秒数 of the last published frame (None until first frame)."""
        return self._pts

    def _consume_seek(self):
        """Apply a pending seek to the PyAV container. False = no request."""
        req = self._seek_req
        if req is None:
            return False
        self._seek_req = None
        self._bc_epoch += 1
        self._sample_reset = True
        try:
            tb = float(self.st.time_base)
            # ★ 2026-11-17：同 `AvAlphaPlayer` —— `Container.seek` 不给 `stream=`
            #   时 offset 是**微秒**，按 `time_base` 换算会小 1/15360 ⇒ 码表永远到不了位。
            self.c.seek(int(round(float(req) / tb)), stream=self.st, backward=True)
            self._skip_until = float(req)
        except Exception:
            # Container seek may fail / land at 0 for some DXV files; the
            # demux loop still discards until the requested pts.
            self._skip_until = float(req)
        return True

    def current(self) -> QImage:
        self._gpu_consumer_until = 0.0
        return self._img

    def current_gpu(self):
        # A short lease expires on renderer fallback/stop without GUI callbacks.
        self._gpu_consumer_until = time.perf_counter() + 0.6
        return self._bc_frame or self._img

    def close(self):
        """只置退出标志，解码线程（daemon）自行释放；**不 join**（渲染线程里调用会卡 10~100ms）。"""
        self._dead = True

    # ---------------- 打开容器 + 判定路径 ----------------
    def _open(self):
        c = self._av.open(self.path, metadata_errors="replace")
        st = c.streams.video[0]
        self.fps = _source_fps(st.average_rate or 30.0, self._cue_timing)
        self._src_w, self._src_h = int(st.width), int(st.height)
        if not self._try_gpu(c, st):
            _cap_decode_threads(st)        # 软解路径才需要限制解码线程数
            # ★ 软解后端选择：DXV3 YCG6/YG10（yuv420p/yuva420p + AVCOL_SPC_YCGCO）由 PyAV 直出
            #   YCoCg 平面送入 GPU 着色器（或纯 numpy YCoCg→BGRA 兜底），彻底跳过 swscale Error -129
            #   与 OpenCV 软解回退。
            try:
                pf = str(st.codec_context.pix_fmt or "")
            except Exception:                                      # noqa: BLE001
                pf = ""
            self._soft_cv = bool(pf.startswith("yuv") and pf not in ("yuv420p", "yuva420p"))
        return c, st

    def _try_gpu(self, c, st):
        """能不能走 GPU；能则设好 self._fmt 并返回 True（GL 上下文由全局工作线程持有）。"""
        global _GPU_DISABLED
        try:
            # ⚠ 不再因为全局 `_GPU_DISABLED` 就一票否决：它可能只是**上一次**的
            #   瞬时失败（GL 工作线程起得慢 / 正在冷却）。真正的硬失败（dxvnative
            #   缺失、依赖导入失败）下面各有独立判据，照样会退回软解。
            if st.codec_context.name != "dxv":
                self.reason = "非 DXV（%s）" % st.codec_context.name
                return False
            if self._src_w % 4 or self._src_h % 4:
                self.reason = "分辨率不是 4 的倍数（%dx%d）" % (self._src_w, self._src_h)
                return False
            try:
                import dxvnative
                import glctx
            except Exception as e:                                     # noqa: BLE001
                _GPU_DISABLED = "依赖导入失败：%s" % str(e)[:80]
                self.reason = _GPU_DISABLED
                return False
            if not dxvnative.available():
                _GPU_DISABLED = "dxvnative 不可用：%s" % (dxvnative.LAST_ERROR or "未知")
                self.reason = _GPU_DISABLED
                return False
            # 取第一包解析 DXV 帧头。⚠⚠ **必须用临时容器探测，绝不能动 `self.c` 的读状态**：
            #   `demux()` 会**消费掉首包** —— 若在 `self.c` 上做，随后走软解路径的
            #   `_soft_frames()` 调 `self.c.decode(video=0)` 就会从**第二帧**开始（丢一帧），
            #   且违背"探测不该有副作用"的契约（用户"切几次突然一个素材就卡住"排查时，
            #   这条"探测污染读状态"曾被怀疑为真因；虽被 `tools/_bench_demux_decode.py`
            #   证明**不会**直接卡死，但仍应消除副作用）。临时容器读完即关，代价仅一次帧头读。
            pk = None
            try:
                tc = self._av.open(self.path, metadata_errors="replace")
                try:
                    tst = tc.streams.video[0]
                    for p in tc.demux(tst):
                        if p.size:
                            pk = bytes(p)
                            break
                finally:
                    try:
                        tc.close()
                    except Exception:                          # noqa: BLE001
                        pass
            except Exception:                                      # noqa: BLE001
                # 临时容器开不了（极少见）：退回主容器探测（有副作用但不致命）
                pk = None
                try:
                    for p in c.demux(st):
                        if p.size:
                            pk = bytes(p)
                            break
                except Exception:                                  # noqa: BLE001
                    pk = None
            hd = dxvnative.parse_header(pk) if pk else None
            if hd is None:
                self.reason = "帧头非 DXT1/DXT5（YCG6/YG10 走 YCoCg GPU 着色器管线）"
                return False
            fmt = int(hd[0])
            if fmt not in (1, 5):
                self.reason = "BC 格式 %d 不受支持" % fmt
                return False
            self._fmt = fmt
            if time.perf_counter() < self._gpu_consumer_until:
                self.gpu_want = True
                self.gpu = True
                self.reason = "DXV BC blocks → render process"
                return True
            px = self._src_w * self._src_h
            if fmt == 1 and px < _gpu_dxt1_min_px():
                self.reason = "DXT1 且尺寸偏小（%.1f Mpx，回读成本大于解压收益）" % (px / 1e6)
                return False
            # Keep the recovery generator selected while .gpu temporarily
            # becomes False; otherwise _loop replaces it with permanent soft decode.
            self.gpu_want = True
            glctx.preinit()
            # ★ 不再为每个播放器建 GL 上下文（那会带来运行期的 glfwCreateWindow/DestroyWindow
            #   → 撞上 NVIDIA 驱动偶发挂死）。改为向**进程唯一**的 GL 工作线程申请：
            #   它只建 1 个上下文且**永不销毁**，所有解码排队串行执行。
            worker = glctx.GLWorker.get()
            # 解码线程里最多等 3 秒；超时就先软解，`_gpu_frames()` 的周期重探
            # 会在工作线程就绪后自动切回 GPU（绝不把首帧拖 12 秒）。
            if not worker.ensure(3.0):
                err = worker.last_error or "未知"
                # ⚠ 「配额达上限」只是**这一个素材**的事（走软解就行），
                #   不能把整条 GPU 路径全局关掉 —— 否则一次瞬时超限会永久禁用 GPU 解码。
                # ⚠⚠ 这里**绝不能就这么 return False 完事**（2026-09-29 现场
                #   CPU 50%+ / 磁盘 300MB/s 的根因）：软解路径 `_soft_frames` 是
                #   **建播放器那一刻定一次、永不重探**的 —— 只要此刻 GL 工作线程
                #   还没就绪（或正在冷却期），这个播放器就**一辈子软解**，
                #   每个 DXV-1080p 烧 0.6~0.95 核 + 一路磁盘读。
                #   正确做法：标记 `gpu_want` 后照常进 `_gpu_frames()` —— 它开头就
                #   `yield from _soft_until_recover()`，**每 3 秒重探**，工作线程一
                #   恢复就自动切回 GPU（这条自愈路径本来就有，只是没人走进去）。
                #   「配额达上限」同理：那是这一个素材的事，不是全局判死刑。
                self.gpu_want = True
                self.reason = ("GL 工作线程暂不可用（%s）—— 先软解，"
                               "恢复后自动切回 GPU" % err)
                return False
            self._fmt = fmt
            self.gpu = True
            self.reason = "DXT%d %dx%d → GPU(单上下文工作线程)" % (
                5 if fmt == 5 else 1, self._src_w, self._src_h)
            return True
        except Exception as e:                                         # noqa: BLE001
            self.reason = "探测异常：%s" % str(e)[:80]
            return False

    def _dst_size(self):
        w, h = self._src_w, self._src_h
        if self._max_w and self._max_h:
            s = min(self._max_w / w, self._max_h / h)
            if s < 1.0:
                return max(1, int(w * s)), max(1, int(h * s))
        return w, h

    def _finish(self, img):
        """解码线程收尾：带 alpha 的帧在这里预乘一次（渲染线程每帧就不用转）。

        见 `premultiply_for_compose`：Qt 画「直通 ARGB32」源图到预乘画布时会在
        drawImage 内部逐帧转换，1080p 每层多 ~1.2ms；解码线程先转掉最省。
        """
        return premultiply_for_compose(img) if self.out_alpha else img

    # ---------------- 两条取帧生成器（各自无限循环） ----------------
    def _rewind(self):
        """回到片头；seek 失败则重开容器。False = 无法继续（生成器收尾）。"""
        self._bc_epoch += 1
        self._sample_reset = True
        try:
            self.c.seek(0)
            return True
        except Exception:
            pass
        try:
            self.c.close()
        except Exception:
            pass
        try:
            self.c = self._av.open(self.path, metadata_errors="replace")
            self.st = self.c.streams.video[0]
            return True
        except Exception:
            return False

    # 降级到软解后，周期性重探 GPU 可用性的间隔（秒）：既不每帧查、也够快自动切回。
    # 2~5s 之间：太密会浪费（available() 只是状态读，但没必要每帧），太疏则长演出回切太慢。
    _GPU_REPROBE_SECS = 3.0

    def _gpu_frames(self):
        """GPU 路径：原始包 → LZ 解包 → BC 块直传 GPU 解压+缩放 → 回读 BGRA。

        解码走**进程唯一的 GL 工作线程**（`glctx.GLWorker`）：上下文不再随本播放器
        创建/销毁，所以 LRU 淘汰、图层切换都**不会再碰 `glfwDestroyWindow`**。
        工作线程失效（请求超时 / 驱动挂死 / 上下文失效）⇒ **就地切软解**保画面连续；
        软解期间**周期性重探**（每 `_GPU_REPROBE_SECS` 秒至多一次，绝非每帧）：worker 一旦
        自动恢复（R2 冷却探测成功）就**切回 GPU 路径**（`.gpu` 变回 True），全程不阻塞。
        """
        import dxvnative
        import glctx
        worker = glctx.GLWorker.get()
        empty = 0
        while True:
            if (time.perf_counter() >= getattr(self, '_gpu_consumer_until', 0.0)
                    and not worker.available()):
                self.reason = worker.last_message() or "GL 工作线程不可用，已切软解"
                self.gpu = False
                # 软解 + 周期重探：用 `yield from` 委托迭代（同时取回生成器的返回值）——
                # 恢复则 recovered=True（回到上面的 GPU 路径），播放器关闭/素材结束则 False。
                recovered = yield from self._soft_until_recover(worker)
                if not recovered:
                    return
                self.gpu = True           # ★ 自动切回 GPU（长演出不换素材的图层也能恢复）
                self.reason = "DXT%s %dx%d → GPU(单上下文工作线程)" % (
                    "5" if self._fmt == 5 else "1", self._src_w, self._src_h)
                continue
            gone = False
            produced = 0
            # cue / external seek request (demux thread only)
            self._consume_seek()
            seeked = False
            try:
                for pkt in self.c.demux(self.st):
                    if self._seek_req is not None:
                        self._consume_seek()
                        seeked = True
                        break
                    if not pkt.size:
                        continue
                    pts = None
                    try:
                        if pkt.pts is not None:
                            pts = float(pkt.pts) * float(self.st.time_base)
                    except Exception:
                        pts = None
                    if (self._skip_until is not None and pts is not None
                            and pts < self._skip_until - 1e-6):
                        continue
                    if self._skip_until is not None and pts is not None:
                        self._skip_until = None
                    if not self._should_present():
                        yield None
                        continue
                    r = dxvnative.frame_blocks(bytes(pkt), self._src_w, self._src_h)
                    if r is None:
                        continue
                    fmt, blk = r
                    dw, dh = self._dst_size()
                    if time.perf_counter() < getattr(self, '_gpu_consumer_until', 0.0):
                        from gpu_frames import BcFrame
                        self.gpu = True
                        self.reason = 'DXV BC blocks → render process'
                        self._bc_seq += 1
                        produced += 1
                        self._pts = pts
                        # Native unpack owns a reusable TLS buffer: publish an
                        # immutable snapshot before the next unpack overwrites it.
                        yield BcFrame(self._bc_source, self._bc_epoch, self._bc_seq,
                                      pts, self._src_w, self._src_h, fmt, bytes(blk),
                                      dw, dh, self.out_alpha)
                        continue
                    arr = worker.decode(blk, self._src_w, self._src_h, fmt, dw, dh,
                                        bgra=True,
                                        priority=(int(getattr(self, "_frames", 0) or 0) == 0))
                    if arr is None:
                        if not worker.available():
                            if self._pts is not None and self._seek_req is None:
                                self._seek_req = self._pts
                            gone = True
                            break
                        continue
                    produced += 1
                    self._pts = pts
                    if not self.out_alpha:
                        # RGB32 promises opaque bytes; a BC3 source can still
                        # contain alpha even when the user chose to discard it.
                        arr[:, :, 3] = 255
                    # ⚠ GPU 回读缓冲是 **worker 内部复用**的（glctx._buf，下一帧会原地覆盖），
                    #   必须整幅 copy；不能像软解那样借缓冲。
                    yield self._finish(QImage(arr.data, dw, dh, 4 * dw, self._qfmt).copy())
            except Exception:                                          # noqa: BLE001
                pass
            if seeked:
                continue                  # re-enter with new container position
            if gone:
                continue                  # 回顶部：降级 → 软解 + 周期重探（worker 恢复即回 GPU）
            # ⚠ 空转退避：整趟 demux 一个帧都没解出来（全是坏包 / 不是真 DXV）时，
            #   立刻 `_rewind()` 会变成无 sleep 的死循环，而且每趟都白跑一次 native 解包。
            empty = 0 if produced else empty + 1
            if empty >= _SOFT_EMPTY_BACKOFF_AFTER:
                time.sleep(min(0.2, 0.02 * empty))
            if self._dead:             # 已被淘汰/关闭：立刻收工
                return
            if empty >= _SOFT_EMPTY_GIVEUP:
                _log_decoder_giveup(self.path, "GPU 路径连续 %d 趟无帧" % empty)
                return
            if not self._rewind():
                return

    def _soft_until_recover(self, worker):
        """软解出帧 + **周期性重探** GPU：worker 恢复可用即 `return True`（切回 GPU），
        播放器关闭或容器无法继续则 `return False`。

        重探每 `_GPU_REPROBE_SECS` 秒至多一次，只做极轻的状态读（`worker.available()`）：
        **绝不阻塞、绝不每帧查**，所以软解出帧节奏完全不受影响。
        """
        next_probe = time.perf_counter() + self._GPU_REPROBE_SECS
        empty = 0
        while True:
            # DXV-YUV（yuv420p/yuva420p）不能交给 PyAV 转 BGRA；必须复用
            # OpenCV 路径，否则 GPU 暂停/超时后会在这里持续 OSError(-129) 空转。
            if getattr(self, "_soft_cv", False):
                got = 0
                try:
                    for img in self._cv_frames():
                        got += 1
                        yield img
                        if time.perf_counter() < getattr(self, '_gpu_consumer_until', 0.0):
                            return True
                        now = time.perf_counter()
                        if now >= next_probe:
                            next_probe = now + self._GPU_REPROBE_SECS
                            if worker.available():
                                return True
                        if self._dead:
                            return False
                except Exception:
                    pass
                if self._dead:
                    return False
                empty = 0 if got else empty + 1
                if empty >= _SOFT_EMPTY_BACKOFF_AFTER:
                    time.sleep(min(0.2, 0.02 * empty))
                if empty >= _SOFT_EMPTY_GIVEUP:
                    _log_decoder_giveup(self.path, "YUV 软解连续 %d 趟无帧" % empty)
                    return False
                continue
            got = 0
            seeked = False
            try:
                for frame in self.c.decode(video=0):
                    if self._seek_req is not None:
                        self._consume_seek()
                        seeked = True
                        break
                    if not self._should_present():
                        yield None
                        continue
                    try:
                        arr = frame.to_ndarray(format="bgra")
                    except Exception:
                        # 转换失败不算出帧；否则 YUV 的 OSError(-129) 会把
                        # empty 清零，绕过退避/收工判据并持续空转。
                        continue
                    got += 1
                    h, w = arr.shape[:2]
                    if self._max_w and self._max_h:
                        s = min(self._max_w / w, self._max_h / h)
                        if s < 1.0:
                            arr = cv2.resize(arr, (max(1, int(w * s)), max(1, int(h * s))),
                                             interpolation=_RESIZE_INTERP)
                            h, w = arr.shape[:2]
                    try:
                        _pts = getattr(frame, "pts", None)
                        self._pts = (float(_pts) * float(self.st.time_base)
                                     if _pts is not None else None)
                    except Exception:
                        self._pts = None
                    yield self._finish(_qimage_owned(arr, w, h, self._qfmt))
                    # Direct BC consumers do not depend on the legacy decoder
                    # GL worker. They must recover even if it never initialized.
                    if time.perf_counter() < getattr(self, '_gpu_consumer_until', 0.0):
                        return True
                    now = time.perf_counter()
                    if now >= next_probe:
                        next_probe = now + self._GPU_REPROBE_SECS
                        if worker.available():
                            return True       # ★ 恢复：切回 GPU 路径
            except Exception:                                      # noqa: BLE001
                pass
            if seeked:
                continue
            # ⚠ 空转退避：理由同 `_soft_frames`（解不出来的素材不能占着一个核空转）
            empty = 0 if got else empty + 1
            if empty >= _SOFT_EMPTY_BACKOFF_AFTER:
                time.sleep(min(0.2, 0.02 * empty))
            if self._dead:             # 已被淘汰/关闭：立刻收工
                return False
            if empty >= _SOFT_EMPTY_GIVEUP:
                _log_decoder_giveup(self.path, "软解(重探)连续 %d 趟无帧" % empty)
                return False
            if not self._rewind():
                return False
            if worker.available():            # 片尾也顺带探一次
                return True

    @staticmethod
    def _plane_2d(plane, w, h):
        stride = int(plane.line_size)
        buf = np.frombuffer(plane, dtype=np.uint8)
        if stride == w:
            return buf[:w * h].reshape(h, w)
        return buf[:stride * h].reshape(h, stride)[:, :w]

    def _ycocg_frame_out(self, frame):
        """DXV3 YCG6 (yuv420p + YCGCO) / YG10 (yuva420p + YCGCO) 零 swscale 直出。

        - GPU 渲染活跃且 gpu_decode_enabled() 时：打包 Y + 交错 (Cg, Co) + 可选 Alpha 为 Nv12Frame(ycocg=True)，
          直接交由 GPU 片元着色器还原 YCoCg→RGB；
        - 否则：纯 numpy 完成 YCoCg→BGRA 转换与缩放，绝不触发 swscale Error -129 或退回 OpenCV。
        """
        w0 = int(frame.width) & ~1
        h0 = int(frame.height) & ~1
        if w0 <= 0 or h0 <= 0 or len(frame.planes) < 3:
            return None
        cw, ch = w0 // 2, h0 // 2
        y_arr = self._plane_2d(frame.planes[0], w0, h0)
        cg_arr = self._plane_2d(frame.planes[1], cw, ch)    # plane 1 = U/Cb = Cg
        co_arr = self._plane_2d(frame.planes[2], cw, ch)    # plane 2 = V/Cr = Co
        has_a = (frame.format.name == "yuva420p" and len(frame.planes) >= 4
                 and bool(getattr(self, "out_alpha", True)))
        a_arr = self._plane_2d(frame.planes[3], w0, h0) if has_a else None
        if gpu_decode_enabled() and time.perf_counter() < getattr(self, "_gpu_consumer_until", 0.0):
            y_bytes = np.ascontiguousarray(y_arr).tobytes()
            uv_bytes = np.stack((cg_arr, co_arr), axis=-1).tobytes()
            a_bytes = np.ascontiguousarray(a_arr).tobytes() if a_arr is not None else None
            self._bc_seq = int(getattr(self, "_bc_seq", 0) or 0) + 1
            self.gpu = True
            self.reason = "DXV YCoCg%s → GPU shader" % ("+A" if a_bytes is not None else "")
            return Nv12Frame(
                getattr(self, "_bc_source", self.path),
                self._bc_seq, w0, h0, y_bytes + uv_bytes,
                full_range=True, ycocg=True, alpha=a_bytes)
        cg = np.repeat(np.repeat(cg_arr, 2, axis=0), 2, axis=1).astype(np.int16) - 128
        co = np.repeat(np.repeat(co_arr, 2, axis=0), 2, axis=1).astype(np.int16) - 128
        y = y_arr.astype(np.int16)
        t = y - cg
        arr = np.empty((h0, w0, 4), dtype=np.uint8)
        arr[:, :, 0] = np.clip(t - co, 0, 255).astype(np.uint8)
        arr[:, :, 1] = np.clip(y + cg, 0, 255).astype(np.uint8)
        arr[:, :, 2] = np.clip(t + co, 0, 255).astype(np.uint8)
        arr[:, :, 3] = a_arr if a_arr is not None else 255
        w, h = w0, h0
        if self._max_w and self._max_h:
            s = min(self._max_w / w, self._max_h / h)
            if s < 1.0:
                arr = cv2.resize(arr, (max(1, int(w * s)), max(1, int(h * s))),
                                 interpolation=_RESIZE_INTERP)
                h, w = arr.shape[:2]
        return self._finish(_qimage_owned(arr, w, h, self._qfmt))

    def _soft_frames(self):
        """软解路径：PyAV 解码（含 YCG6/YG10 YCoCg 平面直出 GPU 着色器与 DXT 软解）。

        ⚠ 必须有"空转退避"：见 `_SOFT_EMPTY_BACKOFF_AFTER` 的说明 —— 否则一个解不出来
          的素材会**占满一个核空转**，而且现场就是这样把 CPU 一点点拖到 100% 的。
        ⚠⚠ 2026-10-02：`got += 1` **必须放在转换成功之后**。原来放在 `to_ndarray` 之前，
          于是"帧解出来、但转换失败（DXV-YUV → OSError -129）"被误当成"出过帧"⇒
          `empty` 永远为 0 ⇒ 空转退避/收工判据全部失效 ⇒ **无限忙等、画面永不前进**
          （用户"切几次突然一个素材就卡住"的真凶之一，见 `tools/_probe_block_cause3.py`）。
        """
        empty = 0
        while True:
            got = 0
            conv_fail = 0
            seeked = False
            try:
                for frame in self.c.decode(video=0):
                    if self._seek_req is not None:
                        self._consume_seek()
                        seeked = True
                        break
                    if not self._should_present():
                        yield None
                        continue
                    # DXV3 YCG6 (yuv420p) / YG10 (yuva420p) with AVCOL_SPC_YCGCO (colorspace=8):
                    # 绕过 swscale Error -129，直接产出 GPU Nv12Frame(ycocg=True) 或纯 numpy BGRA。
                    if (getattr(getattr(frame, "format", None), "name", "") in ("yuv420p", "yuva420p")
                            and int(getattr(frame, "colorspace", 0) or 0) == 8):
                        out_img = self._ycocg_frame_out(frame)
                        if out_img is not None:
                            conv_fail = 0
                            got += 1
                            try:
                                _pts = getattr(frame, "pts", None)
                                self._pts = (float(_pts) * float(self.st.time_base)
                                             if _pts is not None else None)
                            except Exception:
                                self._pts = None
                            yield out_img
                            continue
                    try:
                        arr = frame.to_ndarray(format="bgra")
                    except Exception:                              # noqa: BLE001
                        try:
                            w0, h0 = int(frame.width), int(frame.height)
                            rw, rh = w0, h0
                            if self._max_w and self._max_h:
                                s = min(self._max_w / w0, self._max_h / h0)
                                if s < 1.0:
                                    rw, rh = max(1, int(w0 * s)), max(1, int(h0 * s))
                            rf = frame.reformat(width=rw, height=rh, format="bgra")
                            arr = rf.to_ndarray()
                            if not bool(getattr(self, "out_alpha", True)):
                                arr[:, :, 3] = 255
                        except Exception:
                            # 转换失败（PyAV 转不了的像素格式）**不算出帧**；连续失败就结束本趟，
                            # 让 empty 累加、最终收工（绝不再无限空转）。
                            conv_fail += 1
                            if conv_fail >= 20:
                                break
                            continue
                    conv_fail = 0
                    h, w = arr.shape[:2]
                    if self._max_w and self._max_h:
                        s = min(self._max_w / w, self._max_h / h)
                        if s < 1.0:
                            arr = cv2.resize(arr, (max(1, int(w * s)), max(1, int(h * s))),
                                             interpolation=_RESIZE_INTERP)
                            h, w = arr.shape[:2]
                    got += 1                       # ★ 只有真正要 yield 一帧才算"出帧"
                    try:
                        _pts = getattr(frame, "pts", None)
                        self._pts = (float(_pts) * float(self.st.time_base)
                                     if _pts is not None else None)
                    except Exception:
                        self._pts = None
                    yield self._finish(_qimage_owned(arr, w, h, self._qfmt))
            except Exception:                                      # noqa: BLE001
                pass
            if seeked:
                continue
            empty = 0 if got else empty + 1
            if empty >= _SOFT_EMPTY_BACKOFF_AFTER:
                time.sleep(min(0.2, 0.02 * empty))
            if self._dead:             # 已被淘汰/关闭：立刻收工，别继续空转
                return
            if empty >= _SOFT_EMPTY_GIVEUP:
                _log_decoder_giveup(self.path, "软解连续 %d 趟无帧" % empty)
                return
            if not self._rewind():
                return

    def _soft_gen(self):
        """按 `_soft_cv` 选择软解生成器：DXV-YUV 用 OpenCV，其余用 PyAV。

        ⚠ `getattr(..., False)` 兜底：测试用 `__new__` 直接构播放器（不走 `__init__`），
          此时 `_soft_cv` 不存在，必须默认走 PyAV 软解而不是抛 AttributeError。
        """
        return self._cv_frames() if getattr(self, "_soft_cv", False) else self._soft_frames()

    def _cv_frames(self):
        """OpenCV 软解路径：给 **PyAV 转换不了**的 DXV-YUV（`yuv420p`/`yuva420p`）用。

        为什么需要（2026-10-02 用户"切几次突然一个素材就卡住"的真凶）：
          · 这些素材 `parse_header → None`，被 GPU 格式闸门拒绝 ⇒ 走软解；
          · PyAV 解出的帧是 `yuv420p`/`yuva420p`，**无法 `to_ndarray`/`reformat`**
            （OSError -129）⇒ `_soft_frames` 永远出不了帧；
          · OpenCV（自带 FFmpeg）能正确解码并直接给出 BGR（实测三个素材全 OK）。
        与 `_soft_frames` 同构：出帧、空转退避、收工、回卷片头；绝不忙等。
        """
        empty = 0
        while not self._dead:
            cached = _soft_cache_lookup(self.path, self._max_w, self._max_h, self._qfmt)
            if cached:
                n = len(cached)
                idx = 0
                req = self._seek_req
                if req is not None:
                    self._seek_req = None
                    self._sample_reset = True
                    try:
                        idx = int(float(req) * float(self.fps)) % n
                    except Exception:                              # noqa: BLE001
                        idx = 0
                pos = 0
                while not self._dead and pos < n:
                    if self._seek_req is not None:
                        break
                    if not self._should_present():
                        idx = (idx + 1) % n
                        pos += 1
                        yield None
                        continue
                    self._pts = idx / max(1.0, float(self.fps))
                    img = cached[idx]
                    idx = (idx + 1) % n
                    pos += 1
                    yield img
                continue
            # Single-pass swscale into BGRA uses far less memory bandwidth than
            # OpenCV's BGR decode + resize + cvtColor chain (which contended
            # with the engine's frame copies and stalled output paints).
            for img in self._soft_frames():
                yield img
            return

    def _loop(self):
        """解码线程主体。

        ⚠⚠ 必须能**自愈重开**（2026-10-01 用户报「素材会突然卡住不动，直到下一个切进来才恢复」）：
          原来 `_open()` 一抛异常就 `return`、取帧生成器一收工就 `break`
          ⇒ 这个播放器**永久死掉**，画面停在最后一帧（引擎拿的是 `_img` 的旧值），
          直到下一次切素材新建播放器才恢复正常 —— 与用户描述完全一致。
          现在：打开失败 / 取帧收工 ⇒ **退避后重开容器再试**（最多 `_REOPEN_MAX` 轮），
          只有连续失败那么多次才真的收工；期间一律 sleep 退避，**绝不忙等**。
        """
        tries = 0
        while not self._dead:
            # ---- ① 打开容器：失败就退避重试，而不是直接死掉 ----
            try:
                self.c, self.st = self._open()
            except Exception:                                      # noqa: BLE001
                tries += 1
                if tries >= _REOPEN_MAX:
                    self._ended = True
                    self.gave_up_reason = "连续 %d 次打开失败" % tries
                    _log_decoder_giveup(self.path, self.gave_up_reason)
                    break
                time.sleep(min(_REOPEN_BACKOFF_MAX, _REOPEN_BACKOFF_BASE * tries))
                continue
            if self._dead:                 # 打开期间就被关掉了
                break
            if (getattr(self, "_soft_cv", False) and self._max_w and self._max_h
                    and not getattr(self, "_soft_cache_kick", False)):
                self._soft_cache_kick = True
                try:
                    _soft_cache_start(self.path, self._max_w, self._max_h,
                                      self._qfmt, bool(self.out_alpha))
                except Exception:                              # noqa: BLE001
                    pass
            interval = 1.0 / self.fps
            self._sample_reset = True
            # ★ 绝对时间表节拍器（见 `_Pacer`）—— 旧写法每轮白丢 ~1.7% 速率
            pacer = _Pacer()
            pacer.reset()
            gen_gpu = (self.gpu or self.gpu_want) and gpu_decode_enabled()
            frames = self._gpu_frames() if gen_gpu else self._soft_gen()
            produced = False
            fail = 0
            while not self._dead:
                # ★ 只有"该不该走 GPU"这一件事允许中途换生成器：设置里开关 GPU 解码
                #   立刻生效（以前只在建播放器那一刻定一次 ⇒ 改完开关得重开软件才行）。
                want = (self.gpu or self.gpu_want) and gpu_decode_enabled()
                if want != gen_gpu:
                    gen_gpu = want
                    frames = self._gpu_frames() if want else self._soft_gen()
                if not self._active:
                    if self._warm <= 0:
                        time.sleep(0.05)
                        if self._cue_timing:
                            pacer.reset()
                        continue
                    self._warm -= 1        # 预热：不活跃也只解这一帧
                t0 = time.perf_counter()
                try:
                    img = next(frames)
                except StopIteration:
                    break                  # 生成器收工 ⇒ 走下面"重开再试"
                except Exception:                                      # noqa: BLE001
                    # ⚠ 生成器一直抛异常时必须能累积到"重开"，
                    #   否则这里就是 50Hz 无限空转、画面永远冻着、也永远不重开
                    fail += 1
                    if fail >= 20:
                        break
                    time.sleep(0.02)
                    continue
                if img is not None:
                    from gpu_frames import BcFrame
                    if isinstance(img, (BcFrame, Nv12Frame)):
                        self._bc_frame = img
                    else:
                        self._img = img
                        self._bc_frame = None
                    produced = True
                    fail = 0
                    self._mark_frame()             # ★ 看门狗心跳
                pacer.wait(interval, self.speed)
            if self._dead:
                break
            # ---- ② 取帧收工：出过帧说明素材是好的，重置计数；否则累加 ----
            if produced:
                tries = 0
            else:
                tries += 1
            if tries >= _REOPEN_MAX:
                self._ended = True
                self.gave_up_reason = "连续 %d 轮取帧收工" % tries
                _log_decoder_giveup(self.path, self.gave_up_reason)
                break
            self._release()
            time.sleep(min(_REOPEN_BACKOFF_MAX, _REOPEN_BACKOFF_BASE * tries))
        self._release()

    def _release(self):
        """容器只在解码线程内释放（避免跨线程崩溃）。

        GL 上下文是**进程唯一**的（由 `glctx.GLWorker` 持有并永不销毁），
        所以这里**不再销毁任何 GL 上下文** —— 也就不会再触发挂钩死的 `glfwDestroyWindow`。
        """
        if self.c is not None:
            try:
                self.c.close()
            except Exception:
                pass
            self.c = None
        if self._cap is not None:          # OpenCV 软解路径的 VideoCapture
            try:
                self._cap.release()
            except Exception:
                pass
            self._cap = None


# 磁盘存在性短 TTL 缓存：避免引擎持 _tick_lock 热路径在 create_video_player 中
# 反复同步 stat 缩略图/代理路径，引发机械盘或休眠盘数百毫秒卡顿。
_EXISTS_CACHE = {}           # path -> (exists_bool, expires_at)
_EXISTS_LOCK = threading.Lock()
_EXISTS_TTL = 30.0
_EXISTS_MAX = 4096


def _cached_exists(path):
    if not path:
        return False
    now = time.monotonic()
    with _EXISTS_LOCK:
        hit = _EXISTS_CACHE.get(path)
        if hit is not None and now < hit[1]:
            return hit[0]
    try:
        ok = bool(os.path.exists(path))
    except OSError:
        ok = False
    with _EXISTS_LOCK:
        if len(_EXISTS_CACHE) >= _EXISTS_MAX:
            _EXISTS_CACHE.clear()
        _EXISTS_CACHE[path] = (ok, now + _EXISTS_TTL)
    return ok


def invalidate_exists_cache(path=None):
    """扫描或代理变更时失效磁盘存在性缓存。"""
    with _EXISTS_LOCK:
        if path is None:
            _EXISTS_CACHE.clear()
        else:
            _EXISTS_CACHE.pop(path, None)


_IMAGE_LOAD_Q = queue.Queue()
_IMAGE_LOAD_LOCK = threading.Lock()
_IMAGE_LOAD_THR = None


def _ensure_image_loader():
    global _IMAGE_LOAD_THR
    if _IMAGE_LOAD_THR is not None and _IMAGE_LOAD_THR.is_alive():
        return
    with _IMAGE_LOAD_LOCK:
        if _IMAGE_LOAD_THR is not None and _IMAGE_LOAD_THR.is_alive():
            return

        def _worker():
            while True:
                try:
                    player, gen = _IMAGE_LOAD_Q.get()
                except Exception:                                  # noqa: BLE001
                    return
                if player is None:
                    return
                try:
                    player._load_worker(gen)
                except Exception:                                  # noqa: BLE001
                    pass

        thr = threading.Thread(target=_worker, daemon=True, name="autovj-img-load")
        _IMAGE_LOAD_THR = thr
        thr.start()


def create_video_player(item, cue=False):
    """视频播放器工厂：带 alpha 的视频用 PyAV 解码（保留透明），其余走 VideoPlayer。

    `cue`（**关键字，默认 False**）：这是不是**码表（cue）场景**的播放器。
      · DXV 现在两条路径都支持 `position()` / `seek()`（GpuDxvPlayer 也补了），
        所以 cue=True 不再强制跳过 GPU；GPU 不可用时自动回退软解。
      · `cue=False`（普通图层/预览）⇒ 与原逻辑一致。

    **这里绝不能打开容器做探测**：`_av_probe_alpha` 会 `av.open(path)`，对 4K/DXV 要几十
    到两百毫秒，而本函数是在渲染线程里调的（切素材那一下）→ 直接卡几帧。
    判断 alpha 的免费依据：**缩略图是 PNG 就说明该素材带 alpha** —— 缩略图只在探测到 alpha
    时才存 PNG（要保透明通道），而缩略图在导入时就生成好了，等于把探测结果持久化在了磁盘上。

    ⚠⚠ **本质修复（PNG 生成失败 → alpha 误判 → 黑底）**：
    旧逻辑「无 PNG 缩略图 ⇒ 直接 has=False」是**错的** —— 只要 PNG 生成失败（曾是 qtrle seek
    全废），即便 `_av_probe_alpha` 已明确说带 alpha，也会被误判为无 alpha → 走 OpenCV 丢透明
    → 透明区画黑底。现在改为**三级判据，绝不在渲染线程 av.open**：
      1) 有 PNG 缩略图 → True；有 JPG 缩略图 → False（磁盘上持久化的探测结果，最便宜）；
      2) 无任何缩略图时，**回退用 `_av_probe_alpha` 的既有结论**（`item._has_alpha` /
         `item._av_no_alpha` 实例缓存；两者都是后台 `_probe_alpha_async` /
         `AlphaMigrationWorker` 填的，渲染线程只读）；
      3) 仍未知 → 先按无 alpha 用起来（绝不卡切换），并触发后台补探测 `_probe_alpha_async`。
    """
    has = getattr(item, "_has_alpha", None)
    if has is None:
        try:
            if _cached_exists(item._thumb_path(".png")):
                has = True
            elif _cached_exists(item._thumb_path(".jpg")):
                has = False
            else:
                # 无缩略图：不要直接判 False —— 优先用后台已探测出的结论
                # （`_av_no_alpha` 为 True 表示后台已确认无 alpha；否则按未知处理）。
                # 绝不在此 av.open；`_probe_alpha_async` 会把真结果回填 _has_alpha 并置
                # _alpha_recheck，引擎下次切到它时重开解码器。
                if getattr(item, "_av_no_alpha", False):
                    has = False
                else:
                    has = bool(getattr(item, "_has_alpha", False))
                _probe_alpha_async(item)             # 后台探测，绝不在渲染线程等
        except Exception:
            has = False
        item._has_alpha = bool(has)
    try:
        import av as avmod                              # 模块导入期已预热，这里几乎零成本
    except Exception:
        avmod = None
    # GPU 解码：**只接管 DXV 素材**（普查 144/164，见 tools/_dxv_inventory.py）。
    # 「是不是 DXV」由后台编码普查填进 item._is_dxv —— 没填好时不接管（走原路径），
    # 后台补完下一次切到它就能用，绝不在这里 av.open。
    # `out_alpha` 传「按现状这个素材会不会输出 alpha 通道」，保证画面与改动前一致。
    # ★ 2026-11-08：GpuDxvPlayer 已补 position()/seek()（demux pts + 容器 seek），
    #   码表图层也能走 GPU 解码；不再对 cue 强行回退软解。
    if type(item) is MediaItem:
        _px = getattr(item, "proxy_path", None)
        _pp = _px if (_px and _cached_exists(_px)) else item.path
    else:
        _pp = item.playback_path() if hasattr(item, "playback_path") else item.path
    if gpu_decode_enabled() and avmod is not None:
        dxv = getattr(item, "_is_dxv", None)
        if dxv is None:
            _probe_codec_async(item)
        elif dxv:
            return GpuDxvPlayer(_pp, avmod, out_alpha=bool(has), cue=cue)
    if has and avmod is not None:
        return AvAlphaPlayer(_pp, avmod, cue=cue)          # 构造不再阻塞（容器在解码线程开）
    return VideoPlayer(_pp, cue=cue)


class GifPlayer:
    """GIF 循环播放（QImageReader 逐帧）"""

    # 普通图层自走，码表图层按编排时间直接取缓存帧。
    is_gif = True

    def __init__(self, path, async_load=False):
        self.path = path
        self.frames = []
        self.delays = []
        self._cue_starts = []
        self._cue_duration = 0.0
        self.total = 1.0
        self.speed = 1.0
        self._t0 = time.perf_counter()
        self._dead = False
        if async_load:
            # Decoding hundreds of GIF frames must not run on the engine tick.
            threading.Thread(target=self._load_frames, daemon=True,
                             name="autovj-gif").start()
        else:
            self._load_frames()

    def _load_frames(self):
        from PySide6.QtGui import QImageReader
        frames = []
        delays = []
        starts = []
        duration = 0.0
        try:
            reader = QImageReader(self.path)
            reader.setAutoTransform(True)
            while reader.canRead() and not self._dead:
                img = reader.read()
                if img.isNull():
                    break
                # ★ 2026-11-25：GIF 帧在加载时预乘一次（渲染线程只画预乘源图）。
                frames.append(premultiply_for_compose(img))
                d = reader.nextImageDelay()
                # Keep original GIF timestamps for cues, including 20 ms frames.
                starts.append(duration)
                duration += (d if d > 0 else 100) / 1000.0
                delays.append(max(d, 30) / 1000.0)
                if len(frames) > 300:
                    break
        except Exception:                                          # noqa: BLE001
            pass
        if self._dead:
            return
        self.frames = frames
        self.delays = delays
        self._cue_starts = starts
        self._cue_duration = duration
        self.total = sum(delays) if delays else 1.0
        self._t0 = time.perf_counter()

    def set_speed(self, s: float):
        # ★ 2026-11-18：变速时保持**当前显示帧**不跳（否则每次调速都会从
        #   新的 (elapsed × speed) 位置突然跳一下）。
        try:
            pos = self.position()
        except Exception:                                        # noqa: BLE001
            pos = 0.0
        self.speed = max(0.1, min(3.0, s))
        try:
            self._t0 = time.perf_counter() - (pos / max(0.1, self.speed))
        except Exception:                                        # noqa: BLE001
            pass

    def cue_frame_at(self, seconds):
        """Read a cached GIF frame without moving the ordinary layer playback clock."""
        from bisect import bisect_right
        if not self.frames:
            return QImage()
        pos = seconds % self._cue_duration
        if self._cue_duration - pos < 1e-9:
            pos = 0.0
        return self.frames[bisect_right(self._cue_starts, pos + 1e-6) - 1]

    def position(self) -> float:
        if not self.frames:
            return 0.0
        try:
            el = (time.perf_counter() - self._t0) * self.speed
            return float(el % max(1e-6, self.total))
        except Exception:                                        # noqa: BLE001
            return 0.0

    def seek(self, sec: float) -> bool:
        try:
            s = max(0.0, min(float(sec), max(0.0, self.total)))
            self._t0 = time.perf_counter() - (s / max(0.1, self.speed))
            return True
        except (TypeError, ValueError):
            return False

    def set_active(self, a: bool):
        pass  # GIF 按需取帧，无需挂起

    def warm_up(self):
        pass  # GIF/图片在构造时就已就绪，无需预热

    def current(self) -> QImage:
        if not self.frames:
            return QImage()
        el = (time.perf_counter() - self._t0) * self.speed
        pos = el % self.total
        acc = 0.0
        for img, d in zip(self.frames, self.delays):
            acc += d
            if pos < acc:
                return img
        return self.frames[0]

    def close(self):
        self._dead = True


class ImagePlayer:
    def __init__(self, path, async_load=True, max_size=None):
        # 静态图改为后台单工作线程异步读盘、预乘与缩放，绝不在持 _tick_lock 的
        # 引擎线程同步加载 4K/6MP PNG 造成 [OPEN] 500~900ms 停摆；未就绪前 current()
        # 返回 None，无缝沿用引擎既有“取不到用上帧”兜底。
        self.path = path
        self.img = None
        self._dead = False
        self._async = bool(async_load)
        self._max_size = None
        self._max_key = None
        self._gen = 0
        if max_size is not None:
            try:
                mw, mh = int(max_size[0]), int(max_size[1])
                if mw > 0 and mh > 0:
                    self._max_size = (mw, mh)
            except (TypeError, ValueError, IndexError):
                pass
        if self._async:
            self._schedule_load()
        else:
            img = premultiply_for_compose(QImage(path))
            if self._max_size is not None and img is not None and not img.isNull():
                w, h = self._max_size
                if img.width() > w or img.height() > h:
                    img = img.scaled(w, h, Qt.KeepAspectRatioByExpanding,
                                     Qt.SmoothTransformation)
                self._max_key = self._max_size
            self.img = img

    def _schedule_load(self):
        if self._dead:
            return
        self._gen += 1
        gen = self._gen
        _ensure_image_loader()
        try:
            _IMAGE_LOAD_Q.put_nowait((self, gen))
        except Exception:                                      # noqa: BLE001
            pass

    def _load_worker(self, gen):
        if self._dead or gen != self._gen:
            return
        target = self._max_size
        raw = QImage(self.path)
        if self._dead or gen != self._gen:
            return
        img = premultiply_for_compose(raw)
        if target is not None and img is not None and not img.isNull():
            w, h = target
            if w > 0 and h > 0 and (img.width() > w or img.height() > h):
                img = img.scaled(w, h, Qt.KeepAspectRatioByExpanding,
                                 Qt.SmoothTransformation)
        if self._dead or gen != self._gen:
            return
        self._max_key = target
        self.img = img

    def set_max_size(self, w, h):
        """静态图只缩一次（不是每帧）；异步模式下交由后台线程执行，不阻塞渲染线程。"""
        try:
            if self._dead:
                return
            w, h = int(w), int(h)
            if w <= 0 or h <= 0:
                return
            if self._max_size == (w, h):
                return                     # 同一画布尺寸只处理一次（缓存命中会被反复调用）
            self._max_size = (w, h)
            if self._async:
                cur = self.img
                if (cur is not None and not cur.isNull()
                        and cur.width() <= w and cur.height() <= h
                        and self._max_key is None):
                    self._max_key = (w, h)
                    return
                self._schedule_load()
                return
            if self.img is None or self.img.isNull():
                return
            self._max_key = (w, h)
            if self.img.width() <= w and self.img.height() <= h:
                return
            # KeepAspectRatioByExpanding：短边也覆盖画布，避免引擎再放大变糊
            self.img = self.img.scaled(w, h, Qt.KeepAspectRatioByExpanding,
                                       Qt.SmoothTransformation)
        except Exception:                                      # noqa: BLE001
            pass

    def set_speed(self, s):
        pass

    def set_active(self, a):
        pass

    def warm_up(self):
        pass  # 异步构造时已自动排入后台加载队列

    def current(self) -> QImage:
        return None if self._dead else self.img

    def close(self):
        self._dead = True
        self._gen += 1
        self.img = None


def make_player(item: MediaItem, cue=False, max_size=None):
    """按素材类型建播放器。`cue=True` 只影响视频的 GPU 选择（见 `create_video_player`）。

    ⚠ 用**显式关键字参数**传"使用场景"，不把 `_cue_ctx` 这类标记挂到 `MediaItem` 上：
      数据对象不该知道"自己正在被谁用"，否则以后每个调用方都会想挂自己的标记。
    """
    if item.kind == "video":
        return create_video_player(item, cue=cue)
    if item.kind == "gif":
        return GifPlayer(item.path, async_load=True)
    return ImagePlayer(item.path, async_load=True, max_size=max_size)


# ---------------- 素材网格控件 ----------------
class MediaGrid(QListWidget):
    """素材网格：缩略图、标签、播放高亮；不显示文件名和时长"""
    add_to_layer = Signal(object, int)   # item, layer_index
    remove_from_layer = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setViewMode(QListWidget.IconMode)
        self.setResizeMode(QListWidget.Adjust)
        self.setIconSize(QSize(160, 90))
        self.setGridSize(QSize(178, 138))
        self.setSpacing(8)
        self.setSelectionMode(QListWidget.ExtendedSelection)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)
        self.setWordWrap(False)

    def _menu(self, pos):
        menu = QMenu(self)
        menu.addSeparator()
        for i, act in enumerate(self.window()._layer_actions_for_menu()):
            menu.addAction(act)
        menu.addSeparator()
        rm = menu.addAction("从图层移除")
        act = menu.exec(self.mapToGlobal(pos))
        if act is None:
            return
        sel = [it.data(Qt.UserRole) for it in self.selectedItems()]
        if act == rm:
            for m in sel:
                self.remove_from_layer.emit(m)


# ---------------- 预览棋盘格（透明底） ----------------
_CHECKER_CACHE = {}


def checkerboard(w, h, cell=8):
    """生成棋盘格底图（表示透明区域，类似 Resolume Arena 的透明提示）"""
    key = (int(w), int(h), int(cell))
    pm = _CHECKER_CACHE.get(key)
    if pm is not None:
        return pm.copy()
    from PySide6.QtGui import QPainter, QColor
    pm = QPixmap(int(w), int(h))
    p = QPainter(pm)
    dark, light = QColor(58, 58, 58), QColor(86, 86, 86)
    for y in range(0, int(h), cell):
        for x in range(0, int(w), cell):
            p.fillRect(x, y, cell, cell,
                       light if ((x // cell + y // cell) % 2 == 0) else dark)
    p.end()
    _CHECKER_CACHE[key] = pm
    return pm.copy()


# ---------------- 磁盘上现成的小图（码表包内 thumbs/<clip_id>.png）----------------
_FILE_PIX = {}
_FILE_PIX_CAP = 600


def pixmap_file(path, w, h):
    """把**磁盘上一张现成的图**按尺寸缩放成 QPixmap（进程内缓存；透明区合成棋盘格）。

    用途：码表图层行里的素材格。缩略图**本来就在 `.ercue` 包里**
    （`thumbs/<clip_id>.png`，长边 ≤256，带 alpha 的素材保留透明），
    `cuesheet.extract_thumbs()` 装表时已幂等解到 `<包>.thumbs/` ⇒
    显示这一格只需读这张小 PNG，**不需要解码视频、也不必等后台补图**。

    ⚠ 缓存键带 `(mtime_ns, size)`：重新导出的码表包换了图但 clip_id/文件名不变，
      只按路径做键会一直显示旧图（"换了素材图还是老的"这种排查很贵）。
    ⚠ 只读小 PNG（毫秒级），主线程调用安全；**绝不在这里解码视频**。
    """
    try:
        st = os.stat(str(path))
        key = (os.path.normcase(str(path)), int(st.st_mtime_ns), int(st.st_size),
               int(w), int(h))
    except (OSError, TypeError, ValueError):
        return QPixmap()
    pm = _FILE_PIX.get(key)
    if pm is not None:
        return pm
    src = QPixmap(str(path))
    if src.isNull():
        pm = QPixmap()
    elif w and h:
        pm = src.scaled(int(w), int(h), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        if pm.hasAlphaChannel():
            from PySide6.QtGui import QPainter
            base = checkerboard(pm.width(), pm.height())
            p = QPainter(base)
            p.drawPixmap(0, 0, pm)
            p.end()
            pm = base
    else:
        pm = src
    if len(_FILE_PIX) >= _FILE_PIX_CAP:
        _FILE_PIX.clear()             # 简单封顶：宁可偶尔重读，也不无限涨
    _FILE_PIX[key] = pm
    return pm


def invalidate_checker_cache():
    _CHECKER_CACHE.clear()


# ---------------- 缩略图缓存维护 ----------------
def thumb_cache_size():
    """缩略图缓存大小（MB）"""
    total = 0
    try:
        for f in os.listdir(THUMB_DIR):
            try:
                total += os.path.getsize(os.path.join(THUMB_DIR, f))
            except OSError:
                pass
    except OSError:
        pass
    return total / 1024.0 / 1024.0


def clear_thumb_cache(library=None):
    """清空缩略图文件缓存；library 传入时同步丢弃内存图标缓存"""
    n = 0
    try:
        for f in os.listdir(THUMB_DIR):
            if not f.lower().endswith((".jpg", ".png")):
                continue
            try:
                os.remove(os.path.join(THUMB_DIR, f))
                n += 1
            except OSError:
                pass
    except OSError:
        pass
    if library:
        for m in library.values():
            try:
                m.drop_icon_cache()
            except Exception:
                pass
    return n
