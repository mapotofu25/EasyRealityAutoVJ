"""Windows reference export and packaged Mac verification with isolated data."""
from pathlib import Path
import os
import sys
import sqlite3

def fixture(work, target, prefix):
    from erlib.format import LibWriter
    from erlib.transfer import export_subset
    with LibWriter(str(work)) as w:
        for sid in (11, 22, 33):
            name = f"音乐 # {sid}%.wav"
            path = prefix + name
            w.add_song(sid, dict(file_name=name, title="测试", artist="ER",
                src_path=path, rel_path=path, duration=30, file_size=123,
                grid=dict(bpm=120, beat_len=.5), sections=[dict(t0=0,energy=.7)],
                sections_raw=[dict(t0=0)], build_up=dict(start=0,beats=16)),
                [("abc",4),("def",8)], b"cover-fixture",
                manual=dict(segments=[dict(t0=0,bpm=120,anchor=.25)]),
                waveform=dict(v=1,amp=[0,.5,1],dur=3,cps=1))
    export_subset(str(work),str(target),[11,33],app_ver="1.6")

def snapshot(path):
    from erlib.format import LibReader
    with LibReader(str(path)) as lib:
        assert lib.check_versions()[0]
        assert [s["song_id"] for s in lib.songs()] == [33,11]
        assert lib.conn.execute("pragma integrity_check").fetchone()[0] == "ok"
        assert lib.conn.execute("pragma journal_mode").fetchone()[0] == "delete"
        data = {}
        for table in ("meta","songs","fingerprints","covers","waveforms"):
            cur = lib.conn.execute(f"SELECT * FROM {table} ORDER BY 1,2")
            data[table] = [dict(zip([d[0] for d in cur.description],row)) for row in cur]
        data["meta"] = [x for x in data["meta"] if x["key"] not in ("created_at","updated_at")]
        for s in data["songs"]:
            s.pop("scanned_at")
            assert not s["src_path"] and s["rel_path"] == s["file_name"]
        return data

def check(root):
    import numpy as np
    import soundfile as sf
    import sounddevice as sd
    import phrase_bt
    from PySide6.QtWidgets import QApplication
    from erlib.app import ErlibWindow, work_path
    from erlib.theme import apply_theme
    from erlib.scanner import Scanner
    from erlib.format import LibWriter, LibReader
    from erlib.transfer import export_subset
    from erlib.detail import ErlibDetailDialog
    from erlib.duplicates import Review
    from section_ui import EnergySectionDialog
    app = QApplication.instance() or QApplication([])
    apply_theme(app)
    import type_model
    assert type_model._load() is not None, "missing section model"
    sd.query_devices()
    sess = phrase_bt._session()
    assert sess is not None, phrase_bt._SESS_ERR
    b,d = phrase_bt._frames(sess,np.zeros((100,phrase_bt.N_MELS),dtype=np.float32))
    assert np.isfinite(b).all() and np.isfinite(d).all()
    resources = Path(getattr(sys,"_MEIPASS",Path(__file__).resolve().parent))
    target=root/"中文 #1%.eravjlib"
    fixture(root/"work.eravjlib",target,"/Users/test/Music/")
    assert snapshot(target) == snapshot(resources/"windows.eravjlib"), "Windows export mismatch"
    assert not list(root.glob(target.name+"-*"))
    audio=root/"节奏 #1.wav"
    sr=22050
    t=np.arange(24*sr)/sr
    wave=np.random.default_rng(13).normal(0,.035,len(t)) + .6*np.sin(440*2*np.pi*t)*np.exp(-10*(t%.5))
    sf.write(str(audio),wave,sr)
    work=work_path()
    assert Path(work).resolve().is_relative_to(root.resolve())
    with LibWriter(work) as w:
        result=Scanner().scan_paths([str(audio)],w)
        assert result["ok"]==1, result
    with LibReader(work) as lib:
        sid=next(iter(lib.songs()))["song_id"]
        assert lib.waveform(sid) and lib.fingerprints_of(sid)
    export_subset(work,str(root/"scan.eravjlib"),[sid])
    for _ in range(2):
        win=ErlibWindow()
        win.show()
        app.processEvents()
        assert win.isVisible() and win.tbl.rowCount()==1
        win.close()
        app.processEvents()
    print("ERLIB parity, ONNX, scan, export and reopen passed",flush=True)

if __name__=="__main__":
    import tempfile
    import launch
    launch.configure()
    if sys.platform!="win32" or sys.argv[1:]!=["--reference"]:
        raise SystemExit("Reference creation is Windows only")
    with tempfile.TemporaryDirectory() as tmp:
        for key in ("APPDATA","LOCALAPPDATA","AUTO_VJ_DATA_DIR"):
            os.environ[key]=tmp
        out=Path(__file__).with_name("windows.eravjlib")
        fixture(Path(tmp)/"source.db",out,"D:\\Music\\")
        snapshot(out)
