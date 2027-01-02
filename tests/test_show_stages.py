"""Deterministic frame-input, effect and single-publisher contracts."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import build_up_fx
import build_up_timing
from engine import AutoVJEngine


def make_show(mode, renderer):
    snap = dict(beat_count=1, bar_count=0, bpm=150., level=.8, bass=.6, high=.2,
                energy=.9, recognized_song_id=4, recognized_offset=2., recognized_t=100.)
    show = Mock(spec=AutoVJEngine)
    show.running = True
    show.freeze = show.blackout = show.locked = show.pause_auto = False
    show._thread_prio = 2
    show.layers = []
    show.mode = "normal"
    show.cfg = {"auto": {}, "build_up_effect": "random", "build_up_random": ["pulse", "tile"]}
    show.audio = SimpleNamespace(snapshot_try=lambda: snap)
    show._octave_snapshot.side_effect = lambda audio: audio
    show._bar_off_user = None
    show._last_beat_count = 0
    show._silent_now_debounced = False
    show._silent_low_since = 0.
    show._plan_rev = show._plan_rev_ready = 1
    show._gpu_frame_consumers = False
    show._out_cfg = {"mode": mode} if mode else None
    show._frame_fx_active.return_value = False
    show.manual_switch_mode.return_value = False
    show._song_guard_tick.return_value = False
    show._kv_transition_pending.return_value = False
    show._legacy_gpu_enabled.return_value = renderer == "process"
    show._render_active = renderer in ("process", "fail")
    show._render_proc_tick.return_value = True
    if renderer == "fail":
        show._render_proc_tick.side_effect = RuntimeError("lost context")
    show._gpu_compose_now.return_value = renderer == "scene"
    show._gpu_compose_tick.return_value = True
    show._song_grid_lookup = {4: {"beat_len": .4, "build_up": {"start": 2}}}
    show._build_driver = build_up_fx.BuildUp()
    show._build_driver.rng.seed(416)
    show._build_up_flash_alpha.side_effect = lambda *a: AutoVJEngine._build_up_flash_alpha(show, *a)
    return show, snap


@pytest.mark.parametrize("mode", [None, "multi", "single"])
@pytest.mark.parametrize("renderer", ["cpu", "process", "scene", "fail"])
def test_publish_once_after_selection(monkeypatch, mode, renderer):
    monkeypatch.setattr("time.perf_counter", lambda: 100.)
    show, snap = make_show(mode, renderer)
    AutoVJEngine._tick_locked(show)
    names = [call[0] for call in show.method_calls]
    sequence = ["_auto_switch_tick", "_kv_tick", "_section_tick", "_cuesheet_tick",
                "_build_up_flash_alpha", "_send_multi_routes" if mode else "_spout_send"]
    assert [name for name in names if name in sequence] == sequence
    assert names.count("_ndi_send") == int(not mode)
    assert names.count("_send_multi_routes") == int(bool(mode))
    assert names.count("_spout_send") == int(not mode)
    assert names.count("_compose") == int(renderer in ("cpu", "fail"))
    assert names.count("_build_combined") == int(mode == "single" and renderer != "process")
    assert names.count("_gpu_single_publish") == int(mode == "single" and renderer == "process")
    assert show._bu_effect[0] in (2, 10)
    assert show._bu_effect[1] == 0
    assert show._phase_set.call_args.args == ("ui_snap",)


def test_freeze_standby_and_dj_hold(monkeypatch):
    monkeypatch.setattr("time.perf_counter", lambda: 100.)
    show, snap = make_show("multi", "cpu")
    show.freeze = True
    AutoVJEngine._tick_locked(show)
    show._auto_fps_tick.assert_called_once()
    show._send_multi_routes.assert_not_called()
    show.freeze = False
    snap.update(silent_sec=12., dj_action="hold")
    AutoVJEngine._tick_locked(show)
    assert show._silent_standby
    show._kv_tick.assert_called_once()
    show._auto_switch_tick.assert_not_called()
    show._section_tick.assert_not_called()
    show._send_multi_routes.assert_called_once()
    assert show._bu_effect is None


def test_marker_boundaries_and_stable_modes():
    grid = {"beat_len": .5, "build_ups": [None, {"start": 2}, {"start": 18, "beats": 8}]}
    assert build_up_timing.active_marker(grid, 1.99) is None
    assert build_up_timing.active_marker(grid, 2) == {"start": 2, "end": 18, "beats": 32}
    assert build_up_timing.active_marker(grid, 18) == {"start": 18, "end": 22, "beats": 8}
    assert build_up_timing.active_marker(grid, 22) is None
    keys = "energy pulse shake focus rgb prism vortex pixel tear tile".split()
    assert build_up_fx.MODES == dict(zip(keys, range(1, 11)))
    assert build_up_fx.FLASH_MODE == 11


@pytest.mark.parametrize("running,visible,expected", [
    (True, True, False), (False, True, True), (False, False, False),
])
def test_pause_silent_and_retired_player(running, visible, expected):
    import show_tick
    show, snap = make_show(None, "cpu")
    show.running = running
    current, old = Mock(), Mock()
    layer = SimpleNamespace(lid="L", visible=visible, cache={"a": current, "b": old},
                            player=current, prev_player=old, pause_silent=True)
    show.layers = [layer]
    show._output_layer_ids.return_value = {"L"}
    show._silent_now_debounced = True
    show_tick.update_players(show, snap, 1., False)
    current.set_active.assert_called_once_with(expected)
    old.set_active.assert_called_once_with(False)


def test_bpm_speed_sync_follows_only_output_visible_screens(monkeypatch):
    import show_tick
    show, snap = make_show("multi", "cpu")
    plan = {"mode": "multi", "screens": [
        {"id": "a", "type": "main", "layers": ["L"], "include": True},
        {"id": "b", "type": "independent", "layers": ["L"], "include": True},
    ]}
    show._out_cfg = plan
    show._hidden_sids = set()
    show.cfg = {"auto": {"bpm_speed_sync": True}}
    show._silent_standby = False
    show._sync_shared_player_key = None
    show._tick_speed_bpmsync = {False: 1.0, True: 2.0}
    show._output_layer_ids.return_value = {"L"}
    show._health_tick.return_value = None
    player = Mock()
    layer = SimpleNamespace(lid="L", visible=True, cache={"p": player},
                            player=player, prev_player=None, speed=1.0,
                            pause_silent=False, is_kv=False, opacity=1.0,
                            hide_silent=False, trans_active=False, solo=False)
    show.layers = [layer]
    monkeypatch.setattr(
        show_tick.output_model, "effective_params",
        lambda data, scr: {"auto": {"bpm_speed_sync": scr["id"] == "a"}})

    # Side B has sync=False but its layer hidden on B: only main A counts (True).
    plan["screens"][1]["layer_vis"] = {"L": False}
    show_tick.update_players(show, snap, 1.0, False)
    assert player.set_speed.call_args.args[0] == 2.0
    # Side B include=False should also be ignored.
    plan["screens"][1].pop("layer_vis")
    plan["screens"][1]["include"] = False
    player.reset_mock()
    show_tick.update_players(show, snap, 1.0, False)
    assert player.set_speed.call_args.args[0] == 2.0
    # Legacy single/stage mode (no output plan) uses global, matching the UI.
    show._out_cfg = None
    show.cfg = {"auto": {"bpm_speed_sync": False}}
    player.reset_mock()
    show_tick.update_players(show, snap, 1.0, False)
    assert player.set_speed.call_args.args[0] == 1.0


def test_preview_copy_remains_independent():
    from PySide6.QtGui import QImage
    show, snap = make_show(None, "cpu")
    show.canvas = QImage(23, 16, QImage.Format_RGB32)
    show.canvas.fill(0xffabcdef)
    show._frame_seq = 7
    show._gpu_frame_consumers = show._single_out_full = True
    show.frame_ready = Mock()
    AutoVJEngine._tick_locked(show)
    show.canvas.fill(0)
    assert show._latest_output_frame.pixel(1, 1) == 0xffabcdef
    assert show._latest_output_frame is show._latest_frame
    show.frame_ready.emit.assert_called_once_with(8)
