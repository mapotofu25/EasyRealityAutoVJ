"""Bounded input buffers: parent writes; renderer reads until job acknowledgement.

A buffer is immutable while any submitted job leases it. A slow/dead consumer
causes frame drops, never overwrite. No lock is held across a driver call.
"""
import ctypes
import os
from multiprocessing import shared_memory

import numpy as np


def _load_gil_memmove():
    # PyDLL keeps the GIL. A GIL-releasing copy lets another Python thread
    # take over for its whole switch interval, stretching a 0.5ms copy to 10ms+.
    try:
        lib = ctypes.PyDLL("msvcrt.dll" if os.name == "nt" else None)
        fn = lib.memmove
        fn.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
        fn.restype = ctypes.c_void_p
        return fn
    except Exception:                                          # noqa: BLE001
        return ctypes.memmove


gil_memmove = _load_gil_memmove()


class InputBuffers:
    def __init__(self):
        self.slots = {}
        self.retired = []
        self.version = 0
        self.bytes_written = 0

    def write(self, slot, key, payload, metadata, job):
        need = len(payload)
        if need <= 0 or need > 256 * 1024 * 1024:
            raise ValueError('invalid input buffer size')
        buffers = self.slots.setdefault(slot, [])
        for rec in buffers:
            if rec['key'] == key:
                rec['leases'].add(job)
                return dict(metadata, buf=rec['shm'].name, version=rec['version'], size=need)
        rec = next((r for r in buffers if not r['leases']), None)
        if rec is None:
            if len(buffers) >= 3:
                return None
            rec = dict(shm=None, leases=set(), key=None)
            buffers.append(rec)
        if rec['shm'] is None or rec['shm'].size < need:
            if rec['shm'] is not None:
                rec['shm'].close()
                rec['shm'].unlink()
            rec['shm'] = shared_memory.SharedMemory(create=True, size=need)
        # memmove releases the GIL so the GUI thread keeps painting output
        # while the engine uploads multi-megabyte layer frames.
        try:
            _src = np.frombuffer(payload, dtype=np.uint8, count=need).ctypes.data
            _dst = np.frombuffer(rec['shm'].buf, dtype=np.uint8, count=need).ctypes.data
            gil_memmove(_dst, _src, need)
        except Exception:
            rec['shm'].buf[:need] = payload
        self.version += 1
        self.bytes_written += need
        rec.update(key=key, version=self.version)
        rec['leases'].add(job)
        return dict(metadata, buf=rec['shm'].name, version=self.version, size=need)

    def release(self, job):
        for buffers in list(self.slots.values()) + [self.retired]:
            for rec in buffers:
                rec['leases'].discard(job)
        self._collect()

    def retain_slots(self, used):
        for slot in list(self.slots):
            if slot not in used:
                self.retired.extend(self.slots.pop(slot))
        self._collect()

    def _collect(self):
        for rec in self.retired[:]:
            if not rec['leases']:
                rec['shm'].close()
                rec['shm'].unlink()
                self.retired.remove(rec)

    def close(self):
        for buffers in list(self.slots.values()) + [self.retired]:
            for rec in buffers:
                if rec['shm'] is not None:
                    rec['shm'].close()
                    rec['shm'].unlink()
        self.slots.clear()
        self.retired.clear()
