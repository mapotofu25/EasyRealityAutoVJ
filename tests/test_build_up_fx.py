from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtGui import QImage

from build_up_fx import BuildUp, MODES, participates, apply_strength
from engine import AutoVJEngine, Layer
from gpu_stage_mgl import SceneStage
from cpu_build_up import filtered


def test_live_timing_and_seek(monkeypatch):
    import engine
    monkeypatch.setattr(engine.time, "perf_counter", lambda: 100.)
    driver = SimpleNamespace(
        running=True, cfg={"build_up_random": ["energy", "pulse"]},
        _build_ups_of=AutoVJEngine._build_ups_of,
        _build_up_flash_interval=AutoVJEngine._build_up_flash_interval,
        _song_grid_lookup={1: {"beat_len": .4, "build_ups": [{"start": 2}, {"start": 30}]},
                           2: {"beat_len": .4, "build_up": {"start": 2}}})
    snap = dict(recognized_song_id=1, recognized_t=100., recognized_offset=2.,
                energy=.9, bass=.8, high=.8, level=.9, onset_density=7.)
    def tick(pos, choice="random"):
        snap["recognized_offset"] = pos
        alpha = AutoVJEngine._build_up_flash_alpha(driver, snap, choice)
        return driver._bu_effect, alpha
    assert tick(1.99) == (None, 0)
    first = tick(2.)[0]
    assert first[1] == 0
    end = tick(14.79)[0]
    assert end[0] == first[0] and end[2] > .6
    assert tick(14.8) == (None, 0)
    other = tick(30.)[0]
    assert other[0] != first[0]
    assert tick(32.)[0][0] == other[0]
    assert tick(33., "off") == (None, 0)
    snap.update(recognized_song_id=2, recognized_t=99., recognized_rate=1.2)
    assert tick(2., "energy")[0][1] == pytest.approx(3.)
    assert tick(4., "flash")[1] > 0
    snap["recognized_t"] = 0.
    driver._sec_last_sec = 31.
    driver._sec_last_song_id = 1
    assert tick(4., "energy")[0][1] == pytest.approx(5.)
    snap["silent_sec"] = 2.
    assert tick(3.) == (None, 0)


def test_audio_response_at_identical_position():
    driver = BuildUp()
    soft = driver.sample(1,"pulse",26.,dict(level=.15,energy=.1))
    strong = driver.sample(2,"pulse",26.,dict(level=1.,high=1.,onset_density=8.,energy=1.))
    assert strong[2] > soft[2]*2
    assert strong[3] > soft[3]


def test_layer_policy():
    layer = Layer("overlay")
    assert not participates(layer)
    layer.auto_mode = True
    for role in ("fg", "bg"):
        layer.role = role
        assert participates(layer)
    layer.is_cuesheet = True
    assert not participates(layer)
    layer.is_cuesheet = False
    layer.lock_motion = True
    assert not participates(layer)
    layer.build_up_enabled = True
    assert not participates(layer) and layer.to_dict()["build_up_enabled"] is True
    layer.lock_motion = False
    assert participates(layer)
    layer.build_up_enabled = False
    assert not participates(layer) and layer.to_dict()["build_up_enabled"] is False
    layer.build_up_enabled = None
    layer.is_kv = True
    for layer.build_up_enabled in (None, False, True):
        assert not participates(layer)


def frame(pixels):
    h,w = pixels.shape[:2]
    return QImage(pixels.data,w,h,w*4,QImage.Format_ARGB32_Premultiplied).copy()


def pixels(image):
    assert image is not None
    return np.frombuffer(image.constBits(), np.uint8).reshape(image.height(),image.width(),4).copy()


def test_gpu_and_cpu_separate_effect_and_locked_overlay():
    stage = SceneStage()
    if not stage.ensure():
        pytest.skip("Requires OpenGL")
    try:
        assert stage._build_pass is not None
        h,w= 90,160
        raw = np.random.default_rng(3).integers(0,256,(h,w,4),dtype=np.uint8)
        raw[:,:,3] = 255
        logo = np.zeros_like(raw)
        logo[12:30,10:60] = [30,90,180,255]
        bg=frame(raw)
        top=dict(img=frame(logo),w=w,h=h,slot="logo")
        lower=dict(img=bg,w=w,h=h,slot="bg")
        scene=dict(w=w,h=h,layers=[top,lower])
        original = pixels(stage.compose(scene))
        results=set()
        for m in [*MODES.values(),11]:
            base=(m,26.,.78,.83,.74,.88,10.)
            gpu_frames, cpu_frames = set(), set()
            for strength in ("soft", "strong", "standard"):
                plan = apply_strength(base, {"build_up_strength": strength})
                lower["build_up"] = plan
                changed = pixels(stage.compose(scene))
                assert np.array_equal(changed[12:30,10:60], logo[12:30,10:60])
                assert not np.array_equal(changed, original)
                gpu_frames.add(changed.tobytes())
                cpu = pixels(filtered(bg, plan))
                assert not np.array_equal(cpu, raw)
                assert np.array_equal(pixels(bg), raw)
                assert np.all(cpu[:,:,3] == 255)
                cpu_frames.add(cpu.tobytes())
                if strength == "standard":
                    results.add(changed.tobytes())
            assert len(gpu_frames) == 3, m
            assert len(cpu_frames) == 3, m
        assert len(results)==11
        top["build_up"]=(2,18.,.8,.75,.44,.9,4.)
        assert not np.array_equal(pixels(stage.compose(scene)),changed)
        del top["build_up"],lower["build_up"]
        assert np.array_equal(pixels(stage.compose(scene)),original)
        assert stage._build_pass is not None
    finally:
        stage.close()


@pytest.mark.gui
def test_layer_menu(qtbot):
    from ui_main import MainWindow
    from PySide6.QtWidgets import QMenu
    from unittest.mock import Mock
    host=SimpleNamespace(save_layers=Mock())
    m=QMenu()
    qtbot.addWidget(m)
    layer=Layer("fg")
    MainWindow._add_build_up_action(host,m,layer)
    action=m.actions()[0]
    assert not action.isChecked()
    action.trigger()
    assert layer.build_up_enabled is True
    host.save_layers.assert_called_once()
    layer.lock_motion = True
    MainWindow._add_build_up_action(host,m,layer)
    locked = m.actions()[-1]
    assert not locked.isEnabled() and not locked.isChecked() and locked.toolTip()
    layer.is_kv = True
    layer.lock_motion = False
    m.clear()
    MainWindow._add_build_up_action(host, m, layer)
    assert not m.actions()

def test_layer_selection_in_scene():
    from gpu_compose_layers import collect
    img = QImage(64, 36, QImage.Format_RGB32)
    img.fill(0xff804020)
    layers = [SimpleNamespace(lid=str(i), player=SimpleNamespace(current=lambda: img),
                              cur=-1, clips=[]) for i in range(4)]
    layers[0].is_kv = True
    layers[0].kv_on = .9
    layers[1].lock_motion = True
    layers[3].auto_mode = True
    layers[3].role = "fg"
    layers[2].build_up_enabled = False
    fx = (1, 23., .7, .8, .9, .9, 12.)
    engine = SimpleNamespace(cfg={"auto": {}, "mode": {}}, _cp_cfg=None, _bu_effect=fx)
    def effects():
        return [d["build_up"] for d in collect(engine, layers, {}, 64, 36)]
    assert effects() == [None, None, None, fx]
    layers[0].build_up_enabled = layers[1].build_up_enabled = True
    assert effects() == [None, None, None, fx]
    layers[1].lock_motion = False
    assert effects() == [None, fx, None, fx]

@pytest.mark.gui
def test_build_up_settings_layers(qtbot):
    from ui_widgets import BuildUpLayersDialog
    from PySide6.QtWidgets import QCheckBox
    from unittest.mock import Mock
    layers = [Layer(str(i)) for i in range(6)]
    for i, role in enumerate(("fg", "bg")):
        layers[i].auto_mode = True
        layers[i].role = role
    layers[3].is_kv = layers[3].build_up_enabled = True
    layers[4].is_cuesheet = True
    layers[5].lock_motion = layers[5].build_up_enabled = True
    host = SimpleNamespace(engine=SimpleNamespace(layers=layers),save_layers=Mock())
    dialog = BuildUpLayersDialog(host)
    qtbot.addWidget(dialog)
    checks = dialog.findChildren(QCheckBox)
    assert [c.isChecked() for c in checks] == [True, True, False, False, False]
    assert not any("KV" in c.text() for c in checks)
    dialog._toggle(layers[3], False)
    host.save_layers.assert_not_called()
    locked = checks[-1]
    assert not locked.isEnabled() and locked.parentWidget().toolTip() == locked.toolTip()
    assert "Build Up" in locked.toolTip()
    locked.click()
    host.save_layers.assert_not_called()
    for c in checks[:-1]:
        c.click()
    assert [participates(l) for l in layers] == [False, False, True, False, True, False]
    layers[5].lock_motion = False
    assert participates(layers[5])


def test_random_subset_changes_only_at_next_marker():
    from build_up_fx import random_pool
    defaults = ("energy", "pulse", "shake", "prism", "tear", "flash")
    assert random_pool(None) == random_pool([]) == random_pool(["bad"]) == defaults
    assert random_pool(list(MODES)) == tuple(MODES)
    assert random_pool([*MODES, "flash"]) == (*MODES, "flash")
    assert random_pool(["pulse", "pulse", None, "unknown"]) == ("pulse",)
    driver = BuildUp()
    assert driver.sample(1, "random", 1, {}, ["pulse"])[0] == MODES["pulse"]
    assert driver.sample(1, "random", 2, {}, ["tile"])[0] == MODES["pulse"]
    assert driver.sample(2, "random", 1, {}, ["tile"])[0] == MODES["tile"]
    assert driver.sample(3, "random", 1, {}, ["tile"])[0] == MODES["tile"]
    for key in range(4, 50):
        last = driver.last
        driver.sample(key, "random", 0, {}, ["pulse", "tile"])
        assert driver.last in ("pulse", "tile") and driver.last != last


def test_random_flash_respects_selected_pool(monkeypatch):
    import engine
    monkeypatch.setattr(engine.time, "perf_counter", lambda: 100.)
    driver = SimpleNamespace(
        running=True, cfg={"build_up_random": ["flash"]},
        _build_ups_of=AutoVJEngine._build_ups_of,
        _build_up_flash_interval=AutoVJEngine._build_up_flash_interval,
        _song_grid_lookup={1: {"beat_len": .4, "build_ups": [{"start": 2}, {"start": 30}]}})
    snap = dict(recognized_song_id=1, recognized_t=100., recognized_offset=5.2, level=.9)
    tick = AutoVJEngine._build_up_flash_alpha
    assert tick(driver, snap, "random") > 0 and driver._bu_effect is None
    driver.cfg["build_up_random"] = ["rgb"]
    snap["recognized_offset"] = 30.
    assert tick(driver, snap, "random") == 0
    assert driver._bu_effect[0] == MODES["rgb"]
    assert tick(driver, snap, "off") == 0 and driver._bu_effect is None
