# -*- coding: utf-8 -*-
"""独立 GPU 渲染进程。

职责：
  · 拥有唯一的 GL 上下文 / 原生窗口 / Spout 发送器；
  · 从共享内存读取引擎写好的图层帧；
  · 逐屏合成 1080p，主屏上屏，所有屏按需 Spout；
  · 把主屏缩成 480×270 写回共享内存供主界面预览。

本进程不启动 QApplication，只使用 QImage 作为纹理载体；窗口/事件由 GLFW 负责。
"""
from __future__ import annotations
from diagnostic_privacy import open_log, protect_console
from app_paths import data_root
from app_paths import storage_join

import multiprocessing as _mp
import os
import queue
import struct
import time
import traceback
from multiprocessing import shared_memory

# 必须在 import PySide6 之前声明 DPI 感知：Qt 一旦初始化会把进程钉在
# DPI-unaware，GLFW 随后只能看到 1280x720（150% 缩放），原生窗缩在左上角。
try:
    import ctypes as _ct
    try:
        _ct.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:                                      # noqa: BLE001
        _ct.windll.user32.SetProcessDPIAware()
except Exception:                                          # noqa: BLE001
    pass

import numpy as np
import cv2
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from gpu_frames import BcFrame, Nv12Frame

_PREVIEW_W, _PREVIEW_H = 480, 270


def _log(path, msg):
    try:
        line = "[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open_log(path, "a", encoding="utf-8") as f:
            f.write(line)
    except Exception:                                          # noqa: BLE001
        pass


class _ShmImages:
    """共享内存 → QImage 包装缓存。静态图复用对象，视频帧按 version 新建。"""

    def __init__(self):
        self._shms = {}
        self._last_use = {}
        self._job = 0
        self._imgs = {}
        self._order = []

    def _shm(self, name, need):
        shm = self._shms.get(name)
        if shm is None or shm.size < need:
            if shm is not None:
                try:
                    shm.close()
                except Exception:                              # noqa: BLE001
                    pass
            shm = shared_memory.SharedMemory(name=name)
            if shm.size < need:
                shm.close()
                raise ValueError('shared input smaller than descriptor')
            self._shms[name] = shm
        self._last_use[name] = self._job
        return shm

    @staticmethod
    def _fmt(bgra, premul):
        if int(bgra):
            return (QImage.Format_ARGB32 if int(premul)
                    else QImage.Format_ARGB32_Premultiplied)
        return (QImage.Format_RGBA8888 if int(premul)
                else QImage.Format_RGBA8888_Premultiplied)

    def get(self, desc):
        if not desc:
            return None
        name = str(desc.get("buf") or "")
        # 纹理尺寸用 tex_w/tex_h（旧的 w/h 仅作兼容读取）；图层的 w/h 是
        # 画布目标尺寸，不能被这里的源图尺寸覆盖。
        w = int(desc.get("tex_w") or desc.get("w") or 0)
        h = int(desc.get("tex_h") or desc.get("h") or 0)
        ver = int(desc.get("version") or 0)
        if not name or w <= 0 or h <= 0:
            return None
        key = (name, w, h, ver)
        img = self._imgs.get(key)
        if img is not None:
            return img
        need = w * h * 4
        try:
            if desc.get('kind') == 'bc':
                expected = w // 4 * (h // 4) * (8 if desc.get('bc_fmt') == 1 else 16)
                if desc.get('size') != expected:
                    raise ValueError('BC shared payload size mismatch')
                shm = self._shm(name, expected)
                return BcFrame(desc['source'], desc['epoch'], desc['seq'], desc['pts'],
                               w, h, desc['bc_fmt'], shm.buf[:expected],
                               desc['display_w'], desc['display_h'],
                               desc['source_alpha'], desc.get('crop'), desc.get('flatten', False))
            if desc.get('kind') == 'nv12':
                need = w * h * 3 // 2
                shm = self._shm(name, need)
                return Nv12Frame(desc['source'], desc['seq'], w, h, shm.buf[:need],
                                 desc['full_range'], desc.get('crop'))
            shm = self._shm(name, need)
            mv = memoryview(shm.buf)[:need]
            img = QImage(mv, w, h, w * 4,
                         self._fmt(desc.get("bgra"), desc.get("premul")))
            self._imgs[key] = img
            self._order.append(key)
            if len(self._order) > 96:
                for k in self._order[:32]:
                    self._imgs.pop(k, None)
                self._order = self._order[32:]
            return img
        except Exception as e:                                 # noqa: BLE001
            _log(storage_join(str(data_root()), "gpu_render.log"),
                 "共享内存帧包装失败 %s：%s" % (name, e))
            if desc.get('kind') in ('bc', 'nv12'):
                raise RuntimeError('invalid video input: %s' % name) from e
            return None

    def finish_job(self):
        """Keep mappings, never pixels or exported views, across acknowledgements.

        The producer rotates up to three input buffers per slot. Reopening the
        same Windows mappings every frame forces repeated map/unmap work.
        Bound retained mappings by age, count and total bytes per renderer.
        """
        self._imgs.clear()
        self._order.clear()
        budget = 96 * 1024 * 1024
        count = 0
        for name in sorted(self._shms, key=self._last_use.get, reverse=True):
            shm = self._shms[name]
            if self._job - self._last_use[name] < 3 and count < 48 and shm.size <= budget:
                count += 1
                budget -= shm.size
                continue
            shm.close()
            del self._shms[name], self._last_use[name]
        self._job += 1

    def close(self):
        self._imgs.clear()
        self._order.clear()
        self._last_use.clear()
        for shm in self._shms.values():
            try:
                shm.close()
            except Exception:                                  # noqa: BLE001
                pass
        self._shms.clear()


def _sink_write(sinks, desc, img):
    """把成品帧写进引擎侧共享内存（双缓冲 + seq 发布）。"""
    if not desc or img is None or img.isNull():
        return
    name = str(desc.get("name") or "")
    w, h = int(desc.get("w") or 0), int(desc.get("h") or 0)
    if not name or w <= 0 or h <= 0:
        return
    need = 32 + w * h * 4 * 2
    shm = sinks.get(name)
    try:
        if shm is None or shm.size < need:
            if shm is not None:
                shm.close()
            shm = shared_memory.SharedMemory(name=name)
            sinks[name] = shm
        seq, idx = struct.unpack_from("<qq", shm.buf, 0)
        nxt = 0 if int(idx) != 0 else 1
        off = 32 + nxt * w * h * 4
        bpl = int(img.bytesPerLine())
        need_row = w * 4
        if bpl == need_row:
            src = np.frombuffer(img.constBits(), dtype=np.uint8,
                                count=w * h * 4)
            arr = np.frombuffer(shm.buf, dtype=np.uint8,
                                count=w * h * 4, offset=off)
            np.copyto(arr, src)
        else:
            mv = memoryview(img.constBits())
            arr = np.frombuffer(shm.buf, dtype=np.uint8,
                                count=w * h * 4, offset=off)
            for y in range(h):
                s = y * bpl
                arr[y * need_row:(y + 1) * need_row] = np.frombuffer(
                    mv[s:s + need_row], dtype=np.uint8)
        struct.pack_into("<q", shm.buf, 8, nxt)
        struct.pack_into("<q", shm.buf, 0, int(seq) + 1)
    except Exception as e:                                     # noqa: BLE001
        _log(storage_join(str(data_root()), "gpu_render.log"),
             "路由成品帧写入失败 %s：%s" % (name, e))


def _sink_target(sinks, desc, w, h):
    """Reserve the inactive slot. Only publish after the GL read completes."""
    name = desc.get("name")
    size = w * h * 4
    if not name or (w, h) != (desc.get("w"), desc.get("h")) or min(w, h) <= 0:
        return None
    try:
        shm = sinks.get(name)
        if shm is None:
            shm = sinks[name] = shared_memory.SharedMemory(name=name)
        if shm.size < 32 + 2 * size:
            return None
        seq, idx = struct.unpack_from("<qq", shm.buf, 0)
        nxt = int(idx == 0)
        off = 32 + nxt * size
        return shm.buf[off:off + size], shm, seq + 1, nxt
    except (BufferError, OSError, ValueError):
        return None


def _sink_write_raw(sinks, desc, data):
    """Write contiguous BGRA bytes straight into the published sink slot."""
    if not desc or not data:
        return
    name = str(desc.get("name") or "")
    w, h = int(desc.get("w") or 0), int(desc.get("h") or 0)
    size = w * h * 4
    if not name or w <= 0 or h <= 0 or len(data) != size:
        return
    need = 32 + size * 2
    shm = sinks.get(name)
    try:
        if shm is None or shm.size < need:
            if shm is not None:
                shm.close()
            shm = shared_memory.SharedMemory(name=name)
            sinks[name] = shm
        seq, idx = struct.unpack_from("<qq", shm.buf, 0)
        nxt = 0 if int(idx) != 0 else 1
        off = 32 + nxt * size
        shm.buf[off:off + size] = data
        struct.pack_into("<q", shm.buf, 8, nxt)
        struct.pack_into("<q", shm.buf, 0, int(seq) + 1)
    except Exception as e:                                     # noqa: BLE001
        _log(storage_join(str(data_root()), "gpu_render.log"),
             "路由成品帧写入失败 %s：%s" % (name, e))


def _preview_image(stage, output, width, height):
    """Reuse an existing BGRA readback. Only display-only jobs need a GL read."""
    if output is not None:
        try:
            if isinstance(output, tuple):
                buf, w, h = output
            else:
                buf, w, h = output.constBits(), output.width(), output.height()
            if w > 0 and h > 0 and len(buf) == w * h * 4:
                src = np.frombuffer(buf, dtype=np.uint8).reshape(h, w, 4)
                small = QImage(width, height, QImage.Format_ARGB32_Premultiplied)
                dst = np.frombuffer(small.bits(), dtype=np.uint8).reshape(height, width, 4)
                cv2.resize(src, (width, height), dst=dst, interpolation=cv2.INTER_LINEAR)
                return small
        except (cv2.error, ValueError, TypeError, BufferError, MemoryError):
            # Unsupported buffer: the FBO still holds the finished frame.
            pass
    return stage.read_image(width, height)


def _preview_write(shm, seq, img):
    if img is None or img.isNull():
        return
    try:
        small = img.scaled(_PREVIEW_W, _PREVIEW_H,
                           Qt.AspectRatioMode.IgnoreAspectRatio,
                           Qt.TransformationMode.SmoothTransformation)
        if small.format() != QImage.Format_ARGB32_Premultiplied:
            small = small.convertToFormat(QImage.Format_ARGB32_Premultiplied)
        raw = small.constBits()
        n = _PREVIEW_W * _PREVIEW_H * 4
        try:
            src = np.frombuffer(raw, dtype=np.uint8, count=n)
        except Exception:                                      # noqa: BLE001
            src = np.frombuffer(bytes(raw)[:n], dtype=np.uint8)
        arr = np.frombuffer(shm.buf, dtype=np.uint8, count=n)
        np.copyto(arr, src)
        with seq.get_lock():
            seq.value = int(seq.value) + 1
    except Exception:                                          # noqa: BLE001
        pass


def _keep_live_job(job, now):
    """Retain a just-late Spout frame while it fits the sender's 50 ms lead."""
    if not isinstance(job, dict):
        return False
    screens = job.get("screens") or ()
    if len(screens) != 1:
        return False
    sc = screens[0]
    return (bool(sc.get("pipeline")) and sc.get("send_fps") == 30
            and bool(sc.get("spout")) and not sc.get("blackout")
            and 0 <= now - job.get("submitted", -1.) < .040)


def render_main(job_q, preview_name, preview_seq, log_path, acknowledgements=None):
    """子进程入口。job_q 收到 {"screens":[...]}; None 退出。"""
    protect_console()
    try:
        from output_thread_priority import set_current_priority
        set_current_priority(2)
        # Only resize UI previews in this process. A per-screen OpenCV
        # worker pool competes with the other screens on every preview.
        cv2.setNumThreads(1)
    except (ImportError, AttributeError, cv2.error):
        pass
    _log(log_path, "渲染进程启动 pid=%d" % os.getpid())
    preview = None
    images = _ShmImages()
    sinks = {}
    spouts = {}
    stage = None
    native_mon = None
    last_log = 0.0
    last_parent_check = 0.0
    logged_sink = set()
    logged_scene = set()
    try:
        preview = shared_memory.SharedMemory(name=preview_name)
        while True:
            _nowp = time.time()
            if _nowp - last_parent_check >= 1.0:
                last_parent_check = _nowp
                try:
                    if not _mp.parent_process().is_alive():
                        _log(log_path, "父进程已退出，渲染进程自行结束")
                        break
                except Exception:                          # noqa: BLE001
                    pass
            job = None
            try:
                job = job_q.get(timeout=0.05)
            except Exception:                                  # noqa: BLE001
                job = None
            if job is None:
                # 没有新任务：短暂停，避免空转
                if stage is None:
                    time.sleep(0.002)
                continue
            # Preserve timely live frames, otherwise prefer the newest scene.
            # Superseded jobs never acquire
            # image views, so their leases can be acknowledged immediately.
            while job != 'STOP' and not _keep_live_job(job, time.monotonic()):
                try:
                    newer = job_q.get_nowait()
                except queue.Empty:
                    break
                if acknowledgements is not None:
                    acknowledgements.value = job['seq']
                job = newer
            if job == "STOP":
                break
            # The previous job was fully uploaded/composed before acknowledging
            # it. No object wrapping input SHM may survive into the next job.
            screens = job.get("screens") or []
            if not screens:
                if acknowledgements is not None:
                    acknowledgements.value = job['seq']
                continue
            main = None
            for sc in screens:
                if sc.get("display"):
                    main = sc
                    break
            if main is None and screens:
                main = screens[0]
            # 首次建 stage：主屏若有 display 则开原生窗口；其余屏只 Spout
            if stage is None:
                from gpu_stage_mgl import SceneStage
                stage = SceneStage(log=lambda m: _log(log_path, m))
                disp = int(main.get("display_monitor") or 0) if main.get("display") else -1
                native_mon = disp
                ok = stage.ensure(int(main.get("w") or 1920),
                                  int(main.get("h") or 1080),
                                  native=(disp >= 0), monitor=disp,
                                  # 不置顶：否则单显示器下主界面被永久盖住，
                                  # 预览面板/设置都点不到；Alt+Tab 可回主界面。
                                  always_top=False,
                                  title=str(main.get("title") or
                                            "Easy Reality Output"))
                if not ok:
                    _log(log_path, "SceneStage 初始化失败，渲染进程退出")
                    break
                try:
                    import glfw as _glfw
                    _wsz = _glfw.get_window_size(stage._window) if stage._window else (0, 0)
                    _fsz = _glfw.get_framebuffer_size(stage._window) if stage._window else (0, 0)
                except Exception:                          # noqa: BLE001
                    _wsz = _fsz = (0, 0)
                _log(log_path, "SceneStage 就绪 native=%s monitor=%s %dx%d"
                     " window=%s fb=%s"
                     % (disp >= 0, disp, int(stage._w), int(stage._h),
                        _wsz, _fsz))
            # Spout/NDI 由**引擎进程**里已验证的 SpoutOut/NDIOutput 发送；
            # 本进程只把成品帧写进共享内存，避免在 GLFW 上下文旁再建 Spout GL。
            # 每屏进程只负责自己这一路：SpoutOut 线程和 GLFW 上下文各自独立。
            active_spouts = {str(sc.get("sid") or "") for sc in screens if sc.get("spout")}
            for stale_sid in set(spouts) - active_spouts:
                spouts.pop(stale_sid).close()
            for sc in screens:
                sid = str(sc.get("sid") or "")
                nm = str(sc.get("spout") or "").strip()
                if nm:
                    sp = spouts.get(sid)
                    if sp is None or sp.name != nm:
                        if sp is not None:
                            try:
                                sp.close()
                            except Exception:                  # noqa: BLE001
                                pass
                        try:
                            from spout_out import SpoutOut
                            spouts[sid] = SpoutOut(nm)
                            _log(log_path, "SpoutOut 就绪 %s -> %s" % (sid, nm))
                        except Exception as e:                 # noqa: BLE001
                            _log(log_path, "SpoutOut 创建失败 %s：%s" % (nm, e))
            t_all = time.perf_counter()
            _prof_rows = []
            for sc in screens:
                sid = str(sc.get("sid") or "")
                layers = []
                for lay in (sc.get("layers") or []):
                    img = images.get(lay)
                    if img is None:
                        continue
                    d = dict(lay)
                    d["img"] = img
                    layers.append(d)
                lut = images.get(sc.get("lut")) if sc.get("lut") else None
                _sw, _sh = int(sc.get("w") or 1920), int(sc.get("h") or 1080)
                _ow, _oh = int(sc.get("out_w") or _sw), int(sc.get("out_h") or _sh)
                if sid not in logged_scene:
                    logged_scene.add(sid)
                    _log(log_path, "scene %s %dx%d -> %dx%d display=%s spout=%s"
                         % (sid, _sw, _sh, _ow, _oh, bool(sc.get("display")),
                            str(sc.get("spout") or "")))
                scene = {"sid": sid,
                         "w": _sw,
                         "h": _sh,
                         "out_w": _ow,
                         "out_h": _oh,
                         "alpha": bool(sc.get("alpha")),
                         "flash": int(sc.get("flash") or 0),
                         "display": bool(sc.get("display")),
                         "spout": False,
                         # Only continuous 30 Hz Spout jobs can tolerate a
                         # one-frame pipeline. One-shot capture stays synchronous.
                         "pipeline": (sc.get("pipeline") if sc.get("send_fps") == 30
                                      and not sc.get("ndi") and len(screens) == 1 else None),
                         "blackout": bool(sc.get("blackout")),
                         "layers": layers, "lut": lut,
                         "lut_gray": bool(sc.get("lut_gray")),
                         "postfx": sc.get("postfx")}
                # Native display consumes the FBO directly. Only CPU consumers
                # need a full output frame; interface previews read a small FBO.
                readback = bool(sc.get("spout") or sc.get("sink"))
                _tc0 = time.perf_counter()
                _raw_sink = bool(readback and sc.get("sink") and not sc.get("spout"))
                slot = _sink_target(sinks, sc["sink"], _ow, _oh) if _raw_sink else None
                try:
                    if slot is None:
                        out = stage.compose(scene, readback=readback, raw=_raw_sink)
                    else:
                        out = stage.compose(scene, readback=True, raw=True, read_target=slot[0])
                except TypeError:
                    out = stage.compose(scene, readback=readback)
                except Exception as e:                         # noqa: BLE001
                    _log(log_path, "compose 异常 %s：%s\n%s"
                         % (sid, e, traceback.format_exc()[-800:]))
                    out = None
                if out is not None:
                    if isinstance(out, tuple):
                        if slot is not None and out[0] is slot[0]:
                            struct.pack_into("<q", slot[1].buf, 8, slot[3])
                            struct.pack_into("<q", slot[1].buf, 0, slot[2])
                        else:
                            _sink_write_raw(sinks, sc.get("sink"), out[0])
                        if sid not in logged_sink:
                            logged_sink.add(sid)
                            _log(log_path, "NDI 成品帧 sink 已写入 sid=%s %s"
                                 % (sid, sc.get("sink").get("name")))
                    else:
                        sp = spouts.get(sid)
                        if sp is not None:
                            try:
                                sp.send_fps = sc.get("send_fps")
                                sp.send_image(out)
                            except Exception as e:             # noqa: BLE001
                                _log(log_path, "SpoutOut 发送失败 %s：%s" % (sid, e))
                        if sc.get("sink"):
                            _sink_write(sinks, sc.get("sink"), out)
                            if sid not in logged_sink:
                                logged_sink.add(sid)
                                _log(log_path, "NDI 成品帧 sink 已写入 sid=%s %s"
                                     % (sid, sc.get("sink").get("name")))
                if os.environ.get("AUTOVJ_RENDER_PROFILE"):
                    try:
                        _tc1 = time.perf_counter()
                        _prof_rows.append("%d %.1f %.1f %.1f %.1f" % (
                            len(layers), (_tc1 - _tc0) * 1000.0,
                            (_tc1 - _tc0) * 1000.0 - float(stage.stats().get("last_ms", 0.0)),
                            float(stage.stats().get("last_ms", 0.0)),
                            float(stage.stats().get("readback_ms", 0.0))))
                    except Exception:
                        pass
                if not stage.available:
                    _log(log_path, "GPU 合成失败，进程退出：%s" % stage.last_error)
                    return
                if sc.get("thumb"):
                    td = sc["thumb"]
                    small = _preview_image(stage, out, int(td.get("w") or 320), int(td.get("h") or 180))
                    if small is not None:
                        _sink_write(sinks, td, small)
                if sc.get("preview"):
                    small = _preview_image(stage, out, _PREVIEW_W, _PREVIEW_H)
                    if small is not None:
                        _preview_write(preview, preview_seq, small)
                out = slot = None
            if os.environ.get("AUTOVJ_RENDER_PROFILE"):
                try:
                    with open(storage_join(str(data_root()), "render_prof.log"), "a", encoding="utf-8") as _pf:
                        _pf.write("%.3f %.1f %s\n" % (
                            time.time(), (time.perf_counter() - t_all) * 1000.0,
                            " | ".join(_prof_rows)))
                except Exception:
                    pass
            now_l = time.time()
            scene = layers = d = img = lut = None
            images.finish_job()
            if acknowledgements is not None:
                acknowledgements.value = job['seq']
            if now_l - last_log >= 2.0:
                last_log = now_l
                st = stage.stats() if stage is not None else {}
                _sp = []
                for _sid, _spout in spouts.items():
                    try:
                        _sp.append("%s:send=%d/err=%s"
                                   % (_sid[:6],
                                      int(getattr(_spout, "_sent", 0) or 0),
                                      str(_spout.last_error() if hasattr(_spout, "last_error")
                                          else "-")[:60]))
                    except Exception:                      # noqa: BLE001
                        pass
                _log(log_path, "屏=%d 总 %.1fms spout[%s] | %s"
                     % (len(screens),
                        (time.perf_counter() - t_all) * 1000.0,
                        " ".join(_sp), st))
    except Exception as e:                                     # noqa: BLE001
        _log(log_path, "渲染进程异常：%s\n%s" % (e, traceback.format_exc()))
    finally:
        try:
            if stage is not None:
                stage.close()
        except Exception:                                      # noqa: BLE001
            pass
        for sp in list(spouts.values()):
            try:
                sp.close()
            except Exception:                                  # noqa: BLE001
                pass
        spouts.clear()
        out = slot = None
        for shm in list(sinks.values()):
            try:
                shm.close()
            except Exception:                                  # noqa: BLE001
                pass
        sinks.clear()
        # QImages wrap shared buffers. Drop the last job's local aliases before
        # closing mmap handles, otherwise Windows reports exported pointers.
        scene = layers = d = img = lut = None
        images.close()
        if preview is not None:
            try:
                preview.close()
            except Exception:                                  # noqa: BLE001
                pass
        _log(log_path, "渲染进程退出 pid=%d" % os.getpid())
