"""Versioned embedded-media cache. Both standalone apps carry this stdlib helper."""
import json
import os
from pathlib import Path, PurePosixPath
import tempfile
import zipfile


def _replace(path, write):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".ercue-", delete=False) as output:
            temporary = Path(output.name)
            write(output)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def extract_cached(package_path, destination):
    """Reuse only a verified member identity and unchanged extracted file."""
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    index = destination / ".ercue-cache.json"
    try:
        previous = json.loads(index.read_text(encoding="utf-8"))
        if (not isinstance(previous, dict) or previous.get("schema_version") != 1
                or previous.get("format") != "easyreality.cue-media-cache"
                or not isinstance(previous.get("members"), dict)):
            previous = {}
    except (OSError, ValueError):
        previous = {}
    members, result, seen = {}, {}, set()
    with zipfile.ZipFile(package_path) as archive:
        for entry in archive.infolist():
            if not entry.filename.startswith("media/") or entry.is_dir():
                continue
            inner = entry.filename[6:]
            parts = inner.split("/")
            if (not inner or "\\" in inner or ":" in inner
                    or any(p in ("", ".", "..") or p.rstrip(". ") != p for p in parts)):
                raise ValueError(f"Unsafe embedded media name: {entry.filename}")
            name = PurePosixPath(inner).name
            if name.casefold() == index.name.casefold():
                raise ValueError(f"Reserved embedded media name: {name}")
            if name.casefold() in seen:
                raise ValueError(f"Duplicate embedded media name: {name}")
            seen.add(name.casefold())
            target = destination / name
            if target.is_symlink() or target.resolve().parent != destination.resolve():
                raise ValueError(f"Embedded media target escaped its cache: {name}")
            identity = {"crc32": entry.CRC, "size": entry.file_size}
            old = previous.get("members", {}).get(name, {})
            current = target.stat() if target.is_file() else None
            if not (current and old == dict(identity, mtime_ns=current.st_mtime_ns)
                    and current.st_size == entry.file_size):
                def copy(output):
                    with archive.open(entry) as source:
                        while block := source.read(1024 * 1024):
                            output.write(block)
                _replace(target, copy)  # ZipFile verifies CRC before replacing a usable old file.
            members[name] = dict(identity, mtime_ns=target.stat().st_mtime_ns)
            result[name] = str(target)
    value = {"format": "easyreality.cue-media-cache", "schema_version": 1, "members": members}
    if value != previous:
        payload = json.dumps(value, ensure_ascii=False).encode("utf-8")
        _replace(index, lambda output: output.write(payload))
    return result
