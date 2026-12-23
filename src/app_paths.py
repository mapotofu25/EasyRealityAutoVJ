"""Writable data roots and versioned generations, independent of Qt/config loading."""
from __future__ import annotations

import os
import sys
import json
from functools import lru_cache
from pathlib import Path

DATA_ROOT_ENV = "AUTO_VJ_DATA_DIR"


def data_root() -> Path:
    """Resolve without creating directories; children inherit the explicit override."""
    override = os.environ.get(DATA_ROOT_ENV)
    if override:
        root = Path(override).expanduser()
        if not root.is_absolute():
            raise ValueError(f"{DATA_ROOT_ENV} must be an absolute path")
        return root
    local = Path(os.environ.get("LOCALAPPDATA") or Path.home())
    return local / ("AutoVJ" if getattr(sys, "frozen", False) else "AutoVJ-dev")


def ensure_data_root() -> str:
    root = data_root()
    root.mkdir(parents=True, exist_ok=True)
    return str(root)


@lru_cache(maxsize=8)
def _generation(root: str) -> Path:
    base = Path(root)
    pointer = base / "layout.json"
    if not pointer.exists():
        return base
    layout = read_layout(base)
    return (base / layout["active"]).resolve()


class UnsupportedVersion(ValueError):
    """Incompatible data is never a reason to open a possibly older backup."""


def require_version(value, tag, version):
    if not isinstance(value, dict):
        raise ValueError(f"Damaged {tag} header")
    if ("format" in value and value["format"] != tag) or (
            "schema_version" in value and (type(value["schema_version"]) is not int
                                           or value["schema_version"] != version)):
        raise UnsupportedVersion(f"Unsupported {tag} format/version: {value.get('schema_version')}")
    if "format" not in value or "schema_version" not in value:
        raise ValueError(f"Incomplete {tag} header")


def read_layout(base):
    base = Path(base)
    def read(path):
        value = json.loads(path.read_text(encoding="utf-8"))
        require_version(value, "easyreality.data-layout", 2)
        if not isinstance(value.get("active"), str):
            raise ValueError("Missing data generation")
        target = (base / value["active"]).resolve()
        generations = (base / "data/v2").resolve()
        if (target.parent != generations or not target.is_dir()
                or not generations.is_relative_to(base.resolve())):
            raise ValueError("Invalid active generation")
        return value
    try:
        return read(base / "layout.json")
    except UnsupportedVersion:
        raise
    except (FileNotFoundError, ValueError):
        import logging
        backup = read(base / "layout.previous.json")
        logging.getLogger(__name__).warning("Recovered previous data-layout pointer: %s", base)
        return backup


def runtime_root() -> Path:
    return _generation(os.path.abspath(data_root()))


def refresh_layout():
    _generation.cache_clear()


STORAGE_NAMES = {
    "fingerprints.db": "library/fingerprints.db",
    "imported_meta.db": "library/imported_meta.db",
    "bandfeat.db": "library/bandfeat.db",
    "imported_covers": "library/imported_covers",
    "thumbs": "cache/thumbs", "previews": "cache/previews", "waveforms": "cache/waveforms",
    "erlib_settings.json": "erlib/settings.json", "erlib_ui.ini": "erlib/ui.ini",
    "erlib_scan.eravjlib": "erlib/work/erlib_scan.eravjlib",
}


def storage_join(base, *parts) -> str:
    """Compatibility for existing base_dir APIs; arbitrary external roots keep their layout."""
    current = runtime_root()
    configured = os.path.normcase(os.path.abspath(data_root()))
    active = os.path.normcase(os.path.abspath(current))
    given = os.path.normcase(os.path.abspath(base))
    if active != configured and given in (configured, active) and parts:
        first = str(parts[0])
        mapped = STORAGE_NAMES.get(first, first)
        if first.endswith(".log") or (first.startswith("energy_") and first.endswith(".csv")):
            return os.path.join(str(data_root() / "logs"), *parts)
        return os.path.join(str(current), mapped, *parts[1:])
    return os.path.join(base, *parts)
