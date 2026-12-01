# -*- coding: utf-8 -*-
"""网络 WAV 拉流（net_audio）单元测试。

覆盖：
  1. URL 规范化（host / host:port / 完整 URL / 非法协议 / 空值）
  2. WAV（RIFF）头增量解析：16 位立体声、单声道上混、32 位 extensible
  3. 裸 PCM（EngineX `?format=pcm` 没有 RIFF 头）
  4. 一个数据帧被拆成多次 feed（真实网络的分片）
  5. `_NetWavRecorder`：缓冲不足返回 None（绝不填零）、够长时形状正确、超深裁剪
  6. `NetWavDevice` 的 URL/名称/snapshot 与「没 start 就 stop」不抛异常

全部不连网，毫秒级。真正的端到端联调见 .agent 记录。
"""
import struct
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import net_audio  # noqa: E402


# --------------------------------------------------------------------------- #
# 1. URL 规范化
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("text,expect", [
    ("192.168.1.20", "http://192.168.1.20:8080/live.wav"),
    ("192.168.1.20:9000", "http://192.168.1.20:9000/live.wav"),
    ("http://192.168.1.20:8080/live.wav", "http://192.168.1.20:8080/live.wav"),
    ("http://192.168.1.20:8080/live.wav?buffer=200",
     "http://192.168.1.20:8080/live.wav?buffer=200"),
    ("https://example.com/a.wav", "https://example.com/a.wav"),
    ("  http://10.0.0.5:8080/live.wav  ", "http://10.0.0.5:8080/live.wav"),
    ("", ""),
    ("   ", ""),
    (None, ""),
])
def test_normalize_url_ok(text, expect):
    assert net_audio.normalize_url(text) == expect


@pytest.mark.parametrize("text", ["ftp://1.2.3.4/a.wav", "file:///c:/a.wav"])
def test_normalize_url_rejects_other_schemes(text):
    with pytest.raises(ValueError):
        net_audio.normalize_url(text)


# --------------------------------------------------------------------------- #
# 辅助
# --------------------------------------------------------------------------- #
def _new_dev():
    return net_audio.NetWavDevice("http://127.0.0.1:1/live.wav")


def _new_parser(dev=None):
    return net_audio._PcmParser(dev if dev is not None else _new_dev())


def _pcm16(samples):
    arr = np.asarray(samples, dtype=np.float32)
    return (np.clip(arr, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()


def _wav_bytes(samples, sr, ch, bits=16, extensible=False):
    arr = np.asarray(samples, dtype=np.float32)
    if arr.ndim == 1:
        arr = arr.reshape(-1, 1)
    nch = arr.shape[1]
    if bits == 16:
        data = _pcm16(arr)
    else:
        data = (np.clip(arr, -1.0, 1.0) * 2147483647.0).astype("<i4").tobytes()
    if extensible:
        fmt = struct.pack("<HHIIHH", 0xFFFE, nch, sr, sr * nch * bits // 8,
                          nch * bits // 8, bits)
        fmt += struct.pack("<H", 22)                       # cbSize
        fmt += struct.pack("<H", bits)                     # wValidBitsPerSample
        fmt += struct.pack("<I", 0)                        # dwChannelMask
        fmt += struct.pack("<H", 1 if bits == 16 else 3)   # SubFormat 前 2 字节
        fmt += b"\x00\x00\x00\x00\x10\x00\x80\x00\x00\xaa\x00\x38\x9b\x71"
    else:
        fmt = struct.pack("<HHIIHH", 1, nch, sr, sr * nch * bits // 8,
                          nch * bits // 8, bits)
    chunks = b"fmt " + struct.pack("<I", len(fmt)) + fmt
    chunks += b"data" + struct.pack("<I", len(data)) + data
    return b"RIFF" + struct.pack("<I", 4 + len(chunks)) + b"WAVE" + chunks


# --------------------------------------------------------------------------- #
# 2/3/4. 解析器
# --------------------------------------------------------------------------- #
def test_parser_wav_stereo_16bit():
    sr, ch = 48000, 2
    t = np.arange(480, dtype=np.float32) / 480.0
    left = 0.5 * np.sin(2 * np.pi * 440 * t)
    right = 0.25 * np.sin(2 * np.pi * 880 * t)
    samples = np.stack([left, right], axis=1)

    parser = _new_parser()
    out = parser.feed(_wav_bytes(samples, sr, ch))

    assert parser.mode == "wav"
    assert parser.sr == sr and parser.ch == 2 and parser.bits == 16
    assert out.shape == (480, 2) and out.dtype == np.float32
    assert np.allclose(out[:8, 0], left[:8], atol=1e-3)
    assert np.allclose(out[:8, 1], right[:8], atol=1e-3)


def test_parser_wav_mono_upmixed():
    sr = 44100
    mono = 0.5 * np.sin(np.linspace(0, 4 * np.pi, 128)).astype(np.float32)
    parser = _new_parser()
    out = parser.feed(_wav_bytes(mono, sr, 1))

    assert out.shape == (128, 2)
    assert np.allclose(out[:, 0], out[:, 1])
    assert parser.sr == sr and parser.ch == 1


def test_parser_wav_32bit_extensible():
    sr = 48000
    samples = np.zeros((64, 2), dtype=np.float32)
    samples[:, 0] = 0.5
    samples[:, 1] = -0.5
    parser = _new_parser()
    out = parser.feed(_wav_bytes(samples, sr, 2, bits=32, extensible=True))

    assert parser.bits == 32
    assert out.shape == (64, 2)
    assert out[0, 0] == pytest.approx(0.5, abs=1e-3)
    assert out[0, 1] == pytest.approx(-0.5, abs=1e-3)


def test_parser_raw_pcm_without_riff():
    """EngineX `?format=pcm` 返回裸 audio/L16，没有 RIFF 头。"""
    samples = np.zeros((256, net_audio.RAW_CH), dtype=np.float32)
    samples[:, 0] = 0.75
    samples[:, 1] = 0.25
    parser = _new_parser()
    out = parser.feed(_pcm16(samples))

    assert parser.mode == "raw"
    assert parser.sr == net_audio.RAW_SR and parser.ch == net_audio.RAW_CH
    assert out.shape == (256, 2)
    assert out[0, 0] == pytest.approx(0.75, abs=1e-3)
    assert out[0, 1] == pytest.approx(0.25, abs=1e-3)


def test_parser_handles_split_chunks():
    """一帧数据被拆成多次 feed，解析器要能接起来（真实网络就是这样）。"""
    sr, ch = 48000, 2
    samples = np.full((128, ch), 0.125, dtype=np.float32)
    blob = _wav_bytes(samples, sr, ch)
    parser = _new_parser()
    outs = []
    for i in range(0, len(blob), 7):          # 故意用 7 字节这种不整齐的切法
        part = parser.feed(blob[i:i + 7])
        if part is not None and len(part):
            outs.append(part)
    got = np.concatenate(outs, axis=0)
    assert got.shape == (128, 2)
    assert np.allclose(got[:, 0], 0.125, atol=1e-3)


def test_parser_signal_calls_owner_apply_format():
    """解析出头部后要通知 owner（设备据此拿到采样率）。"""
    dev = _new_dev()
    parser = net_audio._PcmParser(dev)
    samples = np.zeros((32, 2), dtype=np.float32)
    parser.feed(_wav_bytes(samples, 44100, 2))
    assert dev.samplerate == 44100
    assert dev.channels == 2 and dev.bits == 16


# --------------------------------------------------------------------------- #
# 5. 环形缓冲 recorder
# --------------------------------------------------------------------------- #
def _dev_with_sr(sr=48000, target_sec=0.2):
    dev = net_audio.NetWavDevice("http://127.0.0.1:1/live.wav",
                                 target_sec=target_sec)
    dev.samplerate = sr
    return dev


def test_recorder_returns_none_when_starved():
    dev = _dev_with_sr()
    rec = dev._ensure_rec()
    rec.feed(np.zeros((100, 2), dtype=np.float32))
    assert rec.record(numframes=1024) is None          # 绝不填零
    assert dev.stats.underruns >= 1


def test_recorder_returns_exact_shape():
    dev = _dev_with_sr()
    rec = dev._ensure_rec()
    data = np.arange(4096 * 2, dtype=np.float32).reshape(4096, 2) / 100000.0
    rec.feed(data)
    out = rec.record(numframes=1024)
    assert out is not None and out.shape == (1024, 2)
    assert np.allclose(out[:4], data[:4])


def test_recorder_trims_when_too_deep():
    """缓冲涨到 1.6 倍目标深度以上要裁回目标深度，避免延迟越积越大。"""
    dev = _dev_with_sr(sr=48000, target_sec=0.1)
    rec = dev._ensure_rec()
    rec.feed(np.zeros((48000, 2), dtype=np.float32))     # 1 秒 >> 1.6*0.1s
    assert dev.stats.trimmed >= 1
    depth_ms = rec.depth() / 48000.0 * 1000.0
    assert depth_ms <= 1000.0 / 1.6 + 1.0


# --------------------------------------------------------------------------- #
# 6. 设备生命周期
# --------------------------------------------------------------------------- #
def test_device_snapshot_and_stop_without_start():
    dev = net_audio.NetWavDevice("192.168.1.20:8080")
    assert dev.url == "http://192.168.1.20:8080/live.wav"
    assert dev.name.startswith("网络音频")
    snap = dev.snapshot()
    assert snap["url"] == dev.url and snap["connected"] is False
    dev.stop()          # 没 start 也不应该抛
    assert dev.samplerate == 0


def test_device_rejects_empty_url():
    dev = net_audio.NetWavDevice("")
    assert dev.url == ""
    assert dev.start() is False
    assert dev.error
