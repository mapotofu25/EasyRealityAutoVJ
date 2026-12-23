# -*- coding: utf-8 -*-
"""素材扫描：按时间尺度测量运动，按原始帧率检测闪烁，按透明度和铺满度推断图层。"""
import logging
import os

import numpy as np

from dynamic_rating import motion_for_score, score_from_metrics

from tags_def import (DYNAMIC_LOW, DYNAMIC_MID, DYNAMIC_HIGH,
                      DYNAMIC_FLICKER, DIFF_MID_THRESHOLD, DIFF_HIGH_THRESHOLD,
                      DIFF_HIGH_RATIO, COVERAGE_FULL_THRESHOLD,
                      GLOBAL_JUMP_THRESHOLD, GLOBAL_JUMP_RATE_HIGH,
                      GLOBAL_JUMP_MIN_COUNT)


def motion_stride(fps):
    return max(1, round(fps / 30.0)) if fps <= 240 else 1


def _read_fps(cap, default=30.0):
    """帧率用于运动比较间隔、光流速度和每秒事件数，读不到时按 30 fps。"""
    getter = getattr(cap, "get", None)
    if getter is None:
        return float(default)
    try:
        import cv2
        value = float(getter(cv2.CAP_PROP_FPS))
    except Exception:                                          # noqa: BLE001
        return float(default)
    if value <= 0.0 or value != value or value == float("inf"):
        return float(default)
    return value


def _verify_frame_count(path, cancelled):
    """Unknown OpenCV length: use the stream count or independently decode to EOF.

    For variable frame rates, duration multiplied by nominal FPS is unreliable.
    No image conversion, frame cache or second pass on known-length files.
    """
    try:
        import av
        with av.open(path, metadata_errors="replace", timeout=10) as container:
            stream = container.streams.video[0]
            if stream.frames > 0:
                return stream.frames
            stream.thread_count = 1
            count = 0
            for frame in container.decode(stream):
                if count % 8 == 0 and cancelled is not None and cancelled():
                    return 0
                if frame.is_corrupt:
                    return 0
                count += 1
            return count
    except (ImportError, OSError, ValueError, IndexError, RuntimeError, EOFError, TypeError):
        logging.getLogger(__name__).warning("Cannot verify video length: %s", path, exc_info=True)
        return 0


def _open_analysis_capture(path, threads=1):
    """Bound each analysis decoder without changing OpenCV's process-wide threads.

    `threads` 由 `ui_workers.scan_worker_plan()` 按机器核数/并发数算好传进来：
    FFmpeg 帧级多线程**只影响解码速度，不改变解出来的像素**（H.264/HEVC 帧间预测
    是规范定义的，与线程数无关），所以打标结果与「每路 1 线程」逐条一致。
    ★ 2026-12-01 实测（5800X，4K H.264）：1 线程 13 fps → 2 线程 21.6 fps（+66%），
      4/8 线程不再变快 ⇒ 生产档位取 2。
    """
    import cv2
    try:
        threads = max(1, int(threads))
    except (TypeError, ValueError):
        threads = 1
    if hasattr(cv2, "CAP_PROP_N_THREADS"):
        try:
            cap = cv2.VideoCapture(path, cv2.CAP_FFMPEG, [cv2.CAP_PROP_N_THREADS, threads])
        except (cv2.error, TypeError) as exc:
            logging.getLogger(__name__).debug("Analysis decoder thread limit unavailable for %s: %s", path, exc)
        else:
            if cap.isOpened():
                return cap
            cap.release()
            logging.getLogger(__name__).debug("Analysis FFmpeg open failed for %s; trying default backend", path)
    return cv2.VideoCapture(path)


def _cv_imread(path, flags=None):
    """cv2.imread 的**非 ASCII 安全**封装。

    ⚠ OpenCV 在 Windows 上读不了含中文等非 ASCII 字符的路径（实测素材库 5 张图片
      因 `<素材库>/xxx.png` 全部 cv2.imread 返回 None）。
      `imread` 内部走 C 层 narrow 字符 API，Python 层无法修复，须先经
      `media_manager._ascii_safe_path()` 复制到临时 ASCII 副本再读。

    ⚠ **仅图片分支使用**：`cv2.VideoCapture` 自己走 FFmpeg 宽字符通道，实测 157/157
      视频用原始路径全部可读；给视频也套临时副本只会白白多拷一份大文件。
    """
    import cv2
    try:
        from media_manager import _ascii_safe_path
        safe = _ascii_safe_path(path)
    except Exception:                                          # noqa: BLE001
        safe = path
    return cv2.imread(safe, flags) if flags is not None else cv2.imread(safe)


def _coverage_gray(gray):
    """边缘亮度与 16 个边缘分区的覆盖率，兼顾暗场和稀疏黑底线条。"""
    h, w = gray.shape
    if min(h, w) < 8:
        return 0.5
    bh, bw = max(1, int(h * 0.15)), max(1, int(w * 0.15))
    bands = (gray[:bh], gray[-bh:], gray[:, :bw], gray[:, -bw:])
    import cv2
    filled = edge_sum = 0
    edge_count = sum(band.size for band in bands)

    def above(threshold):
        return sum(cv2.countNonZero(cv2.compare(b, threshold, cv2.CMP_GT))
                   for b in bands) / edge_count

    for band in bands:
        axis = 1 if band.shape[1] >= band.shape[0] else 0
        for part in np.array_split(band, 4, axis=axis):
            # 大面积连续的暗纹理也算作背景。孤立亮点不能单靠峰值撑满分区。
            total = cv2.sumElems(part)[0]
            edge_sum += total
            mean = total / part.size
            if mean > 10 or ((part > 5).mean() >= 0.80 and part.std() >= 1.5):
                filled += 1
            elif 3 < mean <= 10:
                # Dim scenes need spatial structure, not just lifted blacks.
                smooth = cv2.resize(part, (8, 6), interpolation=cv2.INTER_AREA)
                if (smooth >= 3).mean() < .75 or smooth.std() < 2.0:
                    continue
                filled += 1
    # Preserve repeated corner pixels and the exact original order of divisions.
    score = max(filled / 16, 0.5 * ((edge_sum / edge_count) / 255 + above(45)))
    # 同时检查整帧和边缘，避免把暗色隧道、实心中心和有边框的画面一律降档。
    if score >= COVERAGE_FULL_THRESHOLD:
        # 黑底压缩后常在 8 附近浮动，只有近乎平坦的暗底才按底色扣除。
        hist = cv2.calcHist([gray], [0], None, [256], [0, 256]).ravel()
        floor = int(hist[:21].argmax())
        flat_dark = hist[max(0, floor - 2):floor + 3].sum() >= gray.size * 0.68
        if flat_dark and hist[45:].sum() >= gray.size * 0.01:
            threshold = max(8, floor + 4)
            occupied = float(hist[threshold + 1:].sum()) / gray.size
            edge_occupied = above(threshold)
            score = min(score, max(occupied, edge_occupied) / 0.31)
    return float(score)


def _rapid_reversals(brights, fps):
    """保留每帧检查，补足固定 40 点恰好命中同一相位造成的漏检。"""
    if len(brights) < 6:
        return False
    changes = np.diff(brights)
    hits = np.flatnonzero(np.abs(changes) > 15)
    if hits.size < 4:
        return False
    signs = np.sign(changes[hits])
    # 同向渐变只算一段。连续四次强变化需在 0.6 秒内交替，排除单次切场及慢闪。
    alternating = hits[np.r_[True, signs[1:] != signs[:-1]]]
    return bool(np.any(alternating[3:] - alternating[:-3] <= 0.6 * fps))


def _local_speed(previous, current, magnitude):
    """局部位移只用于小范围运动补判，排除噪点和整屏曝光变化。"""
    # Absolute difference also works with uint8 frames.
    import cv2
    changed = cv2.absdiff(current, previous) > 12.0
    count = np.count_nonzero(changed)
    if count < 12 or count > changed.size * 0.18:
        return 0.0
    # Trim the extremes so isolated flow outliers cannot drive a whole clip.
    speeds = magnitude[changed]
    k = int(.65 * (count - 1))
    return float(np.partition(speeds, k)[k])


def _temporal_metrics(diffs, local, flow, jumps, frames, fps, stride):
    """Measure persistence over time, including quiet frames and the last partial second."""
    scale = fps / (30 * stride) if 12 <= fps <= 240 else 1.0
    local = np.asarray(local, dtype=float) * scale
    flow = np.asarray(flow, dtype=float) * scale
    active = local[local > .45]
    # Do not turn a single cut into sustained local motion.
    duty = len(active) / max(1, len(local)) if len(active) >= 3 else 0.0
    speed = float(np.median(active)) if duty else 0.0
    moving = float(np.mean(flow > .45)) if flow.size else 0.0
    changing = float(np.mean(diffs >= 5)) if diffs.size else 0.0
    duration = (frames - 1) / fps
    windows = max(1, int(np.ceil(duration)))
    hits = {min(windows - 1, int((i - 1) / fps)) for i in jumps}
    # A short final window contributes only its own duration.
    pulse_duty = sum(min(1., duration - i) for i in hits) / duration
    return {"frames": frames, "duration_s": frames / fps,
            "active_local_speed": speed, "local_duty": duty,
            "motion_duty": max(moving, changing, duty),
            "pulse_duty": pulse_duty}


def auto_roles(kind="video", has_alpha=False, coverage=None, dynamic=False):
    """保留 kind、dynamic 参数以兼容旧调用。运动快慢不决定图层。"""
    cov = 0.5 if coverage is None else float(coverage)
    bg = not has_alpha and cov >= COVERAGE_FULL_THRESHOLD
    return {"fg": not bg, "bg": bg}


class Tagger:
    """素材硬指标检测（纯计算，无模型、无网络）。全部是静态方法，不需要实例。"""

    @staticmethod
    def coverage_score(bgr):
        """估计画面覆盖范围，避免细线穿过全部边缘就被当成实心背景。"""
        import cv2
        return _coverage_gray(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY))

    @staticmethod
    def dynamic_score(diff, flicker=False):
        """Legacy frame-only estimate. Video scans use score_from_metrics."""
        return score_from_metrics({"diff": diff}, "bg")

    @staticmethod
    def motion_for_role(diff, flicker, role):
        return motion_for_score(Tagger.score_for_role(diff, flicker, role))

    @staticmethod
    def motion_from_metrics(metrics, role):
        return motion_for_score(score_from_metrics(metrics, role))

    @staticmethod
    def score_for_role(diff, flicker, role):
        """Compatibility for callers with only a frame difference."""
        return score_from_metrics({"diff": diff}, role)

    @staticmethod
    def analyze_dynamic(path, kind, with_coverage=False, with_metrics=False, decode_threads=1, cancelled=None, *, acceleration=False):
        """动态检测（不跑任何模型，轻量）：返回 `(motion, flicker, diff)`；
        `with_coverage=True` 时返回 `(motion, flicker, diff, coverage)`。

        motion ∈ {低动态, 中动态, 高动态}；图片天然低动态；打不开返回 `("", False, -1.0)`。
        供 `DynTagScanThread` 复用。

        正式扫描顺序读到片尾，快速检测最多 1500 帧。运动以接近 30 Hz 的时间间隔比较，频闪、强跳变
        仍逐帧测量，防止降采样遗漏奇偶帧交替。按角色分档以 motion_from_metrics 为准。
        coverage（可选）：按约 30 Hz 运动时间基准每 10 次取一帧算铺满度；
          剔除平均亮度 < 12 的黑帧；有效样本 ≥3 取 75 分位，<3 取最大值；
          全部是黑帧时退回全样本。这样不会因为某一点刚好黑屏而误判“局部”。
        decode_threads（性能参数，不影响结果）：每路 FFmpeg 解码线程数。解码像素与
          线程数无关，调用方（`DynTagScanThread`）按核数/并发数传入，默认 1 = 旧行为。
        """
        import cv2
        if kind == "image":
            # ★★ 2026-10-31（用户：「图片不要打标」）：静态图片没有"动态"可言，
            #   给它打「低动态 / 铺满」既是噪音（用户截图里那两张黑图就顶着
            #   「低动态·局部」），又会让它混进低动态换池。
            #   ⇒ 返回**空 motion** —— `merge_scan_tags` 见到空 motion 会原样返回
            #     现有标签（即一个也不加）；`dynamic_score(-1.0)` 返回 None（不打分）。
            #   ⚠ 调用方 `DynTagScanThread` 仍会单独算 coverage —— 那个只用于
            #     `auto_roles` 判断"前景/背景"，不进标签。
            if with_metrics:
                return "", False, -1.0, None, {}
            return ("", False, -1.0, None) if with_coverage else ("", False, -1.0)
        available = acceleration if callable(acceleration) else lambda: bool(acceleration)
        if with_metrics and with_coverage and available():
            try:
                from scan_gpu import scan
                return scan(path, decode_threads, cancelled,
                            lambda capture, gpu: Tagger._measure(
                                path, capture, with_metrics, with_coverage, cancelled, gpu), available)
            except Exception as exc:
                logging.getLogger(__name__).debug("CPU scan fallback: %s", exc)
                if cancelled and cancelled():
                    return "", False, -1.0, None, {}
        cap = _open_analysis_capture(path, decode_threads)
        if not cap.isOpened():
            cap.release()
            if with_metrics:
                return "", False, -1.0, None, {}
            return ("", False, -1.0, None) if with_coverage else ("", False, -1.0)
        return Tagger._measure(path, cap, with_metrics, with_coverage, cancelled)

    @staticmethod
    def _measure(path, cap, with_metrics, with_coverage, cancelled, gpu=None):
        import cv2
        fps = _read_fps(cap)
        # 顺序解码，不依赖 DXV 随机定位。
        #   · 全帧相邻帧差均值（整体运动）
        #   · 每帧亮度（整帧频闪）
        #   · 4× 抽样下的局部强变化占比 / 高亮区占比
        #     → 火花、光束、颗粒、闪白这类"面积小但强度高"的变化，整帧均值会被黑底稀释
        diffs = []
        brights = []
        frac30 = []
        frac45 = []
        bright_frac = []
        flow_mags = []
        local_speeds = []
        jump_n = 0          # 整帧像素绝对差的均值超过阈值的相邻帧对数
        stride = motion_stride(fps)
        # Match duplicated 24/48, 25/50 and 30/60 fps footage in time.
        cover_stride = 10 * stride if fps >= 20 else max(1, round(fps / 3))
        native_diffs = []
        native_prev = None
        prev = None
        prevs = None
        prev_small = None
        delta = None
        read = 0
        covers = []         # (coverage, 平均亮度)，只给可选的多帧铺满度用
        # Full scans operate on local video files. Keep the legacy quick probe bounded.
        full_scan = with_metrics and with_coverage
        expected = 0
        if full_scan and hasattr(cap, "get"):
            try:
                expected = max(0, int(cap.get(cv2.CAP_PROP_FRAME_COUNT)))
            except (TypeError, ValueError, OverflowError, cv2.error, AssertionError):
                # Some decoders only expose the frame rate.
                pass
        retries = 0
        jump_frames = []
        try:
            while full_scan or read < 1500:
                if cancelled is not None and read % 8 == 0 and cancelled():
                    # Never publish a partial score when the scan was cancelled.
                    if with_metrics:
                        return "", False, -1.0, None, {}
                    return ("", False, -1.0, None) if with_coverage else ("", False, -1.0)
                ok, f = cap.read()
                if not ok:
                    # A damaged packet can make OpenCV return False before EOF.
                    # Retry sequentially without seeking or inventing a replacement frame.
                    if full_scan and (not expected or read < expected) and retries < 2:
                        retries += 1
                        continue
                    break
                retries = 0
                if gpu is not None:
                    brightness, frame_diff, motion_diff, bright, f30, f45 = f
                    bright_frac.append(bright)
                else:
                    g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
                    # Exact integer accumulation, as in the GL workgroup reduction.
                    brightness = cv2.sumElems(g)[0] / g.size
                    gs = np.ascontiguousarray(g[::4, ::4])
                    bright_frac.append(cv2.countNonZero(cv2.compare(gs, 200, cv2.CMP_GT)) / gs.size)
                brights.append(brightness)
                if with_coverage:
                    if read % cover_stride == 0:
                        covers.append((_coverage_gray(gpu.gray() if gpu is not None else g), brightness))
                    elif covers[-1][1] < 12 <= brightness:
                        # 固定间隔可能一直落在黑场。每组最多用一个亮帧替换黑帧。
                        covers[-1] = (_coverage_gray(gpu.gray() if gpu is not None else g), brightness)
                read += 1
                if read > 1:
                    if gpu is None:
                        if delta is None:
                            delta = np.empty_like(g)
                        cv2.absdiff(g, native_prev, dst=delta)
                        frame_diff = cv2.sumElems(delta)[0] / delta.size
                    if stride > 1:
                        native_diffs.append(frame_diff)
                    if frame_diff > GLOBAL_JUMP_THRESHOLD:
                        jump_n += 1
                        jump_frames.append(read - 1)
                if gpu is None:
                    native_prev = g
                if (read - 1) % stride:
                    continue
                if gpu is not None:
                    small = gpu.flow_image()
                    if prev_small is not None:
                        diffs.append(motion_diff)
                        frac30.append(f30)
                        frac45.append(f45)
                else:
                    # Avoid aliasing thin moving lines by area averaging before flow.
                    source = g if g.shape[0] % 90 == g.shape[1] % 160 == 0 else g.astype(np.float32)
                    small = cv2.resize(source, (160, 90), interpolation=cv2.INTER_AREA).astype(
                        np.float32, copy=False)
                    if prev is not None:
                        if stride > 1:
                            cv2.absdiff(g, prev, dst=delta)
                            frame_diff = cv2.sumElems(delta)[0] / delta.size
                        diffs.append(frame_diff)
                        ad = cv2.absdiff(gs, prevs)
                        frac30.append(cv2.countNonZero(cv2.compare(ad, 30, cv2.CMP_GT)) / ad.size)
                        frac45.append(cv2.countNonZero(cv2.compare(ad, 45, cv2.CMP_GT)) / ad.size)
                    prev = g
                    prevs = gs
                if prev_small is not None:
                    try:
                        _fl = cv2.calcOpticalFlowFarneback(prev_small, small, None,
                                                           0.5, 2, 9, 2, 5, 1.1, 0)
                        magnitude = np.hypot(_fl[..., 0], _fl[..., 1])
                        flow_mags.append(float(np.mean(magnitude)))
                        local_speeds.append(_local_speed(prev_small, small, magnitude))
                    except cv2.error:
                        # 不支持光流的解码环境仍可用逐帧亮度、帧差分档。
                        if len(diffs) == 1:
                            logging.getLogger(__name__).debug("Optical flow unavailable: %s", path, exc_info=True)
                prev_small = small
        finally:
            cap.release()
        if full_scan and not expected and read >= 3:
            expected = _verify_frame_count(path, cancelled)
            if not expected or (cancelled is not None and cancelled()):
                # Verification failed. Keep existing tags and scan version.
                return "", False, -1.0, None, {}
        if native_diffs:
            # 超短片或 A/B/A/B 同相采样：比较帧恰好相同，也不能丢掉原始运动。
            if len(diffs) < 2 or np.median(native_diffs) > np.median(diffs):
                diffs = native_diffs
        if read < 3:
            if with_metrics:
                return "", False, -1.0, None, {}
            return ("", False, -1.0, None) if with_coverage else ("", False, -1.0)

        d = np.asarray(diffs, dtype=np.float64)
        diff = float(np.median(d))
        gt19 = float((d > DIFF_HIGH_THRESHOLD).mean())
        # 跳变率来自原始逐帧像素绝对差，包括空间变化，不能等同于亮度闪烁。
        # 用相邻帧对数量 / 帧率 当时长，避免滑轨/长素材因「跳变帧占比低」被漏掉。
        duration_s = (read - 1) / fps
        jump_rate = (float(jump_n) / duration_s) if duration_s > 0 else 0.0
        strobe = jump_n >= GLOBAL_JUMP_MIN_COUNT and jump_rate >= GLOBAL_JUMP_RATE_HIGH
        if diff >= DIFF_HIGH_THRESHOLD or (diff >= DIFF_MID_THRESHOLD and gt19 >= DIFF_HIGH_RATIO):
            motion = DYNAMIC_HIGH
        elif diff >= DIFF_MID_THRESHOLD:
            motion = DYNAMIC_MID
        else:
            motion = DYNAMIC_LOW

        flicker = _rapid_reversals(brights, fps)
        if not flicker and len(brights) >= 20:
            idx = np.linspace(0, len(brights) - 1, 40).astype(int)
            bs = np.asarray([brights[i] for i in idx], dtype=np.float64)
            bd = np.abs(np.diff(bs))
            # 频闪：明显亮度跳变(>15)占比 ≥0.35。真静止素材 1~12 次(占比<0.3)、
            # 明暗呼吸/逐帧闪 19~32 次(占比 0.5+)——0.35 卡在中间。
            if float((bd > 15).mean()) >= 0.35:
                # 慢速呼吸拉长后，在固定 40 点上也会呈现剧烈差异。
                # 保留快速交替或真实陡变，排除仅缓慢升降的亮度曲线。
                native = np.diff(brights)
                signs = np.sign(native[np.abs(native) > 1])
                turns = int(np.count_nonzero(np.diff(signs)))
                flicker = bool(np.any(np.abs(native) > 30) or turns >= 3.0 * duration_s)
        # Legacy role-free result for callers without metrics. The video scan
        # derives its final role-specific tier from the continuous score.
        if flicker:
            motion = DYNAMIC_HIGH
        # ★ 2026-12-01（用户「007.mov 这一个素材一直在闪，为什么判低动态」）：
        #   「整帧亮暗周期性剧变、画面结构不动」的爆闪素材（007：三联灯轮场景与黑场之间
        #   1 秒闪 2 次）——6 个跳变帧的帧差 40~59，但大量静止保持帧只有 5~8，
        #   帧差中位数被拉到 3.6 → 落进低动态；40 点亮度采样的跳变占比 6.7% < 0.35，
        #   也够不到频闪判据。视觉上这种持续爆闪与高动态一致（换池同样按最炸的一类用），
        #   ⇒ 用「全局跳变率(次/秒)」补判，阈值只在 tags_def 定义一次。
        if strobe:
            motion = DYNAMIC_HIGH
        # —— 局部变化 / 闪白脉冲指标（4× 抽样，抗黑底稀释）——
        act90 = float(np.percentile(d, 90)) if d.size >= 8 else diff
        f30 = float(np.median(frac30)) if frac30 else 0.0
        f45 = float(np.median(frac45)) if frac45 else 0.0
        flow75 = float(np.percentile(flow_mags, 75)) if len(flow_mags) >= 8 else -1.0
        # 至少半数比较帧必须存在局部位移，偶发切镜不能提升档位。
        local_speed = float(np.median(local_speeds)) if len(local_speeds) >= 8 else 0.0
        if 12 <= fps <= 240:
            factor = fps / (30.0 * stride)
            local_speed *= factor
            if flow75 > 0:
                flow75 *= factor
        if len(bright_frac) >= 8:
            _bf = np.asarray(bright_frac, dtype=np.float64)
            flash = float((np.abs(np.diff(_bf)) > 0.02).mean())
        else:
            flash = 0.0
        # ★ 2026-11-20.27：`frac45` 只升到中，不再单独升到高。
        #   反例 ST冰屏素材(1)：缓慢匀速旋转的冰屏，8% 像素有强变化（细碎高光），
        #   但粗尺度光流只有 0.46 px/帧 —— 视觉上是慢速，应判中动态。
        #   ⇒ 高动态只认「真实位移速度」（flow75）+ 闪白 + 帧差 p90/中位数。
        #   001(26) flow75=1.1 但 act90=31.7（闪白脉冲）→ 仍高；
        #   红蓝(1) flow75=1.96 → 高；Balls visual flow75=2.2 → 高。
        if flow75 >= 1.70 or act90 >= 30.0 or flash >= 0.20:
            motion = DYNAMIC_HIGH
        elif motion == DYNAMIC_LOW and (f30 >= 0.045 or f45 >= 0.050 or act90 >= 18.0):
            motion = DYNAMIC_MID
        if not with_coverage:
            return motion, flicker, diff
        cov = None
        try:
            vals = [c for c, b in covers if b >= 12.0]
            if not vals:
                vals = [c for c, _b in covers]
            if len(vals) >= 3:
                cov = float(np.percentile(vals, 75))
            elif vals:
                cov = float(max(vals))
        except Exception:                                      # noqa: BLE001
            cov = None
        if expected and read < expected:
            logging.getLogger(__name__).warning(
                "Video analysis decoded %d of %d reported frames: %s", read, expected, path)
        temporal = _temporal_metrics(d, local_speeds, flow_mags, jump_frames,
                                     read, fps, stride)
        metrics = {
            **temporal,
            "missing_frames": max(0, expected - read),
            "diff": float(diff),
            "flicker": bool(flicker),
            "act_p90": float(act90),
            "frac30": float(f30),
            "frac45": float(f45),
            "flash": float(flash),
            "flow75": float(flow75),
            "local_speed": local_speed,
            # 全局亮暗跳变（爆闪）：事件数 / 次/秒 / 是否命中。`motion_from_metrics`
            # 与 `analyze_dynamic` 用同一组值，保证「先算 metrics 再定档」的调用方一致。
            "jump_n": int(jump_n),
            "jump_rate": float(jump_rate),
            "strobe": bool(strobe),
        }
        if with_metrics:
            return motion, flicker, diff, cov, metrics
        return motion, flicker, diff, cov
