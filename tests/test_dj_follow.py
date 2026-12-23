"""Offline replay of a crossfade to a remix and a delayed lookup."""
from dataclasses import replace

from dj_filter import FilterBinding, FilterController
from dj_follow import DeckFrame, FollowSession
from dj_identity import TrackIdentity, resolve_version
from dj_selection import DeckState


def test_handoff_cannot_reuse_cue_or_filter_from_previous_track():
    source = FollowSession()
    filter_fx = FilterController({"bloom", "glitch"})
    binding = FilterBinding("fixed", "bloom", "glitch")
    original = TrackIdentity("Song", "Artist", 210, "1" * 32)
    library = {0: original}
    version = resolve_version(original, library)
    remix = resolve_version(TrackIdentity("Song (VIP Remix)", "Artist", 210),
                            library, partial_ids={0})
    a = DeckFrame(DeckState(True, True, 1), 1, 120, 128, 0.0)
    b = DeckFrame(DeckState(True, False, 0), 1, 5, 140, 0.75)

    def step(now, connected=True):
        frame = source.update({1: a, 2: b}, now, connected=connected)
        fx = filter_fx.update(binding, position=frame.filter_position,
                              route=frame.route, now=now)
        return frame, fx

    first, fx = step(0)
    assert first.cue(first.route, version) == (0, 120)
    assert fx == {"bloom": 1}
    a = replace(a, state=DeckState(True, True, 0.2))
    b = replace(b, state=DeckState(True, True, 0.8))
    assert step(1)[0].route == first.route
    next_song, fx = step(1.6)
    assert next_song.bpm == 140 and fx == {"glitch": 0.5}
    assert next_song.cue(first.route, version) is None
    assert next_song.cue(next_song.route, remix) is None
    b = replace(b, revision=2, position_s=0)
    reloaded, _ = step(2)
    assert reloaded.cue(next_song.route, version) is None
    assert reloaded.cue(reloaded.route, version) == (0, 0)
    off, fx = step(3, False)
    assert off.selection.action == "hold" and off.route is None and fx is None
    assert off.cue(reloaded.route, version) is None
    resumed, _ = step(4)
    assert resumed.cue(reloaded.route, version) is None
    a = replace(a, state=DeckState(False, False))
    b = replace(b, state=DeckState(False, False, paused=True))
    paused, fx = step(5)
    assert paused.selection.action == "fade" and fx is None and paused.bpm is None


def test_unidentified_deck_can_provide_tempo_but_not_cue():
    f = DeckFrame(DeckState(True, True), None, 100, 132, None)
    frame = FollowSession().update({2: f}, 1)
    assert frame.bpm == 132 and frame.route is None
    assert frame.cue(None, resolve_version(TrackIdentity(), {})) is None
