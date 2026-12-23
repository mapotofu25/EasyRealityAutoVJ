"""不等帧时长的两帧 GIF，覆盖帧边界、循环、裁切、变速与导出重开。"""
import base64
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
GIF = b"R0lGODlhEAAQAIEAAP8AAAAAAAAAAAAAACH/C05FVFNDQVBFMi4wAwEAAAAh+QQACgAAACwAAAAAEAAQAAAIHQABCBxIsKDBgwgTKlzIsKHDhxAjSpxIsaLFgQEBACH5BAEUAAEALAAAAAAQABAAgQAA/wAAAAAAAAAAAAgdAAEIHEiwoMGDCBMqXMiwocOHECNKnEixosWBAQEAOw=="


def check(root):
    os.environ.update(LOCALAPPDATA=str(root), ERCUE_NO_AUTOSAVE="1", QT_QPA_PLATFORM="offscreen")
    from ercue.main import build_app, build_window
    from ercue.media.frames import CueFrameSource
    from ercue.model.timeline import CueRuntime

    path = root / "sample.GIF"
    path.write_bytes(base64.b64decode(GIF))
    src = CueFrameSource()
    try:
        for read in (src.frame_play, src.frame_exact, src.frame):
            for t, red in [(0,255), (.04,255), (.1,0), (.299,0), (.33,255), (2.55,0), (.01,255)]:
                assert read(str(path), t)[0, 0, 2] == red, (read, t)
    finally:
        src.close()
    app = build_app([])
    win = build_window()
    win._interactive = False
    win.show()
    try:
        win.add_track("test", duration_sec=60, bpm=120)
        cid = win.add_media_paths([str(path)])[0]
        it = win.add_cue(win._layers()[0].lyr_id, cid, 0)
        assert it.end_sec == 5
        it.trans_in_sec = it.trans_out_sec = 0
        win._sheet().media_by_id(cid).duration_sec = .3
        assert not win.pre_export_report().overlong
        it.src_in_sec, it.src_out_sec, it.speed = .05, .25, 2
        rt = CueRuntime(win._sheet(), win._track(), win.session.media_paths)
        for t, expected in [(0,.05), (.07,.19), (.1,.05), (1.01,.07), (3.06,.17)]:
            st = rt.update(t)[0]
            assert st.active and not st.src_ended and abs(st.play_sec - expected) < 1e-6, st
        assert not rt.update(5)[0].active
        out = str(root / "loop.ercue")
        assert win.export_sheet(out, force=True) and win.import_sheet(out)
        for t, red in [(1.01,255), (1.07,0), (3.01,255), (3.07,0)]:
            win._set_pos(t)
            win.preview._compose()
            frame = win.preview._img
            assert frame.pixelColor(frame.width()//2, frame.height()//2).red() == red
    finally:
        win.close()
        app.processEvents()


if __name__ == "__main__":
    check(Path(tempfile.mkdtemp(prefix="gifcheck_")))
    print("GIF playback passed")
