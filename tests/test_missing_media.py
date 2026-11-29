import random
import threading
import time
from types import MethodType, SimpleNamespace

import pytest

import engine
from engine import AutoVJEngine, Layer
from match_engine import match_clips
from media_availability import MediaAvailability
from tags_def import DYNAMIC_HIGH, DYNAMIC_LOW


def wait_for(condition, timeout=3):
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() >= deadline:
            pytest.fail("background presence check did not finish")
        threading.Event().wait(.005)


def media(path, tags=(), proxy=None):
    return SimpleNamespace(path=str(path), proxy_path=str(proxy) if proxy else None,
        kind="video", roles={"bg": True, "fg": True}, excluded=False,
        score=None, all_tags=lambda: list(tags), _has_alpha=False, _is_dxv=False)


def make_host(items, availability):
    changes = []
    host = SimpleNamespace(library={c.path: c for c in items}, layers=[],
        _media_availability=availability, _media_watch_at=0.,
        _tick_lock=threading.RLock(), cfg={"auto": {"energy_map": True}},
        audio=SimpleNamespace(snapshot=lambda: {"energy": .5}), running=True,
        locked=False, rng=random.Random(4), _silent_log_t={},
        _auto_for=lambda lay: {"energy_map": True}, _energy_for_switch=lambda snap: snap["energy"],
        _layer_screen=lambda lay: None, beat_owns=lambda lay: False,
        _decode_limit=lambda lay: (160, 90),
        auto_layers_changed=SimpleNamespace(emit=changes.append))
    for name in ("_media_available", "_sync_media_availability", "_refresh_auto_layers",
                 "_candidate_indices", "_switch_layer_random", "_switch_layer_to",
                 "_get_player", "_do_warm", "_schedule_warm", "next_clip_for",
                 "_new_pair", "_beat_show", "_beat_tick", "_heal_silent",
                 "_heal_stalled", "_skip_no_frame_material"):
        setattr(host, name, MethodType(getattr(AutoVJEngine, name), host))
    return host


class Player:
    def __init__(self):
        self.closed = False

    def set_max_size(self, *args):
        pass

    def close(self):
        self.closed = True


@pytest.fixture
def scene(tmp_path, monkeypatch):
    first = tmp_path / "first.mov"
    second = tmp_path / "second.mov"
    first.write_bytes(b"presence fixture, not encoded video")
    second.write_bytes(b"presence fixture, not encoded video")
    items = [media(first, [DYNAMIC_LOW]), media(tmp_path / "lost.mov", [DYNAMIC_HIGH]),
             media(second, [DYNAMIC_LOW])]
    availability = MediaAvailability(items, interval=.02)
    wait_for(lambda: all(availability.status(c) is not None for c in items))
    host = make_host(items, availability)
    lay = Layer("automatic")
    lay.auto_mode = True
    lay.clips = list(items)
    lay.auto_clips = list(items)
    host.layers = [lay]
    opened = []
    def make_player(clip):
        assert clip is not items[1], "missing media reached the decoder"
        opened.append(clip.path)
        return Player()
    monkeypatch.setattr(engine, "make_player", make_player)
    try:
        yield host, lay, items, opened
    finally:
        availability.close()


@pytest.mark.parametrize("energy,tier", [(0.1, "low"), (.5, "mid"), (.9, "high")])
def test_missing_media_never_returns_through_history_or_energy_fallback(scene, energy, tier):
    host, lay, items, _ = scene
    assert set(c.path for c in match_clips(energy, host.library, n=8, tier=tier,
        exclude_paths=[c.path for c in items], is_available=host._media_available)) == {
            items[0].path, items[2].path}
    lay.cur = 0
    lay.recent = [c.path for c in items]
    assert host._candidate_indices(lay, {"energy": energy}) == [2]


def test_missing_target_keeps_current_player_index_and_transition(scene):
    host, lay, items, opened = scene
    assert host._switch_layer_to(lay, 0, instant=True)
    player, recent = lay.player, list(lay.recent)
    for _ in range(20):
        assert host._switch_layer_to(lay, 1) is False
        host._do_warm(lay, 1)
        lay.pair = (0, 1)
        host._beat_show(lay, 1, {})
    assert lay.player is player and lay.cur == 0
    assert lay.prev_player is None and not lay.trans_active
    assert lay.recent == recent and not player.closed
    assert opened == [items[0].path]


@pytest.mark.parametrize("pick_mode", ["seq", "random"])
def test_beat_pairs_and_random_pool_exclude_missing(scene, pick_mode):
    host, lay, _, _ = scene
    previous = None
    lay.rand_pool = [1]
    for _ in range(30):
        pair = host._new_pair(lay, {"pick_mode": pick_mode}, previous)
        assert set(pair) == {0, 2}
        previous = pair[1]
    # Rebuild a previously valid A/B pair after one member disappears.
    lay.pair, lay.beat_sec, lay.role = (0, 1), "drop", "fg"
    host.beat_owns = lambda lay, epoch=None: True
    host.beat_drop_epoch = lambda: "drop"
    host._beat_pos = lambda snap: 12
    host._beat_cfg_for = lambda lay: {"pick_mode": pick_mode}
    host._beat_tick({"energy": .9})
    assert set(lay.pair) == {0, 2}


def test_live_loss_all_missing_and_return_rebuild_without_reimport(scene):
    host, lay, items, opened = scene
    host._switch_layer_to(lay, 0, instant=True)
    old = lay.player
    from pathlib import Path
    Path(items[0].path).unlink()
    wait_for(lambda: host._media_availability.status(items[0]) is False)
    host._media_watch_at = 0
    host._refresh_auto_layers({"energy": .5})
    assert [c.path for c in lay.clips] == [items[2].path]
    assert lay.player is not old and old.closed
    assert lay.cur == 0 and not lay.trans_active
    Path(items[2].path).unlink()
    wait_for(lambda: host._media_availability.status(items[2]) is False)
    host._media_watch_at = 0
    host._refresh_auto_layers({"energy": .5})
    assert lay.clips == [] and lay.player is None and not lay.cache
    before = len(opened)
    for _ in range(30):
        host._refresh_auto_layers({"energy": .5})
        host._switch_layer_random(lay, {"energy": .5})
    assert len(opened) == before
    assert set(host.library) == {c.path for c in items}
    Path(items[0].path).write_bytes(b"returned fixture")
    wait_for(lambda: host._media_availability.is_available(items[0]))
    host._refresh_auto_layers({"energy": .5})
    assert [c.path for c in lay.clips] == [items[0].path]
    assert lay.player is not None and lay.cur == 0


def test_valid_fixed_clip_and_manual_layers_keep_their_control(scene):
    host, lay, items, _ = scene
    host._switch_layer_to(lay, 0, instant=True)
    lay.fixed = 0
    player = lay.player
    host._refresh_auto_layers({"energy": .5})
    assert lay.fixed == 0 and lay.player is player
    assert lay.clips[lay.fixed] is items[0] and items[1] not in lay.clips
    lay.auto_mode = False
    cached = Player()
    lay.cache[items[1].path] = cached
    host._media_watch_at = 0
    host._refresh_auto_layers({"energy": .5}, force=True)
    assert lay.cache[items[1].path] is cached and not cached.closed


def test_unknown_initial_pool_waits_then_starts(scene):
    host, lay, items, opened = scene
    host._media_availability.close()
    status = {"ready": False}
    host._media_availability = SimpleNamespace(revision=0, close=lambda: None,
        set_items=lambda items: None,
        status=lambda item: (item is not items[1]) if status["ready"] else None,
        is_available=lambda item: status["ready"] and item is not items[1])
    host._refresh_auto_layers({"energy": .5})
    assert not opened and lay.clips == items
    status["ready"] = True
    host._refresh_auto_layers({"energy": .5})
    assert lay.player is not None


def test_missing_does_not_trigger_decoder_healing_or_no_frame_fallback(scene):
    host, lay, _, opened = scene
    lay.cur = 1
    lay.player = SimpleNamespace(_frames=3, _last_t=0, _active=True,
        stalled=lambda *a: pytest.fail("missing clip reached stalled watchdog"))
    host._heal_stalled(lay)
    host._heal_silent(lay, {"energy": .5})
    # Once every candidate is missing, the final fallback also must stay empty.
    host._media_available = lambda clip: False
    lay.trans_active = False
    assert host._skip_no_frame_material(lay, time.perf_counter(), 0, {"energy": .5}) is False
    assert not opened


def test_candidates_use_memory_snapshot_and_failed_switch_is_not_reported_success(scene, monkeypatch):
    import os
    host, lay, items, _ = scene
    original_stat = os.stat
    caller = threading.get_ident()
    def stat_only_in_worker(*args, **kwargs):
        assert threading.get_ident() != caller, "selection performed filesystem I/O"
        return original_stat(*args, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(os, "stat", stat_only_in_worker)
        for _ in range(20):
            assert 1 not in host._candidate_indices(lay, {"energy": .9})
            assert items[1] not in match_clips(.9, host.library,
                is_available=host._media_available)
    lay.cur = 0
    host._switch_layer_to = lambda *args: False  # State changed after choosing a candidate.
    assert not host._skip_no_frame_material(lay, time.perf_counter(), 0, {"energy": .5})


def test_proxy_presence_and_source_fallback(tmp_path):
    source, proxy = tmp_path / "original.mov", tmp_path / "proxy.mov"
    proxy.write_bytes(b"proxy")
    clip = media(source, proxy=proxy)
    availability = MediaAvailability([clip], interval=.02)
    try:
        wait_for(lambda: availability.is_available(clip))
        source.write_bytes(b"source")
        proxy.unlink()
        assert availability.is_available(clip)
        source.unlink()
        wait_for(lambda: availability.status(clip) is False)
        source.write_bytes(b"returned")
        wait_for(lambda: availability.is_available(clip))
        # The same proxy field on an image is not used by make_player.
        clip.kind = "image"
        source.unlink()
        proxy.write_bytes(b"unused")
        availability.set_items([clip])
        wait_for(lambda: availability.status(clip) is False)
    finally:
        availability.close()


def test_blocked_filesystem_keeps_selection_and_shutdown_bounded(tmp_path, monkeypatch):
    import media_availability
    entered, release = threading.Event(), threading.Event()
    clip = media(tmp_path / "disconnected.mov")
    original = media_availability.os.stat
    def blocked(path, *args, **kwargs):
        if str(path) == clip.path:
            entered.set()
            release.wait(3)
            raise OSError("disconnected filesystem")
        return original(path, *args, **kwargs)
    monkeypatch.setattr(media_availability.os, "stat", blocked)
    availability = MediaAvailability([clip], interval=.02)
    try:
        assert entered.wait(1)
        started = time.perf_counter()
        for _ in range(1000):
            assert not availability.is_available(clip)
        availability.close()
        assert time.perf_counter() - started < .7
    finally:
        release.set()
        availability._thread.join(2)
    assert not availability._thread.is_alive()
