"""Coverage for actual automatic starts, including the last partial batch."""
from collections import Counter

import pytest

from match_engine import match_clips
from tags_def import DYNAMIC_LOW, DYNAMIC_MID, DYNAMIC_HIGH, DYNAMIC_FLICKER
from test_auto_pool_variety import scene
from test_missing_media import media


@pytest.mark.parametrize("low_count", [23, 24])
@pytest.mark.parametrize("tier,energy", [("low", .1), ("mid", .52), ("high", .9)])
def test_actual_starts_rotate_even_when_music_never_changes_tier(monkeypatch, tier, energy, low_count):
    tags = [DYNAMIC_LOW] * low_count + [DYNAMIC_MID] * 72 + [DYNAMIC_HIGH] * 13 + ["unknown"]
    host, layer, clips, _, clock = scene(monkeypatch, tags)
    for i, clip in enumerate(clips):
        clip.score = energy if i % 3 else 1 - energy
    starts = []
    for _ in range(2 * len(clips)):
        # A warmed clip may already have played since it was scheduled.
        layer._presec_path = starts[0] if starts else None
        clock[0] += 8
        host._refresh_auto_layers({"energy": energy}, force_tier=tier, presec=True)
        starts.append(layer.clips[layer.cur].path)
    assert set(starts[:len(clips)]) == {c.path for c in clips}
    assert set(Counter(starts).values()) == {2}
    layer.close_all()


@pytest.mark.parametrize("tier,energy", [("low", .1), ("mid", .5), ("high", .9)])
def test_no_flash_even_when_only_flash_is_available(tier, energy):
    clip = media("flash", [DYNAMIC_FLICKER])
    assert not match_clips(energy, {clip.path: clip}, tier=tier, allow_flash=False)


def test_flash_waits_for_eligible_section_without_losing_its_turn(monkeypatch):
    host, layer, clips, _, clock = scene(monkeypatch, [DYNAMIC_LOW] * 8 + [DYNAMIC_FLICKER])
    for _ in range(8):
        clock[0] += 8
        host._refresh_auto_layers({"energy": .1}, force_tier="low")
        assert clips[-1] not in layer.clips
    host._refresh_auto_layers({"energy": .9}, force_tier="high")
    assert layer.clips[layer.cur] is clips[-1]
    layer.close_all()


def test_at_most_one_exploration_slot_per_batch():
    clips = [media(str(i), [DYNAMIC_MID if i < 10 else DYNAMIC_HIGH]) for i in range(40)]
    pool = match_clips(.5, {c.path: c for c in clips}, n=4, played={"0": 1})
    assert len(pool) == 4
    assert all(DYNAMIC_MID in c.all_tags() for c in pool[:3])
    assert clips[0] not in pool


def test_fresh_wrong_tier_cannot_replace_three_matching_seats():
    tags = [DYNAMIC_LOW] * 10 + [DYNAMIC_MID] * 10 + [DYNAMIC_HIGH] * 10
    clips = [media(str(i), [tag]) for i, tag in enumerate(tags)]
    for energy, wanted in ((.1, DYNAMIC_LOW), (.5, DYNAMIC_MID), (.9, DYNAMIC_HIGH)):
        played = {c.path: i+1 for i,c in enumerate(clips) if wanted in c.all_tags()}
        pool = match_clips(energy, {c.path:c for c in clips}, n=4, played=played)
        assert len(set(c.path for c in pool)) == 4
        assert all(wanted in c.all_tags() for c in pool[:3])
        assert pool[-1].path not in played


def test_boundary_shortlist_respects_tier_and_drop_even_when_fallback_is_warm():
    from match_engine import section_choices
    low = media('low', [DYNAMIC_LOW])
    mid = media('mid', [DYNAMIC_MID])
    high = media('high', [DYNAMIC_HIGH])
    flash = media('flash', [DYNAMIC_HIGH, DYNAMIC_FLICKER])
    clips = [low, mid, high, flash]
    assert section_choices(clips, {}, 'high', .85, True) == [flash]
    assert section_choices(clips, {}, None, .72) == [high, flash]
    assert section_choices(clips, {}, 'mid', .9) == [mid]
    assert section_choices(clips, {}, None, .2) == [low]
