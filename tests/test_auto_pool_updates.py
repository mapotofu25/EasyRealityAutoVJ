"""Live library changes must reach existing automatic layers without a cut."""
import threading
from types import MethodType

import pytest

import engine
from engine import AutoVJEngine, Layer
from media_availability import MediaAvailability
from test_missing_media import Player, make_host, media, wait_for


@pytest.fixture
def pool(tmp_path, monkeypatch):
    paths = [tmp_path / f"old-{i}.mov" for i in range(4)]
    for path in paths:
        path.write_bytes(b"presence only, not encoded video")
    clips = [media(path) for path in paths]
    availability = MediaAvailability(clips, interval=.02)
    wait_for(lambda: all(availability.is_available(c) for c in clips))
    host = make_host(clips, availability)
    host._auto_pool_refresh = threading.Event()
    host._auto_pool_revision = 0
    host.request_auto_pool_refresh = MethodType(AutoVJEngine.request_auto_pool_refresh, host)
    layer = Layer("existing automatic layer")
    layer.auto_mode = True
    layer.clips = clips.copy()
    layer.auto_clips = clips.copy()
    layer.ensure_clip_xforms()
    host.layers = [layer]
    opened = []
    monkeypatch.setattr(engine, "make_player", lambda clip: opened.append(clip.path) or Player())
    host._switch_layer_to(layer, 2, instant=True)
    host._refresh_auto_layers({"energy": .5})
    try:
        yield host, layer, clips, opened
    finally:
        availability.close()
        layer.close_all()


def add_clip(host, tmp_path, *, notify=True, role="bg"):
    path = tmp_path / "new.mov"
    path.write_bytes(b"newly imported presence fixture")
    clip = media(path)
    clip.roles = {"fg": role == "fg", "bg": role == "bg"}
    host.library[clip.path] = clip
    if notify:
        host.request_auto_pool_refresh()
    host._media_watch_at = 0
    host._refresh_auto_layers({"energy": .5})
    wait_for(lambda: host._media_availability.is_available(clip))
    host._refresh_auto_layers({"energy": .5})
    return clip


@pytest.mark.parametrize("fixed", [False, True])
def test_new_media_enters_live_pool_and_preserves_playback_and_fixed(pool, tmp_path, fixed):
    host, layer, clips, opened = pool
    layer.fixed = layer.cur if fixed else -1
    player = layer.player
    layer.clip_xforms[layer.cur]["x"] = .31
    layer.last_switch_t = 123.0
    new = add_clip(host, tmp_path)
    assert new in layer.clips and new in layer.auto_clips
    assert len(layer.clips) == 4
    assert layer.clips[layer.cur] is clips[2]
    assert layer.player is player and not player.closed
    assert layer.clip_xforms[layer.cur]["x"] == .31
    assert (layer.fixed == layer.cur) if fixed else layer.fixed == -1
    assert layer.last_switch_t == 123.0 and opened == [clips[2].path]
    paths = [c.path for c in layer.clips]
    for _ in range(40):
        host._refresh_auto_layers({"energy": .5})
    assert [c.path for c in layer.clips] == paths


def test_availability_revision_catches_import_before_check_is_ready(pool, tmp_path):
    host, layer, _, _ = pool
    # No notification: the watched library changes first, then presence publishes.
    new = add_clip(host, tmp_path, notify=False)
    assert new in layer.clips


def test_import_before_first_pool_tick_still_refreshes_existing_pool(pool, tmp_path):
    host, layer, _, _ = pool
    del layer._auto_pool_revision
    new = add_clip(host, tmp_path)
    assert new in layer.clips


def test_pool_index_controls_survive_active_transition_and_beat_pair(pool, tmp_path):
    host, layer, clips, _ = pool
    layer.prev_idx, layer.pre_idx = 1, 0
    layer.prev_player = Player()
    layer.trans_active = True
    layer.trans_start = 91.0
    layer.pair = (2, 3)
    layer.beat_sec = "drop"
    new = add_clip(host, tmp_path)
    assert layer.clips[layer.cur] is clips[2]
    assert layer.clips[layer.prev_idx] is clips[1]
    assert [layer.clips[i] for i in layer.pair] == [clips[2], clips[3]]
    assert new in layer.clips
    assert len(layer.clips) == 4
    assert layer.pre_idx == -1 and not layer.warm_pend
    assert layer.trans_active and layer.trans_start == 91.0 and layer.beat_sec == "drop"


def test_import_waits_for_space_when_all_four_slots_have_playback_controls(pool, tmp_path):
    host, layer, clips, _ = pool
    layer.fixed, layer.prev_idx = 0, 1
    layer.trans_active = True
    layer.pair = (2, 3)
    new = add_clip(host, tmp_path)
    assert len(layer.clips) == 4 and new not in layer.clips
    assert layer.clips[layer.fixed] is clips[0]
    assert layer.clips[layer.prev_idx] is clips[1]
    assert [layer.clips[i] for i in layer.pair] == [clips[2], clips[3]]
    layer.trans_active, layer.pair = False, None
    host.request_auto_pool_refresh()
    host._media_watch_at = 0
    host._refresh_auto_layers({"energy": .5})
    assert new in layer.clips and len(layer.clips) == 4


def test_later_role_analysis_and_exclusion_refresh_without_path_change(pool, tmp_path):
    host, layer, _, _ = pool
    new = add_clip(host, tmp_path, role="fg")
    assert new not in layer.clips
    revision = host._media_availability.revision
    new.roles = {"fg": False, "bg": True}
    host.request_auto_pool_refresh()
    host._media_watch_at = 0
    host._refresh_auto_layers({"energy": .5})
    assert new in layer.clips and host._media_availability.revision == revision
    new.excluded = True
    host.request_auto_pool_refresh()
    host._media_watch_at = 0
    host._refresh_auto_layers({"energy": .5})
    assert new not in layer.clips


def test_many_notifications_coalesce_and_manual_layer_is_unchanged(pool, tmp_path):
    host, layer, clips, _ = pool
    manual = Layer("manual")
    manual.clips = [clips[0]]
    manual.cur = 0
    host.layers.append(manual)
    for _ in range(200):
        host.request_auto_pool_refresh()
    host._media_watch_at = 0
    host._refresh_auto_layers({"energy": .5})
    assert host._auto_pool_revision == 1
    assert manual.clips == [clips[0]] and manual.cur == 0


def test_new_media_fills_layer_created_before_library_import(pool, tmp_path):
    host, layer, _, _ = pool
    layer.close_all()
    layer.clips, layer.auto_clips, layer.clip_xforms = [], [], []
    layer.cur, layer.fixed = -1, -1
    host.library.clear()
    host._refresh_auto_layers({"energy": .5}, force=True)
    assert not layer.clips
    new = add_clip(host, tmp_path)
    assert layer.clips == [new] and layer.player is not None
