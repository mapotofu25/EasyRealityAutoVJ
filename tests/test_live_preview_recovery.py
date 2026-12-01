# -*- coding: utf-8 -*-
"""悬停预览解码线程的自恢复回归测试。

2026-12-01 用户反馈：全量扫描 614 个素材后，素材库悬停预览卡在第一帧缩略图，
重启进程才恢复。根因是 DXV 等素材缩放后 FFmpeg 行宽补齐（450×360 rgba 的
linesize 是 1808 而不是 1800），`QImage(pixels.data, ...)` 抛
`BufferError: memoryview: underlying buffer is not C-contiguous`；该异常不在旧
`LivePreview._run` 的捕获列表里，daemon 线程静默退出，而 `_thread` 字段从不重置，
于是本进程内后续所有悬停请求都不会再启动解码线程。

这里用真实解码线程 + 假失败注入复现「线程死了/卡住了」两种污染，断言
`LivePreview` 能自己换线程重新起播，无需重启进程。
"""
from __future__ import annotations

import threading
import time

import av
import numpy as np
import pytest

from live_preview import LivePreview, image_from_rgba


@pytest.fixture
def make_video(tmp_path):
    def make(name="video.mkv", green=False):
        path = tmp_path / name
        with av.open(str(path), "w") as container:
            stream = container.add_stream("ffv1", rate=12)
            stream.width, stream.height, stream.pix_fmt = 64, 40, "bgra"
            for index in range(12):
                pixels = np.zeros((40, 64, 4), dtype=np.uint8)
                pixels[:, :, 1 if green else 0] = 30 + index * 15
                pixels[:, :, 3] = 100
                frame = av.VideoFrame.from_ndarray(pixels, format="rgba")
                for packet in stream.encode(frame):
                    container.mux(packet)
            for packet in stream.encode():
                container.mux(packet)
        return path
    return make


def wait_first_frame(decoder, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = decoder.take_frame()
        if result:
            return result
        time.sleep(0.01)
    return None


def test_decoder_thread_survives_unexpected_decode_error(make_video):
    """任何解码异常都不允许打死线程；旧版只捕获部分异常，BufferError 会打死线程。"""
    decoder = LivePreview()
    original = decoder._decode
    calls = {"count": 0}

    def flaky(request):
        calls["count"] += 1
        if calls["count"] == 1:
            raise BufferError("memoryview: underlying buffer is not C-contiguous")
        return original(request)

    decoder._decode = flaky
    try:
        decoder.request(make_video("first.mkv"))
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not decoder.stats()["last_error"]:
            time.sleep(0.01)
        assert decoder.stats()["last_error"] and "BufferError" in decoder.stats()["last_error"]
        assert decoder.stats()["thread_alive"] is True, "解码线程被打死：本进程后续预览永久失效"
        token = decoder.request(make_video("second.mkv"))
        received = wait_first_frame(decoder)
        assert received is not None, "换素材后预览没有重新起播"
        assert received[0] == token
    finally:
        assert decoder.close()


def test_preview_recovers_after_scan_kills_decoder_thread(make_video):
    """模拟扫描污染：线程已经死掉但 `_thread` 还留着引用（旧版行为），悬停必须能自愈。"""
    decoder = LivePreview()
    dead = threading.Thread(target=lambda: None, name="hover-preview-dead")
    dead.start()
    dead.join()
    decoder._thread = dead
    try:
        token = decoder.request(make_video())
        received = wait_first_frame(decoder)
        assert received is not None, "线程死后没有重建：需要重启软件才能恢复预览"
        assert received[0] == token
        assert decoder.stats()["thread_alive"] is True
    finally:
        assert decoder.close()


def test_stalled_decoder_thread_is_replaced(make_video):
    """卡在原生调用里的线程没有产出，换新线程接管最新请求。"""
    decoder = LivePreview(first_frame_timeout=0.2)
    release = threading.Event()
    stuck_path = str(make_video("stuck.mkv"))
    original = decoder._decode

    def fake_decode(request):
        if request[1] == stuck_path:
            release.wait(20)
            return
        return original(request)

    decoder._decode = fake_decode
    try:
        decoder.request(stuck_path)
        time.sleep(0.45)
        assert decoder.stats()["stalled"] is True
        token = decoder.request(make_video("healthy.mkv"))
        received = wait_first_frame(decoder)
        assert received is not None, "卡死的解码线程没有被替换"
        assert received[0] == token
        assert decoder.stats()["retired"] >= 1
    finally:
        release.set()
        assert decoder.close()


def test_retired_threads_are_bounded(make_video):
    """反复卡死只能保留有限个旧线程引用，不能无限堆线程/引用。"""
    decoder = LivePreview(first_frame_timeout=0.05, max_retired=2)
    release = threading.Event()
    stuck_path = str(make_video("stuck.mkv"))
    original = decoder._decode

    def fake_decode(request):
        if request[1] == stuck_path:
            release.wait(20)
            return
        return original(request)

    decoder._decode = fake_decode
    try:
        for _ in range(6):
            decoder.request(stuck_path)
            time.sleep(0.12)
        assert decoder.stats()["retired"] <= 2
    finally:
        release.set()
        assert decoder.close()


def test_ensure_healthy_is_noop_while_playing(make_video):
    """ensure_healthy 正常时不能打断正在播放的预览（扫描结束回调会调用它）。"""
    decoder = LivePreview()
    try:
        token = decoder.request(make_video())
        first = wait_first_frame(decoder)
        assert first is not None and first[0] == token
        assert decoder.ensure_healthy() is False
        second = wait_first_frame(decoder)
        assert second is not None and second[0] == token
    finally:
        assert decoder.close()


def test_frame_conversion_handles_padded_rows():
    """FX: FFmpeg 行宽补齐后 to_ndarray() 不是 C-contiguous，QImage 会抛 BufferError。"""
    padded = np.zeros((40, 66, 4), dtype=np.uint8)
    view = padded[:, :64]
    assert view.flags["C_CONTIGUOUS"] is False
    image = image_from_rgba(view)
    assert not image.isNull()
    assert (image.width(), image.height()) == (64, 40)
