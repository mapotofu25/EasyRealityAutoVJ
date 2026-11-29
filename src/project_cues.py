"""Restore embedded cue media into the owned import directory, without editing cue packages."""
import hashlib
from pathlib import Path
import shutil
import zipfile


def read_cue_document(path):
    """Read bounded cue JSON and validate Windows names before collecting dependencies."""
    from project_transfer import MAX_JSON, MAX_MEMBERS, _name, _json
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as package:
            infos = package.infolist()
            if len(infos) > MAX_MEMBERS:
                raise ValueError("Too many cue package members")
            names = set()
            for info in infos:
                _name(info.filename.rstrip("/") if info.is_dir() else info.filename)
                key = info.filename.casefold()
                if key in names or info.flag_bits & 1:
                    raise ValueError("Duplicate or encrypted cue package member")
                names.add(key)
            candidates = [info for info in infos if info.filename.endswith(".json") and "/" not in info.filename]
            selected = next((info for info in candidates if info.filename == "cuesheet.json"), None)
            selected = selected or (candidates[0] if candidates else None)
            if selected is None or selected.file_size > MAX_JSON:
                raise ValueError("Missing or oversized cue JSON")
            with package.open(selected) as source:
                return _json(source.read(MAX_JSON + 1)), set(package.namelist())
    with Path(path).open("rb") as source:
        return _json(source.read(MAX_JSON + 1)), set()


def restore_cue_media(state, destination, *, cancelled=None):
    from project_transfer import _name
    for entry in state.get("cue", {}).get("sheets", []):
        path = entry.get("path")
        if not path or not Path(path).is_file():
            continue
        data, embedded = read_cue_document(path)
        if not embedded:
            continue
        folder = Path(destination) / "cue-media" / hashlib.sha256(path.encode()).hexdigest()[:24]
        with zipfile.ZipFile(path) as package:
            for media in data.get("media", []):
                name = media["name"]
                _name(name)
                member = "media/" + name
                if member not in package.namelist():
                    continue
                target = folder.joinpath(*_name(name).parts)
                if not target.resolve().is_relative_to(folder.resolve()):
                    raise ValueError("Cue media escaped import directory")
                info = package.getinfo(member)
                if info.file_size > shutil.disk_usage(destination).free - 64 * 1024 * 1024:
                    raise OSError("Insufficient space for embedded cue media")
                target.parent.mkdir(parents=True, exist_ok=True)
                digest = hashlib.sha256()
                with package.open(info) as source, target.open("xb") as output:
                    while block := source.read(1024 * 1024):
                        if cancelled and cancelled():
                            raise InterruptedError("Cue media extraction cancelled")
                        output.write(block)
                        digest.update(block)
                if media.get("sha256") and media["sha256"] != digest.hexdigest():
                    raise ValueError(f"Embedded cue media checksum mismatch: {name}")
                state.setdefault("cue", {}).setdefault("media_overrides", {}).setdefault(path, {})[name] = str(target)
