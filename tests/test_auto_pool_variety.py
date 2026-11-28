"""A stable DJ set must visit the library, not loop a four-clip batch."""
from types import SimpleNamespace

import pytest

import engine
from engine import Layer
from tags_def import DYNAMIC_LOW, DYNAMIC_MID, DYNAMIC_HIGH, DYNAMIC_FLICKER
from test_missing_media import Player, make_host, media


def scene(monkeypatch, tags, *, role="bg"):
    clips = [media(f"fixture-{i}.mov", [tag]) for i, tag in enumerate(tags)]
    for clip in clips:
        clip.roles = {"bg": role == "bg", "fg": role == "fg"}
    available = SimpleNamespace(revision=1, is_available=lambda clip: True,
                                status=lambda clip: True, set_items=lambda items: None)
    host = make_host(clips, available)
    layer = Layer("full-library automatic selection")
    layer.auto_mode, layer.role = True, role
    host.layers = [layer]
    players = []
    def make_player(clip):
        player = Player()
        players.append(player)
        return player
    monkeypatch.setattr(engine, "make_player", make_player)
    clock = [100.0]
    monkeypatch.setattr(engine.time, "perf_counter", lambda: clock[0])
    return host, layer, clips, players, clock


@pytest.mark.parametrize("energy,tag", [(.1, DYNAMIC_LOW), (.5, DYNAMIC_MID), (.9, DYNAMIC_HIGH)])
@pytest.mark.parametrize("seed", [0, 42])
def test_hour_at_constant_energy_visits_all_eligible_clips_and_bounds_decoders(monkeypatch, energy, tag, seed):
    host, layer, clips, players, clock = scene(monkeypatch, [tag] * 80)
    host.cfg["auto"]["seed"] = seed
    snap = {"energy": energy}
    host._refresh_auto_layers(snap)
    assert len(layer.clips) == len(clips) == 80
    assert len(players) == 1
    played = [layer.clips[layer.cur].path]
    for _ in range(449):  # 450 choices eight seconds apart = a simulated one-hour set.
        clock[0] += 8
        host._refresh_auto_layers(snap)
        host._switch_layer_random(layer, snap)
        played.append(layer.clips[layer.cur].path)
        assert len(layer.cache) <= 8
        assert sum(not p.closed for p in players) <= 8
    assert len(set(played[:80])) == 80
    assert set(played) == {clip.path for clip in clips}
    assert all(a != b for a, b in zip(played, played[1:]))
    layer.close_all()
    assert all(p.closed for p in players)


def test_full_candidates_keep_role_exclusion_availability_and_energy_preferences(monkeypatch):
    tags = [DYNAMIC_MID] * 9 + [DYNAMIC_LOW] * 8 + [DYNAMIC_HIGH] * 7 + [DYNAMIC_FLICKER] * 6
    host, layer, clips, _, clock = scene(monkeypatch, tags)
    clips[0].excluded = True
    clips[1].roles = {"bg": False, "fg": True}
    host._media_availability.is_available = lambda clip: clip is not clips[2]
    host._media_availability.status = lambda clip: clip is not clips[2]
    host._refresh_auto_layers({"energy": .5})
    assert len(layer.clips) > 4
    assert all(c not in layer.clips for c in clips[:3] + clips[17:])
    for _ in range(5):
        clock[0] += 8
        host._switch_layer_random(layer, {"energy": .5})
        assert layer.clips[layer.cur] in clips[3:9]


def test_preview_warming_and_failed_switch_do_not_consume_play_order(monkeypatch):
    host, layer, _, players, _ = scene(monkeypatch, [DYNAMIC_MID] * 12)
    host._refresh_auto_layers({"energy": .5})
    history = layer._auto_played.copy()
    before = layer._auto_play_serial
    for _ in range(50):
        host.next_clip_for(layer)
    assert len(players) == 1
    candidate = host._candidate_indices(layer, {"energy": .5})[0]
    host._do_warm(layer, candidate)
    assert len(players) == 2 and layer._auto_played == history
    monkeypatch.setattr(host, "_get_player", lambda *args: None)
    assert host._switch_layer_to(layer, candidate) is False
    assert layer._auto_played == history and layer._auto_play_serial == before


def test_new_import_can_play_once_without_repeating_until_older_candidates_get_a_turn(monkeypatch):
    host, layer, clips, _, clock = scene(monkeypatch, [DYNAMIC_MID] * 12)
    host._refresh_auto_layers({"energy": .5})
    for _ in range(24):
        clock[0] += 8
        host._switch_layer_random(layer, {"energy": .5})
    new = media("newly-imported.mov", [DYNAMIC_MID])
    host.library[new.path] = new
    host._media_availability.revision += 1
    player = layer.player
    host._refresh_auto_layers({"energy": .5})
    assert len(layer.clips) == 13 and layer.player is player
    host._switch_layer_random(layer, {"energy": .5})
    assert layer.clips[layer.cur] is new
    host._switch_layer_random(layer, {"energy": .5})
    assert layer.clips[layer.cur] in clips


def test_legacy_four_clip_pool_expands_on_first_ready_tick_without_interrupting_playback(monkeypatch):
    host, layer, clips, _, _ = scene(monkeypatch, [DYNAMIC_MID] * 15)
    layer.clips = clips[:4]
    layer.ensure_clip_xforms()
    host._switch_layer_to(layer, 2, instant=True)
    player = layer.player
    layer.fixed = layer.cur
    layer.clip_xforms[layer.cur]["x"] = .23
    host._refresh_auto_layers({"energy": .5})
    assert len(layer.clips) == 15
    assert layer.player is player and not player.closed
    assert layer.clips[layer.cur] is layer.clips[layer.fixed] is clips[2]
    assert layer.clip_xforms[layer.cur]["x"] == .23


def test_manual_layer_selection_does_not_gain_auto_history_or_expand(monkeypatch):
    host, layer, clips, _, _ = scene(monkeypatch, [DYNAMIC_MID] * 12)
    layer.auto_mode = False
    layer.clips = clips[:3]
    host._switch_layer_to(layer, 0, instant=True)
    host._refresh_auto_layers({"energy": .5}, force=True)
    assert layer.clips == clips[:3] and layer._auto_played == {}
    assert host._candidate_indices(layer, {"energy": .5}) == [1, 2]


@pytest.mark.parametrize("energy,tag", [
    (.34, DYNAMIC_LOW), (.35, DYNAMIC_MID), (.36, DYNAMIC_MID),
    (.71, DYNAMIC_MID), (.72, DYNAMIC_HIGH), (.73, DYNAMIC_HIGH), (.79, DYNAMIC_HIGH),
])
def test_expanded_pool_uses_the_matching_thresholds_at_energy_boundaries(monkeypatch, energy, tag):
    host, layer, _, _, clock = scene(monkeypatch,
        [DYNAMIC_LOW] * 8 + [DYNAMIC_MID] * 8 + [DYNAMIC_HIGH] * 8)
    host._refresh_auto_layers({"energy": energy})
    for _ in range(7):
        assert tag in layer.clips[layer.cur].all_tags()
        clock[0] += 8
        host._switch_layer_random(layer, {"energy": energy})


def test_healthy_large_pool_does_not_rescan_every_candidate_on_each_frame(monkeypatch):
    host, layer, _, _, _ = scene(monkeypatch, [DYNAMIC_MID] * 279)
    host._refresh_auto_layers({"energy": .5})
    assert len(layer.clips) == 279
    calls = []
    host._media_availability.status = lambda clip: calls.append(clip.path) or True
    for _ in range(120):
        host._refresh_auto_layers({"energy": .5})
    assert not calls


@pytest.mark.parametrize("energy,tier,tag", [
    (.67, "high", DYNAMIC_HIGH), (.38, "low", DYNAMIC_LOW), (.34, "mid", DYNAMIC_MID),
])
def test_forced_tier_selects_its_primary_group_inside_hysteresis_band(monkeypatch, energy, tier, tag):
    host, layer, _, _, _ = scene(monkeypatch,
        [DYNAMIC_LOW] * 8 + [DYNAMIC_MID] * 8 + [DYNAMIC_HIGH] * 8)
    host._refresh_auto_layers({"energy": energy}, force_tier=tier)
    assert tag in layer.clips[layer.cur].all_tags()
