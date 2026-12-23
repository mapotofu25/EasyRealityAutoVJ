"""Automatic layers roll four eligible videos at each section boundary."""
from types import MethodType

import pytest

from engine import AutoVJEngine
from match_engine import match_clips
from tags_def import DYNAMIC_HIGH, DYNAMIC_MID
from test_auto_pool_variety import scene
from test_missing_media import media


@pytest.mark.parametrize("energy", [.1, .5, .9])
@pytest.mark.parametrize("limit", [4, None])
def test_matching_excludes_nonvideos_even_when_refilling_history(energy, limit):
    clips = [media(f"clip-{i}.mov") for i in range(7)]
    clips[0].kind, clips[1].kind = "image", "gif"
    clips[2].excluded = True
    clips[3].roles = {"fg": True}
    matched = match_clips(energy, {c.path: c for c in clips}, n=limit,
        exclude_paths=[c.path for c in clips], is_available=lambda c: c is not clips[4])
    assert {c.path for c in matched} == {c.path for c in clips[5:]}


@pytest.mark.parametrize("energy", [.1, .5, .9])
def test_images_and_gifs_cannot_fill_an_empty_video_pool(energy):
    clips = [media("still.png"), media("animation.gif")]
    clips[0].kind, clips[1].kind = "image", "gif"
    assert match_clips(energy, {c.path: c for c in clips}, n=4) == []


def test_energy_preference_takes_priority_over_avoiding_previous_pool():
    old = [media(f"mid-{i}.mov", [DYNAMIC_MID]) for i in range(4)]
    other = [media(f"high-{i}.mov", [DYNAMIC_HIGH]) for i in range(8)]
    matched = match_clips(.5, {c.path: c for c in old + other}, n=4,
                         tier="mid", exclude_paths=[c.path for c in old])
    assert {c.path for c in matched} == {c.path for c in old}


def test_same_tier_section_boundaries_roll_new_four_video_batches(monkeypatch):
    host, layer, clips, _, clock = scene(monkeypatch, [DYNAMIC_MID] * 20)
    host._apply_section_switch = MethodType(AutoVJEngine._apply_section_switch, host)
    host._beat_pos = lambda snap: 16
    host._scr_switch = {}
    host._sec_info, host._sec_idx, host._sec_list = {"sec": 0}, 0, [None] * 4
    host._section_log = lambda text: None
    batches = []
    for section in range(4):
        host._sec_idx = section
        host._apply_section_switch({"energy": .5}, {"tier": "mid", "energy": .5})
        paths = {c.path for c in layer.clips}
        assert len(paths) == 4
        assert len(layer.auto_clips) == 4
        assert all(paths.isdisjoint(previous) for previous in batches)
        batches.append(paths)
        for _ in range(4):
            clock[0] += 8
            host._refresh_auto_layers({"energy": .5})
            host._switch_layer_random(layer, {"energy": .5})
            assert {c.path for c in layer.clips} == paths
    assert len(set.union(*batches)) == 16
    assert {c.path for c in layer.clips}.issubset({c.path for c in clips})
    layer.close_all()


def test_fixed_video_survives_section_reroll(monkeypatch):
    host, layer, _, _, _ = scene(monkeypatch, [DYNAMIC_MID] * 12)
    host._refresh_auto_layers({"energy": .5})
    layer.fixed = layer.cur
    current, player = layer.clips[layer.cur], layer.player
    host._refresh_auto_layers({"energy": .9}, force_tier="high", instant=False)
    assert len(layer.clips) == 4
    assert layer.clips[layer.fixed] is layer.clips[layer.cur] is current
    assert layer.player is player and not player.closed
    layer.close_all()


@pytest.mark.parametrize("kind", ["image", "gif"])
def test_existing_nonvideo_cannot_be_kept_as_an_automatic_anchor(monkeypatch, kind):
    host, layer, clips, _, _ = scene(monkeypatch, [DYNAMIC_MID] * 8)
    clips[0].kind = kind
    layer.clips = clips[:4]
    layer.ensure_clip_xforms()
    layer.auto_mode = False  # Simulate a player left running by the older version.
    host._switch_layer_to(layer, 0, instant=True)
    layer.auto_mode = True
    host._refresh_auto_layers({"energy": .5})
    assert len(layer.clips) == 4
    assert clips[0] not in layer.clips
    assert all(c.kind == "video" for c in layer.clips)
    assert layer.cur >= 0 and layer.clips[layer.cur].kind == "video"
    assert layer._prev_pool_clip is None
    layer.close_all()


@pytest.mark.parametrize("kind", ["image", "gif"])
def test_direct_decoder_access_cannot_bypass_automatic_video_filter(monkeypatch, kind):
    host, layer, clips, players, _ = scene(monkeypatch, [DYNAMIC_MID])
    clips[0].kind = kind
    assert host._get_player(layer, clips[0]) is None
    assert players == []


def test_automatic_candidates_and_beat_pairs_reject_nonvideos_without_affecting_manual(monkeypatch):
    host, layer, clips, _, _ = scene(monkeypatch, [DYNAMIC_MID] * 5)
    clips[1].kind, clips[2].kind = "image", "gif"
    clips[3].excluded = True
    layer.clips = clips
    layer.cur = 0
    assert host._candidate_indices(layer, {"energy": .5}) == [4]
    assert host._new_pair(layer, {"pick_mode": "seq"}, None) == (0, 4)
    layer.auto_mode = False
    assert host._candidate_indices(layer, {"energy": .5}) == [1, 2, 3, 4]

def test_refresh_reuses_only_eligibility_and_keeps_per_layer_history():
    clips = [media(f"clip-{i}.mov") for i in range(3)]
    clips[0].roles = clips[1].roles = {"bg": True}
    clips[2].roles = {"fg": True}
    lib = {c.path: c for c in clips}
    calls = []
    cache = {}

    def available(clip):
        calls.append(clip.path)
        return True

    for i in (0, 1):
        result = match_clips(.5, lib, role="bg", n=1,
                             exclude_paths=[clips[i].path], is_available=available,
                             candidate_cache=cache)
        assert result == [clips[1 - i]]
    assert len(calls) == 2
    assert match_clips(.5, lib, role="fg", is_available=available,
                       candidate_cache=cache) == [clips[2]]
    assert len(calls) == 3
