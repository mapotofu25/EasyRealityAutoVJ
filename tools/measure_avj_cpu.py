"""Read-only Windows CPU sampler. Pass the AutoVJ parent PID shown in Task Manager.

Uses GetProcessTimes for that PID and its descendants, no psutil, names, paths,
command lines or log files. Percentages are normalized to the whole machine.
"""
from __future__ import annotations

import argparse
import ctypes as ct
from ctypes import wintypes as wt
import math
import os
from statistics import median
import time


class _ProcessEntry(ct.Structure):
    _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("pid", wt.DWORD),
                ("heap", ct.c_size_t), ("module", wt.DWORD), ("threads", wt.DWORD),
                ("parent", wt.DWORD), ("priority", wt.LONG), ("flags", wt.DWORD),
                ("unused_name", wt.WCHAR * 260)]


class WindowsTimes:
    def __init__(self):
        kernel = ct.WinDLL("kernel32", use_last_error=True)

        def bind(name, result, *args):
            fn = getattr(kernel, name)
            fn.restype, fn.argtypes = result, args
            return fn

        self.snapshot = bind("CreateToolhelp32Snapshot", wt.HANDLE, wt.DWORD, wt.DWORD)
        entry = ct.POINTER(_ProcessEntry)
        self.first = bind("Process32FirstW", wt.BOOL, wt.HANDLE, entry)
        self.next = bind("Process32NextW", wt.BOOL, wt.HANDLE, entry)
        self.open = bind("OpenProcess", wt.HANDLE, wt.DWORD, wt.BOOL, wt.DWORD)
        self.close = bind("CloseHandle", wt.BOOL, wt.HANDLE)
        self.times = bind("GetProcessTimes", wt.BOOL, wt.HANDLE, *([ct.POINTER(wt.FILETIME)] * 4))
        count = bind("GetActiveProcessorCount", wt.DWORD, wt.WORD)
        self.cpus = int(count(0xffff)) or os.cpu_count() or 1

    def children(self):
        handle = self.snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
        if handle == ct.c_void_p(-1).value:
            raise ct.WinError(ct.get_last_error())
        try:
            item = _ProcessEntry()
            item.dwSize = ct.sizeof(item)
            children = {}
            ok = self.first(handle, ct.byref(item))
            while ok:
                children.setdefault(item.parent, []).append(item.pid)
                ok = self.next(handle, ct.byref(item))
            if ct.get_last_error() != 18:  # ERROR_NO_MORE_FILES
                raise ct.WinError(ct.get_last_error())
            return children
        finally:
            self.close(handle)

    def read(self, pid):
        handle = self.open(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return None
        try:
            times = [wt.FILETIME() for _ in range(4)]
            if not self.times(handle, *(ct.byref(t) for t in times)):
                return None
            created, _, kernel, user = [
                (t.dwHighDateTime << 32) | t.dwLowDateTime for t in times
            ]
            return created, kernel + user
        finally:
            self.close(handle)


def sample(api, root):
    children = api.children()
    stack = [(root, 0)]
    result = {}
    skipped = 0
    while stack:
        pid, parent_created = stack.pop()
        if pid in result:
            continue
        times = api.read(pid)
        if times is None or times[0] < parent_created:
            skipped += 1
            continue
        result[pid] = times
        stack.extend((child, times[0]) for child in children.get(pid, ()))
    if root not in result:
        raise RuntimeError("Root process exited or cannot be queried.")
    return result, skipped


def percentages(before, after, elapsed, cpus):
    return {pid: (ticks - before[pid][1]) * 100 / (elapsed * 10_000_000 * cpus)
            for pid, (created, ticks) in after.items()
            if pid in before and before[pid][0] == created and ticks >= before[pid][1]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--interval", type=float, default=1.0, help="seconds, default 1")
    parser.add_argument("--samples", type=int, default=30)
    args = parser.parse_args()
    if os.name != "nt":
        parser.error("Windows is required.")
    if not 0 < args.pid <= 0xffffffff or args.samples < 1 or not 0.1 <= args.interval <= 3600:
        parser.error("Use a valid PID, at least 1 sample and interval in [0.1, 3600].")

    api = WindowsTimes()
    before, _ = sample(api, args.pid)
    t = time.monotonic()
    totals = []
    print("CPU % of machine, logical CPUs =", api.cpus, flush=True)
    for i in range(args.samples):
        time.sleep(args.interval)
        after, skipped = sample(api, args.pid)
        end = time.monotonic()
        if before[args.pid][0] != after[args.pid][0]:
            raise RuntimeError("Root PID was reused.")
        values = percentages(before, after, end - t, api.cpus)
        total = sum(values.values())
        totals.append(total)
        detail = " ".join(f"{pid}={pct:.2f}%" for pid, pct in sorted(values.items()))
        print(f"{i+1:03d} dt={end-t:.3f}s total={total:.2f}% "
              f"new={len(after)-len(values)} skipped={skipped} {detail}", flush=True)
        before, t = after, end

    totals.sort()
    print(f"Group P50={median(totals):.2f}% P95={totals[math.ceil(len(totals)*.95)-1]:.2f}% "
          f"max={totals[-1]:.2f}%")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError) as exc:
        raise SystemExit(str(exc)) from None
