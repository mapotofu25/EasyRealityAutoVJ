"""Translate the legacy runtime view to portable per-asset records, without Qt."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path

VIDEO_FIELDS = ("clip_tags", "clip_score", "clip_scanned")
BUILD_FIELDS = frozenset({"build_up", "build_ups"})
MUSIC_MANUAL = frozenset({"grid_manual", "grid_flip"}) | BUILD_FIELDS
MUSIC_LOCAL = frozenset({"cover", "path", "src_path", "file_path"})


def video_record(state: dict, path: str) -> dict | None:
    if not (state.get("clip_scanned") or {}).get(path):
        return None
    record = {key: deepcopy(state[key][path]) for key in VIDEO_FIELDS
              if path in (state.get(key) or {})}
    label = (state.get("clip_scan_version") or {}).get(path)
    if label:
        record["scan_version"] = label
    record["dyn_tag_ver"] = state.get("dyn_tag_ver", 0)
    return record


def _build_origin(row):
    grid = row.get("grid")
    origin = grid.get("build_origin") if isinstance(grid, dict) else None
    if origin in ("auto", "manual"):
        return origin
    # Before model predictions existed, nonempty markers were always edits.
    return "manual" if row.get("build_up") or row.get("build_ups") else None


def audio_record(state: dict, path: str) -> tuple[dict, dict] | None:
    metadata = (state.get("music_meta") or {}).get(path)
    if not isinstance(metadata, dict) or not metadata:
        return None
    automatic, manual = {}, {}
    origin = _build_origin(metadata)
    for key, value in metadata.items():
        if key in MUSIC_LOCAL:
            continue
        # Hand-edited sections must not be relabelled as automatic analysis.
        edited = key in MUSIC_MANUAL and (key not in BUILD_FIELDS or origin != "auto")
        selected = manual if edited or (key in ("sections", "sections_raw")
                    and metadata.get("sections_auto") is False) else automatic
        selected[key] = deepcopy(value)
    if origin == "manual" and BUILD_FIELDS.isdisjoint(manual):
        # Clear removes both aliases in AVJ. Keep the edit in manual.json too.
        manual["build_ups"] = []
    return automatic, manual


def apply_video(state: dict, path: str, analysis: dict, *, verified=True) -> None:
    """Use supported analysis only; never modify project roles/exclusions/transforms."""
    version = analysis.get("dyn_tag_ver")
    if version != 9:
        raise ValueError(f"Unsupported video analysis version: {version}")
    tags = analysis.get("clip_tags", [])
    score = analysis.get("clip_score")
    if (not isinstance(tags, list) or not all(isinstance(tag, str) for tag in tags)
            or type(analysis.get("clip_scanned")) is not bool
            or (score is not None and (type(score) not in (float, int) or not 0 <= score <= 1))):
        raise ValueError("Invalid video analysis fields")
    for key in VIDEO_FIELDS:
        if key in analysis:
            state.setdefault(key, {})[path] = deepcopy(analysis[key])
    versions = state.get("clip_scan_version")
    if analysis.get("scan_version"):
        state.setdefault("clip_scan_version", {})[path] = analysis["scan_version"]
    elif isinstance(versions, dict):
        versions.pop(path, None)
    # A global version must not mark other legacy assets current.
    if not state.get("dyn_tag_ver"):
        state["dyn_tag_ver"] = version
    if verified:
        state.get("clip_unverified", {}).pop(path, None)
    else:
        state.setdefault("clip_unverified", {})[path] = True


def apply_audio(state: dict, path: str, automatic: dict, manual: dict) -> None:
    for field in ("grid", "grid_manual", "manual"):
        value = automatic.get(field, manual.get(field))
        if value is not None and not isinstance(value, dict):
            raise ValueError(f"Invalid music {field}")
    for field in ("sections", "sections_raw"):
        value = automatic.get(field, manual.get(field))
        if value is not None and not isinstance(value, list):
            raise ValueError(f"Invalid music {field}")
    current = (state.get("music_meta") or {}).get(path) or {}
    incoming = {**automatic, **manual}
    previous_origin = _build_origin(current)
    origin = _build_origin(incoming)
    for key, value in manual.items():
        # Older companions placed predictions in manual.json too.
        if key in BUILD_FIELDS and (previous_origin != "manual" or origin == "auto"):
            continue
        if key in current and current[key] != value:
            raise ValueError(f"Manual music analysis conflict: {Path(path).name}: {key}")
    merged = deepcopy(current)
    merged.pop("scan_version", None)  # A legacy import has no known scan release.
    merged.update(deepcopy(automatic))
    merged.update(deepcopy(manual))
    if previous_origin == "manual" and origin != "manual":
        # Preserve local choices across a grid refresh, including an explicit Clear.
        for key in BUILD_FIELDS:
            if key in current:
                merged[key] = deepcopy(current[key])
            else:
                merged.pop(key, None)
        merged["grid"] = dict(merged.get("grid") or {}, build_origin="manual")
    elif origin is not None or not BUILD_FIELDS.isdisjoint(incoming):
        # Treat the two aliases as one field when changing from a single mark to
        # several (or to none). An obsolete alias must never resurrect a mark.
        for key in BUILD_FIELDS.difference(incoming):
            merged.pop(key, None)
    state.setdefault("music_meta", {})[path] = merged
