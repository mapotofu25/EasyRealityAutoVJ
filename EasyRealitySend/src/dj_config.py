# -*- coding: utf-8 -*-
"""ERSND 配置读写（DJ 数据部分）。

默认目录：%LOCALAPPDATA%\\EasyReality\\ERSND
测试/便携：ERSND_CONFIG_DIR 覆盖。
"""

import json
import os
import tempfile

DEFAULTS = {
    "schema": 1,
    "source": {
        "app": "virtualdj",
        "osc_port": 40100,
        "http_port": 8080,
        "djay_port": 10000,
        "http_token": "",
        "fallback": True,
    },
    "output": {"port": 47812, "rate_hz": 30, "dest": ""},
    "privacy": {"share_path": True},
    "ui": {"show_4decks": True},
}


def config_dir():
    env = os.environ.get("ERSND_CONFIG_DIR")
    if env:
        return env
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "EasyReality", "ERSND")


def config_path():
    return os.path.join(config_dir(), "config.json")


def _merge(base, data):
    out = dict(base)
    for k, v in (data or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config(path=None):
    path = path or config_path()
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    return _merge(DEFAULTS, data)


def save_config(cfg, path=None):
    path = path or config_path()
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=parent or ".", suffix=".tmp")
    os.close(fd)
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    return path
