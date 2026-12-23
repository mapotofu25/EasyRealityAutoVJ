# -*- coding: utf-8 -*-
"""Translation-map regressions for placeholder and newline preservation."""
import re

from i18n import T, Tf, lang, set_lang
from i18n_map import ZH2EN

_PLACEHOLDER = re.compile(r"\{[^{}]*\}|%[a-zA-Z%]")


def test_zh2en_values_are_non_empty_and_keep_placeholders():
    for zh, en in ZH2EN.items():
        assert isinstance(zh, str) and zh.strip()
        assert isinstance(en, str) and en.strip()
        assert _PLACEHOLDER.findall(zh) == _PLACEHOLDER.findall(en), zh


def test_new_entries_keep_newlines_and_format_placeholders():
    multilingual_keys = [
        "【固定开启】多路下每块屏都按预乘 Alpha 发送；\n"
        "OBS 的 Spout2 源把 Composite mode 选 Premultiplied Alpha。",
        "要清理这 {} 首导入副本吗？\n\n{}\n\n这些歌本机已有同名同长的文件，"
        "移除导入副本后将只保留本机记录。\n仅从软件的导入记录中移除，"
        "不会删除你的音乐文件（操作前会自动备份导入记录）。",
        "这台机器暂时用不了 GPU 加速，已自动回退软解：\n{}",
    ]
    for key in multilingual_keys:
        assert key in ZH2EN
        assert key.count("\n") == ZH2EN[key].count("\n")

    previous = lang()
    set_lang("en")
    try:
        assert T("屏幕设置 · 性能（全局）") == "Screen settings · Performance (Global)"
        assert T("【固定开启】多路下每块屏都按预乘 Alpha 发送；\n"
                 "OBS 的 Spout2 源把 Composite mode 选 Premultiplied Alpha。") == (
            "[Always on] In multi-route mode, every screen is sent with premultiplied alpha;\n"
            "set the Spout2 source in OBS to Composite mode: Premultiplied Alpha.")
        assert Tf("原始峰值 {:.0f}% · 补偿后 {:.0f}%", 82, 74) == (
            "Raw peak 82% · after compensation 74%")
        assert Tf("段{} {}BPM · 锚{}", 2, 128, "1.50") == (
            "Section 2 128 BPM · anchor 1.50")
        assert Tf("这台机器暂时用不了 GPU 加速，已自动回退软解：\n{}",
                  "no device").endswith("\nno device")
    finally:
        set_lang(previous)
