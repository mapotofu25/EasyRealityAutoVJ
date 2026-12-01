# -*- coding: utf-8 -*-
"""单屏模式下「当前输出用不到的图层」不解码/不报警（2026-11-30 B1）。"""
import sys
from types import SimpleNamespace

sys.path.insert(0, "src")
import engine


def _cfg(multi, screens):
    return {"output": {"multi_enabled": multi, "active_config": "c1",
                       "configs": [{"id": "c1", "mode": "multi", "screens": screens}]}}


def _lay(lid, kv=False):
    return SimpleNamespace(lid=lid, is_kv=kv, is_cuesheet=False)


def _eng(cfg):
    e = engine.AutoVJEngine.__new__(engine.AutoVJEngine)
    e.cfg = SimpleNamespace(data=cfg, __getitem__=lambda self, k: cfg[k])
    return e


def test_single_screen_lids():
    cfg = _cfg(False, [{"id": "s1", "include": True, "layers": ["a", "b"]},
                       {"id": "s2", "include": True, "layers": ["c"]}])
    assert engine.active_output_lids(cfg) == {"a", "b"}


def test_multi_screen_not_filtered():
    cfg = _cfg(True, [{"id": "s1", "include": True, "layers": ["a"]}])
    assert engine.active_output_lids(cfg) is None
    e = _eng(cfg)
    # 多屏模式不做"单屏收窄"，但被任意屏引用的图层照常解码（2026-11-30 收紧后）
    assert engine._inactive_layer(e, _lay("a")) is False


def test_single_screen_inactive_layer():
    cfg = _cfg(False, [{"id": "s1", "include": True, "layers": ["a"]}])
    e = _eng(cfg)
    assert engine._inactive_layer(e, _lay("a")) is False
    assert engine._inactive_layer(e, _lay("zzz")) is True
    assert engine._inactive_layer(e, _lay("zzz", kv=True)) is False


def test_empty_config_not_filtered():
    assert engine.active_output_lids({"output": {}}) is None
    assert engine.active_output_lids(None) is None


def test_sub_screen_kv_or_cuesheet_layer_skipped_on_single_screen():
    """副屏专属的 Kv / 码表图层，切单屏后也要跳过（2026-11-30 用户要求）。"""
    cfg = _cfg(False, [{"id": "s1", "include": True, "layers": ["main"]},
                       {"id": "s2", "include": True, "layers": ["kv_sub", "cue_sub"]}])
    cfg["layers"] = [{"lid": "main", "name": "Kv 主视觉", "is_kv": True},
                     {"lid": "kv_sub", "name": "副屏 Kv", "is_kv": True},
                     {"lid": "cue_sub", "name": "副屏码表", "is_cuesheet": True}]
    e = _eng(cfg)
    assert engine._inactive_layer(e, _lay("main", kv=True)) is False
    assert engine._inactive_layer(e, _lay("kv_sub", kv=True)) is True
    assert engine._inactive_layer(e, _lay("cue_sub", kv=False)) is True


def test_unbound_kv_layer_still_decoded():
    """完全没绑任何屏的关键层仍然解码（配置漏绑也不至于黑屏）。"""
    cfg = _cfg(False, [{"id": "s1", "include": True, "layers": ["main"]}])
    cfg["layers"] = [{"lid": "main", "name": "Kv 主视觉", "is_kv": True},
                     {"lid": "orphan", "name": "游离 Kv", "is_kv": True}]
    e = _eng(cfg)
    assert engine._inactive_layer(e, _lay("orphan", kv=True)) is False


def test_multi_screen_skips_layer_bound_to_no_screen():
    """多屏模式不过滤屏幕差异，但「任何屏都没绑」的图层一律跳过（2026-11-30）。"""
    cfg = _cfg(True, [{"id": "s1", "include": True, "layers": ["a"]},
                      {"id": "s2", "include": True, "layers": ["b"]}])
    cfg["layers"] = [{"lid": "a", "name": "A"}, {"lid": "b", "name": "B"},
                     {"lid": "orphan", "name": "游离"}]
    e = _eng(cfg)
    assert engine._inactive_layer(e, _lay("a")) is False
    assert engine._inactive_layer(e, _lay("b")) is False
    assert engine._inactive_layer(e, _lay("orphan")) is True
    # 游离的关键层仍然兜底解码
    assert engine._inactive_layer(e, _lay("orphan", kv=True)) is False
