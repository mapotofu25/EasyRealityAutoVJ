from dj_hud import dj_display, song_line
from dj_live import LiveInput
from i18n import T


def test_hud_uses_live_deck_without_library_and_releases_stale_data():
    source = LiveInput({"mode": "virtualdj"}, {})
    deck = dict(id=1, revision=1, loaded=True, playing=True, valid={"playing": True},
                bpm=130, fader=1, pos=73, track=dict(title="Live", duration=198),
                loop=dict(on=True, beats=4))
    raw = dict(session="one", source={"connected": True}, decks=[deck])
    source.consume(raw, 1)
    view = dj_display(source, 1)
    line = song_line(view, {2: dict(title="Old")}, ["Old"])
    assert all(part in line for part in ("Deck 1", "Loop 4", "01:13 / 03:18", "Live"))
    assert "Old" not in line and view["dj_bpm"] == 130
    assert dj_display(source, 3) is None
    deck["playing"] = False
    source.consume(raw, 4)
    assert dj_display(source, 4)["dj_action"] == "fade"
    raw["source"]["connected"] = False
    source.consume(raw, 5)
    assert dj_display(source, 5) is None
    fallback = dict(running=True, recognized_song_id=2)
    assert "Audio" in song_line(fallback, {2: dict(title="Audio")}, [])
    assert not song_line(dict(fallback, running=False), {2: dict(title="Audio")}, [])


def test_overlap_excludes_muted_deck_and_keeps_loop_distinct():
    source = LiveInput({"mode": "lan"}, {})
    deck = dict(id=1, revision=1, loaded=True, playing=True, fader=1, pos=73)
    second = dict(deck, id=2, fader=0)
    raw = dict(session="one", source={"connected": True}, decks=[deck, second])
    for t, level in enumerate([0, .5, 0]):
        second["fader"] = level
        source.consume(raw, t)
        header = dj_display(source, t)["dj_header"]
        assert (T("叠歌中") in header) == bool(level)
        assert "Loop" not in header

