"""Portable static video thumbnails; no Qt or media decoding imports."""
from __future__ import annotations

import hashlib
import io
import json
import logging
from pathlib import Path

from PIL import Image

from app_paths import storage_join
from atomic_io import atomic_write_bytes

LOG = logging.getLogger(__name__)
MAX_BYTES = 1024 * 1024
MAX_EDGE = 1024


def cache_path(source, mtime, directory, ext=".jpg") -> Path:
    key = hashlib.md5(f"{source}|{int(mtime)}".encode("utf-8")).hexdigest()[:16]
    return Path(directory) / (key + ext)


def _inspect(payload, ext):
    if len(payload) > MAX_BYTES:
        raise ValueError("Thumbnail exceeds 1 MiB")
    with Image.open(io.BytesIO(payload)) as image:
        if image.format != ("PNG" if ext == ".png" else "JPEG"):
            raise ValueError("Thumbnail format does not match its name")
        if not (0 < image.width <= MAX_EDGE and 0 < image.height <= MAX_EDGE):
            raise ValueError("Thumbnail dimensions exceed limit")
        size = image.size
        image.verify()
    return size


def collect(source: Path, root: Path) -> dict[str, bytes]:
    """Carry existing pictures only: saving metadata must not decode a video."""
    source = Path(source)
    directory = storage_join(str(root), "thumbs")
    for ext in (".png", ".jpg"):
        path = cache_path(str(source), source.stat().st_mtime, directory, ext)
        if not path.is_file():
            continue
        try:
            if path.stat().st_size > MAX_BYTES:
                raise ValueError("Thumbnail exceeds 1 MiB")
            payload = path.read_bytes()
            width, height = _inspect(payload, ext)
            # Legacy video thumbnail writers use PNG exclusively for alpha video.
            info = {"version": 1, "has_alpha": ext == ".png", "width": width, "height": height}
            return {"thumbnail.json": json.dumps(info).encode(), "thumbnail" + ext: payload}
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
            LOG.warning("Cannot carry thumbnail %s: %s", path, exc)
    return {}


def restore_legacy_cache(source, mtime, root, legacy_directory):
    """Reuse a previous local thumbnail before scheduling expensive video work."""
    directory = Path(storage_join(str(root), "thumbs"))
    legacy_directory = Path(legacy_directory)
    if directory.resolve() == legacy_directory.resolve():
        return None
    for ext in (".png", ".jpg"):
        old = cache_path(str(source), mtime, legacy_directory, ext)
        if not old.is_file():
            continue
        try:
            if old.stat().st_size > MAX_BYTES:
                raise ValueError("Thumbnail exceeds 1 MiB")
            payload = old.read_bytes()
            _inspect(payload, ext)
            target = cache_path(str(source), mtime, directory, ext)
            atomic_write_bytes(target, payload)
            return target
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
            LOG.warning("Cannot reuse legacy thumbnail %s: %s", old, exc)
    return None


def restore(source: Path, root: Path, metadata, *, allow_unverified=False) -> Path | None:
    """Restore bounded validated pictures; emergency import may opt out of source hashing."""
    if metadata.manifest["asset"]["kind"] != "video":
        return None
    if not metadata.verified and not allow_unverified:
        LOG.warning("Thumbnail requires verified media identity: %s", source)
        return None
    if metadata.component_errors:
        LOG.warning("Optional thumbnail components rejected for %s: %s", source, metadata.component_errors)
    if "thumbnail.json" not in metadata.components:
        return None
    try:
        names = {name for name in metadata.components if name.startswith("thumbnail.")}
        for name in names:
            descriptor = metadata.manifest["components"][name]
            if descriptor["algorithm_version"] != "thumbnail-v1" or descriptor["parameters_version"] != 1:
                raise ValueError("Unsupported thumbnail component version")
        info = metadata.json_component("thumbnail.json")
        if (type(info.get("version")) is not int or info["version"] != 1
                or type(info.get("has_alpha")) is not bool
                or type(info.get("width")) is not int or type(info.get("height")) is not int):
            raise ValueError("Invalid thumbnail information")
        ext = ".png" if info["has_alpha"] else ".jpg"
        if names != {"thumbnail.json", "thumbnail" + ext}:
            raise ValueError("Incomplete or ambiguous thumbnail components")
        payload = metadata.components["thumbnail" + ext]
        if _inspect(payload, ext) != (info.get("width"), info.get("height")):
            raise ValueError("Thumbnail dimensions differ from metadata")
        directory = storage_join(str(root), "thumbs")
        target = cache_path(str(source), source.stat().st_mtime, directory, ext)
        if not target.is_file() or target.stat().st_size != len(payload) or target.read_bytes() != payload:
            atomic_write_bytes(target, payload)
        other = cache_path(str(source), source.stat().st_mtime, directory, ".jpg" if ext == ".png" else ".png")
        other.unlink(missing_ok=True)
        return target
    except (OSError, ValueError, SyntaxError, KeyError, Image.DecompressionBombError) as exc:
        LOG.warning("Cannot restore optional thumbnail for %s: %s", source, exc)
        return None


def restore_companion(source, root):
    """Backfill for collected projects/startup, where no import worker ran."""
    import zipfile
    from asset_metadata import companion_path, read_metadata
    source = Path(source)
    sidecar = companion_path(source)
    if sidecar.is_file():
        try:
            metadata = read_metadata(sidecar)
            # Old analysis-only sidecars cannot restore a thumbnail. Do not hash
            # an entire video (often hundreds of MB) just to discover this.
            if "thumbnail.json" not in metadata.components:
                return None
            from media_identity import IdentityCache
            cache = IdentityCache(Path(root) / "library" / "source-identities.sqlite")
            return restore(source, Path(root), read_metadata(sidecar, source, identity_cache=cache))
        except (OSError, ValueError, zipfile.BadZipFile) as exc:
            LOG.warning("Cannot reuse companion thumbnail for %s: %s", source, exc)
    return None
