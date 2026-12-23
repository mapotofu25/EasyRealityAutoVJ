"""Exercise GL readback against actual shared memory and an owned Qt frame."""
import struct
from multiprocessing import shared_memory

import pytest
from test_gpu_pipeline import image, sample, scene, stage
from gpu_render_proc import _sink_target


@pytest.mark.parametrize("active", [0, 1])
def test_readback_only_writes_inactive_slot_until_published(stage, active):
    w, h = 128, 96
    size = w * h * 4
    shm = shared_memory.SharedMemory(create=True, size=32 + size * 2)
    sinks = {}
    desc = dict(name=shm.name, w=w, h=h)
    target = result = None
    try:
        struct.pack_into("<qq", shm.buf, 0, 37, active)
        shm.buf[32:] = bytes([123]) * (2 * size)
        assert _sink_target(sinks, desc, w // 2, h) is None
        target = _sink_target(sinks, desc, w, h)
        assert target[2:] == (38, 1 - active)
        config = scene(image(sample(64, 48, alpha=True)), out_w=w, out_h=h)
        owned = stage.compose(config)
        reference = bytes(owned.constBits())
        result = stage.compose(config, raw=True, read_target=target[0])
        assert result[0] is target[0]
        assert bytes(result[0]) == reference
        assert struct.unpack_from("<qq", shm.buf, 0) == (37, active)
        start = 32 + active * size
        assert bytes(shm.buf[start:start + size]) == bytes([123]) * size
        target[0][:] = bytes(size)
        assert bytes(owned.constBits()) == reference
    finally:
        if target is not None:
            target[0].release()
        for handle in sinks.values():
            handle.close()
        shm.close()
        shm.unlink()


def test_readback_rejects_short_buffer_and_preserves_pixels(stage):
    config = scene(image(sample(64, 48)))
    small = bytearray(7)
    raw, w, h = stage.compose(config, raw=True, read_target=small)
    assert small == bytes(7)
    assert (w, h) == (64, 48)
    owned = stage.compose(config)
    assert raw == bytes(owned.constBits())
