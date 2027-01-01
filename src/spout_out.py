# -*- coding: utf-8 -*-
"""Spout 输出：**渲染线程只拷贝+入队，native 提交在专用线程**。

为什么要这个文件（2026-10-29 现场「预览和输出都一卡一卡」）：

    `engine._spout_send()` 原来在 `_tick_locked`（渲染线程）里**同步**调
    `s.sendImage(buf, w, h, ...)`。实测（tools/_probe_spout.py）：

        720p   中位 1.01ms  p95 1.44ms  **max 14327ms**
        1080p  中位 2.04ms  p95 2.77ms  **max   217ms**

    也就是说 `sendImage` 会偶发阻塞到十几秒。它跑在渲染线程里 ⇒ 整个 tick 停住
    ⇒ **预览面板和输出窗口同时冻**，而 GUI 主线程没事（所以 `ui_stall.log` 干净、
    `layer_health.log` 里好几层 age 一起飙）。用户对照"OBS 的 Spout/NDI 输出不卡"
    也正好说明：问题不在 Spout 技术本身，而在**我们用同步调用的方式用它**。

    这与 NDI 那条路的结论完全一样（见 `ndi_out.send_video` 注释里的 14ms 实测），
    NDI 早在 2026-10-08 就改成了"入队 + 专用线程"，Spout 一直漏了。

设计要点：
  · **GL 上下文是线程绑定的**：`SpoutSender()` / `createOpenGL()` 必须和 `sendImage()`
    在同一线程 ⇒ 整个 sender 的生命周期都在发送线程里，渲染线程绝不碰 SDK。
  · 渲染线程只做一次 `bytearray(...)` 拷贝（实测 720p ≈ 1.7ms，max 2.8ms）。
    ⚠ 绝不能用 `bytes(...)`：`sendImage` 的形参要求**可写** buffer（同 NDI 的
      `BufferError: Object is not writable` 坑）。
  · 队列最多保留两帧：发送线程慢的时候丢旧帧，绝不排队积压。
  · 发送线程里的异常只记录、不抛出，由 `last_error()` 交给引擎走既有的
    退避重试（`_output_fail`），**绝不永久停**。
"""
import queue
import threading
import time
import traceback

try:
    from PySide6.QtGui import QImage
except Exception:                                              # noqa: BLE001
    QImage = None


class _TextureUpload:
    """Stage one BGRA frame on the sender's private GL context before playout."""
    def __init__(self):
        import ctypes as ct
        self._gl = gl = ct.WinDLL("opengl32")
        self._id = ct.c_uint()
        self._size = None
        gl.glGenTextures(1, ct.byref(self._id))
        if not self._id.value:
            raise RuntimeError("OpenGL texture allocation failed")
        gl.glBindTexture(0x0DE1, self._id)  # GL_TEXTURE_2D
        for param in (0x2800, 0x2801):  # MAG/MIN_FILTER
            gl.glTexParameteri(0x0DE1, param, 0x2601)  # LINEAR
        gl.glBindTexture(0x0DE1, 0)

    def prepare(self, buf, w, h):
        import ctypes as ct
        import numpy as np
        gl = self._gl
        pixels = np.frombuffer(buf, dtype=np.uint8, count=w*h*4)
        address = ct.c_void_p(pixels.ctypes.data)
        gl.glBindTexture(0x0DE1, self._id)
        try:
            # BGRA / UNSIGNED_BYTE, no channel swap or row reversal on CPU.
            if self._size != (w, h):
                gl.glTexImage2D(0x0DE1, 0, 0x8058, w, h, 0, 0x80E1, 0x1401, address)
                self._size = w, h
            else:
                gl.glTexSubImage2D(0x0DE1, 0, 0, 0, w, h, 0x80E1, 0x1401, address)
        finally:
            gl.glBindTexture(0x0DE1, 0)
        gl.glFlush()
        if gl.glGetError():
            raise RuntimeError("Spout texture upload failed")

    def send(self, sender, width, height):
        return sender.sendTexture(self._id.value, 0x0DE1, width, height, False, 0)

    def close(self):
        import ctypes as ct
        self._gl.glDeleteTextures(1, ct.byref(self._id))


class _FrameClock:
    """A bounded playout delay for real frames. Reset phase after a stall."""
    def __init__(self, live=False):
        self.live = live
        self._dry = 0
        self.deadline = self.period = self.last_start = 0.0

    def sent(self, started, completed):
        self.last_start = started
        if self.live and self.period == 1 / 30:
            # A blocked SDK call may return after the next frame is due.
            # Keep at least 0.55 periods after completion for a 60 Hz receiver.
            self.last_start = max(started, completed - .20 * self.period)

    def delay(self, now, fps, *, backlog=False):
        try:
            fps = float(fps or 0)
        except (ValueError, TypeError):
            fps = 0
        if not 1 <= fps <= 120:
            self.period = 0.0
            return 0.0
        period = 1.0 / fps
        live30 = self.live and fps == 30
        restart = period != self.period or now - self.last_start > 3 * period
        if period != self.period:
            # At 30 Hz leave half a period for upload / GPU scheduling jitter.
            # The two-slot queue can hold the next frame without an overflow.
            self.deadline = now + (1.5 * period if live30 else min(period, 1 / 30))
            self.period = period
            self.last_start = now - period
        elif now > self.deadline + 3 * period:
            # Re-prime after the render processes finish starting up. With
            # exactly matched clocks an empty queue never refills on its own.
            # With a backlog the next frame is already available. Another
            # 50 ms hold would unnecessarily overflow the two-slot queue.
            self.deadline = now + (1.5 * period if live30 and not backlog else 0.)
            # The ideal deadline can fall behind cumulatively even when the
            # previous actual send is recent. Keep its spacing guard in that case.
            if restart or not live30:
                self.last_start = now - period
        # A skipped render can shift arrivals by one or two whole periods
        # without triggering the long-gap reset. With matched clocks the
        # sender would then run empty indefinitely. Refill only after six
        # late arrivals, never while draining queued frames or a slow SDK.
        if (live30 and not restart and not backlog and now - self.last_start > .010
                and self.deadline - now < .017):
            self._dry += 1
            if self._dry == 6:
                self.deadline = now + .040
                self._dry = 0
        else:
            self._dry = 0
        # Recover short slips gradually, with real frames only. Never empty
        # the queue in a burst when two jobs arrive together after a stall.
        target = max(self.deadline, self.last_start + .75 * period)
        if live30 and not restart:
            # Recover lost buffering over several real frames. A fresh 50 ms
            # hold after a short gap doubles the stall. Leave 10 ms for the
            # scheduler and SDK within a 50 ms inter-frame budget.
            target = min(target, self.last_start + .040)
        self.last_start = max(now, target)
        self.deadline += period
        return self.last_start - now


class SpoutOut:
    """Spout 发送端。`send()` 可在渲染线程安全调用（只拷贝+入队）。"""

    def __init__(self, name="EasyRealityAutoVJ", *, in_render_proc=False):
        self.name = str(name or "EasyRealityAutoVJ")
        self._in_render_proc = bool(in_render_proc)
        self._q = queue.Queue(maxsize=2)
        self._dead = False
        self._thr = None
        self._lock = threading.Lock()
        self._err = None            # 最近一次发送线程异常（None = 正常）
        self.send_fps = None
        self._sent = 0              # 成功提交帧数（诊断用）
        self._longest_ms = 0.0      # 单帧 sendImage 最长耗时（诊断用）
        self._size = (0, 0)
        # ★ 2026-11-08（输出偶发卡顿）：**复用发送缓冲**，不再每帧分配 3.7MB bytearray。
        #   每帧新建大 buffer 会持续推高 Python GC/分配压力；Spout 发送线程拿到 GIL 时
        #   偶发一次长时间停顿，渲染线程和执行输出一起卡住。缓冲在渲染线程/发送线程
        #   之间通过队列交接，任意时刻只属于一方，无需加长锁。
        self._free = []
        self._buf_max = 4
        self._buf_cap = 0           # 池内最大缓冲字节数（分辨率变大时允许重新分配）
        self.dropped = 0            # 池忙/太小丢弃的帧数（诊断）

    # ---------------------------------------------------------------- 生命周期
    def start(self):
        if self._thr is not None and self._thr.is_alive():
            return True
        self._thr = threading.Thread(target=self._loop, daemon=True,
                                     name="autovj-spout-send")
        self._thr.start()
        return True

    def close(self):
        self._dead = True
        try:
            while True:
                item = self._q.get_nowait()
                if item is not None and not (QImage is not None
                                             and isinstance(item[0], QImage)):
                    with self._lock:
                        self._free.append(item[0])
        except queue.Empty:
            pass
        try:
            self._q.put_nowait(None)
        except queue.Full:
            pass
        if self._thr is not None:
            self._thr.join(timeout=1.0)
            self._thr = None
        with self._lock:
            self._free.clear()

    # ---------------------------------------------------------------- 渲染线程侧
    def send(self, bits, w, h, bpl=0):
        """渲染线程调用：**只拷贝 + 入队**，绝不接触 SDK。

        `bits`：可读 buffer（通常是 `QImage.bits()`，行序自上而下、BGRA）。
        `bpl`：源行字节数（`QImage.bytesPerLine()`）；0 或等于 w*4 时走整块拷贝。
        """
        w = int(w)
        h = int(h)
        if w <= 0 or h <= 0:
            return False
        # ★ BUG-A（2026-11-10）：已 close 的发送端不能再假装成功。
        #   以前 `close()` 只把 `_dead=True`，`send()` 照样入队并返回 True，
        #   而发送线程 `_loop` 第一句 `while not self._dead` 直接退出
        #   ⇒ 画面永久哑火、调用方毫不知情（OBS 里少一个 sender）。
        if self._dead:
            with self._lock:
                self._err = "sender 已关闭（is_dead）"
            return False
        need = w * 4
        total = need * h
        try:
            mv = memoryview(bits)
        except TypeError:
            return False
        # ⚠ `len(memoryview)` 是**第一维长度**，不是字节数：`QImage.bits()` 给 1 维
        #   （len==字节数），但 numpy 的 (h, w, 4) 视图 len==h ⇒ 用 nbytes 判长度，
        #   再 cast 成字节视图拷贝。用 len() 会让每帧都被长度校验挡掉、一帧都发不出去。
        if mv.nbytes < total:
            return False
        try:
            if mv.ndim != 1 or mv.format != "B" or mv.itemsize != 1:
                mv = mv.cast("B")
        except TypeError:
            pass
        if len(mv) < total:
            return False
        # ★ 复用缓冲（见 __init__ 说明）：优先从 free 池取，池空才分配。
        buf = None
        with self._lock:
            while self._free:
                b = self._free.pop()
                if len(b) == total:
                    buf = b
                    break
                if len(b) > total:
                    buf = b
                    break
            if buf is not None:
                self._buf_cap = max(int(getattr(self, "_buf_cap", 0) or 0), len(buf))
        if buf is None:
            # ★★ 2026-11-10（性能：routes 偶发 271~278ms 尖峰）：
            #   池被发送线程抽干（Spout `sendImage` 偶发阻塞，项目里量到过 14s）⇒
            #   以前这里**每帧新分配 10.8MB**（3000×900×4），在渲染线程上造成尖峰。
            #   现在池空时丢这一帧；但**分辨率变大**（total > 池容量）必须允许重新分配，
            #   否则 720p→1080p 后会永久丢帧。
            #   ⚠ 不能 `return False`：引擎把它当发送失败 ⇒ 触发 1s→30s 退避 + 关闭重建，
            #     会把"丢一帧"放大成"停发几秒"。这里返回 True 并在 `dropped` 里计数。
            if total <= int(getattr(self, "_buf_cap", 0) or 0):
                self.dropped = int(getattr(self, "dropped", 0)) + 1
                self._size = (w, h)
                return True
            self._buf_cap = total
            buf = bytearray(total)
        # 拷贝：`bits` 是画布的活动视图，渲染线程下一帧就会覆写（同 NDI 的坑）
        if bpl and bpl != need:
            for y in range(h):
                s = y * bpl
                buf[y * need:(y + 1) * need] = mv[s:s + need]
        else:
            buf[:total] = mv[:total]
        self._size = (w, h)
        self.start()
        # 只保留最新帧：满了就丢掉旧的（旧缓冲立即回收，绝不泄漏）
        try:
            self._q.put_nowait((buf, w, h))
        except queue.Full:
            try:
                old = self._q.get_nowait()
                if old is not None:
                    self.dropped += 1
                if old is not None and not (QImage is not None
                                            and isinstance(old[0], QImage)):
                    with self._lock:
                        self._free.append(old[0])
            except queue.Empty:
                pass
            try:
                self._q.put_nowait((buf, w, h))
            except queue.Full:
                self.dropped += 1
                with self._lock:
                    self._free.append(buf)
        return True

    def is_dead(self):
        """发送端是否已被 close（close 后 send 永久失败，必须由调用方重建）。"""
        return bool(self._dead)

    def send_image(self, img):
        """渲染线程调用：**只入队一个 QImage 引用**（不拷贝、不转格式）。

        ★ 2026-11-25（用户：开 NDI+Spout 掉到 20 帧）：
          旧 `send()` 要在渲染线程做两次整帧操作 ——
            ① 若画布是直通 ARGB32：`convertToFormat(Premultiplied)`（1080p ~1.2ms）
            ② 拷进发送缓冲（1080p ~1.4ms）
          多一路 NDI 又各做一遍，两路合计 ~5ms/帧，正好把 30fps 顶到 20fps。
          现在引擎只做**一次**私有快照，NDI / Spout **共用同一张 QImage**；
          发送线程直接读它的 `constBits()`（只读，不修改），渲染线程零拷贝入队。

        Qt 画布用隐式共享快照，外部缓冲仍须由调用方保证发送期间不被覆写。
        """
        if self._dead:
            with self._lock:
                self._err = "sender 已关闭（is_dead）"
            return False
        if img is None or img.isNull():
            return False
        try:
            w, h = int(img.width()), int(img.height())
            if w <= 0 or h <= 0:
                return False
            self._size = (w, h)
            self.start()
            try:
                self._q.put_nowait((QImage(img), w, h))
            except queue.Full:
                try:
                    old = self._q.get_nowait()
                    if old is not None:
                        self.dropped += 1
                    if old is not None and not isinstance(old[0], QImage):
                        with self._lock:
                            self._free.append(old[0])
                except queue.Empty:
                    pass
                try:
                    self._q.put_nowait((QImage(img), w, h))
                except queue.Full:
                    self.dropped += 1
            return True
        except Exception as e:                                     # noqa: BLE001
            with self._lock:
                self._err = str(e)[:160]
            return False

    def last_error(self):
        """返回最近一次发送线程异常（字符串）；None = 正常。取走即清。"""
        with self._lock:
            e = self._err
            self._err = None
        return e

    def stats(self):
        with self._lock:
            return {"sent": self._sent, "longest_ms": self._longest_ms,
                    "size": self._size, "dropped": int(getattr(self, "dropped", 0) or 0)}

    # ---------------------------------------------------------------- 发送线程
    def _loop(self):
        try:
            from SpoutGL import SpoutSender
            from SpoutGL.enums import GL_BGRA_EXT
        except Exception:                                          # noqa: BLE001
            with self._lock:
                self._err = "SpoutGL 不可导入：%s" % traceback.format_exc(limit=1)
            return
        s = upload = None
        try:
            s = SpoutSender()
            s.setSenderName(self.name)
            # ★ createOpenGL 必须在本线程：GL 上下文线程绑定（实测专用线程可行）
            s.createOpenGL()
            # 主进程内保持 NORMAL(0) 防止抢占 GUI 主线程；独立渲染子进程内最多 ABOVE_NORMAL(1)。
            from output_thread_priority import set_current_priority
            set_current_priority(1 if self._in_render_proc else 0)
            # 解除 30fps 硬编码限制：所有帧率均优先使用 _TextureUpload + sendTexture，
            # 失败时自动回退 sendImage。
            if hasattr(s, "sendTexture"):
                try:
                    upload = _TextureUpload()
                except (AttributeError, OSError, RuntimeError):
                    pass
            clock = _FrameClock(live=True)
            failed = 0
            while not self._dead:
                try:
                    item = self._q.get(timeout=0.2)
                except queue.Empty:
                    continue
                if item is None:
                    break
                # Absorb producer jitter in the sender, never block the renderer.
                # Each deadline consumes a real frame; never replay stale images.
                now = time.perf_counter()
                deadline = now + clock.delay(now, self.send_fps, backlog=not self._q.empty())
                buf, w, h = item
                is_img = QImage is not None and isinstance(buf, QImage)
                try:
                    pixels = buf
                    if is_img:
                        img = buf
                        if img.format() == QImage.Format_ARGB32:
                            img = img.convertToFormat(QImage.Format_ARGB32_Premultiplied)
                        pixels = memoryview(img.constBits())
                    if upload is not None:
                        try:
                            upload.prepare(pixels, w, h)
                        except Exception:
                            upload.close()
                            upload = None
                    delay = deadline - time.perf_counter()
                    if delay > 0:
                        time.sleep(delay)
                    if self._dead:
                        break
                    t0 = time.perf_counter()
                    if upload is not None:
                        try:
                            sent = upload.send(s, w, h)
                        except Exception:
                            sent = False
                        if sent is False:
                            upload.close()
                            upload = None
                    if upload is None:
                        sent = s.sendImage(pixels, int(w), int(h), GL_BGRA_EXT, False, 0)
                    pixels = None
                finally:
                    # 缓冲交还给渲染线程复用（限制上限，分辨率切换时旧尺寸自然淘汰）
                    # QImage 快照不归池管：发送线程用完直接丢引用即可。
                    if not is_img:
                        with self._lock:
                            if len(self._free) < self._buf_max:
                                self._free.append(buf)
                # Release pooled QImage references before waiting on the next deadline.
                item = img = buf = None
                completed = time.perf_counter()
                clock.sent(t0, completed)
                dt = (completed - t0) * 1000
                if sent is False:
                    # Creating/resizing a shared texture can take multiple calls.
                    # Keep the GL context alive and never count a rejected frame.
                    failed += 1
                    if failed < 8:
                        continue
                    raise RuntimeError("Spout sendImage failed on eight consecutive frames")
                failed = 0
                with self._lock:
                    self._err = ""
                    self._sent += 1
                    if dt > self._longest_ms:
                        self._longest_ms = dt
        except Exception:                                          # noqa: BLE001
            with self._lock:
                self._err = traceback.format_exc()
        finally:
            if upload is not None:
                try:
                    upload.close()
                except Exception:
                    pass
            if s is not None:
                try:
                    s.releaseSender()
                except Exception:                                  # noqa: BLE001
                    pass
