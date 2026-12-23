from types import SimpleNamespace

import pytest

import media_manager as mm


def test_codec_cache_roundtrip_and_stale_check(tmp_path):
    cache = tmp_path / "codec_cache.json"
    clip = tmp_path / "clip.mov"
    clip.write_bytes(b"x")
    item = SimpleNamespace(path=str(clip), _codec="dxv", _is_dxv=True)
    lib = {str(clip): item}
    assert mm.save_codec_cache(lib, path=str(cache)) is True
    loaded = SimpleNamespace(path=str(clip), _codec=None, _is_dxv=None)
    assert mm.load_codec_cache({str(clip): loaded}, path=str(cache)) == 1
    assert loaded._codec == "dxv" and loaded._is_dxv is True
    # Size/mtime change invalidates only that entry.
    clip.write_bytes(b"changed")
    stale = SimpleNamespace(path=str(clip), _codec=None, _is_dxv=None)
    assert mm.load_codec_cache({str(clip): stale}, path=str(cache)) == 0
    assert stale._codec is None


def test_codec_worker_pauses_while_playing(qtbot, monkeypatch, tmp_path):
    import av
    monkeypatch.setattr(av, "open", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("probe ran while paused")))
    items = [SimpleNamespace(path=str(tmp_path / "a.mov"), _codec=None)]
    flags = [True]
    worker = mm.CodecProbeWorker(items, should_pause=lambda: flags[0])
    worker.start()
    qtbot.wait(150)
    assert worker.isRunning() and items[0]._codec is None
    flags[0] = False
    worker.wait(2000)
    assert items[0]._codec == ""
