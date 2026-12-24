# -*- coding: utf-8 -*-
"""离线 BPM 锚点：把最近 N 秒音频交给离线两级细扫，给素材倍速一个可信的参照。

★★★ 为什么必须有这个（2026-11-02 现场取证，OBS 录像 22:20–23:10）：

  那段是 Funkot，实际 **190 BPM**，实时的自相关估计器在现场粒度下锁到
  **125.5**（偶尔 95.5），素材倍速因此只有 0.75~0.98×（应为 1.48×），
  用户现场感受就是「素材速度没跟上来」。

  根因不是参数没调好，是**信号本身不够**：
    · 现场 `block=1323`（ToDesk 虚拟声卡 441×3）⇒ 33.3 帧/秒；
    · 190 BPM 的周期 = 10.53 帧，落在整数格 10/11 之间，`acn` 被摊薄到 0.158/0.194；
    · 而 4/4 的 kick 只在 1、3 拍响 ⇒ 自相关最强的周期是 **2 拍**（95 BPM），
      实测 kick 分支 score=0.967、全频 2.149，**两条都指向 lag=21（95.2）**。
  ⇒ 任何「谐波/相对强度」判据都救不回来（125.5 的峰 0.428 就是比 190 的 0.2 强）。

  而离线的 `beatgrid.analyze_bpm_only`（全频 onset + 两级细扫 + 网格集中度）
  在同一段音频上稳定给 **190.1**（连续 300 次一次没跳）。
  ⇒ 让它当**锚点**驱动「素材播放倍速」。高于 200 BPM 的锚点经新鲜度与
    谐波一致性检查后，也可纠正实时估计器的半速锁定和拍钟（见 audio_engine）。

★ 设计约束（用户 2026-11-02 追问性能/泄漏后定的）：
  · 启动使用有限的短窗确认，随后按需分析并保留长窗口及稳态兜底校准；
  · 单发：上一轮没跑完就跳过，绝不排队（避免 CPU 紧张时堆积）；
  · 任何异常只记账，**绝不退出线程**（一次失败 ≠ 永久失效）；
  · 采集线程只做一次 `mean` + 环形缓冲写（~几微秒），分析全在本线程；
  · 实测代价：30 秒窗单次 ~76ms、每 20 秒一次 = 0.38% 单核；
    300 次循环 RSS +2MB（无泄漏）；CPU 89% 时耗时涨到 ~100ms、音频线程抖动 4.2ms。
"""

import threading
import time

import numpy as np


class BpmAnchor(threading.Thread):
    """后台线程：按需把最近 `win_sec` 秒音频跑一次离线 BPM，结果写 `state.bpm_anchor`。"""

    def __init__(self, state, sr=44100, win_sec=30.0, tick=0.5,
                 min_gap=6.0, max_gap=45.0, base_dir=None, name="BpmAnchor"):
        super().__init__(name=name, daemon=True)
        self.state = state
        self.sr = int(sr)
        self.win_sec = float(win_sec)
        self.tick = float(tick)
        self.min_gap = float(min_gap)     # 两次分析的最小间隔（防抖）
        # ★ 2026-11-02 真机踩到：第一次触发时缓冲区只攒了 24 秒（不到 30），
        #   而 `analyze_bpm_only` 在 20~24 秒窗口上给 **152**、30 秒给 **190**
        #   —— 窗口不够会把结果算成另一个值，而且之后"实时==锚点"就不再触发，错值会一直挂着。
        #   ⇒ ① 攒够 95% 才分析；② 兜底间隔从 120s 降到 45s（45s×76ms = 0.17% CPU）。
        self.max_gap = float(max_gap)     # 兜底：再稳也每隔这么久校准一次
        self.base_dir = base_dir

        self._cap = max(1, int(self.sr * (self.win_sec + 2.0)))
        self._buf = np.zeros(self._cap, dtype=np.float32)
        self._pos = 0
        self._filled = 0
        self._epoch = state.analysis_epoch
        self._preview_stage = 0
        self._preview_sec = 0.0
        self._full_done = False
        self._lk = threading.Lock()       # 只护「写」与「取快照」，持锁时间是微秒级

        self._stop = threading.Event()
        self._last_t = 0.0                # 上次成功分析的墙钟
        self._last_req = 0.0
        self._follow_last_t = 0.0
        self.runs = 0                     # 成功次数（诊断）
        self.last_error = ""              # 最近一次异常（诊断）
        self.last_bpm = 0.0

    # ------------------------------------------------------------------ 采集侧
    def feed(self, chunk):
        """采集线程调用：单声道化后写入环形缓冲。**只做拷贝，不做任何计算**。"""
        try:
            a = np.asarray(chunk, dtype=np.float32)
            if a.ndim > 1:
                a = a.mean(axis=1)        # ★ 左右平均：与建库/指纹同一个口径
            a = a.ravel()
            n = len(a)
            if n <= 0:
                return
            with self._lk:
                epoch = self.state.analysis_epoch
                if epoch != self._epoch:
                    self._epoch = epoch
                    self._pos = self._filled = 0
                    self._last_t = self._last_req = 0.0
                    self._follow_last_t = 0.0
                    self._preview_stage = 0
                    self._full_done = False
                if self.state.silent_sec >= 3.0:
                    return  # Do not fill a fresh playback window with stopped audio.
                if n >= self._cap:
                    self._buf[:] = a[-self._cap:]
                    self._pos = 0
                    self._filled = self._cap
                    return
                p = self._pos
                end = p + n
                if end <= self._cap:
                    self._buf[p:end] = a
                else:
                    k = self._cap - p
                    self._buf[p:] = a[:k]
                    self._buf[:n - k] = a[k:]
                self._pos = end % self._cap
                self._filled = min(self._cap, self._filled + n)
        except Exception as e:                                    # noqa: BLE001
            self.last_error = "feed: %s" % e

    def _snapshot(self, n):
        with self._lk:
            n = int(min(n, self._filled))
            if n <= 0:
                return np.zeros(0, dtype=np.float32)
            start = (self._pos - n) % self._cap
            if start + n <= self._cap:
                return self._buf[start:start + n].copy()          # ★ 必须拷贝（跨线程）
            k = self._cap - start
            out = np.empty(n, dtype=np.float32)
            out[:k] = self._buf[start:]
            out[k:] = self._buf[:n - k]
            return out

    # ------------------------------------------------------------------ 触发
    def request(self, now=None):
        """外部请求一次分析（换歌 / 实时值明显不对时由 `_Analyzer` 打标记）。"""
        try:
            self.state.anchor_req = float(now if now is not None else time.time())
        except Exception:                                         # noqa: BLE001
            pass

    def _due(self, now_wall):
        st = self.state
        if st.analysis_epoch != self._epoch or st.silent_sec >= 3.0:
            return False, ""
        req = float(getattr(st, "anchor_req", 0.0) or 0.0)
        # ★ 必须接近满窗（95%）：短窗会算出另一个 BPM（实测 20s→152 / 30s→190）
        ready = self._filled >= int(self.win_sec * self.sr * 0.95)
        if not ready:
            stages = (8.0, 12.0, 20.0)
            if (self._preview_stage < len(stages)
                    and stages[self._preview_stage] < self.win_sec
                    and self._filled >= stages[self._preview_stage] * self.sr
                    and (self._last_t <= 0 or now_wall - self._last_t >= self.min_gap)):
                self._preview_sec = stages[self._preview_stage]
                self._preview_stage += 1
                return True, "preview"
            return False, ""
        if not self._full_done and (self._last_t <= 0 or now_wall - self._last_t >= self.min_gap):
            return True, "full"
        if req > self._last_req:
            if (now_wall - self._last_t) < self.min_gap:
                return False, ""           # 防抖：刚跑过就等一等
            self._last_req = req
            return True, "req"
        if self._last_t <= 0:
            return True, "first"
        if (now_wall - self._last_t) >= self.max_gap:
            return True, "max_gap"
        return False, ""

    # ------------------------------------------------------------------ 分析
    def follow_due(self, now_wall):
        st = self.state
        return (st.analysis_epoch == self._epoch and st.bpm_locked and st.silent_sec < 3
                and self._filled >= 6*self.sr
                and (now_wall < self._follow_last_t or now_wall-self._follow_last_t >= 2.0)
                and time.perf_counter()-st.tempo_pulse_at > 2.5)

    def follow_once(self):
        """A bounded local scan in this worker; never run in the capture thread."""
        import beatgrid as BG
        from tempo_follow import grid_tempo

        self._follow_last_t = time.time()
        st, epoch = self.state, self._epoch
        sid = st.recognized_song_id
        if epoch != st.analysis_epoch or not st.bpm_locked or st.silent_sec >= 3:
            return 0.0
        snap = self._snapshot(int(6*self.sr))
        if len(snap) < int(6*self.sr):
            return 0.0
        mono, _ = BG.resample(snap, self.sr, BG.SR_TARGET)
        bpm = grid_tempo(BG.features(mono, BG.SR_TARGET), st.bpm)
        if not st.lock.acquire(timeout=.2):
            self.last_error = "follow_publish_lock_timeout"
            return 0.0
        try:
            if (self._stop.is_set() or epoch != st.analysis_epoch
                    or sid != st.recognized_song_id or not st.bpm_locked):
                return 0.0
            st.tempo_observation = (bpm, time.perf_counter())
        finally:
            st.lock.release()
        return bpm

    def analyze_once(self, *, preview=False):
        """跑一次（同步，供测试直接调用）。返回 bpm 或 0。"""
        import beatgrid as BG

        song_id = getattr(self.state, "recognized_song_id", -1)
        epoch = self._epoch
        if epoch != self.state.analysis_epoch:
            self.last_error = "analysis_cancelled"
            return 0.0
        window_sec = self._preview_sec if preview else self.win_sec
        snap = self._snapshot(int(window_sec * self.sr))
        # ★ 同上：窗口不足 90% 一律不算（宁可不给，也不给一个窗口不够的错值）
        if window_sec <= 0 or len(snap) < int(window_sec * self.sr * 0.9):
            self.last_error = "window_short: %.1fs" % (len(snap) / float(self.sr))
            return 0.0
        m22, _sr = BG.resample(snap, self.sr, BG.SR_TARGET)       # ⚠ 返回元组
        if preview:
            # Short windows only publish independently supported fast pulses;
            # the known ambiguous 190 BPM case still needs the full window.
            f = BG.features(m22, BG.SR_TARGET)
            peaks = BG.scan_bpm(f, BG.onset_env(f, "mix"), topk=8)
            bpm = float(BG.fast_feature_bpm(f, peaks) or 0.0)
        else:
            bpm = float(BG.analyze_bpm_only(m22, BG.SR_TARGET) or 0.0)
        now = time.time()
        if not (BG.BPM_MIN <= bpm <= BG.BPM_MAX):
            self.last_error = "out_of_range: %.1f" % bpm
            return 0.0
        try:
            live = float(getattr(self.state, "bpm", 0.0) or 0.0)
        except (TypeError, ValueError):
            live = 0.0
        if not self.state.lock.acquire(timeout=.2):
            self.last_error = "publish_lock_timeout"
            return 0.0
        try:
            if (self._stop.is_set() or epoch != self.state.analysis_epoch
                    or song_id != getattr(self.state, "recognized_song_id", -1)):
                self.last_error = "analysis_cancelled"
                return 0.0
            self.state.bpm_anchor = bpm
            self.state.bpm_anchor_t = now
        finally:
            self.state.lock.release()
        self.last_bpm = bpm
        if not preview:
            self._full_done = True
        self.runs += 1
        self._last_t = now
        self.last_error = ""
        # 取证一行（现场可 grep；失败绝不影响主流程）
        try:
            from energy_log import log_capture_event
            log_capture_event(
                "[BPM] 锚点 %.1f（实时 %.1f，比值 %.2f）第%d次"
                % (bpm, live, (live / bpm) if bpm > 0 else 0.0, self.runs),
                base_dir=self.base_dir)
        except Exception:                                         # noqa: BLE001
            pass
        return bpm

    # ------------------------------------------------------------------ 线程
    def stop(self):
        self._stop.set()

    def run(self):
        # 预热：第一次调用要建 FFT 计划 / 导入路径，别让现场第一次真用付这个钱
        try:
            import beatgrid as BG
            BG.analyze_bpm_only(np.zeros(int(3 * BG.SR_TARGET), dtype=np.float32),
                                BG.SR_TARGET)
        except Exception:                                         # noqa: BLE001
            pass
        while not self._stop.wait(self.tick):
            try:
                if self.follow_due(time.time()):
                    self.follow_once()
                good, why = self._due(time.time())
                if not good:
                    continue
                self.analyze_once(preview=(why == "preview"))
            except Exception as e:                                # noqa: BLE001
                # ★ 绝不能退出：一次失败只是这一轮没更新（铁律 0）
                self.last_error = "%s: %s" % (type(e).__name__, e)
