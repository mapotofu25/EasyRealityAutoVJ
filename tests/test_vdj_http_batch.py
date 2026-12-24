"""Regressions for VirtualDJ Network Control's on/off and millisecond responses."""
from dj.adapters.virtualdj import VirtualDjAdapter
from dj.hub import DjHub
from dj_live import LiveInput


def test_elapsed_time_is_converted_once_before_section_lookup():
    from dj.vdj_map import apply_http
    from dj_clock import Clock
    from dj_identity import TrackIdentity
    hub = DjHub("real-time", "virtualdj")
    hub.set_deck(1, t=1, loaded=True, playing=True, fader=1.,
                 track=dict(file_md5="c"*32, duration=308.8))
    live = LiveInput({"mode": "virtualdj"}, {})
    live.library = {0: TrackIdentity("Song", "Artist", 308.8, "c"*32)}
    clock = Clock(live)
    for t, elapsed, expected in [(1, 180000, 174.), (2, 240000, 232.), (3, 300000, 290.)]:
        for name, value in [("get_bpm", "145"), ("get_bpm absolute", "150"),
                            ("get_time elapsed", str(elapsed))]:
            assert apply_http(hub, "deck 1 " + name, value, t)
        raw = hub.snapshot(t)
        raw["source"]["connected"] = True
        live.consume(raw, t)
        assert abs(live.latest[3]["pos"] - expected) < .001
        assert abs(clock.merge({}, t)["dj_cue"][1] - expected) < .001


def test_first_poll_identity_and_pause_then_unload(monkeypatch):
    hub = DjHub("test", "virtualdj")
    adapter = VirtualDjAdapter(hub)
    states = []
    controls = {
        "loaded": "on", "play": "on", "is_audible": "on", "get_volume": "1", "get_pitch": "0",
        "filter": "0.8", "get_bpm": "140", "get_bpm absolute": "140", "get_active_loop": "0",
        "get_beatpos": "-36.85", "gain": "0.5", "eq_low": "0.5", "eq_mid": "0.5",
        "eq_high": "0.5", "is_sync": "off", "get_songlength": "286", "get_filepath": "demo.flac",
    }
    def query(script, apply=True):
        if script == "crossfader":
            return "0.5"
        if "get_text" in script:
            assert not apply
            n = int(script.split()[1])
            return "|".join(controls[k] if n == 1 else "off" for k in adapter._LIVE_FIELDS)
        from dj.vdj_map import apply_http
        import time
        value = {"get_title": "Demo", "get_artist": "A", "get_time elapsed": "14251"}.get(script[7:])
        if value:
            apply_http(hub, script, value, time.monotonic())
        return value
    def advance(seconds):
        states.append(hub.snapshot())
        if len(states) == 1:
            controls.update(play="off", is_audible="off")
        elif len(states) == 2:
            controls["loaded"] = "off"
        else:
            adapter._stop.set()
    monkeypatch.setattr(adapter, "_query", query)
    monkeypatch.setattr(adapter._stop, "wait", advance)
    adapter._http_loop()
    live = LiveInput({"mode": "virtualdj"}, {})
    live.consume(states[0], 1)
    deck = live.latest[3]
    assert deck["pos"] == 14.251 and deck["track"]["path"] == "demo.flac"
    assert deck["filter"] == .8 and deck["beatpos"] == -36.85
    live.consume(states[1], 2)
    assert live.latest[1].selection.action == "fade"
    assert not states[2]["decks"][0]["loaded"]
    assert not states[2]["decks"][0]["track"]["path"]

