# -*- coding: utf-8 -*-
"""GPU 合成进程的引擎侧客户端（共享内存帧通道）。

引擎进程只做：
  · DXV 解包 → BC 块，其余解码 → QImage；
  · 写入有界 SharedMemory，消费确认前禁止复用；
  · 把“场景描述”（小 dict）投给渲染进程；
  · 从共享内存读回 480×270 预览。

渲染进程（gpu_render_proc.py）拥有 GL 上下文、原生窗口、Spout，不受 GUI GIL 影响。
"""
from __future__ import annotations
from app_paths import data_root
from app_paths import storage_join

import ctypes
import hashlib
import queue
import multiprocessing as mp
import os
import struct
import time
import uuid
from multiprocessing import shared_memory

import numpy as np
from PySide6.QtGui import QImage
from gpu_frames import BcFrame, Nv12Frame
from gpu_frame_transport import InputBuffers, gil_memmove

_PREVIEW_W, _PREVIEW_H = 480, 270
_SINK_HDR = 32


def _read_published(sinks, pooled=False):
    """Copy directly into private Qt storage and publish only a stable slot."""
    out = {}
    for sid, st in list(sinks.items()):
        try:
            buf = st["shm"].buf
            for _ in range(2):
                seq, index = struct.unpack_from("<qq", buf, 0)
                if seq == st["seq"] or index not in (0, 1):
                    break
                w, h = st["w"], st["h"]
                size = w * h * 4
                if w <= 0 or h <= 0 or _SINK_HDR + 2 * size > len(buf):
                    break
                # The producer may reuse this slot immediately after publication.
                # Never return a QImage wrapping shared memory or an exported view.
                if pooled:
                    pool = st.get("pool")
                    if (not pool or pool[0].width() != w or pool[0].height() != h):
                        pool = st["pool"] = [QImage(w, h, QImage.Format_ARGB32_Premultiplied)
                                             for _ in range(6)]
                        st["pool_i"] = 0
                    gi = int(st.get("pool_i", 0)) % len(pool)
                    img = pool[gi]
                    st["pool_i"] = (gi + 1) % len(pool)
                else:
                    img = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
                if img.isNull():
                    break
                source = np.frombuffer(buf, np.uint8, size, _SINK_HDR + index * size)
                _dstarr = np.frombuffer(img.bits(), np.uint8, size)
                # gil_memmove aliases CDLL memmove (releases GIL); both numpy views
                # stay pinned until return, and the (seq, index) check below guards races.
                gil_memmove(_dstarr.ctypes.data, source.ctypes.data, size)
                del source, _dstarr
                if struct.unpack_from("<qq", buf, 0) != (seq, index):
                    continue
                st["seq"] = seq
                out[sid] = img
                break
        except (ValueError, TypeError, BufferError, struct.error, OSError):
            # A resized or closed shared memory block may disappear during shutdown.
            continue
    return out


def _read_views(sinks):
    """Zero-copy QImage views over the current double-buffer slot (single output path)."""
    out, tokens = {}, {}
    for sid, st in list(sinks.items()):
        try:
            buf = st["shm"].buf
            seq, index = struct.unpack_from("<qq", buf, 0)
            if index not in (0, 1):
                continue
            w, h = int(st["w"]), int(st["h"])
            size = w * h * 4
            if w <= 0 or h <= 0 or _SINK_HDR + 2 * size > len(buf):
                continue
            views = st.get("views")
            if views is None or st.get("view_size") != (w, h):
                bufs = [buf[_SINK_HDR + i * size:_SINK_HDR + (i + 1) * size]
                        for i in (0, 1)]
                views = [QImage(mv, w, h, w * 4,
                                QImage.Format_ARGB32_Premultiplied) for mv in bufs]
                st["views"] = views
                st["view_bufs"] = bufs
                st["view_size"] = (w, h)
            out[sid] = views[index]
            tokens[sid] = (st, int(seq), int(index))
        except (ValueError, TypeError, BufferError, struct.error, OSError):
            continue
    return out, tokens


def _fmt_of(img):
    """返回 (bgra, premul)；不支持的格式返回 (None, None)。"""
    f = img.format()
    if f in (QImage.Format_ARGB32_Premultiplied, QImage.Format_RGB32):
        return 1, 0
    if f == QImage.Format_ARGB32:
        return 1, 1
    if f == QImage.Format_RGBA8888_Premultiplied:
        return 0, 0
    if f == QImage.Format_RGBA8888:
        return 0, 1
    return None, None


class GpuRenderClient:
    def __init__(self, log=None, name="autovj_gpu_render"):
        self._log = log or (lambda _m: None)
        self._ctx = mp.get_context("spawn")
        self._q = None
        self._proc = None
        self._preview = None
        self._preview_seq = None
        self._preview_last = 0
        self._inputs = InputBuffers()
        self._acks = None
        self._pending = set()
        self._job_seq = 0
        self._last_ack_at = self._last_submit_at = time.monotonic()
        self._got_ack = False
        self._sinks = {}
        self._thumbs = {}
        self._gen = 0
        self._run = "%d_%s" % (os.getpid(), uuid.uuid4().hex[:8])
        self._started = False
        self._name = name
        self._last_job = 0

    # ------------------------------------------------------------------ 生命周期
    def start(self):
        if self._started:
            return True
        try:
            self._preview = shared_memory.SharedMemory(
                create=True, size=_PREVIEW_W * _PREVIEW_H * 4,
                name="avj_prev_%s" % self._run)
            self._preview_seq = self._ctx.Value("q", 0)
            self._q = self._ctx.Queue(maxsize=2)
            self._acks = self._ctx.Value("q", 0)
            from gpu_render_proc import render_main
            self._proc = self._ctx.Process(
                target=render_main,
                args=(self._q, self._preview.name, self._preview_seq,
                      storage_join(str(data_root()), "gpu_render.log"), self._acks),
                name=self._name, daemon=True)
            self._proc.start()
            self._started = True
            self._log("GPU 渲染进程已启动 pid=%s" % self._proc.pid)
            return True
        except Exception as e:                                 # noqa: BLE001
            self._log("GPU 渲染进程启动失败：%s" % e)
            self.close()
            return False

    def alive(self):
        return bool(self._started and self._proc is not None
                    and self._proc.is_alive())

    def close(self, wait=1.0):
        try:
            if self._q is not None:
                try:
                    self._q.put_nowait("STOP")
                except Exception:                              # noqa: BLE001
                    pass
            if self._proc is not None:
                try:
                    self._proc.join(timeout=wait)
                except Exception:                              # noqa: BLE001
                    pass
                try:
                    if self._proc.is_alive():
                        self._proc.terminate()
                        self._proc.join(timeout=0.5)
                except Exception:                              # noqa: BLE001
                    pass
            self._proc = None
        except Exception:                                      # noqa: BLE001
            pass
        self._inputs.close()
        self._pending.clear()
        if self._q is not None:
            self._q.cancel_join_thread()
            self._q.close()
        self._q = self._acks = None
        for st in list(self._sinks.values()):
            try:
                st["shm"].close()
                st["shm"].unlink()
            except Exception:                                  # noqa: BLE001
                pass
        self._sinks.clear()
        for st in list(self._thumbs.values()):
            try:
                st["shm"].close()
                st["shm"].unlink()
            except Exception:                              # noqa: BLE001
                pass
        self._thumbs.clear()
        if self._preview is not None:
            try:
                self._preview.close()
                self._preview.unlink()
            except Exception:                                  # noqa: BLE001
                pass
            self._preview = None
        self._started = False

    def ready(self):
        """The child has finished everything submitted so far, at least one job."""
        self._drain_acks()
        return self._got_ack and not self._pending

    # ------------------------------------------------------------------ 共享内存槽
    def _drain_acks(self):
        # One FIFO producer and one consumer. Completed and superseded jobs
        # are acknowledged in order. Avoid polling a Win32 pipe per frame.
        ack = self._acks
        if not self._pending or ack is None or not ack.get_lock().acquire(False):
            return
        try:
            completed = ack.get_obj().value
        finally:
            ack.get_lock().release()
        for job in tuple(self._pending):
            if job <= completed:
                self._inputs.release(job)
                self._pending.remove(job)
                self._last_ack_at = time.monotonic()
                self._got_ack = True

    def _write(self, key, img, job):
        if img is None or img.isNull():
            return None
        if isinstance(img, BcFrame):
            meta = dict(kind='bc', source=img.source, epoch=img.epoch, seq=img.seq,
                        pts=img.pts, tex_w=img.source_w, tex_h=img.source_h,
                        bc_fmt=img.fmt, display_w=img.display_w, display_h=img.display_h,
                        source_alpha=img.alpha, crop=img.crop, flatten=img.flatten)
            return self._inputs.write(key, img.key, img.data, meta, job)
        if isinstance(img, Nv12Frame):
            has_alpha = img.alpha is not None
            payload = (bytes(img.data) + bytes(img.alpha)) if has_alpha else img.data
            return self._inputs.write(key, img.key, payload, dict(
                kind='nv12', source=img.source, seq=img.seq, tex_w=img.w, tex_h=img.h,
                full_range=img.full_range, crop=img.crop,
                ycocg=img.ycocg, has_alpha=has_alpha, flatten=img.flatten), job)
        bgra, premul = _fmt_of(img)
        if bgra is None:
            img = img.convertToFormat(QImage.Format_ARGB32_Premultiplied)
            bgra, premul = 1, 0
        w, h = img.width(), img.height()
        payload = img.constBits()
        if img.bytesPerLine() != w * 4:
            payload = np.frombuffer(payload, np.uint8).reshape(h, img.bytesPerLine())[:, :w*4].copy().data.cast('B')
        return self._inputs.write(key, ('image', int(img.cacheKey()), w, h), payload,
                                  dict(kind='image', tex_w=w, tex_h=h,
                                       bgra=bgra, premul=premul), job)

    # ------------------------------------------------------------------ 路由成品帧
    def _ensure_sink(self, sid, w, h):
        need = _SINK_HDR + int(w) * int(h) * 4 * 2
        st = self._sinks.get(sid)
        if st is not None and st.get("w") == w and st.get("h") == h \
                and st.get("shm").size >= need:
            return st
        if st is not None:
            try:
                st["shm"].close()
                st["shm"].unlink()
            except Exception:                                  # noqa: BLE001
                pass
        self._gen = int(getattr(self, "_gen", 0)) + 1
        tag = hashlib.sha1(("sink:" + str(sid)).encode("utf-8", "ignore")).hexdigest()[:10]
        nm = "avj_sink_%s_%s_g%d" % (self._run, tag, self._gen)
        try:
            shm = shared_memory.SharedMemory(create=True, size=need, name=nm)
        except FileExistsError:
            shm = shared_memory.SharedMemory(name=nm)
        st = {"shm": shm, "name": nm, "w": int(w), "h": int(h),
              "seq": 0}
        self._sinks[sid] = st
        return st

    def _ensure_thumb(self, sid, w=320, h=180):
        st = self._thumbs.get(sid)
        need = _SINK_HDR + int(w) * int(h) * 4 * 2
        # ★ 2026-11-30：尺寸必须**精确匹配**才能复用。以前只看容量够不够，
        #   预览分辨率从 960 降到 320 后仍沿用 960 的 shm 头（w/h=960/540），
        #   子进程按 320×180 写、引擎按 960×540 读 ⇒ 花屏/错位。
        if (st is not None and int(st.get("w") or 0) == int(w)
                and int(st.get("h") or 0) == int(h)
                and st.get("shm").size >= need):
            return st
        if st is not None:
            try:
                st["shm"].close()
                st["shm"].unlink()
            except Exception:                              # noqa: BLE001
                pass
        self._gen = int(getattr(self, "_gen", 0)) + 1
        tag = hashlib.sha1(("thumb:" + str(sid)).encode("utf-8", "ignore")).hexdigest()[:10]
        nm = "avj_thumb_%s_%s_g%d" % (self._run, tag, self._gen)
        try:
            shm = shared_memory.SharedMemory(create=True, size=need, name=nm)
        except FileExistsError:
            shm = shared_memory.SharedMemory(name=nm)
        st = {"shm": shm, "name": nm, "w": int(w), "h": int(h), "seq": 0}
        self._thumbs[sid] = st
        return st

    def poll_thumbs(self):
        return _read_published(self._thumbs)

    def poll_route_frames(self, pooled=False):
        """返回 {sid: QImage}，只给本 tick 有新帧的屏。"""
        return _read_published(self._sinks, pooled=pooled)

    def poll_route_views(self):
        """零拷贝：返回当前共享内存槽的 QImage 视图，用完须立即 views_stable()。"""
        return _read_views(self._sinks)

    def views_stable(self, tokens):
        """槽位在被消费期间不能被循环写回（最多允许发布下一帧到另一槽）。"""
        for _sid, (st, seq, index) in (tokens or {}).items():
            try:
                now_seq, now_index = struct.unpack_from("<qq", st["shm"].buf, 0)
            except (ValueError, TypeError, BufferError, struct.error, OSError):
                return False
            if now_seq != seq and not (now_seq == seq + 1 and now_index != index):
                return False
        return True

    # ------------------------------------------------------------------ 提交
    def submit(self, screens, mapping=None):
        """screens: [{'sid','w','h','alpha','display','spout','layers',
        'lut','blackout'}], layers 的 img 为 QImage、BcFrame 或 Nv12Frame。"""
        if not self.alive():
            try:
                self._log("提交失败：渲染进程不存活 started=%s exitcode=%s"
                          % (self._started,
                             getattr(self._proc, "exitcode", None)))
            except Exception:                                  # noqa: BLE001
                pass
            return False
        self._drain_acks()
        # Time in which the engine itself was frozen says nothing about the child.
        now, previous = time.monotonic(), self._last_submit_at
        self._last_submit_at = now
        if now - previous > 1.0:
            self._last_ack_at = now
        if not screens:
            return True
        if self._pending and time.monotonic() - self._last_ack_at > (
                4.0 if self._got_ack else 60.0):
            self._log('GPU input acknowledgement timed out; falling back to CPU')
            return False
        if len(self._pending) >= 3:
            return True  # bounded backpressure: retain the last complete output
        self._job_seq += 1
        job_id = self._job_seq
        used = set()
        written_in_job = {}
        try:
            out = []
            for sc in screens:
                layers = []
                for lay in (sc.get("layers") or []):
                    img_obj = lay.get("img")
                    slot = str(lay.get("slot") or ("L:%d" % id(img_obj)))
                    used.add(slot)
                    _dedup_key = (slot, id(img_obj))
                    desc = written_in_job.get(_dedup_key)
                    if desc is None:
                        desc = self._write(slot, img_obj, job_id)
                        if desc is None:
                            raise RuntimeError("input buffer unavailable: %s" % slot)
                        written_in_job[_dedup_key] = desc
                    d = dict(lay)
                    d.pop("img", None)
                    d.update(desc)
                    layers.append(d)
                lut = None
                li = sc.get("lut")
                if li is not None and not li.isNull():
                    lut_slot = "LUT:%s" % sc.get("sid")
                    used.add(lut_slot)
                    ld = self._write(lut_slot, li, job_id)
                    if ld is not None:
                        lut = ld
                sid = str(sc.get("sid") or "")
                w = int(sc.get("w") or 1920)
                h = int(sc.get("h") or 1080)
                ow = int(sc.get("out_w") or w)
                oh = int(sc.get("out_h") or h)
                sink = None
                direct = sc.get("direct_only") and sc.get("spout") and not sc.get("display")
                if sc.get("ndi") or (sc.get("capture") and not direct):
                    _s = self._ensure_sink(sid, ow, oh)
                    sink = {"name": _s["name"], "w": ow, "h": oh}
                thumb = None
                if sc.get("thumbnail", True):
                    # ★ 2026-11-30：缩略图尺寸由引擎按 `ui.preview.res` 计算后下发
                    #   （960/640/320 长边）；旧调用不带 thumb_w/thumb_h 时保持 320×180。
                    _tw = int(sc.get("thumb_w") or 320)
                    _th = int(sc.get("thumb_h") or 180)
                    _t = self._ensure_thumb(sid, _tw, _th)
                    thumb = {"name": _t["name"],
                             "w": int(_t.get("w") or _tw),
                             "h": int(_t.get("h") or _th)}
                out.append({"sid": sid,
                            "w": w, "h": h,
                            "out_w": ow, "out_h": oh,
                            "alpha": bool(sc.get("alpha")),
                            "flash": int(sc.get("flash") or 0),
                            "display": bool(sc.get("display")),
                            "preview": bool(sc.get("preview")),
                            "display_monitor": int(sc.get("display_monitor") or 0),
                            "title": str(sc.get("title") or "Easy Reality Output"),
                            "send_fps": sc.get("send_fps"),
                            "pipeline": sc.get("pipeline"),
                            "spout": str(sc.get("spout") or ""),
                            "ndi": bool(sc.get("ndi")),
                            "sink": sink,
                            "thumb": thumb,
                            "postfx": sc.get("postfx"),
                            "layers": layers, "lut": lut,
                            "lut_gray": bool(sc.get("lut_gray")),
                            "blackout": bool(sc.get("blackout"))})
            job = {"seq": job_id, "screens": out, "submitted": time.monotonic()}
            if isinstance(mapping, dict):
                msid = str(mapping.get("sid") or "__combined__")
                mw = int(mapping.get("w") or 1920)
                mh = int(mapping.get("h") or 1080)
                msink = None
                m_direct = bool(
                    mapping.get("direct_only") and mapping.get("spout")
                    and not mapping.get("display"))
                if mapping.get("ndi") or (mapping.get("capture") and not m_direct):
                    _ms = self._ensure_sink(msid, mw, mh)
                    msink = {"name": _ms["name"], "w": mw, "h": mh}
                job["mapping"] = {
                    "sid": msid, "w": mw, "h": mh,
                    "alpha": bool(mapping.get("alpha")),
                    "display": bool(mapping.get("display")),
                    "preview": bool(mapping.get("preview")),
                    "send_fps": mapping.get("send_fps"),
                    "pipeline": mapping.get("pipeline"),
                    "spout": str(mapping.get("spout") or ""),
                    "ndi": bool(mapping.get("ndi")),
                    "sink": msink,
                    "items": list(mapping.get("items") or ()),
                }
            if not self._pending:
                self._last_ack_at = time.monotonic()
            try:
                self._q.put_nowait(job)
            except queue.Full:
                self._inputs.release(job_id)
                return True
            self._pending.add(job_id)
            self._inputs.retain_slots(used)
            self._last_job = job_id
            return True
        except Exception as e:                                 # noqa: BLE001
            self._inputs.release(job_id)
            self._log("GPU 渲染提交失败：%s" % e)
            return False

    # ------------------------------------------------------------------ 预览
    def poll_preview(self):
        if self._preview is None or self._preview_seq is None:
            return None
        try:
            seq = int(self._preview_seq.value)
            if seq == self._preview_last:
                return None
            self._preview_last = seq
            # Copy once into Qt-owned storage. Never export the shared view.
            return QImage(self._preview.buf, _PREVIEW_W, _PREVIEW_H, _PREVIEW_W * 4,
                          QImage.Format_ARGB32_Premultiplied).copy()
        except Exception:                                      # noqa: BLE001
            return None
