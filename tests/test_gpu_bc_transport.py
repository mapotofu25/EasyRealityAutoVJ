"""BC pixels, bounded IPC ownership, and decoder fallback without real user data."""
from dataclasses import replace
from fractions import Fraction
from multiprocessing import shared_memory
from types import SimpleNamespace
import struct
import time
import uuid

import numpy as np
import pytest
from PySide6.QtGui import QImage

from gpu_frames import BcFrame, Nv12Frame
from gpu_frame_transport import InputBuffers
from gpu_stage_mgl import SceneStage


def frame(fmt=5, alpha=True, w=32, h=24):
    colors = [0xf800, 0x07e0, 0x001f, 0xffff]
    data = b''.join((bytes([80, 255])+bytes(6) if fmt == 5 else b'')
                    + struct.pack('<HHI', colors[(x+y) % 4], 0, 0)
                    for y in range(h//4) for x in range(w//4))
    return BcFrame(uuid.uuid4().hex, 0, 1, 0.0, w, h, fmt, data, w, h, alpha)


def pixels(img):
    assert img is not None
    return np.frombuffer(img.constBits(), np.uint8).reshape(img.height(), img.width(), 4).copy()


def scene(img):
    layer = dict(img=img, w=64, h=48, x=0, y=0, opacity=0.7, blend='normal')
    if not isinstance(img, BcFrame):
        layer['slot'] = 'L'
    return dict(w=64, h=48, alpha=True, layers=[layer])


@pytest.mark.parametrize('fmt,alpha,flatten,crop', [
    (1, False, False, False), (5, True, False, False),
    (5, False, False, False), (5, True, True, False), (5, True, False, True)])
def test_bc_matches_legacy_decoder_resize_alpha_and_crop(fmt, alpha, flatten, crop):
    import glctx
    import media_manager as mm
    stage = SceneStage()
    assert stage.ensure(), stage.last_error
    try:
        glctx.preinit()
        worker = glctx.GLWorker.get()
        assert worker.ensure(3), worker.last_error
        bc = replace(frame(fmt, alpha), display_w=23, display_h=17, flatten=flatten)
        arr = worker.decode(bc.data, bc.source_w, bc.source_h, fmt, 23, 17, bgra=True)
        assert arr is not None
        if not alpha:
            arr[:, :, 3] = 255
        img = QImage(arr.data, 23, 17, 23*4,
                     QImage.Format_ARGB32 if alpha else QImage.Format_RGB32).copy()
        if alpha:
            img = mm.premultiply_for_compose(img)
        if flatten:
            from PySide6.QtGui import QPainter
            flat = QImage(23, 17, QImage.Format_RGB32)
            flat.fill(0xff000000)
            painter = QPainter(flat)
            painter.drawImage(0, 0, img)
            painter.end()
            img = flat
        if crop:
            bc, img = bc.copy(3, 2, 16, 12), img.copy(3, 2, 16, 12)
        expected = pixels(stage.compose(scene(img)))
        actual = pixels(stage.compose(scene(bc)))
        delta = np.abs(actual.astype(int)-expected.astype(int))
        assert delta.max() <= 2, (delta.max(), delta.mean(), stage.last_error)
        assert delta.mean() < 0.5
        assert stage.stats()['bc_bytes'] == len(bc.data)
        stage.compose(scene(bc))
        assert stage.stats()['bc_uploads'] == 1
        # New player with the same seq must replace the old texture.
        changed = replace(frame(fmt, alpha), data=bytes(len(bc.data)),
                          display_w=23, display_h=17)
        stage.compose(scene(changed))
        assert stage.stats()['bc_uploads'] == 2
        stage.compose(scene(img))
        assert not stage._bc_textures.slots
    finally:
        stage.close()


@pytest.mark.parametrize('full_range', [False, True])
@pytest.mark.parametrize('crop', [False, True])
def test_nv12_matches_cpu_conversion(full_range, crop):
    y, x = np.mgrid[0:48, 0:64]
    luma = (30 + 2*x + 1.5*y).astype(np.uint8)
    chroma = np.stack([90 + x[::2, ::2], 170 - y[::2, ::2]], 2).astype(np.uint8)
    nv12 = Nv12Frame('clip', 1, 64, 48, luma.tobytes() + chroma.tobytes(), full_range)
    if crop:
        nv12 = nv12.copy(6, 4, 32, 24)
    stage = SceneStage()
    assert stage.ensure(), stage.last_error
    try:
        w, h = nv12.width(), nv12.height()
        def render(img, slot):
            return pixels(stage.compose(dict(w=w, h=h, layers=[dict(img=img, w=w, h=h, slot=slot)])))
        delta = np.abs(render(nv12, 'gpu').astype(int) - render(nv12.to_image(), 'cpu').astype(int))
        assert delta.max() <= 4 and delta.mean() < 1.5, (delta.max(), delta.mean())
        assert not stage._nv12_textures.slots       # replaced by the QImage scene
        render(nv12, 'gpu')
        render(nv12, 'gpu')
        assert stage.stats()['nv12_uploads'] == 2   # an unchanged frame is not uploaded again
    finally:
        stage.close()


def test_input_leases_backpressure_retirement_and_static_reuse():
    pool = InputBuffers()
    names = []
    try:
        for job in range(1, 4):
            desc = pool.write('L', job, bytes([job])*64, {}, job)
            names.append(desc['buf'])
        assert len(set(names)) == 3
        assert pool.write('L', 4, b'x'*64, {}, 4) is None
        for job, name in enumerate(names, 1):
            shm = shared_memory.SharedMemory(name=name)
            assert bytes(shm.buf[:64]) == bytes([job])*64
            shm.close()
        # Read-only reuse adds a lease and writes no new bytes.
        before = pool.bytes_written
        assert pool.write('L', 1, bytes([1])*64, {}, 4)['buf'] == names[0]
        assert pool.bytes_written == before
        pool.release(1)
        assert pool.write('L', 5, b'z'*64, {}, 5) is None
        pool.release(4)
        assert pool.write('L', 5, b'z'*128, {}, 5) is not None
        pool.retain_slots(set())
        assert len(pool.retired) == 3
        for job in (2, 3, 5):
            pool.release(job)
        assert not pool.retired
    finally:
        pool.close()


@pytest.mark.parametrize('change', [dict(fmt=7), dict(data=b'x'), dict(source_w=31),
                                    dict(pts=float('nan')), dict(crop=(-1, 0, 3, 3))])
def test_reject_invalid_frame(change):
    with pytest.raises(ValueError):
        replace(frame(), **change)


def test_decoder_publishes_owned_blocks_and_switches_to_cpu_without_gui_decode(monkeypatch):
    import media_manager as mm
    import dxvnative
    import glctx
    decode_calls = []
    worker = SimpleNamespace(available=lambda: True,
        decode=lambda *a, **kw: decode_calls.append(a) or np.zeros((24, 32, 4), np.uint8))
    monkeypatch.setattr(glctx.GLWorker, 'get', lambda: worker)
    original = frame()
    scratch = bytearray(original.data)
    monkeypatch.setattr(dxvnative, 'frame_blocks', lambda *a: (5, memoryview(scratch)))
    class Packet(bytes):
        def __new__(cls, pts):
            obj = bytes.__new__(cls, b'packet')
            obj.pts, obj.size = pts, 6
            return obj
    host = mm.GpuDxvPlayer.__new__(mm.GpuDxvPlayer)
    host.__dict__.update(fps=30, speed=1, _sample_reset=True, _sampler=mm.FrameSampler(),
        _src_w=32, _src_h=24, _seek_req=None, _skip_until=None, _dead=False,
        st=SimpleNamespace(time_base=Fraction(1, 30)),
        c=SimpleNamespace(demux=lambda st: iter([Packet(0), Packet(1)])),
        _qfmt=QImage.Format_ARGB32, _consume_seek=lambda: False,
        _dst_size=lambda: (32, 24), _finish=lambda im: im, _rewind=lambda: False,
        _bc_source='player', _bc_epoch=7, _bc_seq=0, _bc_frame=None, _img=None,
        _gpu_consumer_until=time.perf_counter()+100, out_alpha=True)
    frames = host._gpu_frames()
    bc = next(frames)
    scratch[:] = bytes(len(scratch))
    assert bc.data == original.data and bc.epoch == 7 and bc.seq == 1
    assert bc.pts == 0 and not decode_calls
    host._bc_frame = bc
    assert host.current_gpu() is bc
    assert host.current() is None and host._gpu_consumer_until == 0
    assert isinstance(next(frames), QImage)
    assert len(decode_calls) == 1


def test_bc_real_child_acknowledges_and_releases_buffers():
    from gpu_render_client import GpuRenderClient
    client = GpuRenderClient()
    bc = frame(1, False)
    config = dict(sid='bc', w=64, h=48, preview=True, capture=True, thumbnail=False,
                  layers=scene(bc)['layers'])
    try:
        assert client.start()
        assert client.submit([config])
        deadline = time.monotonic()+15
        result = None
        while time.monotonic() < deadline:
            result = client.poll_route_frames().get('bc') or result
            client._drain_acks()
            if result is not None and not client._pending:
                break
            assert client.alive()
            time.sleep(.02)
        assert result is not None and not client._pending
        assert pixels(result)[:, :, :3].max() > 100
        assert client._inputs.bytes_written == len(bc.data)
        proc = client._proc
    finally:
        client.close()
    assert not proc.is_alive()


def test_stalled_renderer_times_out_without_reusing_leased_inputs():
    from gpu_render_client import GpuRenderClient
    client = GpuRenderClient()
    client.alive = lambda: True
    client._pending.add(1)
    client._last_ack_at = time.monotonic()-5
    assert not client.submit([dict(sid='stalled')])
    assert client._pending == {1}
    client.close()


def test_engine_freeze_is_not_blamed_on_the_renderer():
    from gpu_render_client import GpuRenderClient
    client = GpuRenderClient()
    client.alive = lambda: True
    client._pending.update((1, 2, 3))
    client._got_ack = True
    client._last_ack_at = client._last_submit_at = time.monotonic()-20
    assert client.submit([dict(sid='resumed')])
    client._last_ack_at = time.monotonic()-5
    assert not client.submit([dict(sid='stalled')])
    client.close()


def test_supported_direct_player_keeps_recovery_intent(monkeypatch):
    import media_manager as mm
    import dxvnative
    monkeypatch.setattr(dxvnative, 'available', lambda: True)
    monkeypatch.setattr(dxvnative, 'parse_header', lambda p: (5, 1, 12, 16))
    container = SimpleNamespace(demux=lambda st: [SimpleNamespace(size=6, __bytes__=lambda: b'packet')])
    class Packet(bytes):
        size = 6
    container.demux = lambda st: [Packet(b'packet')]
    container.streams = SimpleNamespace(video=[None])
    container.close = lambda: None
    host = SimpleNamespace(_src_w=1920, _src_h=1080,
        _gpu_consumer_until=time.perf_counter()+1, _av=SimpleNamespace(open=lambda *a, **kw: container),
        path='isolated', gpu=False, gpu_want=False)
    assert mm.GpuDxvPlayer._try_gpu(host,container,SimpleNamespace(codec_context=SimpleNamespace(name='dxv')))
    host.gpu = False  # temporary fallback must not select the permanent soft generator
    assert host.gpu_want


def test_scene_fallback_holds_output_until_cpu_frame_is_ready():
    from engine import AutoVJEngine
    calls = []
    player = SimpleNamespace(_bc_frame=frame(), current=lambda: None, warm_up=lambda: calls.append('warm'))
    host = SimpleNamespace(_render_active=True, _render_scene_layers=[SimpleNamespace(player=player)],
                           _render_note=calls.append)
    def close(reason):
        calls.append('close')
        host._render_active=False
    host._close_render_client=close
    host._defer_render_scene=lambda reason: AutoVJEngine._defer_render_scene(host,reason)
    assert host._defer_render_scene('unsupported scene')
    assert host._render_active and 'close' not in calls
    assert AutoVJEngine._render_proc_tick(host,{})
    player._bc_frame=None
    player.current=lambda: QImage(16,16,QImage.Format_RGB32)
    assert not AutoVJEngine._render_proc_tick(host,{})
    assert not host._render_active and calls.count('close')==1


def test_cpu_handoff_has_bounded_wait():
    from gpu_frames import CpuHandoff
    player=SimpleNamespace(_bc_frame=frame(),current=lambda: None,warm_up=lambda: None)
    handoff=CpuHandoff([SimpleNamespace(player=player)],'unresponsive decoder')
    assert handoff.waiting()
    handoff.deadline=time.perf_counter()-1
    assert not handoff.waiting()
