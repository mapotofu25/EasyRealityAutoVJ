"""Bounded media-scan scheduling. No UI, vendor API or scan-result dependencies."""
import os
import threading
import time


class _GpuGate:
    """One shared limit, even if a previous scan is still winding down."""

    def __init__(self):
        self.lock = threading.Lock()
        self.limit = 3
        self.active = 0
        self.spills = 0

    def resize(self, limit):
        with self.lock:
            self.limit = max(1, int(limit))
            return self.spills

    def acquire(self):
        with self.lock:
            if self.active >= self.limit:
                self.spills += 1
                return False
            self.active += 1
            return True

    def release(self):
        with self.lock:
            if self.active == 0:
                raise ValueError("Unbalanced GPU scan slot release")
            self.active -= 1


_gate = _GpuGate()


def try_gpu():
    """Non-blocking: the caller can immediately continue via the CPU scanner."""
    return _gate.acquire()


def release_gpu():
    _gate.release()


def _cpu_sample(cpus):
    """Independent of the UI sampler. Fall back to this process on other hosts."""
    if os.name == "nt":
        import ctypes
        idle, kernel, user = (ctypes.c_ulonglong() for _ in range(3))
        if ctypes.windll.kernel32.GetSystemTimes(
                ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            total = kernel.value + user.value
            return total - idle.value, total
    return time.process_time(), time.monotonic() * cpus


class ScanScheduler:
    """One coordinator per scan; only its owning thread updates feedback."""

    def __init__(self, cpus, total, idle, live):
        self.cpus = cpus
        self.idle = idle
        self.live = live
        # Start with one worker per GL slot. Excess CPU decodes of large
        # DXV/4K clips can dominate the tail even when host load is low.
        self.maximum = max(1, min(total, idle))
        self.max_gpu = min(6, self.maximum)
        self.gpu = min(5 if cpus >= 16 else 3, self.max_gpu)
        self.target = self.gpu
        _gate.resize(self.gpu)
        self._live = False
        self._sample = _cpu_sample(cpus)
        self._reset()

    def _reset(self):
        self._completed = 0
        self._rates = {}
        self._baseline = {}
        self._cooldown = 0
        self._start = time.monotonic()

    def window(self, live):
        if live != self._live:
            self._live = live
            self._reset()
            self._sample = _cpu_sample(self.cpus)
            _gate.resize(self.gpu)
        return self.live if live else self.target

    def complete(self, result, elapsed):
        if self._live:
            return
        metrics = result[1] if isinstance(result, tuple) and len(result) == 4 else None
        if not metrics or not metrics.get("frames"):
            return
        backend = metrics.get("backend")
        if backend and elapsed > 0:
            self._rates.setdefault(backend, []).append(metrics["frames"] / elapsed)
        self._completed += 1
        now = time.monotonic()
        if self._completed < max(3, self.target) or now - self._start < .5:
            return

        busy, total = _cpu_sample(self.cpus)
        old_busy, old_total = self._sample
        self._sample = busy, total
        load = (busy - old_busy) / max(1, total - old_total)
        self._start = now
        self._completed = 0
        rates, self._rates = self._rates, {}
        # Compare like decoders only. Multiple clips avoid reacting to one
        # short or unusual file. Treat this as a throughput probe, not a
        # hardware utilization reading.
        throughput = {name: self.gpu * sum(samples) / len(samples)
                      for name, samples in rates.items() if len(samples) >= 2}
        regression = any(rate < .85 * self._baseline.get(name, 0)
                         for name, rate in throughput.items())
        if regression or load > .94:
            self.gpu = max(1, self.gpu - 1)
            self._baseline = {}
            self._cooldown = 2
        elif self._cooldown:
            self._cooldown -= 1
        elif throughput and self.gpu < self.max_gpu and load < .85:
            self._baseline = throughput
            self.gpu += 1
        else:
            self._baseline = {}
        _gate.resize(self.gpu)
        # CPU-only systems may use the full decoder budget.
        ceiling = self.gpu if rates else self.maximum
        if load > .9:
            self.target = max(1, self.target - 1)
        elif load < .72 and self.target < ceiling:
            self.target += 1
        self.target = min(self.target, ceiling)
