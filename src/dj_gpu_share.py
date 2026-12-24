"""Let the video output share the graphics card with DJ software in front.

Windows serves the foreground program's GPU work first. VirtualDJ separating
stems in front holds every other program, OBS included, for 100 to 250 ms at a
time. At the idle GPU class it still gets all spare time but no longer blocks.
Raising our own class instead starves OBS even more.
"""
import ctypes
import logging
import os
import threading
from ctypes import wintypes

_IDLE, _NORMAL = 0, 2
_ACCESS = 0x0200 | 0x0400 | 0x00100000      # set / query information, synchronize


class _Entry(ctypes.Structure):             # PROCESSENTRY32W
    _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD),
                ("pid", wintypes.DWORD), ("heap", ctypes.c_size_t),
                ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
                ("parent", wintypes.DWORD), ("priority", wintypes.LONG),
                ("flags", wintypes.DWORD), ("name", wintypes.WCHAR * 260)]


class _Windows:
    def __init__(self):
        # Private DLL objects: other modules may change the shared prototypes.
        k, g = ctypes.WinDLL("kernel32"), ctypes.WinDLL("gdi32")
        handle, dword = wintypes.HANDLE, wintypes.DWORD
        self._snapshot = k.CreateToolhelp32Snapshot
        self._snapshot.argtypes, self._snapshot.restype = (dword, dword), handle
        self._first, self._next = k.Process32FirstW, k.Process32NextW
        for call in (self._first, self._next):
            call.argtypes = (handle, ctypes.POINTER(_Entry))
        self._open = k.OpenProcess
        self._open.argtypes, self._open.restype = (dword, wintypes.BOOL, dword), handle
        self._wait = k.WaitForSingleObject
        self._wait.argtypes, self._wait.restype = (handle, dword), dword
        self.close = k.CloseHandle
        self.close.argtypes = (handle,)
        self._get = g.D3DKMTGetProcessSchedulingPriorityClass
        self._get.argtypes = (handle, ctypes.POINTER(ctypes.c_int))
        self._set = g.D3DKMTSetProcessSchedulingPriorityClass
        self._set.argtypes = (handle, ctypes.c_int)

    def pids(self, names):
        snap = self._snapshot(2, 0)
        if snap in (None, ctypes.c_void_p(-1).value):
            return []
        entry, found = _Entry(size=ctypes.sizeof(_Entry)), []
        try:
            more = self._first(snap, ctypes.byref(entry))
            while more:
                if entry.name.lower() in names:
                    found.append(entry.pid)
                more = self._next(snap, ctypes.byref(entry))
        finally:
            self.close(snap)
        return found

    def open(self, pid):
        return self._open(_ACCESS, False, pid)

    def exited(self, handle):
        return self._wait(handle, 0) == 0

    def gpu_class(self, handle):
        value = ctypes.c_int(_NORMAL)
        self._get(handle, ctypes.byref(value))
        return value.value

    def set_gpu_class(self, handle, value):
        return self._set(handle, value) == 0


class DjGpuShare:
    """Between start() and stop(), keep DJ programs at the idle GPU class."""

    def __init__(self, names=("virtualdj.exe",), interval=3.0):
        self._names, self._interval = names, interval
        self._thread = self._stop = None

    def start(self):
        if os.name != "nt" or self._thread is not None:
            return
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(self._stop,),
                                        daemon=True, name="autovj-dj-gpu-share")
        self._thread.start()

    def stop(self):
        """Put the original class back. The DJ program may outlive this one."""
        thread, self._thread = self._thread, None
        if thread is not None:
            self._stop.set()
            thread.join(timeout=2.0)

    def _run(self, stop):
        held, refused, win = {}, set(), None    # held: pid -> (handle, class before)
        try:
            win = _Windows()
            while True:
                for pid in [p for p, (h, _) in held.items() if win.exited(h)]:
                    win.close(held.pop(pid)[0])
                for pid in win.pids(self._names):
                    if pid in held or pid in refused:
                        continue
                    handle = win.open(pid)
                    if not handle:              # usually it runs as administrator
                        refused.add(pid)
                        logging.warning("DJ GPU share: access to the DJ program was refused")
                        continue
                    before = win.gpu_class(handle)
                    if win.set_gpu_class(handle, _IDLE):
                        # Idle already: left behind by a run that was killed.
                        held[pid] = handle, before if before != _IDLE else _NORMAL
                    else:                       # still starting, no graphics yet
                        win.close(handle)
                if stop.wait(self._interval):
                    break
        except (AttributeError, OSError, ctypes.ArgumentError) as exc:
            logging.warning("DJ GPU share stopped: %s", type(exc).__name__)
        finally:
            for handle, before in held.values():
                win.set_gpu_class(handle, before)
                win.close(handle)
