"""Independent Break between Build Up and Drop, in original-song beats."""
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

import sections
from show_tick import jump_break_gain
from test_dip_render import Engine, collect, cpu, dip_opacity, host, make


def sequence(n):
    end = 16 + n * .5
    return sections.normalize([
        dict(t0=0, t1=16, type="build", energy=.64),
        dict(t0=16, t1=end, type="break", energy=.2),
        dict(t0=end, t1=end+16, type="drop", energy=.94)])


@pytest.mark.parametrize("n", [8, 16])
def test_break_section_switch_and_seek(n):
    h = Engine.__new__(Engine)
    h.running = True
    h._song_grid_lookup = {1: dict(beat_len=.5)}
    rows = sequence(n)
    h._sections_for_sid = lambda sid: rows
    h._sec_seen_path = h._sec_path = "song"
    h._sec_applied_idx = -1
    h._sec_reset_n = 0
    h._sec_why = ""
    h.layers = []
    h._refresh_auto_layers = Mock()
    h._section_log = Mock()
    h._cue_pos_tracker = NS(beat_len=.5)

    def tick(beat):
        h._section_tick(dict(dj_active=True, dj_cue=(1, 16 + beat / 2)))

    tick(-1)
    assert h._dip_gain is None
    for beat in range(n):
        for phase, gain in [(0, 1.), (.25, .65), (.5, .3), (.75, .65)]:
            tick(beat + phase)
            assert h._dip_gain == pytest.approx(gain)
            assert h._sec_info["type"] == "break" and not h._sec_info["allow_flash"]
            assert h._sec_info["material_tier"] == "mid"
            assert h.beat_drop_epoch() is None
    assert h._refresh_auto_layers.call_count == 2
    assert h._refresh_auto_layers.call_args.kwargs["force_tier"] == "mid"
    assert rows[1]["tier"] == "low" and rows[1]["energy"] == .2
    tick(n)
    assert h._dip_gain is None and h._sec_info["prefer_flash"]
    assert h.beat_drop_epoch() is not None and h._refresh_auto_layers.call_count == 3
    assert h._refresh_auto_layers.call_args.kwargs["force_tier"] == "high"
    tick(1)
    assert h._dip_gain is not None
    h._section_tick(dict(dj_active=True, dj_cue=(-1, None)))
    assert h._dip_gain is None
    h._song_grid_lookup[1]["build_ups"] = [dict(start=16, beats=32)]
    tick(1)
    assert h._bu_active and h._dip_gain is None


def test_break_requires_full_sequence_and_original_grid():
    h = NS(running=True, _song_grid_lookup={1: dict(beat_len=.5)})
    for n in [2, 4, 7, 9, 12, 15, 17, 32]:
        assert jump_break_gain(h, 1, sequence(n), 1, 16.) is None
    for i, change in [(0, dict(type="verse")), (1, dict(type="build")),
                      (1, dict(tier="high")), (2, dict(tier="mid")),
                      (2, dict(type="chorus")), (2, dict(dip_beats=8))]:
        rows = sequence(8)
        rows[i].update(change)
        assert jump_break_gain(h, 1, rows, 1, 16.) is None
    rows = sequence(6)
    h._song_grid_lookup[1]["segments"] = [dict(t0=18, beat_len=.25)]
    assert jump_break_gain(h, 1, rows, 1, 18.5) == pytest.approx(1.)
    h.blackout = True
    assert jump_break_gain(h, 1, rows, 1, 18.5) is None
    h.blackout = False
    h._song_grid_lookup.clear()
    assert jump_break_gain(h, 1, rows, 1, 18.5) is None


@pytest.mark.parametrize("role,locked", [("manual", False), ("bg", False), ("fg", False),
                                          ("kv", False), ("fg", True), ("bg", True)])
def test_break_cpu_gpu_gain_and_restore(role, locked):
    h = host()
    lay, img = make(role, locked)
    h.running = True
    h._song_grid_lookup = {1: dict(beat_len=.5)}
    for pos in (16., 16.25, 20.):
        gain = h._dip_gain = jump_break_gain(h, 1, sequence(8), 1, pos)
        expected = .8 if role == "kv" else .4 * (1 if locked or gain is None else gain)
        if role == "bg" and gain is not None:
            expected = 0.
        assert cpu(h, lay, img) == pytest.approx(expected, abs=.01)
        for fn in (collect, Engine._gpu_simple_layers):
            assert fn(h, [lay], {}, 64, 36)[0]["opacity"] == pytest.approx(expected)
        assert lay.opacity == .8 and dip_opacity(h, make("cue")[0]) == 1.


def test_jump_break_pixels_on_both_canvases():
    from gpu_stage_mgl import SceneStage

    h = host()
    h.running = True
    h._dj_gain = 1.
    h._song_grid_lookup = {1: dict(beat_len=.5)}
    bg, _ = make("bg")
    fg, _ = make("fg")
    stage = SceneStage()
    try:
        if not stage.ensure():
            pytest.skip("GL unavailable")
        for n in (8, 16):
            rows = sequence(n)
            for beat, expected in [(0, 1.), (n-1.5, .3), (n-.25, .65), (n, 1.)]:
                h._dip_gain = jump_break_gain(h, 1, rows, 1, 16 + beat/2)
                for w, lay in ((64, bg), (96, fg)):
                    desc = collect(h, [lay], {}, w, 36)
                    frame = stage.compose(dict(w=w, h=36, alpha=True, layers=desc))
                    alpha = frame.pixelColor(w//2, 18).alpha() / 255.
                    target = 0. if lay is bg and beat < n else .8 * expected
                    assert alpha == pytest.approx(target, abs=.01)
    finally:
        stage.close()


@pytest.mark.parametrize("n", [8, 16, "dip"])
@pytest.mark.parametrize("count", [1, 6])
def test_low_foreground_until_jump_or_ninth_beat(monkeypatch, n, count):
    from tags_def import DYNAMIC_LOW, DYNAMIC_MID, DYNAMIC_HIGH
    from test_auto_pool_variety import scene

    pool, layer, _, _, _ = scene(
        monkeypatch, [DYNAMIC_LOW] * count + [DYNAMIC_MID] * 12 + [DYNAMIC_HIGH] * 4,
        role="fg")
    h = Engine.__new__(Engine)
    h.running = True
    h._song_grid_lookup = {1: dict(beat_len=.5)}
    rows = sequence(8 if n == "dip" else n)
    if n == "dip":
        rows = sections.normalize([rows[0], dict(t0=16., t1=32., type="drop",
                                                energy=.94, dip_beats=8)])
    boundary = 20. if n == "dip" else rows[1]["t1"]
    h._sections_for_sid = lambda sid: rows
    h._sec_seen_path = h._sec_path = "song"
    h._sec_applied_idx = -1
    h._sec_reset_n = 0
    h._sec_why = ""
    h._section_log = Mock()
    h._cue_pos_tracker = NS(beat_len=.5)
    h.layers = pool.layers
    pool._song_grid_lookup = h._song_grid_lookup
    pool._energy_for_switch = lambda snap: h._sec_energy

    def refresh(*args, **kwargs):
        pool._dip_gain = h._dip_gain
        pool._sec_info = h._sec_info
        pool._refresh_auto_layers(*args, **kwargs)

    h._refresh_auto_layers = refresh

    def tick(pos):
        h._section_tick(dict(dj_active=True, dj_cue=(1, pos)))
        return layer.clips[layer.cur]

    build = tick(15.)
    Engine._presec_tick(pool, 1, rows, 0, 15.)
    assert DYNAMIC_LOW in pool.library[layer._presec_path].all_tags()
    transition = tick(16.)
    assert transition is not build and DYNAMIC_LOW in transition.all_tags()
    assert len(layer.clips) == min(count, 4)
    assert all(DYNAMIC_LOW in clip.all_tags() for clip in layer.clips)
    assert tick(boundary - .25) is transition
    jump = tick(boundary)
    assert jump is not transition and DYNAMIC_HIGH in jump.all_tags()
    layer.close_all()


def test_dip_limits_only_foreground_without_polluting_cached_roles():
    from match_engine import match_clips
    from tags_def import DYNAMIC_LOW, DYNAMIC_MID, DYNAMIC_FLICKER
    from test_missing_media import media

    low = media("slow.mov", [DYNAMIC_LOW])
    mid = media("normal.mov", [DYNAMIC_MID])
    flash = media("flash.mov", [DYNAMIC_LOW, DYNAMIC_FLICKER])
    clips = {m.path: m for m in (low, mid, flash)}
    cache = {}
    opts = dict(energy=.5, library=clips, tier="mid", played={low.path: 1},
                candidate_cache=cache, allow_flash=False)
    assert match_clips(role="fg", dip=True, **opts) == [low]
    assert mid in match_clips(role="fg", **opts)
    assert mid in match_clips(role="bg", dip=True, **opts)
    cache.clear()
    low.excluded = True
    assert match_clips(role="fg", dip=True, **opts) == [mid]
