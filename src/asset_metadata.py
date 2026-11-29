"""Versioned .eravjmeta containers. File identity is independent of drive letters."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import re
import uuid
import zipfile
import zlib

from atomic_io import atomic_write_bytes, exclusive_lock

FORMAT = "easyreality.asset-metadata"
SCHEMA_VERSION = 1
READER_VERSION = 2
MAX_MEMBERS = 16
MAX_EXPANDED_BYTES = 128 * 1024 * 1024
# ZIP headers and deflate overhead are bounded above the existing expansion limit.
MAX_CONTAINER_BYTES = MAX_EXPANDED_BYTES + 1024 * 1024
MAX_JSON_BYTES = 8 * 1024 * 1024
THUMBNAIL_MEMBERS = frozenset({"thumbnail.json", "thumbnail.jpg", "thumbnail.png"})
MEMBERS = frozenset({"analysis.json", "manual.json", "fingerprints.bin", "bandfeat.bin",
                     "cover.jpg", "waveform.json"}) | THUMBNAIL_MEMBERS


class MetadataConflict(ValueError):
    pass


@dataclass
class Metadata:
    manifest: dict
    components: dict[str, bytes]
    verified: bool = False
    component_errors: dict[str, str] = field(default_factory=dict)
    payload: bytes = field(default=b"", repr=False)

    @property
    def revision(self) -> str:
        return self.manifest["revision"]

    def json_component(self, name: str) -> dict:
        return _json(self.components[name])


def companion_path(source: Path) -> Path:
    return Path(str(source) + ".eravjmeta")


def file_identity(source: Path, cancelled=None, *, progress=None, identity_cache=None) -> dict:
    source = Path(source)
    if identity_cache is not None:
        return identity_cache.identity(source, lambda: file_identity(source, cancelled, progress=progress),
                                       cancelled=cancelled, progress=progress)
    before = source.stat()
    digest = hashlib.sha256()
    processed = 0
    if progress is not None:
        progress(0, before.st_size)
    with source.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            if cancelled is not None and cancelled():
                raise InterruptedError("Content verification cancelled")
            digest.update(block)
            processed += len(block)
            if progress is not None:
                progress(processed, before.st_size)
    after = source.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError(f"Source changed during verification: {source}")
    return {"original_name": source.name, "size_bytes": after.st_size, "mtime_ns": after.st_mtime_ns,
            "content_hash": {"algorithm": "sha256", "value": digest.hexdigest()}}


def _json(payload: bytes) -> dict:
    if len(payload) > MAX_JSON_BYTES:
        raise ValueError("Metadata JSON exceeds size limit")
    def invalid(value):
        raise ValueError(f"Non-finite JSON number: {value}")
    value = json.loads(payload, parse_constant=invalid)
    if not isinstance(value, dict):
        raise ValueError("Metadata JSON must be an object")
    return value


def read_metadata(path: Path, source: Path | None = None, cancelled=None, *, progress=None,
                  identity_cache=None) -> Metadata:
    # Retain the exact bytes being verified. Another process can atomically replace
    # the sidecar while source hashing runs; rereading its path would mix revisions.
    if cancelled is not None and cancelled():
        raise InterruptedError("Metadata read cancelled")
    if isinstance(path, (str, os.PathLike)):
        with Path(path).open("rb") as stream:
            snapshot = stream.read(MAX_CONTAINER_BYTES + 1)
    else:
        path.seek(0)
        snapshot = path.read(MAX_CONTAINER_BYTES + 1)
    if len(snapshot) > MAX_CONTAINER_BYTES:
        raise ValueError("Metadata container exceeds size limit")
    with zipfile.ZipFile(io.BytesIO(snapshot)) as package:
        entries = package.infolist()
        names = [entry.filename for entry in entries]
        if (len(entries) > MAX_MEMBERS or len(set(names)) != len(names)
                or set(names) - (MEMBERS | {"manifest.json"})
                or sum(entry.file_size for entry in entries) > MAX_EXPANDED_BYTES):
            raise ValueError("Invalid metadata members or expansion size")
        if "manifest.json" not in names:
            raise ValueError("Missing metadata manifest")
        manifest_entry = package.getinfo("manifest.json")
        if manifest_entry.file_size > MAX_JSON_BYTES:
            raise ValueError("Metadata manifest exceeds size limit")
        manifest = _json(package.read("manifest.json"))
        minimum = manifest.get("min_reader_version", SCHEMA_VERSION)
        if (manifest.get("format") != FORMAT or manifest.get("schema_version") != SCHEMA_VERSION
                or type(minimum) is not int or not 1 <= minimum <= READER_VERSION):
            raise ValueError("Unsupported metadata format/version")
        if not isinstance(manifest.get("revision"), str) or not manifest["revision"]:
            raise ValueError("Missing metadata revision")
        asset = manifest.get("asset", {})
        if not isinstance(asset, dict):
            raise ValueError("Invalid metadata asset")
        identity = asset.get("content_hash", {})
        if (not isinstance(identity, dict) or asset.get("kind") not in ("video", "audio", "image")
                or identity.get("algorithm") != "sha256"
                or not re.fullmatch(r"[0-9a-f]{64}", str(identity.get("value", "")))
                or type(asset.get("size_bytes")) is not int or asset["size_bytes"] < 0):
            raise ValueError("Invalid metadata asset identity")
        descriptors = manifest.get("components")
        if not isinstance(descriptors, dict) or set(descriptors) != set(names) - {"manifest.json"}:
            raise ValueError("Metadata component manifest mismatch")
        if "analysis.json" not in descriptors:
            raise ValueError("Missing analysis component")
        components = {}
        component_errors = {}
        for name, descriptor in descriptors.items():
            try:
                if (not isinstance(descriptor, dict)
                        or not isinstance(descriptor.get("algorithm_version"), str)
                        or type(descriptor.get("parameters_version")) is not int):
                    raise ValueError(f"Invalid metadata component descriptor: {name}")
                limit = 1024 * 1024 if name in THUMBNAIL_MEMBERS else MAX_JSON_BYTES
                if (name in THUMBNAIL_MEMBERS or name.endswith(".json")) and package.getinfo(name).file_size > limit:
                    raise ValueError(f"Metadata component exceeds size limit: {name}")
                payload = package.read(name)
                if hashlib.sha256(payload).hexdigest() != descriptor.get("sha256"):
                    raise ValueError(f"Metadata checksum mismatch: {name}")
                if name.endswith(".json"):
                    _json(payload)
                components[name] = payload
            except (ValueError, EOFError, zipfile.BadZipFile, zlib.error) as exc:
                if name not in THUMBNAIL_MEMBERS:
                    raise
                # Rebuildable pictures must not invalidate verified analysis/manual results.
                component_errors[name] = str(exc)
    result = Metadata(manifest, components, component_errors=component_errors, payload=snapshot)
    if source is not None:
        actual = file_identity(source, cancelled, progress=progress, identity_cache=identity_cache)
        if (actual["size_bytes"] != asset["size_bytes"]
                or actual["content_hash"] != identity):
            raise ValueError("Metadata belongs to different source content")
        result.verified = True
    return result


def write_metadata(source: Path, analysis: dict, *, kind: str, algorithm_version: str,
                   manual: dict | None = None, attachments: dict[str, bytes] | None = None,
                   expected_revision: str | None = None, destination: Path | None = None,
                   producer_version: str = "dev", cancelled=None, identity_cache=None) -> Metadata:
    """Require the observed revision to replace an existing companion, never guess a winner."""
    target = Path(destination) if destination is not None else companion_path(source)
    source = Path(source)
    if os.path.normcase(str(target.resolve())) == os.path.normcase(str(source.resolve())):
        raise ValueError("Metadata destination cannot replace the source")
    asset = file_identity(source, cancelled, identity_cache=identity_cache)
    asset["kind"] = kind
    payloads = dict(attachments or {})
    if set(payloads) - (MEMBERS - {"analysis.json", "manual.json"}):
        raise ValueError("Unsupported attachment name")
    for name, value in (("analysis.json", analysis), ("manual.json", manual)):
        if value is not None:
            payloads[name] = json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
    manifest = {"format": FORMAT, "schema_version": SCHEMA_VERSION,
                "min_reader_version": 2 if THUMBNAIL_MEMBERS.intersection(payloads) else 1,
                "asset": asset, "producer": {"app": "AutoVJ", "version": producer_version},
                "created_at": datetime.now(timezone.utc).isoformat(),
                "revision": uuid.uuid4().hex, "parent_revision": expected_revision,
                "components": {name: {"sha256": hashlib.sha256(value).hexdigest(),
                                       "algorithm_version": "thumbnail-v1" if name in THUMBNAIL_MEMBERS else algorithm_version,
                                       "parameters_version": 1}
                               for name, value in payloads.items()}}
    memory = io.BytesIO()
    with zipfile.ZipFile(memory, "w", compression=zipfile.ZIP_DEFLATED) as package:
        package.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, allow_nan=False))
        for name, payload in payloads.items():
            package.writestr(name, payload)
    # Validate writer output with the same bounds as external input before touching a target.
    validated = read_metadata(io.BytesIO(memory.getvalue()))
    if validated.component_errors:
        raise ValueError(f"Invalid writer thumbnail components: {validated.component_errors}")
    with exclusive_lock(Path(str(target) + ".lock")):
        current = read_metadata(target) if target.exists() else None
        if (current.revision if current else None) != expected_revision:
            raise MetadataConflict(f"Companion changed: {target}")
        if cancelled is not None and cancelled():
            raise InterruptedError("Metadata write cancelled")
        latest_stat = source.stat()
        if (latest_stat.st_size, latest_stat.st_mtime_ns) != (asset["size_bytes"], asset["mtime_ns"]):
            raise ValueError("Source changed before metadata commit")
        atomic_write_bytes(target, memory.getvalue())
    return Metadata(manifest, payloads, verified=True, payload=memory.getvalue())
