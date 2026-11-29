"""Translate the legacy runtime view to portable per-asset records, without Qt."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path

VIDEO_FIELDS = ("clip_tags", "clip_score", "clip_scanned")
MUSIC_MANUAL = frozenset({"grid_manual", "grid_flip", "build_up", "build_ups"})
MUSIC_LOCAL = frozenset({"cover", "path", "src_path", "file_path"})


def video_record(state: dict, path: str) -> dict | None:
    if not (state.get("clip_scanned") or {}).get(path):
        return None
    record = {key: deepcopy(state[key][path]) for key in VIDEO_FIELDS
              if path in (state.get(key) or {})}
    record["dyn_tag_ver"] = state.get("dyn_tag_ver", 0)
    return record


def audio_record(state: dict, path: str) -> tuple[dict, dict] | None:
    metadata = (state.get("music_meta") or {}).get(path)
    if not isinstance(metadata, dict) or not metadata:
        return None
    automatic, manual = {}, {}
    for key, value in metadata.items():
        if key in MUSIC_LOCAL:
            continue
        # Hand-edited sections must not be relabelled as automatic analysis.
        selected = manual if key in MUSIC_MANUAL or (key in ("sections", "sections_raw")
                    and metadata.get("sections_auto") is False) else automatic
        selected[key] = deepcopy(value)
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
    for key, value in manual.items():
        if key in current and current[key] != value:
            raise ValueError(f"Manual music analysis conflict: {Path(path).name}: {key}")
    merged = deepcopy(current)
    merged.update(deepcopy(automatic))
    merged.update(deepcopy(manual))
    state.setdefault("music_meta", {})[path] = merged
