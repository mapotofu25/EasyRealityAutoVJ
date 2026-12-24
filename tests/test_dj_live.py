import base64
import socket
import threading

import pytest

from dj import osc
from dj.adapters.djay import DjayAdapter
from dj.adapters.virtualdj import VirtualDjAdapter
from dj.hub import DjHub
from dj.transport import pack
from dj_clock import Clock
from dj_identity import TrackIdentity
from dj_live import LiveInput
from dj_receiver import Receiver


def packet(kind, stamp, **payload):
    return pack(kind, 123, stamp, dict(schema="ersnd.dj/1", session="test", **payload))


def state(revision=1, **kw):
    return dict(id=1, loaded=True, revision=revision, playing=True, fader=1, bpm=140.8,
                rate=1.1, filter=.75, pos=10, valid={"playing": True}, **kw)


def test_same_seq_udp_order_timeout_and_thumbnail():
    r = Receiver(0, "127.0.0.1")
    r.start()
    addr = ("127.0.0.1", r.sock.getsockname()[1])
    raw = b"\xff\xd8\xff" * 16
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            for msg in (packet("text", 2, deck=1, revision=1, track={"title": "Demo"}),
                        packet("state", 2, deck=state()), packet("state", 1, deck=state(0)),
                        packet("art", 2, deck=1, revision=1, count=1, index=0,
                               data=base64.b64encode(raw).decode()),
                        packet("mix", 2, mix={}, source={"connected": True})):
                sender.sendto(msg, addr)
        import select
        assert select.select([r.sock], [], [], 1)[0]
        snap = r.snapshot(2)
        assert snap["decks"][0]["track"]["title"] == "Demo"
        assert snap["decks"][0]["art"] == raw
        assert not r.ingest(packet("state", 3, deck=state(2)), "10.10.10.10", 3)
        assert r.ingest(packet("state", 3, deck=state(2)), "127.0.0.1", 3)
        assert "track" not in r.snapshot(3)["decks"][0]
        assert "art" not in r.snapshot(3)["decks"][0]
        assert not r.snapshot(5)["source"]["connected"]
    finally:
        r.stop()


@pytest.mark.parametrize("mode,expected", [("http", 174), ("osc", 180)])
def test_ersnd_uses_file_time_once_and_ignores_remote_clock(mode, expected):
    r = Receiver(0, "127.0.0.1")
    d = dict(state(), rate=145/150, pos=180, pos_stamp=1234567.)
    assert r.ingest(packet("state", 2, deck=d), "127.0.0.1", 1)
    assert r.ingest(packet("mix", 2, mix={}, source=dict(connected=True, mode=mode)),
                    "127.0.0.1", 1)
    for now in (1, 1.1):
        row = r.snapshot(now)["decks"][0]
        assert row["pos"] == pytest.approx(expected)
        assert "pos_stamp" not in row


@pytest.mark.parametrize("app", ["virtualdj", "djay"])
def test_direct_osc_feeds_engine_clock_without_audio(app):
    hub = DjHub("test", app)
    if app == "djay":
        adapter = DjayAdapter(hub)
        events = [("/djay/turntable1/song/loaded", 1), ("/djay/turntable1/playback/playing", 1),
                  ("/djay/turntable1/playback/bpm", 135.), ("/djay/mixer/turntable1/lineFader", .9)]
    else:
        adapter = VirtualDjAdapter(hub, start_http=False)
        events = [("/vdj/deck/1/" + k, v) for k, v in
                  (("get_songlength", "180"), ("get_bpm", 135.), ("get_volume", .9))]
    for path, value in events:
        assert adapter.handle_datagram(osc.encode(path, [value]), 1)
    if app == "virtualdj":
        from dj.vdj_map import apply_http
        assert apply_http(hub, "deck 1 play", "true", 1)
    live = LiveInput({"mode": app}, {})
    live.consume(hub.snapshot(1), 1)
    snap = Clock(live).merge({"silent_sec": 20}, 1)
    assert snap["bpm"] == 135 and snap["silent_sec"] == 0
    assert snap["dj_cue"] is None and snap["dj_active"]


def test_scanned_track_auto_matches_without_link_and_releases_on_edit():
    from dj_live import catalog
    track = dict(title="Song", artist="Artist", duration=180, file_md5="a" * 32)
    cfg = {"music_meta": {"track.flac": dict(track, song_id=77)}}
    live = LiveInput({"mode": "virtualdj"}, cfg)
    live.library, _ = catalog(cfg)
    raw = dict(session="source", source={"connected": True}, decks=[state(track=track)])
    live.consume(raw, 1)
    assert live.latest[2] == (77, 10)
    raw["decks"] = [state(2, track=dict(track, file_md5="b" * 32))]
    live.consume(raw, 2)
    assert live.latest[2] is None
    assert live.latest[5][1][1].status == "conflict"
    assert "dj_links" not in cfg


def test_cue_pause_hold():
    inp = LiveInput({"mode": "lan"}, {})
    inp.library = {0: TrackIdentity("Private title", "Artist", 180, "c" * 32)}
    d = state(track={"title": "Private title", "file_md5": "c" * 32, "duration": 180})
    raw = dict(session="source", source={"connected": True}, decks=[d])
    clock = Clock(inp)
    def tick(t):
        inp.consume(raw, t)
        return clock.merge({}, t)
    snap = tick(1)
    assert snap["dj_cue"] == (0, 10)
    assert snap["bpm"] == 140.8 and snap["recognized_rate"] == 1.1
    d["loop"] = {"on": True}
    d["pos"] = 14
    assert tick(1.1)["dj_cue"] == (0, 14)
    d["pos"] = 11
    assert tick(1.2)["dj_cue"] == (0, 14)
    d["loop"]["on"] = False
    d["playing"] = False
    assert tick(1.3)["dj_gain"] < 1
    assert tick(1.4)["dj_action"] == "fade"
    raw["source"]["connected"] = False
    assert tick(1.5)["dj_action"] == "hold"
    assert not hasattr(inp, "trace")


@pytest.mark.parametrize("enabled,delta", [(True, .1), (False, 0)])
def test_offset_switch_aligns_cue_and_beats(enabled, delta):
    live = LiveInput({"mode": "lan", "offset_ms": 100, "offset_enabled": enabled}, {})
    live.library = {0: TrackIdentity("Test", "Artist", 180, "c" * 32)}
    d = state(track={"title": "Test", "file_md5": "c" * 32, "duration": 180}, beatpos=4)
    live.consume(dict(session="s", source={"connected": True}, decks=[d]), 1)
    snap = Clock(live).merge({}, 1)
    assert snap["dj_cue"][1] == pytest.approx(10 + delta * 1.1)
    assert snap["beat_phase"] == pytest.approx(delta * d["bpm"] / 60)


def test_missing_deck_handoff_and_real_downbeat():
    live = LiveInput({"mode": "lan"}, {})
    clock = Clock(live)
    d = state(beatpos=15.75)
    raw = dict(session="s", source={"connected": True}, decks=[d])
    live.consume(raw, 1)
    assert clock.merge({}, 1)["beat_phase"] == .75
    d["beatpos"] = 16.
    live.consume(raw, 1.05)
    assert clock.merge({}, 1.05)["is_bar"]
    raw["decks"] = [dict(state(), id=2)]
    live.consume(raw, 2)
    assert live.latest[1].selection.action == "hold"
    live.consume(raw, 3.1)
    assert live.latest[1].selection.deck_id == 2


@pytest.mark.parametrize("track", [{"title": "Rise (Extended Mix)"}, {"file_md5": "b" * 32}])
def test_manual_cannot_force_wrong_version(track):
    live = LiveInput({"mode": "lan"}, {})
    live.library = {0: TrackIdentity("Rise", "A", 180, "a" * 32)}
    live.session_bindings["selected"] = 0
    assert live._match(state(track=dict(track, duration=180)), "selected").status == "conflict"


def test_dj_cue_rechecks_sheet_edition():
    from types import SimpleNamespace
    from engine import AutoVJEngine
    from cuesheet import TrackEntry, Identity
    tr = TrackEntry(identity=Identity(title="Rise", duration_sec=180))
    st = SimpleNamespace(sheet=SimpleNamespace(match_track=lambda **kw: (tr, 1)), track=tr)
    engine = SimpleNamespace(_cue_state=lambda layer: st)
    query = dict(title="Rise (Remix)", duration_sec=180)
    match = AutoVJEngine._cue_match_track_local
    assert match(engine, query) == (True, tr)
    assert match(engine, dict(query, _dj_strict=True)) == (False, None)


@pytest.mark.parametrize("mode", ["virtualdj", "lan"])
def test_eq_only_handoff_with_both_faders_up(mode):
    from dj.vdj_map import apply_http
    hub = DjHub("test", "virtualdj")
    live = LiveInput({"mode": mode}, {})
    receiver = Receiver(0, "127.0.0.1")
    for step, expected in enumerate((1, 2, 1)):
        now = 1 + step * .1
        for n in (1, 2):
            hub.set_deck(n, t=now, loaded=True, playing=True, fader=1., audible=True,
                         pos=10. + step, bpm=128., track={"title": f"Song {n}"})
            for band in ("low", "mid", "high"):
                assert apply_http(hub, f"deck {n} eq_{band}", "0.5" if n == expected else "0", now)
        raw = hub.snapshot(now)
        raw["source"]["connected"] = True
        if mode == "lan":
            for deck in raw["decks"][:2]:
                fields = {k: deck[k] for k in ("id", "loaded", "playing", "revision", "fader",
                                               "audible", "eq", "pos", "bpm", "valid")}
                assert receiver.ingest(packet("state", step+1, deck=fields), "127.0.0.1", now)
            raw = receiver.snapshot(now)
        live.consume(raw, now)
        assert live.latest[1].selection.deck_id == expected
        assert live.latest[1].selection.action == "follow"
        assert live.latest[6] == (expected,)


def test_four_channel_faders_ties_and_lock():
    live = LiveInput({"mode": "virtualdj"}, {})

    def step(now, levels):
        rows = [dict(state(), id=i, fader=f) for i, f in enumerate(levels, 1)]
        live.consume(dict(session="s", source={"connected": True}, decks=rows), now)
        d = live.latest[1].selection
        return d.deck_id, d.reason

    assert step(1, [1, 1, 1, 1]) == (None, "ambiguous")
    assert step(2, [1, 0, 0, 0]) == (1, "initial")
    assert step(3, [0, 1, 0, 0]) == (2, "hard_cut")
    assert step(4, [0, .2, 1, 0]) == (2, "confirming")
    assert step(4.51, [0, .2, 1, 0]) == (3, "sustained_lead")
    assert step(5, [1, 1, 1, 1]) == (3, "no_clear_lead")
    assert step(6, [0, 0, 0, 1]) == (4, "hard_cut")
    live.locked = 2
    assert step(7, [0, .1, 0, 1]) == (2, "locked")
    assert step(8, [0, 0, 0, 1]) == (2, "locked_unavailable")


def test_crossfader_needs_assignment_or_audibility():
    live = LiveInput({"mode": "virtualdj"}, {})
    rows = [dict(state(), id=i) for i in (1, 2)]
    raw = dict(session="s", source={"connected": True}, decks=rows, mixer={"crossfader": 0.})
    live.consume(raw, 1)
    assert live.latest[1].selection.reason == "ambiguous"
    rows[1].update(audible=False, valid={"audible": True, "playing": True})
    live.consume(raw, 2)
    assert live.latest[1].selection.deck_id == 1
    rows[1].update(audible=True)
    live.settings["xf_sides"] = {"1": "left", "2": "right"}
    for t, pos, expected in [(3, 0., 1), (4, .5, 1), (5, 1., 2), (6, 0., 1)]:
        raw["mixer"]["crossfader"] = pos
        live.consume(raw, t)
        assert live.latest[1].selection.deck_id == expected


def test_manual_crossfader_sides_and_handoff():
    live = LiveInput({"mode": "lan", "xf_sides": {"1": "left", "2": "right"}}, {})
    raw = dict(session="s", source={"connected": True}, decks=[state(), dict(state(), id=2)],
               mixer={"crossfader": 0.})
    live.consume(raw, 1)
    assert live.latest[1].selection.deck_id == 1
    raw["decks"] = raw["decks"][1:]
    raw["mixer"]["crossfader"] = 1.
    live.consume(raw, 2)
    assert live.latest[1].selection.deck_id == 1
    live.consume(raw, 3.1)
    assert live.latest[1].selection.deck_id == 2



def test_data_only_discards_stale_audio():
    from engine import content_speed
    live = LiveInput({"mode": "lan", "dj_only": True}, {})
    live.consume(dict(session="s", source={"connected": True}, decks=[state()]), 2)
    snap = Clock(live).merge(dict(running=True, level=1, energy=.9, recognized_song_id=10,
                                  bpm_anchor=98, bpm=100), 2)
    assert snap["energy"] == 0 and snap["recognized_song_id"] == -1
    assert snap["dj_active"] and not snap["dj_has_audio"]
    assert content_speed(snap) == pytest.approx(1.1)


def test_seek_scratch_and_recovery_do_not_rewind_auto_switch_clock():
    live = LiveInput({"mode": "lan"}, {})
    live.library = {0: TrackIdentity("Rise", "A", 180, "a" * 32)}
    d = state(beatpos=256, track={"file_md5": "a" * 32})
    clock = Clock(live)
    def tick(t, pos, beat):
        d.update(pos=pos, beatpos=beat)
        live.consume(dict(session="s", source={"connected": True}, decks=[d]), t)
        return clock.merge({}, t)
    assert tick(1, 100, 256)["beat_count"] == 256
    jumped = tick(1.1, 10, 16)
    assert jumped["dj_cue"] == (0, 10) and jumped["beat_count"] >= 256
    assert tick(1.2, 9.9, 15.8)["dj_action"] == "hold"
    assert tick(1.5, 10.1, 16.2)["dj_cue"] == (0, 10.1)
    d.pop("revision")
    assert tick(1.6, 10.2, 16.4)["dj_cue"] is None


def test_other_format_matches_by_sound_only_on_the_same_timeline(tmp_path, monkeypatch):
    import app_paths
    import numpy as np
    import soundfile as sf
    from fp import FingerprintDB
    rate, rng = 44100, np.random.default_rng(3)

    def song(seconds=40):
        notes = rng.uniform(200, 4000, (seconds * 4, 3))
        t = np.arange(rate // 4) / rate
        fade = np.linspace(1, 0, len(t)) ** 2
        return np.concatenate([sum(np.sin(2 * np.pi * f * t) for f in n) * fade / 4
                               for n in notes]).astype("float32")
    known, other = song(), song()
    db = FingerprintDB(str(tmp_path / "fingerprints.db"))
    db.add_song(7, known, rate)
    db.add_song(8, song(), rate)
    db.close()
    monkeypatch.setattr(app_paths, "runtime_root", lambda: tmp_path)
    monkeypatch.setattr(app_paths, "storage_join", lambda *parts: str(tmp_path / parts[-1]))
    live = LiveInput({"mode": "virtualdj", "port": 0}, {})
    live.library = {n: TrackIdentity(str(n), "Circle", 40.0) for n in (7, 8)}

    def match(name, audio):
        path = str(tmp_path / name)
        sf.write(path, audio, rate)
        deck = dict(track=dict(title="Untitled", duration=40.0, path=path))
        assert live._match(deck, "key").status == "unknown"
        for thread in threading.enumerate():
            if thread.name == "DJ recording":
                thread.join(30)
        return live._match(deck, "key")
    found = match("copy.mp3", known)
    assert (found.status, found.song_id) == ("exact", 7)
    assert live.relook
    assert match("other.mp3", other).status == "unknown"
    assert match("shifted.mp3", np.roll(known, 3 * rate)).status == "unknown"


def test_retagged_copy_matches_by_audio_but_other_audio_does_not(tmp_path):
    def flac(name, audio, tags):
        head = b"fLaC" + b"\0\0\0\x22" + bytes(10) + b"\x0a\xc4\x42\xf0" + bytes(4)
        (tmp_path / name).write_bytes(head + audio * 16 + tags)
        return str(tmp_path / name)
    local = flac("a.flac", b"\1", b"circle")
    live = LiveInput({"mode": "virtualdj", "port": 0}, {})
    live.library = {7: TrackIdentity("Song", "Circle", 236.347, file_md5="a" * 32, path=local)}
    def match(path):
        return live._match(dict(track=dict(title="Song", artist="Composer", duration=236.347,
                                           file_md5="b" * 32, path=path)), "key")
    found = match(flac("b.flac", b"\1", b"composer"))
    assert (found.status, found.song_id) == ("exact", 7)
    assert match(flac("c.flac", b"\2", b"composer")).status != "exact"
    assert match(flac("d.flac", b"\0", b"composer")).status != "exact"
