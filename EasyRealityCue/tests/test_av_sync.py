"""Run with venv/Scripts/python tests/test_av_sync.py. No user media required."""
import os
import tempfile
import time
import sys
import wave
from pathlib import Path
import av
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ercue.media.av_sync import match, locate, audible_video
from ercue.model.cuesheet import CueItem

SR = 16000


def wav(path, data):
    with wave.open(str(path), "wb") as f:
        f.setparams((1, 2, SR, 0, "NONE", ""))
        f.writeframes((data * 32767).astype("<i2").tobytes())


def video(path, data):
    with av.open(str(path), "w") as f:
        v = f.add_stream("mpeg4", rate=4)
        v.width, v.height, v.pix_fmt = 64, 48, "yuv420p"
        if data is not None:
            a = f.add_stream("aac", rate=SR)
            a.layout = "mono"
        for i in range(48):
            frame = av.VideoFrame.from_ndarray(np.full((48, 64, 3), i, np.uint8), format="rgb24")
            frame.pts = i
            f.mux(v.encode(frame))
            if data is not None:
                block = data[i*4000:(i+1)*4000].astype("float32")
                sound = av.AudioFrame.from_ndarray(block[None, :], format="fltp", layout="mono")
                sound.sample_rate = SR
                sound.pts = i*4000
                f.mux(a.encode(sound))
        f.mux(v.encode())
        if data is not None:
            f.mux(a.encode())


def test_sync(root):
    rng = np.random.default_rng(28)
    song = rng.normal(0, .09, SR*32) * np.repeat(rng.uniform(.01, 1, 320), SR//10)
    audio = root / "song.wav"
    wav(audio, song)
    silent, mute, pv, intro = [root / (n+".mp4") for n in ("no-track", "silent", "pv", "intro")]
    video(silent, None)
    video(mute, np.zeros(SR*12))
    video(pv, song[SR*7:SR*19] * .5)
    video(intro, np.r_[np.zeros(2*SR), song[:SR*10]])
    assert not audible_video(str(silent)) and not audible_video(str(mute))
    assert audible_video(str(intro)) and audible_video(str(pv))
    it = CueItem(item_id="i", clip_id="a", at_sec=3., end_sec=15.)
    r = match(str(audio), str(pv), it)
    assert abs(r.at-7) < .01 and abs(r.end-19) < .01, r
    r = match(str(audio), str(intro), it)
    assert r.at == 0 and abs(r.source-2) < .01 and abs(r.end-10) < .01, r
    it.src_in_sec = 1.25
    it.speed = 1.5
    r = match(str(audio), str(pv), it)
    assert abs(r.at-8.25) < .01 and abs(r.end-20.25) < .01 and it.speed == 1.5, r
    for x, y in [(song, np.zeros(SR*5)), (song, rng.normal(size=SR*5)),
                 (np.tile(song, 2), song[:SR*4]), (song, song[:800])]:
        try:
            locate(x, y)
        except ValueError:
            continue
        raise AssertionError("unreliable match accepted")
    print("PASS sound detection, offsets, trimming, speed and ambiguous matches", flush=True)

    from ercue.main import build_app, MainWindow
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QPushButton, QDialog
    from PySide6.QtGui import QImage
    app = build_app()
    win = MainWindow(restore_workspace=False, autosave=False)
    win._interactive = False
    win.show()
    def pump(ms):
        end = time.monotonic() + ms / 1000
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(.01)
    try:
        img = root / "a.png"
        assert QImage(32, 32, QImage.Format_RGB32).save(str(img))
        win.add_track("test", duration_sec=32, bpm=120)
        win.session.track_audio[0] = str(audio)
        ly = win._layers()[0]
        for i, path in enumerate([intro, silent, mute, img, pv]):
            cid = win.add_media_paths([str(path)])[0]
            win.add_cue(ly.lyr_id, cid, 3.)
            item = win.timeline.selected_item()[1]
            menu = win._build_item_menu(ly.lyr_id, item.item_id)
            expected = path in (pv, intro)
            for _ in range(100):
                pump(30)
                if win._sound.job is None:
                    break
            assert not win._sound.job
            assert win.props_panel.sync_button.isVisible() == expected, path
            assert any(a.isVisible() and a.text()=="一键音画同步" for a in menu.actions()) == expected
            win.props_panel.categories.setCurrentIndex(1)
            assert not win.props_panel.sync_button.isVisible()
            win.props_panel.categories.setCurrentIndex(0)
        print("PASS menu and properties visibility", flush=True)
        item.end_sec = 15.
        before = len(win.session.undo)
        def choose(label):
            box = app.activeModalWidget()
            if not isinstance(box,QDialog):
                return
            next(b for b in box.findChildren(QPushButton) if b.text()==label).click()
        QTimer.singleShot(30, lambda: choose("取消"))
        win.props_panel.sync_button.click()
        assert item.at_sec == 3. and len(win.session.undo)==before
        QTimer.singleShot(30, lambda: choose("应用"))
        win.props_panel.sync_button.click()
        assert abs(item.at_sec-7)<.01 and len(win.session.undo)==before+1
        win.undo()
        assert win._find_item(ly.lyr_id,item.item_id)[1].at_sec==3.
        win.redo()
        assert abs(win._find_item(ly.lyr_id,item.item_id)[1].at_sec-7)<.01
        print("PASS cancel, apply, undo, redo")
    finally:
        win.shutdown()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        os.environ.update(LOCALAPPDATA=folder, QT_QPA_PLATFORM="offscreen", ERCUE_NO_AUTOSAVE="1")
        test_sync(Path(folder))
