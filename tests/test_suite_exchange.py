"""Suite interoperability. Invoke pytest in the Codex workspace with all four products present."""
from pathlib import Path
import subprocess
import sys
import json
import sqlite3
import socket
import threading
import time
from contextlib import closing

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
SUITE = ROOT.parent.parent


def run_external(folder, code, tmp, *args):
    candidates = list((SUITE / folder).glob("*/src"))
    if not candidates:
        pytest.skip(f"{folder} source not installed")
    assert len(candidates) == 1
    subprocess.run([sys.executable, "-I", "-B", "-c",
                    "import sys;sys.path.insert(0,sys.argv[1]);" + code,
                    str(candidates[0]), *map(str, args)], cwd=tmp, timeout=30, check=True)


def test_sender_real_udp(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOVJ_LAN_ALLOW_SELF","1")
    from lan_audio_recv import LanDevice
    import ipaddress
    # The production receiver intentionally rejects loopback and VPN test networks.
    addr = next((ip for ip in socket.gethostbyname_ex(socket.gethostname())[2]
                 if ip.startswith(("192.168.", "10.")) or
                 ipaddress.ip_address(ip) in ipaddress.ip_network("172.16.0.0/12")), None)
    if not addr:
        pytest.skip("No private LAN interface")
    rx = LanDevice(bind=addr, target_sec=.01,peer_hint=addr)
    rx._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rx._sock.bind((addr, 0))
    rx._sock.setblocking(False)
    t = threading.Thread(target=rx._rx_loop, daemon=True)
    t.start()
    try:
        run_external("ersnd", """
from lan_audio_send import Sender, LA
import socket, numpy as np
sender = Sender(dest=(sys.argv[3], int(sys.argv[2])))
with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sender._sock:
    sender._sock.bind((sys.argv[3],0))
    data = np.linspace(-.75,.75,960,dtype=np.float32)
    sender._send(LA.TYPE_DATA, 71, 2, 48000, 480, 98765, data.tobytes())
    assert sender.stats.packets == 1
""", tmp_path, rx._sock.getsockname()[1],addr)
        end = time.monotonic()+3
        while (not rx._rec or not rx._rec.depth()) and time.monotonic()<end:
            time.sleep(.005)
        assert rx.stats.last_seq == 71 and rx.samplerate == 48000
        np.testing.assert_array_equal(rx._rec.record(480), np.linspace(-.75,.75,960,dtype=np.float32).reshape(-1,2))
    finally:
        rx._stop.set()
        t.join(2)
        rx._sock.close()


def test_external_packages_reopen(tmp_path):
    from erlib.transfer import import_into
    from app_paths import storage_join
    from project_store import ProjectSession
    import imported_lib
    import cuesheet
    library = tmp_path/"test.eravjlib"
    cue = tmp_path/"test.ercue"
    run_external("erlib", """
from erlib.format import LibWriter
with LibWriter(sys.argv[2]) as w:
    w.add_song(123, {"file_name":"test.wav","title":"Demo","manual":{"bpm_manual":150},
                    "fp_id":"fp2-123456789abcdef0"}, [("abcd",42)], b"")
""",tmp_path,library)
    run_external("ercue", """
from ercue.model.cuesheet import CueSheet,TrackEntry,Identity,CompLayer,CueItem,MediaRef
from ercue.model.ercue_io import save
track = TrackEntry(track_key="demo",identity=Identity(fp_id="fp2-123456789abcdef0",title="Demo"))
track.layers.append(CompLayer(lyr_id="fg", items=[CueItem(item_id="1",clip_id="m",at_sec=1.25,end_sec=3)]))
sheet = CueSheet(title="Test",tracks=[track])
sheet.media.append(MediaRef(clip_id="m",name="test.png"))
import base64
open("test.png","wb").write(base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="))
save(sheet,sys.argv[2],media_paths={"m":"test.png"},embed=True)
""",tmp_path,cue)
    before = [p.read_bytes() for p in (cue,library)]
    root = tmp_path/"avj"
    root.mkdir()
    result = import_into(str(library),str(root))
    assert result["songs"] == result["fingerprints"] == 1
    state = {}
    session = ProjectSession(root,state)
    from cue_index import CueIndex
    entry = CueIndex().add(str(cue))
    assert entry["n_tracks"] == 1
    state["cue"]={"sheets":[entry]}
    session.save(state)
    for _ in range(3):
        state = {"_active_project":state["_active_project"]}
        ProjectSession(root,state)
        sheet, info = cuesheet.load(state["cue"]["sheets"][0]["path"])
        assert sheet.tracks[0].layers[0].items[0].at_sec == 1.25
        assert info["present_media"]["m"]
        with closing(imported_lib.open_meta(str(root))) as db:
            sid, manual, fp = db.execute("SELECT song_id,manual,fp_id FROM songs").fetchone()
            assert json.loads(manual)["bpm_manual"] == 150
            assert fp == sheet.tracks[0].identity.fp_id
        with closing(sqlite3.connect(storage_join(str(root),"fingerprints.db"))) as db:
            assert db.execute("SELECT hash,song_id,offset FROM fingerprints").fetchone() == ("abcd",sid,42)
    assert before == [p.read_bytes() for p in (cue,library)]
