"""A deck's current song and a layer's right to run a cue are separate."""
from dataclasses import replace

import pytest

from dj_identity import TrackIdentity, resolve_version


BASE = TrackIdentity(title="Rise", artist="Artist", duration_s=180,
                     file_md5="ab" * 16, fp_id="fp2-" + "1c" * 8)


@pytest.mark.parametrize("change", [
    {"title": "renamed.wav", "file_md5": BASE.file_md5.upper(), "fp_id": ""},
    {"file_md5": "", "fp_id": BASE.fp_id.upper()},
])
def test_confirmed_content_survives_rename(change):
    match = resolve_version(replace(BASE, **change), {0: BASE})
    assert match.status == "exact" and match.song_id == 0
    assert match.cue_position(0) == 0
    assert match.cue_position(42.5) == 42.5


@pytest.mark.parametrize("pos", [None, -1, 180, 181, True, float("nan"), float("inf")])
def test_bad_or_ended_position_never_starts_a_cue(pos):
    assert resolve_version(BASE, {3: BASE}).cue_position(pos) is None


@pytest.mark.parametrize("title", ["Rise (ABC Remix)", "Rise [Extended Mix]",
                                    "Rise（Radio Edit）", "Rise VIP"])
def test_shared_chorus_never_promotes_another_version(title):
    incoming = TrackIdentity(title, "Artist", 180)
    result = resolve_version(incoming, {1: BASE}, partial_ids={1})
    assert result.status == "conflict"
    assert result.song_id is None and result.cue_position(45) is None


def test_text_only_and_partial_hits_remain_untrusted():
    incoming = TrackIdentity("  RISE ", "artist", 180)
    assert resolve_version(incoming, {3: BASE}).status == "candidate"
    partial = resolve_version(incoming, {3: BASE}, partial_ids={3})
    assert partial.status == "partial" and partial.cue_position(90) is None
    assert resolve_version(TrackIdentity(), {3: BASE}).status == "unknown"


def test_duration_or_disagreeing_evidence_blocks_stale_association():
    assert resolve_version(replace(BASE, duration_s=210), {1: BASE}).status == "conflict"
    assert resolve_version(replace(BASE, fp_id="fp2-" + "c" * 16), {1: BASE}).song_id is None
    assert resolve_version(BASE, {1: BASE, 2: BASE}).status == "ambiguous"


def test_path_ids_and_empty_hashes_are_not_content_evidence():
    for value in (None, 123456, "12345678", "z" * 32, ""):
        t = TrackIdentity(file_md5=value, fp_id=value)
        assert resolve_version(t, {1: t}).song_id is None


def test_no_leak_between_queries_and_no_unknown_timeline():
    assert resolve_version(BASE, {3: BASE}).song_id == 3
    assert resolve_version(TrackIdentity(), {3: BASE}).song_id is None
    no_length = replace(BASE, duration_s=None)
    assert resolve_version(no_length, {3: no_length}).cue_position(1) is None
