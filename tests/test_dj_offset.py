from types import SimpleNamespace

import pytest

from dj_identity import VersionMatch
from dj_offset import OffsetMeasurement


def observation(index, route, delay=.125, rate=1.0):
    elapsed = .5 * index
    pos = 20 + elapsed * rate
    # Distinct clock origins and delivery delays. The already shifted cue is irrelevant.
    frame = SimpleNamespace(route=route, selection=SimpleNamespace(action="follow", deck_id=1))
    deck = dict(id=1, pos=pos-.05*rate, playing=True, rate=rate)
    packet = (99.95+elapsed, frame, (99, pos+1.5), deck, (deck,),
              {1: ("key", VersionMatch("exact", 99, 180))})
    audio = dict(running=True, recognized_song_id=99, recognized_offset=pos+rate*(delay-.25),
                 recognized_t=9.75+elapsed, recognized_rate=rate, recognized_votes=26, level=.3)
    return packet, audio, dict(now=100+elapsed, perf=10+elapsed)


@pytest.mark.parametrize("ms,rate", [(125, 1.), (-224, 1.12), (0, .96), (2010, 1.)])
def test_offset_sign_clocks_and_repeated_polls(ms, rate):
    session = OffsetMeasurement()
    route = object()
    for i in range(session.count):
        packet, audio, clocks = observation(i, route, ms/1000, rate)
        result = session.observe(packet, audio, **clocks)
        if i < session.count-1:
            assert result == session.observe(packet, audio, **clocks) == ("sampling", None)
    assert result == (("ok", ms) if abs(ms) <= 2000 else ("range", None))


def test_offset_rejects_mixed_timeline_and_unstable_playback():
    session = OffsetMeasurement()
    route = object()
    packet, audio, clocks = observation(0, route)
    for bad in [dict(dj_active=True), dict(recognized_t=8), dict(recognized_votes=0),
                dict(running=False), dict(recognized_offset=float("nan"))]:
        assert session.observe(packet, dict(audio, **bad), **clocks) == ("audio", None)
    assert session.observe(packet, dict(audio, recognized_song_id=22), **clocks) == ("version", None)
    assert session.observe(packet, dict(audio, recognized_rate=1.2), **clocks) == ("speed", None)
    assert session.observe(packet, audio, now=101, perf=10) == ("dj", None)
    assert session.observe(packet, audio, **clocks) == ("sampling", None)
    new, audio, clocks = observation(1, route)
    new[3]["pos"] += 6
    assert session.observe(new, audio, **clocks) == ("unstable", None)
    for i in range(6):
        packet, audio, clocks = observation(i, object())
        assert session.observe(packet, audio, **clocks) == ("sampling", None)


@pytest.mark.parametrize("rate", [145/150, 1.08])
def test_dj_rate_compensates_fingerprint_window_and_one_bad_read(rate):
    session = OffsetMeasurement()
    route = object()
    for i in range(6):
        packet, audio, clocks = observation(i, route, .080, rate)
        audio.update(recognized_rate=1., recognized_window=4.5)
        audio["recognized_offset"] += 4.5*(1-rate) + (.32 if i == 2 else 0)
        status, ms = session.observe(packet, audio, **clocks)
        if i < 5:
            assert ms is None
    assert (status, ms) == ("ok", 80)


def test_real_drift_cannot_be_corrected_by_constant_offset():
    session = OffsetMeasurement()
    route = object()
    for i in range(10):
        packet, audio, clocks = observation(i, route, .080, 145/150)
        audio["recognized_offset"] += i*.5*(1-145/150)
        assert session.observe(packet, audio, **clocks)[1] is None
