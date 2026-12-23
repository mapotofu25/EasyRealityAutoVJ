"""Double-buffer consistency and split reuse with synthetic source frames."""
from types import SimpleNamespace
from multiprocessing import shared_memory
import struct

import pytest
from PySide6.QtGui import QImage, QColor

import gpu_render_client as client
from engine import AutoVJEngine


@pytest.mark.parametrize("poll,field", [
    (client.GpuRenderClient.poll_route_frames, "_sinks"),
    (client.GpuRenderClient.poll_thumbs, "_thumbs"),
])
def test_shared_frames_remain_private_after_reuse_and_close(poll, field):
    w, h = 359, 124
    size = w * h * 4
    shm = shared_memory.SharedMemory(create=True, size=32 + size * 2)
    try:
        st = dict(seq=0, shm=shm, w=w, h=h)
        host = SimpleNamespace(**{field: {"test": st}})
        snapshots = []
        for seq in range(1, 5):
            index = seq % 2
            start = 32 + index * size
            shm.buf[start:start+size] = bytes([0, 0, seq, 255]) * (w * h)
            struct.pack_into("<qq", shm.buf, 0, seq, index)
            snapshots.append(poll(host)["test"])
            assert poll(host) == {}
    finally:
        shm.close()
        shm.unlink()
    for seq, img in enumerate(snapshots, 1):
        assert img.format() == QImage.Format_ARGB32_Premultiplied
        assert img.pixelColor(w - 1, h - 1) == QColor(seq, 0, 0)


def test_racing_writer_retries_once_then_defers_to_next_poll(monkeypatch):
    buf = bytearray(40)
    st = dict(seq=0, shm=SimpleNamespace(buf=buf), w=1, h=1)
    struct.pack_into("<qq", buf, 0, 1, 1)
    orig = client.gil_memmove

    def race(*args):
        orig(*args)
        seq, idx = struct.unpack_from("<qq", buf)
        struct.pack_into("<qq", buf, 0, seq + 1, 1 - idx)

    with monkeypatch.context() as m:
        m.setattr(client, "gil_memmove", race)
        assert client._read_published({"s": st}) == {}
        assert st["seq"] == 0
    assert "s" in client._read_published({"s": st})
    assert st["seq"] == 3


@pytest.mark.parametrize("length,index", [(0, 0), (36, 1), (40, -1), (40, 2)])
def test_invalid_sink_is_not_consumed(length, index):
    buf = bytearray(length)
    if length:
        struct.pack_into("<qq", buf, 0, 1, index)
    st = dict(seq=0, shm=SimpleNamespace(buf=buf), w=1, h=1)
    assert client._read_published({"s": st}) == {}
    assert st["seq"] == 0


def test_same_tick_split_cache_checks_source_and_crop():
    cfg = {"screens": [{"id": "a", "type": "main"},
                        {"id": "s", "type": "split", "source_id": "a", "uv": [0, 0, .5, 1]}]}
    source = QImage(1280, 720, QImage.Format_RGB32)
    source.fill(QColor("red"))
    host = SimpleNamespace(_split_cache={}, _route_source_frame=lambda plan, src: source)

    def crop():
        return AutoVJEngine._split_route_frame(host, cfg, "s")

    first = crop()
    assert crop() is first
    source.fill(QColor("blue"))
    second = crop()
    assert first.pixelColor(0, 0) == QColor("red")
    assert second.pixelColor(0, 0) == QColor("blue")
    cfg["screens"][1]["uv"] = [0, 0, .25, 1]
    assert crop().width() == 320
    assert second.width() == 640
    host._split_cache.clear()
    assert crop() is not second
