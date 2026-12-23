"""Partition the legacy runtime dictionary without coupling storage to Qt.

Unknown fields survive in the project, while migration markers remain local.
The runtime view is reconstructed so nested mutations keep their old semantics.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field

LOCAL_KEYS = frozenset({"dj_input", "release_center", "lang", "theme", "audio", "perf", "hotkeys"})
SHARED_KEYS = frozenset({"dj_links", "clip_tags", "clip_score", "clip_scanned", "clip_scan_version", "clip_unverified", "dyn_tag_ver", "music_meta"})
LOCAL_OUTPUT = frozenset({"screen", "geometry", "borderless", "always_top", "gpu_display",
                          "library_dir", "import_strategy"})
PROJECT_UI = frozenset({"favorites", "active_favorite"})
LOCAL_CUE = frozenset({"recent", "media_dir", "seek_profile"})
SHARED_CUE = frozenset({"fp_songs", "fp_same"})


@dataclass
class StateParts:
    settings: dict
    shared: dict
    project: dict
    devices: dict = field(default_factory=dict)


def _merge(target: dict, source: dict) -> None:
    for key, value in source.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _merge(target[key], value)
        else:
            target[key] = deepcopy(value)


def _screens(state: dict):
    output = state.get("output")
    configs = output.get("configs") if isinstance(output, dict) else None
    if not isinstance(configs, list):
        return
    for ci, cfg in enumerate(configs):
        screens = cfg.get("screens") if isinstance(cfg, dict) else None
        if isinstance(screens, list):
            for si, screen in enumerate(screens):
                if isinstance(screen, dict):
                    # Positions remain unambiguous even for old missing/duplicate IDs.
                    yield str(ci), str(si), screen


def split_state(state: dict) -> StateParts:
    """Return independent copies. Preserve unknown and empty sections exactly."""
    if not isinstance(state, dict):
        raise ValueError("runtime state must be an object")
    parts = StateParts({}, {}, {})
    for key, value in state.items():
        destination = (parts.settings if key in LOCAL_KEYS or key.startswith("_")
                       else parts.shared if key in SHARED_KEYS else parts.project)
        if key in ("output", "ui", "cue") and isinstance(value, dict):
            # Keep even empty sections; a round trip must not add or remove keys.
            destination[key] = {}
            for field, item in value.items():
                if key == "output":
                    selected = parts.settings if field in LOCAL_OUTPUT else parts.project
                elif key == "ui":
                    selected = parts.project if field in PROJECT_UI else parts.settings
                else:
                    selected = (parts.settings if field in LOCAL_CUE else parts.shared
                                if field in SHARED_CUE else parts.project)
                selected.setdefault(key, {})[field] = deepcopy(item)
        else:
            destination[key] = deepcopy(value)
    devices = {}
    for ci, si, screen in _screens(parts.project):
        if "display" in screen:
            devices.setdefault(ci, {})[si] = screen.pop("display")
    parts.devices = devices
    return parts


def join_state(parts: StateParts) -> dict:
    result = {}
    devices = parts.devices
    for section in (parts.project, parts.shared, parts.settings):
        _merge(result, section)
    for ci, si, screen in _screens(result):
        if si in devices.get(ci, {}):
            screen["display"] = deepcopy(devices[ci][si])
    return result
