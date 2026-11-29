"""Managed-media location policy, independent of the application directory."""
import os
from pathlib import Path
import tempfile

from app_paths import data_root


def default_library_dir():
    return str(data_root() / "media")


def _configured_path(state):
    path = (state.get("output") or {}).get("library_dir")
    return path if isinstance(path, str) else ""


def inside_program(path, program_dir):
    if not path:
        return False
    target = os.path.normcase(os.path.abspath(path))
    program = os.path.normcase(os.path.abspath(program_dir))
    try:
        return os.path.commonpath((target, program)) == program
    except ValueError:  # Different Windows drives have no common parent.
        return False


def needs_library_setup(state, program_dir):
    path = _configured_path(state)
    return "\0" in path or not os.path.isabs(path) or inside_program(path, program_dir)


def library_directory(state, program_dir):
    """Never replace a saved offline path with an application-directory fallback."""
    path = _configured_path(state)
    if not path:
        return default_library_dir()
    return os.path.abspath(path if os.path.isabs(path) else os.path.join(program_dir, path))


def prepare_library_directory(path, program_dir):
    """Create/check the selected directory; run on an I/O worker, not the GUI."""
    target = Path(path).expanduser()
    if not path.strip() or not target.is_absolute():
        raise ValueError("absolute_directory_required")
    target = target.resolve()
    if inside_program(target, Path(program_dir).resolve()):
        raise ValueError("directory_inside_program")
    target.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryFile(prefix=".autovj-write-", dir=target) as probe:
        probe.write(b"AutoVJ")
        probe.flush()
    return str(target)
