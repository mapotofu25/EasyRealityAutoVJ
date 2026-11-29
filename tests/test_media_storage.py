from copy import deepcopy
from pathlib import Path

import pytest

from app_paths import data_root
from data_schema import split_state, join_state
from media_storage import (default_library_dir, inside_program, library_directory,
                           needs_library_setup, prepare_library_directory)


def test_new_storage_does_not_default_to_executable_or_cwd(tmp_path, monkeypatch):
    program = tmp_path / "release"
    program.mkdir()
    monkeypatch.chdir(program)
    state = {"output": {"library_dir": ""}}
    assert needs_library_setup(state, program)
    assert library_directory(state, program) == str(data_root() / "media")
    assert not (program / "素材库").exists()


def test_offline_saved_directory_stays_selected(tmp_path):
    target, program = tmp_path / "offline" / "media", tmp_path / "release"
    state = {"output": {"library_dir": str(target)}}
    before = deepcopy(state)
    assert not target.exists()
    assert not needs_library_setup(state, program)
    assert library_directory(state, program) == str(target)
    assert state == before


@pytest.mark.parametrize("invalid", [123, ["broken"], "F:\\broken\0folder"])
def test_invalid_legacy_directory_requires_explicit_selection(tmp_path, invalid):
    assert needs_library_setup({"output": {"library_dir": invalid}}, tmp_path)


@pytest.mark.parametrize("child", ["", "素材库", "nested/media"])
def test_program_directory_and_children_are_rejected_before_creating(tmp_path, child):
    program = tmp_path / "release"
    program.mkdir()
    path = program / child
    state = {"output": {"library_dir": str(path)}}
    assert needs_library_setup(state, program)
    with pytest.raises(ValueError, match="directory_inside_program"):
        prepare_library_directory(str(path), program)
    assert not list(program.iterdir())


@pytest.mark.parametrize("path", ["", "relative/media"])
def test_empty_and_relative_paths_require_selection(tmp_path, path):
    assert needs_library_setup({"output": {"library_dir": path}}, tmp_path)
    with pytest.raises(ValueError, match="absolute_directory_required"):
        prepare_library_directory(path, tmp_path)


def test_selected_external_directory_is_created_writable_and_has_no_probe_residue(tmp_path):
    selected = tmp_path / "media" / "素材"
    assert prepare_library_directory(str(selected), tmp_path / "release") == str(selected)
    assert selected.is_dir() and not list(selected.iterdir())
    assert not inside_program(selected, tmp_path / "release")


def test_readonly_selection_surfaces_error_and_keeps_existing_files(tmp_path, monkeypatch):
    selected = tmp_path / "media"
    selected.mkdir()
    existing = selected / "keep.mov"
    existing.write_bytes(b"keep")
    import media_storage
    def denied(**kwargs):
        raise PermissionError("read only fixture")
    monkeypatch.setattr(media_storage.tempfile, "TemporaryFile", denied)
    with pytest.raises(PermissionError, match="read only"):
        prepare_library_directory(str(selected), tmp_path / "release")
    assert existing.read_bytes() == b"keep"


def test_location_remains_local_and_does_not_rewrite_project_references(tmp_path):
    original = str(tmp_path / "old-release" / "素材库" / "clip.mov")
    state = {"output": {"library_dir": str(tmp_path / "selected"), "unknown": {"x": 1}},
             "library": [original], "clip_roles": {original: {"bg": True}},
             "layers": [{"clips": [original]}], "clip_tags": {original: ["tag"]}}
    parts = split_state(state)
    assert "library_dir" not in parts.project["output"]
    assert parts.settings["output"]["library_dir"] == state["output"]["library_dir"]
    assert join_state(parts) == state
