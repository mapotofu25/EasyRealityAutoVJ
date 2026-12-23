from types import SimpleNamespace

import av

from engine import AutoVJEngine
import media_manager as mm


def test_codec_probe_marks_soft_player_for_upgrade(monkeypatch):
    class Stream:
        video = [SimpleNamespace(codec_context=SimpleNamespace(name="dxv"))]

    class Container:
        streams = Stream()

        def close(self):
            pass

    monkeypatch.setattr(mm, "_start_decoder_thread", lambda fn, **kw: fn())
    monkeypatch.setattr(av, "open", lambda *a, **kw: Container())
    item = SimpleNamespace(path="clip.mov", _codec=None, _is_dxv=None)
    mm._probe_codec_async(item)
    assert item._is_dxv is True
    assert item._codec_recheck is True


def test_upgrade_soft_player_swaps_to_gpu(monkeypatch):
    monkeypatch.setattr(mm, "gpu_decode_enabled", lambda: True)
    closed = []

    class Old:
        gpu_want = False
        gpu = False

        def set_active(self, a):
            pass

        def close(self):
            closed.append(True)

    old = Old()
    new = SimpleNamespace(gpu_want=True, gpu=True)
    clip = SimpleNamespace(path="dxv.mov", _is_dxv=True, _codec_recheck=True)
    lay = SimpleNamespace(visible=True, is_kv=False, is_cuesheet=False,
                          cur=0, clips=[clip], player=old, cache={clip.path: old},
                          prev_player=old, prev_idx=0, trans_active=True,
                          _trans_prev_item=clip)
    host = SimpleNamespace(layers=[lay], _get_player=lambda lay, clip: new)
    AutoVJEngine._upgrade_soft_players(host)
    assert lay.player is new
    assert lay.prev_player is None and lay.prev_idx == -1
    assert lay.trans_active is False
    assert clip._codec_recheck is False
    assert old not in lay.cache.values()
    assert closed
