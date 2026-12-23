"""Read-only Windows media capability detector. Unknown -> None."""
import os
import ctypes as C
from ctypes import wintypes as W
import struct
import threading
from contextlib import contextmanager

if os.name == "nt":
    k = C.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.argtypes = [W.LPCWSTR,W.DWORD,W.DWORD,C.c_void_p,W.DWORD,W.DWORD,W.HANDLE]
    k.CreateFileW.restype = W.HANDLE
    k.DeviceIoControl.argtypes = [W.HANDLE,W.DWORD,C.c_void_p,W.DWORD,C.c_void_p,W.DWORD,C.POINTER(W.DWORD),C.c_void_p]
    k.DeviceIoControl.restype = W.BOOL
    k.CloseHandle.argtypes = [W.HANDLE]
    k.GetVolumePathNameW.argtypes = [W.LPCWSTR,W.LPWSTR,W.DWORD]
    k.GetVolumeNameForVolumeMountPointW.argtypes = [W.LPCWSTR,W.LPWSTR,W.DWORD]
    k.GetDriveTypeW.argtypes = [W.LPCWSTR]


@contextmanager
def _open(name):
    # No data access, permit other readers/writers, OPEN_EXISTING.
    h = k.CreateFileW(name, 0, 3, None, 3, 0, None)
    if h in (None, C.c_void_p(-1).value):
        raise C.WinError(C.get_last_error())
    try:
        yield h
    finally:
        k.CloseHandle(h)


def _ioctl(h, code, request=b""):
    out = C.create_string_buffer(256)
    count = W.DWORD()
    if not k.DeviceIoControl(h, code, request, len(request), out, len(out), C.byref(count), None):
        raise C.WinError(C.get_last_error())
    return out.raw[:count.value]


def _seek(h):
    # IOCTL_STORAGE_QUERY_PROPERTY, StorageDeviceSeekPenaltyProperty, PropertyStandardQuery
    out = _ioctl(h, 0x2D1400, struct.pack("<III", 7, 0, 0))
    if len(out) >= 12:
        version,size,flag = struct.unpack_from("<IIB", out)
        if version >= 12 and 12 <= size <= len(out) and flag in (0,1):
            return bool(flag)
    return None


def volume(path):
    if os.name != "nt" or not path:
        return None
    path = os.path.abspath(os.fspath(path))
    if path.startswith("\\\\") or k.GetDriveTypeW(os.path.splitdrive(path)[0] + "\\") != 3:
        return None
    path = os.path.realpath(path)
    mount = C.create_unicode_buffer(32768)
    guid = C.create_unicode_buffer(128)
    if (k.GetVolumePathNameW(path, mount, len(mount)) and k.GetDriveTypeW(mount.value) == 3
            and k.GetVolumeNameForVolumeMountPointW(mount.value, guid, len(guid))):
        return guid.value.rstrip("\\")
    return None


def _disk_numbers(h):
    # VOLUME_DISK_EXTENTS: DWORD count, 4 bytes padding, DISK_EXTENT[...].
    # 24 bytes per extent (DWORD DiskNumber, pad, two LARGE_INTEGER values).
    out = _ioctl(h, 0x560000)
    if len(out) < 8:
        return ()
    n, = struct.unpack_from("<I", out)
    if not n or len(out) < 8 + 24*n:
        return ()
    return tuple(sorted({struct.unpack_from("<I", out, 8+i*24)[0] for i in range(n)}))


def _physical_seek(n):
    try:
        with _open(r"\\.\PhysicalDrive" + str(n)) as h:
            return _seek(h)
    except OSError:
        return None


def disk_profile(path):
    """Return (physical_disk_ids, seek_penalty). Only False is fast.

    Cache by volume within a scan only. For unknown volume membership, share
    one conservative budget. No inference from drive letters or filenames.
    """
    try:
        name = volume(path)
        if not name:
            return (), None
        with _open(name) as h:
            try:
                direct = _seek(h)
            except OSError:
                direct = None
            try:
                disks = _disk_numbers(h)
            except OSError:
                disks = ()
        if direct is True:
            return disks, True
        if not disks:
            return (), None
        if direct is False and len(disks) == 1:
            return disks, False
        hints = [_physical_seek(n) for n in disks]
        # Never call a mixed or partly unknown volume fast.
        return disks, True if True in hints else (None if None in hints else False)
    except (OSError, ValueError, TypeError):
        return (), None


def seek_penalty(path):
    return disk_profile(path)[1]




_CHUNK = 2 * 1024 * 1024


def enough_memory(size):
    """Bound each file to a fraction of available RAM, including reclaimable cache."""
    if os.name != "nt" or size <= 0 or size > 1024 ** 3:
        return False
    # MEMORYSTATUSEX starts with length, load, total and available physical bytes.
    data = C.create_string_buffer(64)
    struct.pack_into("<I", data, 0, len(data))
    if not k.GlobalMemoryStatusEx(data):
        return False
    available = struct.unpack_from("<Q", data, 16)[0]
    return available >= max(1536 * 1024 ** 2, size * 7)


class ScanPrefetch:
    """Warm the OS cache in file order. Decoders still open the original path."""

    def __init__(self):
        self._reader = threading.Lock()
        self._checked = {}

    def prepare(self, path, cancelled, idle):
        if cancelled() or not idle():
            return
        try:
            # Recheck per folder for volume mount points. Only a confirmed
            # rotational drive gets the sequential reader. Cache per scan.
            key = os.path.normcase(os.path.dirname(os.path.abspath(path)))
            if key not in self._checked:
                self._checked[key] = seek_penalty(path)
            if not self._checked[key]:
                return
            size = os.path.getsize(path)
            if not enough_memory(size):
                return
            # Share one warm-up stream even across partitions on the same disk.
            while not self._reader.acquire(timeout=.05):
                if cancelled() or not idle():
                    return
            try:
                if cancelled() or not idle() or not enough_memory(size):
                    return
                buf = bytearray(min(size, _CHUNK))
                with open(path, 'rb', buffering=0) as stream:
                    while size > 0 and not cancelled() and idle():
                        count = stream.readinto(buf)
                        if not count:
                            break
                        size -= count
            finally:
                self._reader.release()
        except (OSError, MemoryError, ValueError, TypeError):
            # Missing, changing and corrupt files go through normal issue handling.
            return
