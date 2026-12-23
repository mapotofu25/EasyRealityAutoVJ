"""Verified reference/collected stage packages. All expensive work runs off the GUI."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import tempfile
import uuid
import zipfile

from asset_metadata import companion_path, file_identity, read_metadata
from atomic_io import atomic_write_json
from data_schema import StateParts, join_state, split_state
from project_store import FORMAT as PROJECT_FORMAT, VERSION as PROJECT_VERSION, write_project
from recognition_bundle import export_recognition, import_recognition
from erlib.format import LibReader

FORMAT = "easyreality.stage-package"
VERSION = 1
MAX_JSON = 32 * 1024 * 1024
MAX_MEMBERS = 100000


class MissingDependencies(ValueError):
    def __init__(self, missing):
        self.missing = missing
        super().__init__(f"Missing required dependencies: {len(missing)}")


def remap(value, mapping):
    if isinstance(value, str):
        return mapping.get(value, value)
    if isinstance(value, list):
        return [remap(item, mapping) for item in value]
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            renamed = mapping.get(key, key)
            mapped = remap(item, mapping)
            if renamed in result and result[renamed] != mapped:
                raise ValueError(f"Relocation would merge conflicting records: {renamed}")
            result[renamed] = mapped
        return result
    return deepcopy(value)


def _paths(value):
    if isinstance(value, str):
        if os.path.isabs(value) and not value.endswith((".eravjproject", ".eravjpack")):
            yield value
    elif isinstance(value, dict):
        for key, child in value.items():
            yield from _paths(key)
            yield from _paths(child)
    elif isinstance(value, list):
        for child in value:
            yield from _paths(child)


def _json(payload):
    if len(payload) > MAX_JSON:
        raise ValueError("Package JSON exceeds size limit")
    result = json.loads(payload)
    if not isinstance(result, dict):
        raise ValueError("Package JSON must be an object")
    return result


def _name(name):
    path = PurePosixPath(name)
    if (not name or "\\" in name or ":" in name or path.is_absolute()
            or any(part in (".", "..", "") or part.rstrip(". ") != part for part in name.split("/"))):
        raise ValueError(f"Unsafe package member: {name}")
    if any(part.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", *[f"COM{i}" for i in range(1,10)], *[f"LPT{i}" for i in range(1,10)]}
           for part in path.parts):
        raise ValueError(f"Reserved Windows package member: {name}")
    return path


def dependencies(state):
    project = split_state(state).project
    resources = {path: {"source": path, "required": True} for path in _paths(project)
                 if Path(path).suffix or Path(path).is_file()}
    for path in state.get("music_library", []):
        resources.setdefault(path, {"source": path, "required": False})["required"] = False
    for entry in state.get("cue", {}).get("sheets", []):
        path = entry.get("path")
        if not path or not Path(path).is_file():
            continue
        from project_cues import read_cue_document
        data, names = read_cue_document(path)
        for media in data.get("media", []):
            name = media.get("name", "")
            _name(name)
            if "media/" + name in names:
                continue
            override = state.get("cue", {}).get("media_overrides", {}).get(path, {}).get(name)
            candidates = ([Path(override)] if override else []) + [Path(path + ".media") / name,
                          Path(state.get("cue", {}).get("media_dir") or Path(path).parent) / name,
                          Path(path).parent / name]
            source = next((p for p in candidates if p.is_file()), candidates[0])
            resources.setdefault(str(source), {"source": str(source), "required": True})
            resources[str(source)].setdefault("cue_links", []).append({"cue": path, "name": name,
                                                                       "zipped": bool(names)})
    values = []
    roots = {}
    for path, record in resources.items():
        parent = str(Path(path).parent)
        root_id = roots.setdefault(parent, f"root-{len(roots)+1}")
        token = hashlib.sha256(path.encode("utf-8")).hexdigest()[:24]
        values.append(dict(record, id=token, root_id=root_id, relative_path=Path(path).name,
                           exists=Path(path).is_file(), size_bytes=Path(path).stat().st_size if Path(path).is_file() else 0))
    missing = [{"path": v["source"], "reason": "file-not-found"} for v in values if v["required"] and not v["exists"]]
    return {"resources": values, "roots": [{"id": rid, "label": Path(path).name} for path, rid in roots.items()],
            "missing": missing, "bytes": sum(v["size_bytes"] for v in values if v["exists"])}


def _cancel(cancelled):
    if cancelled and cancelled():
        raise InterruptedError("Project transfer cancelled")


def _add_file(package, source, name, members, cancelled):
    _name(name)
    if name.casefold() in {key.casefold() for key in members}:
        raise ValueError(f"Duplicate package member: {name}")
    before = Path(source).stat()
    digest = hashlib.sha256()
    size = 0
    with Path(source).open("rb") as stream, package.open(name, "w", force_zip64=True) as target:
        while block := stream.read(1024 * 1024):
            _cancel(cancelled)
            digest.update(block)
            size += len(block)
            target.write(block)
    after = Path(source).stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError(f"Source changed while exporting: {source}")
    members[name] = {"size_bytes": size, "sha256": digest.hexdigest()}
    return members[name]


def _add_json(package, name, value, members):
    payload = json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
    if len(payload) > MAX_JSON:
        raise ValueError("Package JSON exceeds size limit")
    package.writestr(name, payload, compress_type=zipfile.ZIP_DEFLATED)
    members[name] = {"size_bytes": len(payload), "sha256": hashlib.sha256(payload).hexdigest()}


def export_package(state, root, document, output, *, mode, scratch, allow_incomplete=False,
                   progress=None, cancelled=None):
    if mode not in ("reference", "collect"):
        raise ValueError("Unknown project export mode")
    plan = dependencies(state)
    if plan["missing"] and not allow_incomplete:
        raise MissingDependencies(plan["missing"])
    scratch, output = Path(scratch), Path(output)
    scratch.mkdir(parents=True, exist_ok=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    estimate = plan["bytes"] if mode == "collect" else 0
    if shutil.disk_usage(output.parent).free < estimate + 64 * 1024 * 1024:
        raise OSError("Insufficient destination space")
    if os.name == "nt" and estimate >= 4 * 1024**3:
        import ctypes
        filesystem = ctypes.create_unicode_buffer(64)
        if ctypes.windll.kernel32.GetVolumeInformationW(str(output.resolve().anchor), None, 0, None, None, None, filesystem, 64):
            if filesystem.value.upper() == "FAT32":
                raise OSError("FAT32 cannot store this package; select exFAT or NTFS")
    recognition = scratch / "recognition.eravjlib"
    provenance = export_recognition(root, state, recognition, cancelled=cancelled)
    recognition_missing = [{"path": f"song_id:{sid}", "reason": "fingerprints-not-found"}
                           for sid in provenance["missing_fingerprints"]]
    missing = plan["missing"] + recognition_missing
    if missing and not allow_incomplete:
        raise MissingDependencies(missing)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=output.parent, prefix="." + output.name + ".", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
        members, resources, mapping = {}, [], {}
        destinations = {}
        for record in plan["resources"]:
            source = record["source"]
            folder = "cues" if Path(source).suffix.lower() in (".ercue", ".json") else "media"
            destinations[source] = f"{folder}/{record['id']}/{Path(source).name}"
            mapping[source] = "@resource:" + record["id"]
        with zipfile.ZipFile(temporary, "w", allowZip64=True) as package:
            for index, record in enumerate(plan["resources"]):
                _cancel(cancelled)
                source = record["source"]
                if progress:
                    progress(index, len(plan["resources"]), source)
                item = {key: deepcopy(value) for key, value in record.items() if key not in ("source", "cue_links", "exists")}
                item["name"] = Path(source).name
                if mode == "reference":
                    item["external_path"] = source
                if record.get("cue_links"):
                    item["cue_links"] = [{"cue": mapping[link["cue"]], "name": link["name"]}
                                         for link in record["cue_links"]]
                if record["exists"]:
                    if mode == "collect":
                        item["member"] = destinations[source]
                        item.update(_add_file(package, source, item["member"], members, cancelled))
                    else:
                        identity = file_identity(Path(source), cancelled)
                        item["sha256"] = identity["content_hash"]["value"]
                    sidecar = companion_path(Path(source))
                    if sidecar.is_file():
                        metadata = read_metadata(sidecar)
                        if metadata.manifest["asset"]["content_hash"]["value"] != item["sha256"]:
                            raise ValueError(f"Companion no longer describes its media: {source}")
                        # Export the same sidecar revision checked against the media hash.
                        name = destinations[source] + ".eravjmeta"
                        _name(name)
                        if name.casefold() in {key.casefold() for key in members}:
                            raise ValueError(f"Duplicate package member: {name}")
                        package.writestr(name, metadata.payload)
                        members[name] = {"size_bytes": len(metadata.payload),
                                         "sha256": hashlib.sha256(metadata.payload).hexdigest()}
                else:
                    item["missing"] = "file-not-found"
                resources.append(item)
            parts = split_state(state)
            selected = set(mapping)
            shared = {key: ({path: deepcopy(value) for path, value in values.items() if path in selected}
                            if key in ("clip_tags", "clip_score", "clip_scanned", "clip_scan_version", "clip_unverified", "music_meta") else deepcopy(values))
                      for key, values in parts.shared.items()}
            project = {"format": PROJECT_FORMAT, "schema_version": PROJECT_VERSION,
                       "id": document["id"], "name": document.get("name", "Stage"),
                       "revision": document["revision"], "project": remap(parts.project, mapping)}
            _add_json(package, "show.eravjproject", project, members)
            _add_json(package, "analysis.json", remap(shared, mapping), members)
            _add_json(package, "recognition/sources.json", remap(provenance, mapping), members)
            _add_file(package, recognition, "recognition/library.eravjlib", members, cancelled)
            from audio_companions import _band_payload
            from recognition_bundle import db_path
            with LibReader(str(recognition)) as reader:
                for song in reader.songs():
                    blob = _band_payload(db_path(root, "bandfeat.db"), song["song_id"])
                    if blob:
                        name = f"recognition/bands/{song['song_id']}.json"
                        _add_json(package, name, json.loads(blob), members)
            manifest = {"format": FORMAT, "schema_version": VERSION, "mode": mode,
                        "complete": not bool(missing), "missing": missing,
                        "recognition_missing": provenance["missing_fingerprints"],
                        "roots": plan["roots"], "resources": resources, "members": members}
            package.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False).encode())
        inspect_package(temporary, verify=True, cancelled=cancelled)
        _cancel(cancelled)
        with temporary.open("r+b") as stream:
            os.fsync(stream.fileno())
        os.replace(temporary, output)
        return manifest
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)


def inspect_package(path, *, verify=False, cancelled=None):
    with zipfile.ZipFile(path) as package:
        entries = package.infolist()
        names = [entry.filename for entry in entries]
        if len(entries) > MAX_MEMBERS or len(set(n.casefold() for n in names)) != len(names):
            raise ValueError("Invalid or duplicate package members")
        for entry in entries:
            _name(entry.filename)
            if entry.is_dir() or stat.S_ISLNK(entry.external_attr >> 16) or entry.flag_bits & 1:
                raise ValueError("Directory, symlink or encrypted package member refused")
        if "manifest.json" not in names or package.getinfo("manifest.json").file_size > MAX_JSON:
            raise ValueError("Missing/oversized package manifest")
        manifest = _json(package.read("manifest.json"))
        if manifest.get("format") != FORMAT or manifest.get("schema_version") != VERSION:
            raise ValueError("Unsupported stage package")
        members = manifest.get("members")
        if not isinstance(members, dict) or set(members) != set(names) - {"manifest.json"}:
            raise ValueError("Package member manifest mismatch")
        if not {"show.eravjproject", "analysis.json", "recognition/sources.json", "recognition/library.eravjlib"}.issubset(members):
            raise ValueError("Package is missing required data components")
        if (manifest.get("mode") not in ("reference", "collect") or type(manifest.get("complete")) is not bool
                or not isinstance(manifest.get("missing"), list) or not isinstance(manifest.get("resources"), list)):
            raise ValueError("Invalid stage package manifest")
        import re
        tokens = set()
        for resource in manifest["resources"]:
            if (not isinstance(resource, dict) or not re.fullmatch(r"[0-9a-f]{24}", str(resource.get("id", "")))
                    or resource["id"] in tokens or type(resource.get("required")) is not bool
                    or not isinstance(resource.get("name"), str)):
                raise ValueError("Invalid package resource descriptor")
            tokens.add(resource["id"])
            if len(_name(resource["name"]).parts) != 1:
                raise ValueError("Resource name must be a filename")
            _name(resource.get("relative_path", ""))
            if resource.get("member"):
                if resource["member"] not in members or not resource["member"].startswith(("media/", "cues/")):
                    raise ValueError("Resource points outside its declared members")
                descriptor = members[resource["member"]]
                if any(resource.get(key) != descriptor.get(key) for key in ("sha256", "size_bytes")):
                    raise ValueError("Resource identity differs from its package member")
            elif manifest["mode"] == "collect" and not resource.get("missing"):
                raise ValueError("Collected resource has no member or missing marker")
            if not resource.get("missing") and not re.fullmatch(r"[0-9a-f]{64}", str(resource.get("sha256", ""))):
                raise ValueError("Invalid resource identity")
        for entry in entries:
            _cancel(cancelled)
            if entry.filename == "manifest.json":
                continue
            descriptor = members[entry.filename]
            if (not isinstance(descriptor, dict) or type(descriptor.get("size_bytes")) is not int
                    or descriptor["size_bytes"] != entry.file_size
                    or not isinstance(descriptor.get("sha256"), str) or len(descriptor["sha256"]) != 64):
                raise ValueError(f"Invalid member descriptor: {entry.filename}")
            if entry.filename.endswith((".json", ".eravjproject")) and entry.file_size > MAX_JSON:
                raise ValueError(f"Oversized package JSON: {entry.filename}")
            if verify:
                digest = hashlib.sha256()
                with package.open(entry) as stream:
                    while block := stream.read(1024 * 1024):
                        _cancel(cancelled)
                        digest.update(block)
                if digest.hexdigest() != descriptor["sha256"]:
                    raise ValueError(f"Package checksum mismatch: {entry.filename}")
        return manifest


def prepare_import(package_path, root, state, destination, *, scratch, allow_incomplete=False,
                   root_mappings=None, progress=None, cancelled=None):
    """Return an isolated staged result. Caller commits only after closing live DB users."""
    manifest = inspect_package(package_path)
    destination, scratch = Path(destination), Path(scratch)
    if destination.exists():
        raise FileExistsError("Import directory must be new; existing data was preserved")
    scratch.mkdir(parents=True, exist_ok=True)
    expanded = sum(value["size_bytes"] for value in manifest["members"].values())
    destination.parent.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(destination.parent).free < expanded + 64 * 1024 * 1024:
        raise OSError("Insufficient import destination space")
    destination.mkdir()
    with zipfile.ZipFile(package_path) as package:
        for index, (name, descriptor) in enumerate(manifest["members"].items()):
            _cancel(cancelled)
            if progress:
                progress(index, len(manifest["members"]), name)
            target = destination.joinpath(*_name(name).parts)
            if not target.resolve().is_relative_to(destination.resolve()):
                raise ValueError("Package extraction escaped its destination")
            target.parent.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha256()
            with package.open(name) as source, target.open("xb") as output:
                while block := source.read(1024 * 1024):
                    _cancel(cancelled)
                    digest.update(block)
                    output.write(block)
            if digest.hexdigest() != descriptor["sha256"]:
                raise ValueError(f"Package checksum mismatch: {name}")
    mapping = {}
    missing = [item for item in manifest["missing"] if item.get("reason") == "fingerprints-not-found"]
    for resource in manifest["resources"]:
        token = "@resource:" + resource["id"]
        if resource.get("member"):
            resolved = destination.joinpath(*_name(resource["member"]).parts)
        else:
            candidates = []
            if resource.get("root_id") in (root_mappings or {}):
                candidates.append(Path(root_mappings[resource["root_id"]]) / str(_name(resource["relative_path"])))
            if resource.get("external_path"):
                candidates.append(Path(resource["external_path"]))
            resolved = None
            for candidate in candidates:
                if candidate.is_file() and file_identity(candidate, cancelled)["content_hash"]["value"] == resource.get("sha256"):
                    resolved = candidate.resolve()
                    break
            if resolved is None:
                resolved = destination / "missing" / resource["id"] / resource["name"]
        if not resolved.is_file() and resource.get("required"):
            missing.append({"path": resource.get("external_path", resource["name"]), "reason": "unresolved-or-mismatched"})
        mapping[token] = str(resolved)
    if missing and not allow_incomplete:
        raise MissingDependencies(missing)
    from project_store import read_project
    document = read_project(destination / "show.eravjproject", allow_legacy=True)
    project = remap(document["project"], mapping)
    incoming = remap(_json((destination / "analysis.json").read_bytes()), mapping)
    provenance = remap(_json((destination / "recognition/sources.json").read_bytes()), mapping)
    parts = split_state(state)
    # Preserve the receiving machine's settings; imported screens stay unbound.
    parts.project, parts.devices = project, {}
    from data_schema import SHARED_KEYS, SHARED_CUE
    if set(incoming) - (SHARED_KEYS | {"cue"}) or set(incoming.get("cue", {})) - SHARED_CUE:
        raise ValueError("Analysis component contains local or stage settings")
    # An older pack can replace tags at the same path without a scan label.
    versions = parts.shared.get("clip_scan_version", {})
    for key in ("clip_scanned", "clip_tags", "clip_score"):
        for path in incoming.get(key, {}):
            versions.pop(path, None)
    for key, value in incoming.items():
        if key in ("music_meta", "cue"):
            continue  # Recognition restores these only after resolving IDs and manual conflicts.
        if isinstance(value, dict):
            parts.shared.setdefault(key, {}).update(value)
        else:
            parts.shared[key] = value
    merged = join_state(parts)
    for resource in manifest["resources"]:
        for link in resource.get("cue_links", []):
            if link.get("cue") not in mapping:
                raise ValueError("Cue dependency references an unknown resource")
            _name(link["name"])
            merged.setdefault("cue", {}).setdefault("media_overrides", {}).setdefault(
                mapping[link["cue"]], {})[link["name"]] = mapping["@resource:" + resource["id"]]
    from project_cues import restore_cue_media
    restore_cue_media(merged, destination, cancelled=cancelled)
    staged = scratch / "generation"
    staged.mkdir()
    from data_migration import _database_backup
    from recognition_bundle import db_path
    for name in ("fingerprints.db", "imported_meta.db", "bandfeat.db"):
        source = db_path(root, name)
        if source.is_file():
            _database_backup(source, staged / "library" / name, cancelled)
    (staged / "library").mkdir(exist_ok=True)
    covers = db_path(root, "imported_covers")
    if covers.is_dir():
        shutil.copytree(covers, staged / "library/imported_covers")
    result = import_recognition(destination / "recognition/library.eravjlib", staged, merged,
                                provenance, scratch=scratch, cancelled=cancelled)
    for fingerprint, path in incoming.get("cue", {}).get("fp_same", {}).items():
        merged.setdefault("cue", {}).setdefault("fp_same", {}).setdefault(fingerprint, path)
    with LibReader(str(destination / "recognition/library.eravjlib")) as reader:
        for path, metadata in provenance.get("music_meta", {}).items():
            old_id = metadata["song_id"]
            new_id = result["id_map"][str(old_id)]
            cover = staged / f"library/imported_covers/{new_id}.jpg"
            if cover.is_file():
                merged["music_meta"][path]["cover"] = str(cover)
            waveform = reader.waveform(old_id)
            if waveform and Path(path).is_file():
                from waveform import waveform_save
                if not waveform_save(path, waveform, cache_dir=staged / "cache/waveforms"):
                    raise OSError(f"Could not restore waveform: {path}")
    from audio_companions import restore_band
    for name in manifest["members"]:
        if name.startswith("recognition/bands/") and name.endswith(".json"):
            old_id = PurePosixPath(name).stem
            restore_band((destination / name).read_bytes(), staged / "library/bandfeat.db",
                         result["id_map"].get(old_id, int(old_id)))
    project_path = destination / "imported.eravjproject"
    imported = write_project(project_path, split_state(merged).project, name=document.get("name"), source_id=document["id"])
    merged["_active_project"] = {"path": str(project_path.resolve()), "id": imported["id"]}
    atomic_write_json(destination / "import-report.json", {"missing": missing, "recognition": result,
                                                         "source_id": document["id"], "status": "staged"})
    return {"state": merged, "generation": str(staged), "project": str(project_path),
            "missing": missing, "recognition": result, "directory": str(destination)}
