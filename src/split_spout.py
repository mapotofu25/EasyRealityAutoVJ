"""Keep native Spout calls for a cropped output outside the show process.

Only the relay thread touches the pipe. It owns at most one in-flight frame;
two queued snapshots bound both memory and latency during SDK stalls.
Frame payloads transfer over a 3-slot SharedMemory ring with GIL-releasing copy
(falling back to Pipe bytes if SHM is unavailable or a test injects a custom worker).
"""
import multiprocessing as mp
from multiprocessing import shared_memory
import os
import queue
import sys
import threading
import uuid

import numpy as np

from gpu_frame_transport import shm_memmove
from spout_out import QImage, SpoutOut

_SHM_SLOTS = 3
_SHM_TAG = "shm"


class _ShmRing:
    """3-slot SharedMemory ring owned by the parent relay thread."""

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
            name = "avj_split_%s_%d_%d" % (self._run, idx, self._gen)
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


def make_sender(name, kind):
    if sys.platform == "win32" and kind == "split" and not mp.current_process().daemon:
        return SplitSpoutOut(name)
    return SpoutOut(name)


def _worker(conn, name):
    sender = SpoutOut(name, in_render_proc=True)
    shms = {}
    order = []
    try:
        while True:
            hdr = conn.recv()
            if hdr is None:
                break
            if isinstance(hdr, tuple) and hdr and hdr[0] == _SHM_TAG:
                _, fps, w, h, stride, fmt, shm_name, size, _seq = hdr
                if size != stride * h:
                    raise ValueError("Invalid split SHM frame length")
                shm = shms.get(shm_name)
                if shm is None or shm.size < size:
                    if shm is not None:
                        try:
                            shm.close()
                        except Exception:                      # noqa: BLE001
                            pass
                    shm = shared_memory.SharedMemory(name=shm_name)
                    shms[shm_name] = shm
                    order.append(shm_name)
                    while len(order) > _SHM_SLOTS + 1:
                        old_name = order.pop(0)
                        if old_name != shm_name:
                            old_shm = shms.pop(old_name, None)
                            if old_shm is not None:
                                try:
                                    old_shm.close()
                                except Exception:              # noqa: BLE001
                                    pass
                image = QImage(w, h, QImage.Format(fmt))
                if image.bytesPerLine() == stride:
                    src_arr = np.frombuffer(shm.buf, dtype=np.uint8, count=size)
                    dst_arr = np.frombuffer(image.bits(), dtype=np.uint8, count=size)
                    shm_memmove(dst_arr.ctypes.data, src_arr.ctypes.data, size)
                    del src_arr, dst_arr
                else:
                    mv = memoryview(shm.buf)[:size]
                    try:
                        image = QImage(mv, w, h, stride, QImage.Format(fmt)).copy()
                    finally:
                        mv.release()
            else:
                fps, w, h, stride, fmt = hdr
                data = conn.recv_bytes()
                if len(data) != stride * h:
                    raise ValueError("Invalid split frame length")
                # Sender may still be consuming the previous frame after this ACK.
                image = QImage(data, w, h, stride, QImage.Format(fmt)).copy()
            sender.send_fps = fps
            error = sender.last_error()
            if not error and not sender.send_image(image):
                error = sender.last_error() or "Split frame rejected"
            conn.send((error, sender.stats()))
            if error:
                break
    except (EOFError, BrokenPipeError):
        pass
    finally:
        conn.close()
        sender.close()
        for shm in list(shms.values()):
            try:
                shm.close()
            except Exception:                                  # noqa: BLE001
                pass
        shms.clear()


_DEFAULT_WORKER = _worker


class SplitSpoutOut:
    def __init__(self, name):
        self.name = name
        self.send_fps = None
        self._pending = queue.Queue(maxsize=2)
        self._stop = threading.Event()
        self._thread = None
        self._child = None
        self._error = None
        self._stats = dict(sent=0, longest_ms=0., size=(0, 0), dropped=0)
        self._skipped = 0

    def start(self):
        if self._thread is None and not self._stop.is_set():
            self._thread = threading.Thread(target=self._relay, daemon=True,
                                            name="AVJ-split-relay")
            self._thread.start()

    def is_dead(self):
        return self._stop.is_set()

    def last_error(self):
        error, self._error = self._error, None
        return error

    @property
    def dropped(self):
        return self._skipped + self._stats.get("dropped", 0)

    def stats(self):
        return dict(self._stats, dropped=self.dropped)

    def send_image(self, img):
        if self.is_dead() or img is None or img.isNull():
            return False
        self.start()
        frame = (self.send_fps, QImage(img))
        try:
            self._pending.put_nowait(frame)
        except queue.Full:
            try:
                self._pending.get_nowait()
                self._skipped += 1
            except queue.Empty:
                pass
            self._pending.put_nowait(frame)
        return True

    def _relay(self):
        ctx = mp.get_context("spawn")
        child = None
        use_shm = (_worker is _DEFAULT_WORKER)
        ring = _ShmRing() if use_shm else None
        seq = 0
        try:
            parent, remote = ctx.Pipe()
            with parent, remote:
                child = ctx.Process(target=_worker, args=(remote, self.name),
                                    name="AVJ-split-spout", daemon=True)
                child.start()
                self._child = child
                remote.close()
                while not self._stop.is_set():
                    try:
                        fps, img = self._pending.get(timeout=.05)
                    except queue.Empty:
                        if not child.is_alive():
                            raise RuntimeError("Split output worker exited")
                        continue
                    w, h = img.width(), img.height()
                    stride = img.bytesPerLine()
                    fmt = img.format().value
                    size = stride * h
                    sent_shm = False
                    if ring is not None and size > 0:
                        try:
                            seq += 1
                            _slot_idx, shm_name = ring.write(img.constBits(), size)
                            parent.send((_SHM_TAG, fps, w, h, stride, fmt,
                                         shm_name, size, seq))
                            sent_shm = True
                        except Exception:                      # noqa: BLE001
                            sent_shm = False
                    if not sent_shm:
                        parent.send((fps, w, h, stride, fmt))
                        parent.send_bytes(img.constBits())
                    if not parent.poll(15):
                        raise TimeoutError("Split output worker timed out")
                    error, self._stats = parent.recv()
                    if error:
                        raise RuntimeError(error)
        except Exception as exc:
            if not self._stop.is_set():
                self._error = f"Spout {self.name}: {exc!r}"
        finally:
            self._stop.set()
            if child is not None and child.pid is not None:
                child.join(.5)
                if child.is_alive():
                    child.terminate()
                    child.join(.5)
            self._child = None
            if ring is not None:
                ring.close()

    def close(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(.65)
            child = self._child
            if child is not None and child.is_alive():
                child.terminate()
                self._thread.join(.5)
