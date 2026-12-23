"""批量配对和整批撤销的独立回归。"""
from concurrent.futures import CancelledError
import os
import tempfile
from pathlib import Path
from unittest.mock import patch
import numpy as np

from test_av_sync import wav, video, SR
from ercue.media.batch_sync import candidates, resolve, Pair


def run(root):
    from ercue.main import build_app, MainWindow
    app = build_app()
    rng = np.random.default_rng(2026)
    def song():
        return rng.normal(0, .1, SR*26) * np.repeat(rng.uniform(.01, 1, 260), SR//10)
    a, b, other = song(), song(), song()
    for name, data in (("A", a), ("B", b), ("C", other)):
        wav(root / (name+".wav"), data)
    video(root/"A.mp4", np.r_[np.zeros(2*SR), b[:10*SR]])
    video(root/"B.mp4", a[8*SR:20*SR])
    video(root/"silent.mp4", np.zeros(12*SR))
    videos = {name:str(root/(name+".mp4")) for name in ("A","B","silent")}
    songs = {i:(str(root/(name+".wav")),26.) for i,name in enumerate("ABC")}
    paired, skips, bad = candidates(songs, videos)
    assert set(paired)=={0,1} and 2 in skips and "silent" in bad
    assert paired[0].cid=="B" and abs(paired[0].at-8)<.01
    assert paired[1].cid=="A" and paired[1].at==0 and abs(paired[1].source-2)<.01
    assert not resolve([Pair(0,"a",0,0,10,.9), Pair(1,"a",0,0,10,.89)])
    assert not resolve([Pair(0,"a",0,0,10,.9), Pair(0,"b",0,0,10,.89)])
    w = MainWindow(restore_workspace=False, autosave=False)
    w._interactive = False
    try:
        with patch("PySide6.QtWidgets.QFileDialog.getOpenFileNames", return_value=([v[0] for v in songs.values()],"")):
            w._import_track_audio_dialog()
        assert len(w._sheet().tracks)==3
        assert all(t.identity.fp_id for t in w._sheet().tracks)
        w.add_media_paths(list(videos.values()))
        w.add_cue(w._layers()[0].lyr_id,w._sheet().media[-1].clip_id,1.)
        before=w._sheet().to_state_dict()
        undo=len(w.session.undo)
        with patch("ercue.media.batch_sync.candidates", side_effect=CancelledError):
            w._batch_pair()
        assert before==w._sheet().to_state_dict() and len(w.session.undo)==undo
        paired, skipped, rejected=w._batch_pair()
        assert set(paired)=={0,1} and 2 in skipped and len(rejected)==1
        assert w._sheet().tracks[2].to_state_dict()==before['tracks'][2]
        after=w._sheet().to_state_dict()
        assert not w._batch_pair()[0] and len(w.session.undo)==undo+1
        w.undo()
        assert w._sheet().to_state_dict()==before
        w.redo()
        assert w._sheet().to_state_dict()==after
        print("PASS pairing, conflicting names, ambiguity, silence, cancellation, undo, redo")
    finally:
        w.shutdown()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        os.environ.update(LOCALAPPDATA=d, QT_QPA_PLATFORM="offscreen", ERCUE_NO_AUTOSAVE="1")
        run(Path(d))
