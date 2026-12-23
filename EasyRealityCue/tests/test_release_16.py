"""ERCue 1.6 回归。独立进程，合成音频与图片，临时工作区。"""
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch
import wave
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


def main(folder):
    os.environ.update(LOCALAPPDATA=str(folder), ERCUE_AUTOSAVE_DIR=str(folder / "save"),
                      QT_QPA_PLATFORM="offscreen")
    os.environ.pop("ERCUE_NO_AUTOSAVE", None)
    from PySide6.QtWidgets import QApplication
    from PySide6.QtGui import QImage
    from ercue.ui.window import MainWindow, session_store, ercue_io
    from ercue.model import fp_core, fp_pack
    from ercue.model.timeline import CueRuntime
    from ercue.audio import waveform

    app = QApplication.instance() or QApplication([])
    def window():
        w = MainWindow()
        w._interactive = False
        w.thumbs_enabled = False
        w.show()
        app.processEvents()
        return w

    w = window()
    try:
        assert w.windowTitle().startswith("Easy Reality Cue") and "1.6" in w.windowTitle()
        key = w.current_key
        w.add_track("A", bpm=120, duration_sec=120)
        assert w._flush_autosave()
        w.undo()
        assert w._flush_autosave()
        assert not json.loads(session_store.read_session(key))["sheet"]["tracks"]
        w.redo()
        with patch.object(session_store, "write_session", return_value=False):
            assert not w._flush_autosave() and key in w._autosave_pending
        assert w._flush_autosave() and not w._autosave_pending
        assert not w.import_audio_as_new_track(str(folder / "missing.wav"))
        wav = folder / "sound.wav"
        with wave.open(str(wav), "wb") as audio:
            audio.setparams((1, 2, 44100, 0, "NONE", ""))
            audio.writeframes(bytes(44100 * 2))
        # 解码中和进入频谱分析时取消，均不得留下不完整的波形缓存。
        for stop_at in (0.0, 0.5):
            progress = []
            assert waveform.load_or_compute(
                str(wav), progress=progress.append,
                cancelled=lambda: progress[-1] >= stop_at) is None
            assert progress[-1] >= stop_at
            assert not Path(waveform.cache_path_for(str(wav))).exists()
        assert w.import_audio_as_new_track(str(wav))
        w.undo()
        assert len(w.session.sheet.tracks) == 1 and not w.session.track_audio
        w._start_play()
        w.new_sheet("test")
        assert not w._playing
        w._switch_to(key)
        paths = []
        for n in range(2):
            path = folder / str(n) / "visual.png"
            path.parent.mkdir()
            img = QImage(24, 24, QImage.Format_RGB32)
            img.fill(0xff0000 if n else 0x00ff00)
            assert img.save(str(path))
            paths.append(str(path))
        ids = w.add_media_paths(paths)
        assert len(set(ids)) == 2 and len(set(m.name for m in w._sheet().media)) == 2
        it = w.add_cue(w._layers()[0].lyr_id, ids[0], 0)
        it.src_in_sec, it.src_out_sec, it.end_sec = 1, 3, 10
        state = CueRuntime(w._sheet(), w._track(), {ids[0]: "a.gif"}).update(3)[0]
        assert not state.src_ended and state.play_sec == 2
        still = CueRuntime(w._sheet(), w._track(), {ids[0]: "a.mp4"}).update(3)[0]
        assert still.src_ended and still.play_sec == 3
        hashes = [("b"*20, 1), ("a"*20, 2)]
        fid = fp_core.signature_from_hashes(hashes)
        blob = fp_pack.pack_hashes(hashes)
        w._track().identity.fp_id = fid
        source = str(folder / "in.ercue")
        target = str(folder / "out.ercue")
        ercue_io.save(w._sheet(), source, w.session.media_paths, embed=True, fp_packs={fid: blob})
        assert w.import_sheet(source)
        assert w.export_sheet(target, force=True)
        assert ercue_io.read_fp_pack(target, fid) == blob
        with zipfile.ZipFile(target) as z:
            assert json.loads(z.read("cuesheet.json"))["generator"]["tool"] == "Easy Reality Cue"
            media = [i for i in z.infolist() if i.filename.startswith("media/")]
            assert len(media) == 2 and all(i.compress_type == zipfile.ZIP_STORED for i in media)
            assert len({z.read(m) for m in media}) == 2
        def fail(*args):
            raise OSError("simulated disk failure")
        try:
            ercue_io.save(w._sheet(), target, w.session.media_paths, embed=True, progress=fail)
            raise AssertionError("expected write failure")
        except OSError:
            assert not list(folder.glob("*.tmp"))
            assert ercue_io.read_fp_pack(target, fid) == blob
        for content in (b"abc", b"def"):
            archive = folder / "same.ercue"
            with zipfile.ZipFile(archive, "w") as z:
                z.writestr("media/a.dat", content)
            assert (Path(w._extract_embedded_media(str(archive))) / "a.dat").read_bytes() == content
        w.add_track("第二首", duration_sec=90)
        w.sld.setValue(12567)
        assert abs(w._pos - 12.567) < .0001
        w.timeline.set_view(4, 21)
        w._mark_dirty()
        key = w.current_key
        w.grab().save(str(folder / "edited.png"))
    finally:
        w.close()
        app.processEvents()
    w = window()
    try:
        assert w.current_key == key and w._ti == 1 and w.session.dirty
        assert w.session.backing_path == target
        assert abs(w._pos - 12.567) < .001 and w.timeline.view_span == 21
        assert w.export_sheet(target, force=True)
        assert ercue_io.read_fp_pack(target, fid) == blob
        w.add_track("备份测试")
        assert w._flush_autosave()
    finally:
        w.close()
    Path(session_store.session_path(key)).write_text("{", encoding="utf8")
    w = window()
    try:
        assert w.current_key == key and len(w._sheet().tracks) == 2 and w.session.dirty
    finally:
        w.close()
    print("1.6: workspace, media, audio, fingerprint, export and recovery passed")


if __name__ == "__main__":
    main(Path(tempfile.mkdtemp(prefix="ercue16_")))
