"""Reuse full content hashes only while a local file's change identity is stable."""
from contextlib import closing
from functools import lru_cache
import json
import logging
import os
from pathlib import Path
import re
import sqlite3

LOG = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _windows_api():
    import ctypes
    from ctypes import wintypes as w

    class BasicInfo(ctypes.Structure):
        _fields_ = [(name, ctypes.c_longlong) for name in
                    ("creation", "access", "write", "change")] + [("attributes", w.DWORD)]

    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE]
    api.CreateFileW.restype = w.HANDLE
    api.CloseHandle.argtypes = [w.HANDLE]
    api.CloseHandle.restype = w.BOOL
    api.GetFileInformationByHandleEx.argtypes = [w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD]
    api.GetFileInformationByHandleEx.restype = w.BOOL
    api.GetVolumeInformationByHandleW.argtypes = [w.HANDLE, w.LPWSTR, w.DWORD,
        ctypes.POINTER(w.DWORD), ctypes.POINTER(w.DWORD), ctypes.POINTER(w.DWORD), w.LPWSTR, w.DWORD]
    api.GetVolumeInformationByHandleW.restype = w.BOOL
    api.GetDriveTypeW.argtypes = [w.LPCWSTR]
    api.GetDriveTypeW.restype = w.UINT
    return api, BasicInfo


def _windows_change_time(source):
    import ctypes
    api, basic_type = _windows_api()
    if str(source).startswith("\\\\") or api.GetDriveTypeW(source.anchor) == 4:
        return None  # Remote metadata caches do not establish a local change identity.
    handle = api.CreateFileW(str(source), 0x80, 7, None, 3, 0, None)  # attributes only; share read/write/delete
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        filesystem = ctypes.create_unicode_buffer(32)
        if not api.GetVolumeInformationByHandleW(handle, None, 0, None, None, None, filesystem, len(filesystem)):
            raise ctypes.WinError(ctypes.get_last_error())
        if filesystem.value.upper() not in ("NTFS", "REFS"):
            return None
        basic = basic_type()
        if not api.GetFileInformationByHandleEx(handle, 0, ctypes.byref(basic), ctypes.sizeof(basic)):
            raise ctypes.WinError(ctypes.get_last_error())
        return basic.change or None
    finally:
        api.CloseHandle(handle)


def file_stamp(source):
    """No media reads. Windows ctime is creation time, so query ChangeTime explicitly."""
    source = Path(source).resolve()
    stat = source.stat()
    if not stat.st_ino:
        return None
    try:
        changed = _windows_change_time(source) if os.name == "nt" else stat.st_ctime_ns
    except OSError:
        LOG.debug("Cannot establish file change identity for %s; using full hash", source, exc_info=True)
        return None
    if changed is None:
        return None
    return {"device": stat.st_dev, "file": stat.st_ino, "size": stat.st_size,
            "mtime": stat.st_mtime_ns, "changed": changed}


class IdentityCache:
    def __init__(self, path):
        self.path = Path(path)

    def _lookup(self, key, stamp):
        if not self.path.is_file():
            return None
        with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
            if db.execute("PRAGMA user_version").fetchone()[0] != 1:
                return None
            row = db.execute("SELECT signature,sha256 FROM identities WHERE path=?", (key,)).fetchone()
        if row and json.loads(row[0]) == stamp and re.fullmatch(r"[0-9a-f]{64}", row[1]):
            return row[1]
        return None

    def _store(self, key, stamp, digest):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1):
                raise ValueError(f"Unsupported media identity cache version: {version}")
            # Normal reads must not rewrite the schema header or contend with a writer.
            if version == 0:
                db.execute("BEGIN IMMEDIATE")
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if version not in (0, 1):
                    raise ValueError(f"Unsupported media identity cache version: {version}")
                db.execute("CREATE TABLE IF NOT EXISTS identities(path TEXT PRIMARY KEY,signature TEXT,sha256 TEXT)")
                db.execute("PRAGMA user_version=1")
            db.execute("INSERT OR REPLACE INTO identities VALUES (?,?,?)",
                       (key, json.dumps(stamp, sort_keys=True), digest))

    def identity(self, source, verify, *, cancelled=None, progress=None):
        source = Path(source).resolve()
        if cancelled is not None and cancelled():
            raise InterruptedError("Content verification cancelled")
        before = file_stamp(source)
        key = os.path.normcase(str(source))
        digest = None
        if before is not None:
            try:
                digest = self._lookup(key, before)
            except (OSError, sqlite3.Error, ValueError, TypeError):
                LOG.debug("Cannot read identity cache %s; using full hash", self.path, exc_info=True)
        if digest is not None and file_stamp(source) == before:
            if cancelled is not None and cancelled():
                raise InterruptedError("Content verification cancelled")
            if progress is not None:
                progress(before["size"], before["size"])
            return {"original_name": source.name, "size_bytes": before["size"], "mtime_ns": before["mtime"],
                    "content_hash": {"algorithm": "sha256", "value": digest}}
        result = verify()
        after = file_stamp(source)
        if before is not None and after != before:
            raise ValueError(f"Source changed during verification: {source}")
        if before is not None:
            try:
                self._store(key, before, result["content_hash"]["value"])
            except (OSError, sqlite3.Error, ValueError):
                # This index is disposable; a cache write failure cannot lose valid analysis.
                LOG.debug("Cannot persist identity cache %s", self.path, exc_info=True)
        return result
