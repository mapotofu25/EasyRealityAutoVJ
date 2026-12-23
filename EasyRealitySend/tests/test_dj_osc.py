# -*- coding: utf-8 -*-
"""最小 OSC 编解码测试（VDJ/djay/Serato 共用）。"""

from dj import osc


def test_decode_float_message():
    data = osc.encode("/vdj/deck/1/get_bpm", [128.0])
    msgs = osc.decode(data)
    assert msgs[0][0] == "/vdj/deck/1/get_bpm"
    assert abs(msgs[0][1][0] - 128.0) < 1e-6


def test_decode_bundle_expands_messages():
    a = osc.encode("/a", [1])
    b = osc.encode("/b", ["x"])
    bundle = b"#bundle\x00" + b"\x00" * 8 + len(a).to_bytes(4, "big") + a + len(b).to_bytes(4, "big") + b
    assert [m[0] for m in osc.decode(bundle)] == ["/a", "/b"]


def test_bad_packet_returns_empty():
    assert osc.decode(b"junk") == []
