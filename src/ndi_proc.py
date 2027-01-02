# -*- coding: utf-8 -*-
"""Out-of-process NDI video/audio sender.

Isolates cyndilib and Processing.NDI.Lib.x64.dll (SpeedHQ software encoding and
native SDK calls) inside a dedicated child process (`AVJ-ndi-proc`) so NDI never
contends for the main process Python GIL or starves the Qt GUI thread.

Video pixels travel across a 3-slot SharedMemory ring written with GIL-releasing
`shm_memmove`; the control Pipe carries only lightweight metadata tuples. Audio
PCM chunks (~38 KB / 100 ms) travel over a dedicated bounded non-blocking relay
so audio capture is never backpressured.

The child worker is strictly Qt-free (never imports PySide6 / Qt).
"""
from __future__ import annotations

from collections import deque
import multiprocessing as mp
from multiprocessing import shared_memory
import os
import sys
import threading
import time
import uuid

import numpy as np

from gpu_frame_transport import shm_memmove
import ndi_out as _ndi_mod

_ORIG_NDI_CLS = _ndi_mod.NDIOutput

_SHM_SLOTS = 3
_SHM_TAG = "shm"
_RAW_TAG = "raw"
_INIT_TAG = "init"
_STOP_TAG = "stop"
_AUDIO_Q_MAX = 32
_ACK_TIMEOUT_SEC = 10.0


class _ShmRing:
    """3-slot SharedMemory ring owned by the parent video relay thread."""

    def __init__(self):
        self._slots = [None] * _SHM_SLOTS
        self._sizes = [0] * _SHM_SLOTS
        self._next = 0
        self._gen = 0
        self._run = "%d_%s" % (os.getpid(), uuid.uuid4().hex[:8])

    def write(self, payload, need):
        idx = self._next
        self._next = (idx + 1) % _SHM_SLOTS
        shm = self._slots[idx]
        if shm is None or self._sizes[idx] < need:
            if shm is not None:
                try:
                    shm.close()
                    shm.unlink()
                except Exception:                              # noqa: BLE001
                    pass
                self._slots[idx] = None
                self._sizes[idx] = 0
            self._gen += 1
            name = "avj_ndi_%s_%d_%d" % (self._run, idx, self._gen)
            shm = shared_memory.SharedMemory(create=True, size=need, name=name)
            self._slots[idx] = shm
            self._sizes[idx] = shm.size
        src_arr = np.frombuffer(payload, dtype=np.uint8, count=need)
        dst_arr = np.frombuffer(shm.buf, dtype=np.uint8, count=need)
        shm_memmove(dst_arr.ctypes.data, src_arr.ctypes.data, need)
        del src_arr, dst_arr
        return idx, shm.name

    def close(self):
        for idx, shm in enumerate(self._slots):
            if shm is not None:
                try:
                    shm.close()
                    shm.unlink()
                except Exception:                              # noqa: BLE001
                    pass
                self._slots[idx] = None
                self._sizes[idx] = 0


def _ndi_worker(video_conn, audio_conn, name, enable_audio=False):
    """Spawned child entry point. Must remain top-level picklable and Qt-free."""
    try:
        from diagnostic_privacy import protect_console
        protect_console()
    except Exception:                                          # noqa: BLE001
        pass
    try:
        from output_thread_priority import set_current_priority
        set_current_priority(0)
    except Exception:                                          # noqa: BLE001
        pass

    from ndi_out import NDIOutput

    audio_on = bool(enable_audio and audio_conn is not None)
    ndi = NDIOutput(name, in_child_proc=True, enable_audio=audio_on)
    stop_evt = threading.Event()
    shms = {}
    shm_order = []
    pack_buf = None
    pack_cap = 0
    audio_thr = None

    if audio_on:
        def _audio_loop():
            try:
                while not stop_evt.is_set():
                    if not audio_conn.poll(0.1):
                        continue
                    msg = audio_conn.recv()
                    if msg is None:
                        break
                    pcm_bytes, n_frames, n_ch, sr = msg
                    if n_frames <= 0 or n_ch <= 0:
                        continue
                    arr = np.frombuffer(pcm_bytes, dtype=np.float32)
                    need = int(n_frames) * int(n_ch)
                    if arr.size < need:
                        continue
                    ndi.feed_audio(arr[:need].reshape(int(n_frames), int(n_ch)), sr)
            except (EOFError, BrokenPipeError, OSError):
                pass
            except Exception:                                  # noqa: BLE001
                pass

        audio_thr = threading.Thread(
            target=_audio_loop, daemon=True, name="avj-ndi-child-audio")
        audio_thr.start()

    def _open_shm(shm_name, size):
        shm = shms.get(shm_name)
        if shm is None or shm.size < size:
            if shm is not None:
                try:
                    shm.close()
                except Exception:                              # noqa: BLE001
                    pass
            shm = shared_memory.SharedMemory(name=shm_name)
            shms[shm_name] = shm
            shm_order.append(shm_name)
            while len(shm_order) > _SHM_SLOTS + 1:
                old_name = shm_order.pop(0)
                if old_name != shm_name:
                    old_shm = shms.pop(old_name, None)
                    if old_shm is not None:
                        try:
                            old_shm.close()
                        except Exception:                      # noqa: BLE001
                            pass
        return shm

    def _pack_rows(src_mv, w, h, bpl):
        nonlocal pack_buf, pack_cap
        row_bytes = w * 4
        need = row_bytes * h
        if pack_buf is None or pack_cap != need:
            pack_buf = bytearray(need)
            pack_cap = need
        for y in range(h):
            s = y * bpl
            pack_buf[y * row_bytes:(y + 1) * row_bytes] = src_mv[s:s + row_bytes]
        return pack_buf

    try:
        while True:
            hdr = video_conn.recv()
            if hdr is None:
                break
            tag = hdr[0] if isinstance(hdr, tuple) and hdr else None
            if tag == _STOP_TAG:
                break
            if tag == _INIT_TAG:
                _, w, h = hdr
                ok = bool(ndi._ensure(int(w), int(h)))
                video_conn.send(("init_ack", ok, ndi.last_error(), ndi.stats()))
                continue
            if tag == _SHM_TAG:
                _, w, h, bpl, shm_name, size, _seq = hdr
                w, h, bpl, size = int(w), int(h), int(bpl), int(size)
                if size <= 0 or size != bpl * h:
                    raise ValueError("Invalid NDI SHM frame length")
                shm = _open_shm(shm_name, size)
                mv = memoryview(shm.buf)[:size]
                try:
                    if bpl == w * 4:
                        ndi.send_video(mv, w, h)
                    else:
                        ndi.send_video(_pack_rows(mv, w, h, bpl), w, h)
                finally:
                    mv.release()
            elif tag == _RAW_TAG:
                _, w, h, bpl = hdr
                w, h, bpl = int(w), int(h), int(bpl)
                data = video_conn.recv_bytes()
                if len(data) != bpl * h:
                    raise ValueError("Invalid NDI raw frame length")
                mv = memoryview(data)
                try:
                    if bpl == w * 4:
                        ndi.send_video(mv, w, h)
                    else:
                        ndi.send_video(_pack_rows(mv, w, h, bpl), w, h)
                finally:
                    mv.release()
            else:
                continue
            video_conn.send(("ack", ndi.last_error(), ndi.stats()))
    except (EOFError, BrokenPipeError, OSError):
        pass
    except Exception as exc:                                   # noqa: BLE001
        try:
            video_conn.send(("ack", "%s: %s" % (type(exc).__name__, str(exc)[:140]),
                             ndi.stats()))
        except Exception:                                      # noqa: BLE001
            pass
    finally:
        stop_evt.set()
        if audio_conn is not None:
            try:
                audio_conn.close()
            except Exception:                                  # noqa: BLE001
                pass
        try:
            video_conn.close()
        except Exception:                                      # noqa: BLE001
            pass
        if audio_thr is not None:
            try:
                audio_thr.join(timeout=0.5)
            except Exception:                                  # noqa: BLE001
                pass
        try:
            ndi.close()
        except Exception:                                      # noqa: BLE001
            pass
        for shm in list(shms.values()):
            try:
                shm.close()
            except Exception:                                  # noqa: BLE001
                pass
        shms.clear()


_DEFAULT_NDI_WORKER = _ndi_worker


class NdiProcOutput:
    """Drop-in out-of-process NDI sender mirroring `ndi_out.NDIOutput`."""

    def __init__(self, name="EasyRealityAutoVJ", *, enable_audio=False):
        self.name = str(name or "EasyRealityAutoVJ")
        self._enable_audio = bool(enable_audio)
        self.enabled = False
        self._inited = False
        self._w = None
        self._h = None
        self._fps = 60
        self._last_err = ""
        self._audio_sr = 48000
        self._vsend_ok = 0
        self._dropped = 0
        self._audio_ok = 0
        self._audio_dropped = 0
        self._vsend_block_ms = 0.0
        self._stats = {
            "sent": 0, "dropped": 0, "size": (0, 0),
            "block_ms": 0.0, "audio_ok": 0, "audio_dropped": 0,
        }
        self._vstop = False
        self._lock = threading.Lock()
        self._vcv = threading.Condition()
        self._vq = None
        self._vbuf_pool = _ndi_mod._BytePool(2)
        self._aq = deque(maxlen=_AUDIO_Q_MAX)
        self._acv = threading.Condition()
        self._child = None
        self._vparent = None
        self._aparent = None
        self._vrelay = None
        self._arelay = None
        self._ring = None
        self._seq = 0
        self._fallback = None

    # ---- Compatibility properties ----
    @property
    def width(self):
        return self._w or 0

    @property
    def height(self):
        return self._h or 0

    @property
    def fps(self):
        return self._fps

    @property
    def is_open(self):
        if self._fallback is not None:
            return bool(self._fallback.enabled and not self._fallback.is_dead())
        return bool(self.enabled and not self._vstop)

    def is_dead(self):
        if self._fallback is not None:
            return self._fallback.is_dead()
        return bool(self._vstop)

    def last_error(self):
        if self._fallback is not None:
            return self._fallback.last_error()
        e = str(getattr(self, "_last_err", "") or "")
        if e:
            self._last_err = ""
            return e
        return None

    def stats(self):
        if self._fallback is not None:
            return self._fallback.stats()
        st = dict(self._stats)
        st["dropped"] = int(st.get("dropped", 0)) + int(self._dropped)
        return st

    def reset_stats(self):
        if self._fallback is not None:
            return self._fallback.reset_stats()
        self._vsend_ok = 0
        self._dropped = 0
        self._audio_ok = 0
        self._audio_dropped = 0
        self._vsend_block_ms = 0.0
        self._stats = {
            "sent": 0, "dropped": 0, "size": (self._w or 0, self._h or 0),
            "block_ms": 0.0, "audio_ok": 0, "audio_dropped": 0,
        }

    # ---- Lifecycle & fallback ----
    def _activate_fallback(self, reason, w=None, h=None):
        self._teardown_child()
        try:
            fb = _ORIG_NDI_CLS(
                self.name, in_child_proc=False, enable_audio=self._enable_audio)
            self._fallback = fb
            if w is not None and h is not None:
                ok = fb._ensure(int(w), int(h))
                self.enabled = bool(ok)
                self._w, self._h = fb._w, fb._h
                self._inited = True
                return ok
            return True
        except Exception as exc:                               # noqa: BLE001
            self._last_err = "%s; fallback failed: %s" % (reason, str(exc)[:120])
            self.enabled = False
            return False

    def _start_child_locked(self):
        if self._child is not None and self._child.is_alive():
            return True
        self._teardown_child()
        ctx = mp.get_context("spawn")
        vparent, vremote = ctx.Pipe()
        # 仅在显式开启 NDI 音频时才建立单向音频管道与转发线程，纯视频模式省 2 线程 + 1 对管道。
        aremote = aparent = None
        if self._enable_audio:
            aremote, aparent = ctx.Pipe(duplex=False)
        try:
            ring = _ShmRing()
            child = ctx.Process(
                target=_ndi_worker,
                args=(vremote, aremote, self.name, bool(self._enable_audio)),
                name="AVJ-ndi-proc",
                daemon=True,
            )
            child.start()
        except Exception:
            for c in (vparent, vremote, aparent, aremote):
                if c is None:
                    continue
                try:
                    c.close()
                except Exception:                              # noqa: BLE001
                    pass
            raise
        try:
            vremote.close()
        except Exception:                                      # noqa: BLE001
            pass
        if aremote is not None:
            try:
                aremote.close()
            except Exception:                                  # noqa: BLE001
                pass
        self._child = child
        self._vparent = vparent
        self._aparent = aparent
        self._ring = ring
        self._vstop = False
        self._vrelay = threading.Thread(
            target=self._video_relay_loop, daemon=True, name="AVJ-ndi-relay")
        self._vrelay.start()
        if self._enable_audio and aparent is not None:
            self._arelay = threading.Thread(
                target=self._audio_relay_loop, daemon=True, name="AVJ-ndi-audio-relay")
            self._arelay.start()
        else:
            self._arelay = None
        return True

    def open(self, w=None, h=None, enable_audio=None):
        if enable_audio is not None:
            want = bool(enable_audio)
            if want != self._enable_audio:
                self._enable_audio = want
                if self._fallback is not None:
                    self._fallback.open(w, h, enable_audio=want)
                elif self._inited:
                    self.close()
                    self._vstop = False
        return self._ensure(w, h)

    def _ensure(self, w=None, h=None):
        if self._fallback is not None:
            ok = self._fallback._ensure(w, h)
            self.enabled = bool(self._fallback.enabled)
            self._w, self._h = self._fallback._w, self._fallback._h
            return ok
        if self._vstop:
            return False
        if self._inited and self.enabled and (
                w is None or (self._w == int(w) and self._h == int(h))):
            if self._child is not None and self._child.is_alive():
                return True
        if w is None or h is None:
            return False
        w, h = int(w), int(h)
        if w <= 0 or h <= 0:
            return False
        with self._lock:
            if self._fallback is not None:
                ok = self._fallback._ensure(w, h)
                self.enabled = bool(self._fallback.enabled)
                self._w, self._h = self._fallback._w, self._fallback._h
                return ok
            if (self._inited and self.enabled and self._w == w and self._h == h
                    and self._child is not None and self._child.is_alive()):
                return True
            try:
                self._start_child_locked()
            except Exception as exc:                           # noqa: BLE001
                return self._activate_fallback("child start failed: %s" % exc, w, h)
            self._inited = True
            self._w = w
            self._h = h
            self.enabled = True
            self._last_err = ""
            try:
                self._vbuf_pool.prealloc(w * h * 4)
            except Exception:                                  # noqa: BLE001
                pass
            return True

    # ---- Video send (engine thread: O(1) enqueue, zero SDK/Pipe calls) ----
    def send_video(self, bgra, w, h):
        if self._fallback is not None:
            return self._fallback.send_video(bgra, w, h)
        if self._vstop:
            return
        w, h = int(w), int(h)
        if not self._ensure(w, h):
            return
        if self._fallback is not None:
            return self._fallback.send_video(bgra, w, h)
        try:
            need = w * h * 4
            mv = memoryview(bgra)
            if mv.nbytes != need:
                self._last_err = "帧数据 %d 字节 != 期望 %d" % (mv.nbytes, need)
                return
            if mv.ndim != 1 or mv.format != "B":
                mv = mv.cast("B")
            try:
                snap = self._vbuf_pool.acquire(need)
                snap[:] = mv
            except Exception:                                  # noqa: BLE001
                snap = bytearray(mv)
            _old = None
            with self._vcv:
                _old = self._vq
                self._vq = (snap, w, h, w * 4, False)
                self._vcv.notify()
            if _old is not None and not _old[4]:
                self._vbuf_pool.release(_old[0])
        except Exception as exc:                               # noqa: BLE001
            self._last_err = str(exc)[:160]

    def send_image(self, img):
        if self._fallback is not None:
            return self._fallback.send_image(img)
        if self._vstop or img is None or img.isNull():
            return
        w, h = int(img.width()), int(img.height())
        if w <= 0 or h <= 0:
            return
        if not self._ensure(w, h):
            return
        if self._fallback is not None:
            return self._fallback.send_image(img)
        try:
            QImage = _ndi_mod._get_qimage_cls()
            snap_img = QImage(img) if QImage is not None else img
            _old = None
            with self._vcv:
                _old = self._vq
                self._vq = (snap_img, w, h, int(img.bytesPerLine()), True)
                self._vcv.notify()
            if _old is not None and not _old[4]:
                self._vbuf_pool.release(_old[0])
        except Exception as exc:                               # noqa: BLE001
            self._last_err = str(exc)[:160]

    # ---- Audio send (audio forward thread: O(1) non-blocking enqueue) ----
    def set_audio_rate(self, sr):
        if self._fallback is not None:
            return self._fallback.set_audio_rate(sr)
        try:
            self._audio_sr = int(sr)
        except Exception:                                      # noqa: BLE001
            pass

    def feed_audio(self, pcm_interleaved, sr):
        if not getattr(self, "_enable_audio", False):
            return
        if self._fallback is not None:
            return self._fallback.feed_audio(pcm_interleaved, sr)
        if self._vstop or not self.enabled or self._aparent is None:
            return
        try:
            arr = np.asarray(pcm_interleaved, dtype=np.float32)
            if arr.size == 0:
                return
            if arr.ndim == 1:
                n = (arr.size // 2) * 2
                if n <= 0:
                    return
                arr = arr[:n].reshape(-1, 2)
            elif arr.ndim != 2:
                return
            if not arr.flags["C_CONTIGUOUS"]:
                arr = np.ascontiguousarray(arr)
            item = (arr.tobytes(), int(arr.shape[0]), int(arr.shape[1]), int(sr or 48000))
            with self._acv:
                self._aq.append(item)
                self._acv.notify()
        except Exception:                                      # noqa: BLE001
            pass

    send_audio = feed_audio

    # ---- Parent relay threads ----
    def _video_relay_loop(self):
        try:
            from output_thread_priority import set_current_priority
            set_current_priority(-1)
        except Exception:                                      # noqa: BLE001
            pass
        QImage = _ndi_mod._get_qimage_cls()
        while not self._vstop:
            item = None
            with self._vcv:
                if self._vq is None:
                    self._vcv.wait(0.15)
                item = self._vq
                self._vq = None
            if item is None:
                child = self._child
                if child is not None and not child.is_alive() and not self._vstop:
                    self._last_err = "NDI 子进程意外退出"
                    self._vstop = True
                    break
                continue
            snap, w, h, bpl, is_img = item
            t0 = time.perf_counter()
            try:
                conn = self._vparent
                ring = self._ring
                if conn is None:
                    continue
                if is_img:
                    img = snap
                    if QImage is not None:
                        fmt = img.format()
                        if fmt not in (
                                QImage.Format_ARGB32_Premultiplied,
                                QImage.Format_RGB32,
                                QImage.Format_ARGB32):
                            img = img.convertToFormat(QImage.Format_ARGB32_Premultiplied)
                    bpl = int(img.bytesPerLine())
                    size = bpl * h
                    payload = img.constBits()
                else:
                    size = bpl * h
                    payload = snap
                sent_shm = False
                if ring is not None and size > 0:
                    try:
                        self._seq += 1
                        _slot_idx, shm_name = ring.write(payload, size)
                        conn.send((_SHM_TAG, w, h, bpl, shm_name, size, self._seq))
                        sent_shm = True
                    except Exception:                          # noqa: BLE001
                        sent_shm = False
                if not sent_shm:
                    conn.send((_RAW_TAG, w, h, bpl))
                    conn.send_bytes(payload)
                if not conn.poll(_ACK_TIMEOUT_SEC):
                    raise TimeoutError("NDI 子进程响应超时（%.0fs）" % _ACK_TIMEOUT_SEC)
                reply = conn.recv()
                if isinstance(reply, tuple) and len(reply) >= 3:
                    _tag, err, stats = reply[0], reply[1], reply[2]
                    if err:
                        self._last_err = str(err)[:160]
                    if isinstance(stats, dict):
                        self._stats = stats
                        self._vsend_ok = int(stats.get("sent", self._vsend_ok))
                        self._audio_ok = int(stats.get("audio_ok", self._audio_ok))
                        self._audio_dropped = int(stats.get("audio_dropped", self._audio_dropped))
            except Exception as exc:                           # noqa: BLE001
                if not self._vstop:
                    self._last_err = "NDI 子进程通信失败：%s" % str(exc)[:140]
                    self._vstop = True
                    break
            finally:
                self._vsend_block_ms = (time.perf_counter() - t0) * 1000.0
                if not is_img:
                    self._vbuf_pool.release(snap)

    def _audio_relay_loop(self):
        try:
            from output_thread_priority import set_current_priority
            set_current_priority(-1)
        except Exception:                                      # noqa: BLE001
            pass
        while not self._vstop:
            item = None
            with self._acv:
                if not self._aq:
                    self._acv.wait(0.15)
                if self._aq:
                    item = self._aq.popleft()
            if item is None:
                continue
            conn = self._aparent
            if conn is None:
                continue
            try:
                conn.send(item)
            except (BrokenPipeError, EOFError, OSError):
                break
            except Exception:                                  # noqa: BLE001
                pass

    def _teardown_child(self, *, close_ring=True):
        child = self._child
        vparent = self._vparent
        aparent = self._aparent
        ring = self._ring if close_ring else None
        self._child = None
        self._vparent = None
        self._aparent = None
        if close_ring:
            self._ring = None
        if vparent is not None:
            try:
                vparent.send((_STOP_TAG,))
            except Exception:                                  # noqa: BLE001
                pass
            try:
                vparent.close()
            except Exception:                                  # noqa: BLE001
                pass
        if aparent is not None:
            try:
                aparent.send(None)
            except Exception:                                  # noqa: BLE001
                pass
            try:
                aparent.close()
            except Exception:                                  # noqa: BLE001
                pass
        if child is not None and child.pid is not None:
            try:
                child.join(timeout=0.6)
                if child.is_alive():
                    child.terminate()
                    child.join(timeout=0.5)
            except Exception:                                  # noqa: BLE001
                pass
        if ring is not None:
            ring.close()

    def close(self):
        if self._fallback is not None:
            fb, self._fallback = self._fallback, None
            try:
                fb.close()
            except Exception:                                  # noqa: BLE001
                pass
        self._vstop = True
        with self._vcv:
            old = self._vq
            self._vq = None
            self._vcv.notify_all()
        if old is not None and not old[4]:
            self._vbuf_pool.release(old[0])
        with self._acv:
            self._aq.clear()
            self._acv.notify_all()
        # 先发停机并关闭管道/回收子进程，立刻唤醒可能阻塞在 conn.poll() 的 relay 线程，
        # 等两个 relay 线程退出后再统一释放 SharedMemory 环，消除 0.8s 空等与清理竞态。
        self._teardown_child(close_ring=False)
        for thr in (self._vrelay, self._arelay):
            if thr is not None and thr.is_alive():
                try:
                    thr.join(timeout=0.8)
                except Exception:                              # noqa: BLE001
                    pass
        self._vrelay = None
        self._arelay = None
        ring = self._ring
        self._ring = None
        if ring is not None:
            ring.close()
        self._w = None
        self._h = None
        self._inited = False
        self.enabled = False


def make_ndi_output(name="EasyRealityAutoVJ", *, ndi_cls=None, enable_audio=False):
    """Create out-of-process NDI sender on Windows, with automatic in-process fallback.

    Falls back to in-process `NDIOutput` when:
      - `AUTOVJ_NDI_INPROC=1` is set;
      - running on non-Windows or inside a daemon process;
      - `ndi_out.NDIOutput` or explicit `ndi_cls` has been monkeypatched by tests;
      - out-of-process creation fails.
    """
    want_audio = bool(enable_audio)

    def _build_inproc(cls):
        try:
            return cls(name, enable_audio=want_audio)
        except TypeError:
            return cls(name)

    current_cls = getattr(_ndi_mod, "NDIOutput", _ORIG_NDI_CLS)
    if ndi_cls is not None and ndi_cls is not _ORIG_NDI_CLS:
        return _build_inproc(ndi_cls)
    if current_cls is not _ORIG_NDI_CLS:
        return _build_inproc(current_cls)
    if str(os.environ.get("AUTOVJ_NDI_INPROC", "")).strip() == "1":
        return _build_inproc(current_cls)
    if sys.platform != "win32" or mp.current_process().daemon:
        return _build_inproc(current_cls)
    try:
        return NdiProcOutput(name, enable_audio=want_audio)
    except Exception:                                          # noqa: BLE001
        return _build_inproc(current_cls)
