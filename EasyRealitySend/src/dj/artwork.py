"""Embedded audio artwork only. File reads and image decoding stay off the send loop."""
import base64
import hashlib
import os
from pathlib import Path
import threading

_MAX = 8 * 1024 * 1024


def _picture(path):
    """Locate a bounded JPEG/PNG in an ID3 APIC or FLAC picture block."""
    with path.open("rb") as f:
        head = f.read(10)
        if head[:3] == b"ID3" and head[3] in (3, 4):
            def size(raw):
                return sum((v & 127) << (7 * (3 - i)) for i, v in enumerate(raw))
            data = f.read(min(size(head[6:]), _MAX))
            pos = 0
            while pos + 10 <= len(data):
                kind, raw = data[pos:pos+4], data[pos+4:pos+8]
                n = size(raw) if head[3] == 4 else int.from_bytes(raw, "big")
                pos += 10
                if not n or pos + n > len(data):
                    break
                if kind == b"APIC":
                    field = data[pos:pos+n]
                    for signature in (b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n"):
                        offset = field.find(signature)
                        if offset >= 0:
                            return field[offset:]
                pos += n
        elif head[:4] == b"fLaC":
            f.seek(4)
            while f.tell() < _MAX:
                header = f.read(4)
                if len(header) < 4:
                    break
                n = int.from_bytes(header[1:], "big")
                if not n or f.tell() + n > _MAX:
                    break
                if header[0] & 127 == 6:
                    block = f.read(n)
                    pos = 4
                    for _ in range(2):
                        pos += 4 + int.from_bytes(block[pos:pos+4], "big")
                    pos += 16
                    length = int.from_bytes(block[pos:pos+4], "big")
                    return block[pos+4:pos+4+length]
                if header[0] & 128:
                    break
                f.seek(n, os.SEEK_CUR)
    return b""


def _local_audio(filename):
    path = Path(filename)
    if not path.is_absolute() or str(path).startswith(("\\", "//")):
        return None
    if path.suffix.lower() not in {".mp3", ".flac", ".wav", ".aif", ".aiff", ".m4a",
                                   ".mp4", ".aac", ".opus", ".ogg", ".wma"}:
        return None
    if os.name == "nt":
        from ctypes import windll
        # Reject remote mapped drives as well as UNC and device paths.
        if ":" in str(path)[2:] or windll.kernel32.GetDriveTypeW(path.anchor) not in (2, 3):
            return None
        path = path.resolve(strict=True)
        if str(path).startswith("\\") or windll.kernel32.GetDriveTypeW(path.anchor) not in (2, 3):
            return None
    if not path.is_file() or not 0 < path.stat().st_size <= 512 * 1024 * 1024:
        return None
    return path


def _content_id(path, cancel):
    digest = hashlib.md5(usedforsecurity=False)
    with path.open("rb") as source:
        stat = os.fstat(source.fileno())
        for _ in range(512):
            if cancel():
                return None
            data = source.read(1024 * 1024)
            if not data:
                break
            digest.update(data)
        if source.read(1):
            return None
    after = path.stat()
    if (after.st_size, after.st_mtime_ns, after.st_ino) != (stat.st_size, stat.st_mtime_ns, stat.st_ino):
        return None
    return digest.hexdigest()


def thumbnail(filename):
    path = Path(filename)
    if not path.is_absolute() or str(path).startswith(("\\", "//")):
        return ""
    if path.suffix.lower() not in (".mp3", ".flac", ".aac", ".aif", ".aiff"):
        return ""
    data = _picture(path)
    if not data.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")):
        return ""
    from PySide6.QtCore import QBuffer, QIODevice, Qt
    from PySide6.QtGui import QImageReader, QImage
    source = QBuffer()
    source.setData(data)
    source.open(QIODevice.ReadOnly)
    reader = QImageReader(source)
    size = reader.size()
    if size.isEmpty() or size.width() * size.height() > 16_777_216:
        return ""
    size.scale(96, 96, Qt.KeepAspectRatio)
    reader.setScaledSize(size)
    image = reader.read()
    if image.isNull():
        return ""
    # Blit into a fresh image to discard source EXIF and text metadata.
    from PySide6.QtGui import QPainter
    clean = QImage(image.size(), QImage.Format_RGB32)
    clean.fill(Qt.black)
    painter = QPainter(clean)
    painter.drawImage(0, 0, image)
    painter.end()
    out = QBuffer()
    out.open(QIODevice.WriteOnly)
    if clean.save(out, "JPEG", 72) and out.size() <= 11520:
        return base64.b64encode(bytes(out.data())).decode("ascii")
    return ""


class CoverSender:
    """Keep one latest request per deck and emit at most one fragment per tick."""

    def __init__(self):
        self._lock = threading.Condition()
        self._pending = {}
        self._ready = {}
        self._keys = {}
        self._active = {}
        self._ids = {}
        self._stop = False
        self._thread = threading.Thread(target=self._worker, name="dj-art", daemon=True)
        self._thread.start()

    def stop(self):
        with self._lock:
            self._stop = True
            self._lock.notify()
        self._thread.join(0.5)

    def _worker(self):
        while True:
            with self._lock:
                self._lock.wait_for(lambda: self._pending or self._stop)
                if self._stop:
                    return
                deck = next(iter(self._pending))
                key = self._pending.pop(deck)
            def stale():
                with self._lock:
                    return self._stop or self._keys.get(deck) != key

            try:
                path = _local_audio(key[1])
                if path is None:
                    continue
                try:
                    data = thumbnail(path)
                except Exception:
                    # Unreadable artwork must not disable file identity or DJ data.
                    data = ""
                if data and not stale():
                    with self._lock:
                        self._ready[deck] = key, data
                digest = _content_id(path, stale)
                if digest:
                    with self._lock:
                        self._ids[deck] = key, digest
            except (OSError, ValueError, RuntimeError):
                # The file may have moved or its removable drive gone offline.
                continue

    def content_id(self, deck):
        with self._lock:
            item = self._ids.get(deck["id"])
            if item and deck["loaded"] and item[0] == (deck["revision"], deck["track"].get("path")):
                return item[1]
        return None

    def tick(self, state, now, send):
        with self._lock:
            for d in state["decks"]:
                deck = d["id"]
                key = d["revision"], d["track"].get("path")
                if not d["loaded"]:
                    key = None
                if self._keys.get(deck) != key:
                    self._keys[deck] = key
                    self._active.pop(deck, None)
                    self._ids.pop(deck, None)
                    self._pending.pop(deck, None)
                    if key and key[1]:
                        self._pending[deck] = key
                        self._lock.notify()
                item = self._ready.pop(deck, None)
                if item and item[0] == key:
                    self._active[deck] = item[1], 0, now
        for deck, (data, index, due) in self._active.items():
            if now < due:
                continue
            count = (len(data) + 959) // 960
            send("art", {"schema": state["schema"], "session": state["session"],
                         "deck": deck, "revision": self._keys[deck][0],
                         "index": index, "count": count,
                         "data": data[index*960:(index+1)*960]}, now)
            index = (index + 1) % count
            self._active[deck] = data, index, now if index else now + 10.0
            break
