import sys
from fractions import Fraction
from types import SimpleNamespace

import numpy as np
import pytest

import media_manager as mm


@pytest.mark.parametrize("cap,expected", [(0, 60), (15, 30), (5, 10)])
def test_dxv_skips_unpack_and_gpu_upload_for_unpresented_packets(monkeypatch, cap, expected):
    calls = []
    worker = SimpleNamespace(available=lambda: True,
        decode=lambda *args, **kwargs: np.zeros((4, 4, 4), dtype=np.uint8))
    def unpack(*args):
        calls.append(args)
        return 5, b"blocks"
    monkeypatch.setitem(sys.modules, "dxvnative", SimpleNamespace(frame_blocks=unpack))
    monkeypatch.setitem(sys.modules, "glctx", SimpleNamespace(
        GLWorker=SimpleNamespace(get=lambda: worker)))
    monkeypatch.setattr(mm, "DECODE_FPS_CAP", cap)
    class Packet(bytes):
        def __new__(cls, pts):
            packet = super().__new__(cls, b"packet")
            packet.pts, packet.size = pts, 6
            return packet
    packets = [Packet(i) for i in range(60)]
    host = SimpleNamespace(fps=30, speed=1, out_alpha=True,
        _sample_reset=True, _sampler=mm.FrameSampler(),
        _src_w=4, _src_h=4, _seek_req=None, _skip_until=None, _dead=False,
        st=SimpleNamespace(time_base=Fraction(1, 30)),
        c=SimpleNamespace(demux=lambda st: iter(packets)),
        _qfmt=mm.QImage.Format_ARGB32, _consume_seek=lambda: False,
        _dst_size=lambda: (4, 4), _finish=lambda image: image, _rewind=lambda: False)
    host._should_present = lambda: mm._DecoderHealth._should_present(host)
    frames = list(mm.GpuDxvPlayer._gpu_frames(host))
    assert len(frames) == 60
    assert sum(frame is not None for frame in frames) == expected
    assert len(calls) == expected
    assert host._pts >= 1.8
