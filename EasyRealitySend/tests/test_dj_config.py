# -*- coding: utf-8 -*-
"""配置读写：默认值、原子写、环境目录隔离。"""

from dj_config import load_config, save_config


def test_config_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("ERSND_CONFIG_DIR", str(tmp_path))
    cfg = load_config()
    cfg["output"]["rate_hz"] = 60
    save_config(cfg)
    assert load_config()["output"]["rate_hz"] == 60


def test_config_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("ERSND_CONFIG_DIR", str(tmp_path))
    cfg = load_config()
    assert cfg["source"]["osc_port"] == 40100
    assert cfg["output"]["port"] == 47812
