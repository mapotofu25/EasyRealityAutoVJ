"""Check that optimization never bypasses an actual consumer."""
from types import SimpleNamespace
from engine import AutoVJEngine
from spout_out import _FrameClock
from test_split_screen_routes import _render_tick_host, plan


def test_direct_copy_elision_respects_split_and_preview(monkeypatch):
    cfg = plan()
    submitted = []
    host = _render_tick_host(monkeypatch, cfg, submitted, _stage_spout_sids={"dj","main"})
    def direct():
        submitted.clear()
        assert AutoVJEngine._render_proc_tick(host, {})
        return {s["sid"] for s in submitted if s["direct_only"]}
    assert direct() == {"dj"}
    host._preview_route_id = "dj"
    assert not direct()
    host._preview_route_id = ""
    cfg["screens"][2]["source_id"] = "dj"
    assert not direct()


def test_card_deferral_never_stops_output_or_skips_twice():
    calls = []
    def poll(pooled):
        calls.append("frame")
        return {}
    cli = SimpleNamespace(poll_thumbs=lambda: calls.append("cards"), poll_route_frames=poll)
    host = SimpleNamespace(_render_clients={"main":cli}, _out_cfg=plan(),
                           _route_thumb_consumers=False, _last_tick_start=0)
    for i in range(2):
        AutoVJEngine._publish_render_preview(host, emit_preview=False)
    assert calls == ["frame","cards","frame"]


def test_private_win32_prototype_survives_shared_handle_change(monkeypatch):
    import os
    import ctypes
    import pytest
    from output_thread_priority import set_current_priority
    if os.name != "nt":
        pytest.skip("Win32 only")
    shared = ctypes.windll.kernel32
    monkeypatch.setattr(shared.GetCurrentThread, "restype", ctypes.c_void_p)
    handle = ctypes.c_void_p(shared.GetCurrentThread())
    old = shared.GetThreadPriority(handle)
    try:
        assert set_current_priority(2)
        assert shared.GetThreadPriority(handle) == 2
        assert shared.GetCurrentThread.restype is ctypes.c_void_p
    finally:
        set_current_priority(old)


def test_spout_rejected_frame_does_not_advance_counter_or_recreate_context(monkeypatch):
    import sys
    from spout_out import SpoutOut
    from PySide6.QtGui import QImage
    monkeypatch.setattr("output_thread_priority.set_current_priority", lambda p: True)
    calls = []
    class Sender:
        def setSenderName(self, name):
            pass
        def createOpenGL(self):
            calls.append("open")
        def sendImage(self, *args):
            calls.append("send")
            return len(calls) > 2
        def releaseSender(self):
            calls.append("close")
    monkeypatch.setitem(sys.modules, "SpoutGL", SimpleNamespace(SpoutSender=Sender))
    monkeypatch.setitem(sys.modules, "SpoutGL.enums", SimpleNamespace(GL_BGRA_EXT=123))
    from queue import Queue
    sp = SpoutOut()
    sp._q = Queue()
    for _ in range(2):
        sp._q.put((QImage(4, 4, QImage.Format_RGB32), 4, 4))
    sp._q.put(None)
    sp._loop()
    assert calls == ["open", "send", "send", "close"]
    assert sp._sent == 1
    assert not sp.last_error()

def test_short_gpu_wait_recovers_without_bursts_or_phase_drift():
    import pytest
    clock = _FrameClock()
    p = 1/30
    starts = []
    for i in range(16):
        available = 5 + i*p
        if i == 3:
            available += 2.2*p
        now = max(available, starts[-1] if starts else 0)
        starts.append(now + clock.delay(now,30))
    assert min(b-a for a,b in zip(starts,starts[1:])) >= .75*p - 1e-9
    assert starts[-1] == pytest.approx(5 + len(starts)*p)
    assert clock.delay(10,30) == 0
    assert clock.delay(10.01,30) == pytest.approx(p-.01)


def test_direct_spout_keeps_ndi_and_new_consumers(monkeypatch):
    from gpu_render_client import GpuRenderClient
    client = GpuRenderClient()
    monkeypatch.setattr(client, "alive", lambda: True)
    sent = []
    client._q = SimpleNamespace(put_nowait=sent.append)
    seen = []
    def sink(sid,w,h):
        seen.append(sid)
        return {"name":"test","w":w,"h":h}
    monkeypatch.setattr(client, "_ensure_sink", sink)
    for ndi, direct in [(False,True), (True,True), (False,False)]:
        screen = dict(sid="dj", spout="DJ", capture=True, direct_only=direct,
                      thumbnail=False, ndi=ndi, layers=[])
        assert client.submit([screen])
        desc = sent[-1]["screens"][0]["sink"]
        assert bool(desc) == (ndi or not direct)
    assert seen == ["dj","dj"]


def test_wide_preview_only_defers_once_and_never_skips_a_display():
    from engine import _combined_preview_due
    cfg = plan()
    cfg["mode"] = "single"
    cfg["screens"][0]["spout"] = True
    host = SimpleNamespace(running=True, _out_cfg=cfg, _last_tick_start=0,
                           cfg={"perf":{"render_fps":30}})
    frame = SimpleNamespace(width=lambda: 4378)
    assert not _combined_preview_due(host, frame)
    assert _combined_preview_due(host, frame)
    host._single_out_full = True
    assert _combined_preview_due(host, frame)
    host._single_out_full = False
    host._display_route_ids = {"main"}
    assert _combined_preview_due(host, frame)
    host._display_route_ids.clear()
    cfg["screens"][0]["spout"] = False
    assert _combined_preview_due(host, frame)

def test_texture_fallback_sends_same_pixels_once(monkeypatch):
    import sys
    import spout_out
    from PySide6.QtGui import QImage
    from queue import Queue
    trace = []
    monkeypatch.setattr("output_thread_priority.set_current_priority", lambda p: True)

    class Sender:
        def setSenderName(self, name):
            pass

        def createOpenGL(self):
            pass

        def sendImage(self, pixels, *args):
            trace.append(("fallback", bytes(pixels)))
            return True

        def sendTexture(self, *args):
            return False

        def releaseSender(self):
            trace.append("release")

    class Upload:
        def prepare(self, buf, w, h):
            trace.append(("prepare", bytes(buf)))

        def send(self, sender, w, h):
            trace.append("try")
            return sender.sendTexture()

        def close(self):
            trace.append("close")

    monkeypatch.setattr(spout_out, "_TextureUpload", Upload)
    monkeypatch.setitem(sys.modules, "SpoutGL", SimpleNamespace(SpoutSender=Sender))
    monkeypatch.setitem(sys.modules, "SpoutGL.enums", SimpleNamespace(GL_BGRA_EXT=123))
    sp = spout_out.SpoutOut()
    sp.send_fps = 30
    sp._q = Queue()
    frame = QImage(16, 16, QImage.Format_ARGB32_Premultiplied)
    frame.fill(0x80704010)
    original = bytes(frame.constBits())
    sp._q.put((frame, 16, 16))
    sp._q.put(None)
    sp._loop()
    assert sp._sent == 1 and not sp.last_error()
    assert trace == [("prepare", original), "try", "close", ("fallback", original), "release"]
