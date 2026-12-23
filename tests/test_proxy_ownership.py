"""Ownership decisions only. No transcode, replacement, or actual media files."""
import os
from types import SimpleNamespace as NS

import pytest

from proxy_plan import _classify
from proxy_policy import may_replace, remember_import, remap_imports, restore_imports


def item(path, link=False):
    return NS(path=str(path), kind="video", _reference_only=link,
              _proxy_meta=dict(codec="h264", pf="yuv420p", w=3840, h=2160,
                               dur=1., fps=30., frames=30), _has_alpha=False)


def allowed(root, data, path):
    restored = item(path)
    restore_imports(data, {restored.path: restored})
    job, _ = _classify(restored)
    assert job and job["item"] is restored
    return may_replace(job["item"], job["path"], str(root), lambda _: False)


def test_missing_legacy_external_proxy_cannot_authorize_original(tmp_path):
    path = str(tmp_path / "clip.mp4")
    legacy = str(tmp_path / "已转码" / "external" / "012abcde_clip.mov")
    data = {"proxy_paths": {path: legacy}, "proxy_meta": {path: {"codec": "dxv"}}}
    assert not allowed(tmp_path, data, path)
    # A proxy made while a managed file was in use is not a reference marker.
    data["proxy_paths"][path] = str(tmp_path / "已转码" / "clip.mov")
    assert allowed(tmp_path, data, path)


@pytest.mark.parametrize("reference", [True, False])
def test_explicit_mode_before_and_after_reopen(tmp_path, reference):
    path = str(tmp_path / "new.mp4")
    data = {}
    remember_import(data, item(path, reference))
    assert allowed(tmp_path, data, path) is not reference
    assert allowed(tmp_path, {}, path)
    assert not allowed(tmp_path, {}, tmp_path.parent / "outside.mp4")


def test_alias_spellings_do_not_erase_explicit_link(tmp_path):
    path = str(tmp_path / "sub" / "clip.mp4")
    alias = os.path.join(str(tmp_path), "sub", ".", "clip.mp4")
    if os.name == "nt":
        alias = alias.swapcase().replace("\\", "/")
    data = {"proxy_meta": {alias: {"reference_only": True}, path: {"codec": "h264"}}}
    assert not allowed(tmp_path, data, path)


@pytest.mark.parametrize("old_link,new_link", [(True, False), (False, True), (True, True), (False, False)])
def test_resolved_path_conflicts_keep_destination_and_strictest_protection(tmp_path, old_link, new_link):
    old, new = str(tmp_path / "old.mp4"), str(tmp_path / "new.mp4")
    rows = {old: {"reference_only": old_link}, new: {"reference_only": new_link, "codec": "dxv"}}
    data = {"proxy_meta": rows, "proxy_paths": {old: "old.mov", new: "new.mov"}}
    remap_imports(data, {old: new})
    assert old not in rows and rows[new]["codec"] == "dxv"
    assert data["proxy_paths"] == {new: "new.mov"}
    assert allowed(tmp_path, data, new) == (not (old_link or new_link))


def test_migration_moves_original_keys_before_restore(tmp_path, monkeypatch):
    from media_workflows import MediaWorkflowController

    class Config(dict):
        @property
        def data(self):
            return self

        def save(self):
            self.saved = True

    old = str(tmp_path / "offline" / "素材库" / "clip.mp4")
    folder = tmp_path / "active" / "素材库"
    new = str(folder / "clip.mp4")
    cfg = Config(library=[old], layers=[], music_library=[],
                 proxy_meta={old: {"reference_only": True}}, proxy_paths={old: "proxy.mov"})
    for key in ("clip_adj", "clip_tags", "clip_tags_manual", "clip_tags_disabled",
                "clip_roles", "clip_excluded", "clip_scan_version", "music_meta"):
        cfg[key] = {}
    with monkeypatch.context() as local:
        local.setattr(os.path, "exists", lambda p: p == new)
        MediaWorkflowController(NS(cfg=cfg, library_dir=lambda: str(folder)))._migrate_library_paths()
    assert cfg.saved and cfg["library"] == [new]
    assert cfg["proxy_paths"] == {new: "proxy.mov"}
    assert not allowed(folder, cfg.data, new)


@pytest.mark.parametrize("flag", [True, 1, "true", "1"])
def test_legacy_reference_marker(tmp_path, flag):
    source = str(tmp_path / "clip.mp4")
    assert not allowed(tmp_path, {"proxy_meta": {source: {"reference_only": flag}}}, source)


def test_managed_reimport_supersedes_legacy_proxy_hint(tmp_path):
    path = str(tmp_path / "clip.mp4")
    legacy = str(tmp_path / "已转码" / "external" / "012abcde_clip.mov")
    data = {"proxy_paths": {path: legacy}, "proxy_meta": {path: None}}
    remember_import(data, item(path))
    assert allowed(tmp_path, data, path)
    remember_import(data, item(path, True))
    assert not allowed(tmp_path, data, path)


def test_legacy_external_protection_survives_proxy_path_collision(tmp_path):
    old = str(tmp_path / "old.mp4")
    new = str(tmp_path / "new.mp4")
    data = {"proxy_paths": {old: "已转码/external/123abcde_old.mov", new: "busy.mov"},
            "proxy_meta": None}
    remap_imports(data, {old: new})
    assert data["proxy_paths"] == {new: "busy.mov"}
    assert not allowed(tmp_path, data, new)
