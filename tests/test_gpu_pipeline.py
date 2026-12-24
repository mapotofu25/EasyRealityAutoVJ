"""Real GL pixel comparisons; no production config, audio or media is opened."""
import time
from types import MethodType, SimpleNamespace

import numpy as np
import pytest
from PySide6.QtGui import QImage, QPainter

from gpu_stage_mgl import SceneStage
import postprocess


@pytest.fixture
def stage():
    messages = []
    instance = SceneStage(log=messages.append)
    if not instance.ensure():
        instance.close()
        pytest.skip("GL context unavailable: " + " ".join(messages))
    yield instance
    instance.close()


def image(pixels):
    h, w = pixels.shape[:2]
    return QImage(pixels.data, w, h, w*4, QImage.Format_ARGB32_Premultiplied).copy()


def pixels(img):
    assert img is not None
    return np.frombuffer(img.constBits(), np.uint8).reshape(img.height(), img.width(), 4).copy()


def scene(img, **kwargs):
    w, h = img.width(), img.height()
    return dict(w=w, h=h, alpha=True, layers=[dict(img=img, w=w, h=h,
                opacity=1.0, blend='normal', slot='input')], **kwargs)


def sample(w=103, h=67, alpha=False):
    arr = np.random.default_rng(125).integers(0, 256, (h, w, 4), dtype=np.uint8)
    if alpha:
        arr[:, :, :3] = np.minimum(arr[:, :, :3], arr[:, :, 3:])
    else:
        arr[:, :, 3] = 255
    return arr


@pytest.mark.parametrize('flash', [128, 225])
@pytest.mark.parametrize('scale', [1, 2])
def test_flash_draws_only_its_quad_and_does_not_replay_stale_geometry(stage, tmp_path, flash, scale):
    base = np.full((48, 64, 4), (20, 40, 60, 255), np.uint8)
    img = image(base)
    config = scene(img, flash=flash, out_w=64*scale, out_h=48*scale)
    # Leave a second quad in the shared VBO, as a multi-layer scene does.
    config['layers'].insert(0, dict(img=img, w=64, h=24, y=24,
                                  opacity=1., blend='normal', slot='bottom-half'))
    stage._vbo.write(bytes(stage._vbo.size))
    result = stage.compose(config)
    assert result is not None
    result.save(str(tmp_path / 'flash-output.png'))
    expected = np.full((48*scale, 64*scale, 3),
                       np.rint(base[0, 0, :3] * (1-flash/255) + flash), np.uint8)
    actual = pixels(result)
    np.testing.assert_allclose(actual[:, :, :3], expected, atol=1)
    assert np.all(actual[:, :, 3] == 255)
    config['flash'] = 0
    restored = pixels(stage.compose(config))
    np.testing.assert_array_equal(restored[:, :, :3], np.broadcast_to(base[0, 0, :3], expected.shape))


def test_legacy_glitch_draw_cannot_paint_stale_quads_outside_its_vertical_bounds(stage):
    import struct
    from gpu_stage_mgl import _quad_ndc
    base = np.full((48, 64, 4), (0, 0, 0, 255), np.uint8)
    stage.compose(scene(image(base)))
    # Poison a later quad that belongs to another layer, not to this slice.
    stage._vbo.write(struct.pack('<16f', *_quad_ndc(64, 48, 0, 0, 64, 48)), offset=64)
    white = image(np.full((8, 8, 4), 255, np.uint8))
    stage._draw_glitch(dict(img=white, x=8, y=8, w=32, h=32,
                           opacity=.25, slot='glitch-test', glitch_seed=1234))
    actual = np.frombuffer(stage._fbo_out.read(components=4, alignment=1), np.uint8).reshape(48, 64, 4)
    assert np.all(actual[:8, :, :3] == 0)
    assert np.all(actual[40:, :, :3] == 0)
    assert np.any(actual[8:40, :, :3] > 0)


def test_blackout_still_suppresses_build_up_flash(stage):
    original = image(sample(64, 48))
    actual = pixels(stage.compose(scene(original, flash=225, blackout=True)))
    assert np.all(actual[:, :, :3] == 0)
    assert np.all(actual[:, :, 3] == 255)


def test_raw_readback_matches_qimage(stage):
    img = image(sample(64, 48))
    sc = scene(img)
    normal = pixels(stage.compose(sc))
    raw = stage.compose(sc, raw=True)
    assert isinstance(raw, tuple)
    data, w, h = raw
    arr = np.frombuffer(data, np.uint8).reshape(h, w, 4)
    np.testing.assert_array_equal(arr, normal)


@pytest.mark.parametrize('blend', ['lighten', 'darken', 'multiply'])
@pytest.mark.parametrize('opacity', [0.0, 0.37, 1.0])
def test_alpha_blend_matches_qpainter(stage, blend, opacity):
    bottom = image(sample(alpha=True))
    top = image(np.roll(sample(alpha=True), 9, axis=1))
    expected = bottom.copy()
    painter = QPainter(expected)
    painter.setCompositionMode({'lighten': QPainter.CompositionMode_Lighten,
                               'darken': QPainter.CompositionMode_Darken,
                               'multiply': QPainter.CompositionMode_Multiply}[blend])
    painter.setOpacity(opacity)
    painter.drawImage(0, 0, top)
    painter.end()
    config = scene(bottom)
    config['layers'].insert(0, dict(img=top, w=top.width(), h=top.height(),
                                   opacity=opacity, blend=blend, slot='top'))
    actual = stage.compose(config)
    assert stage.available, stage.last_error
    error = np.abs(pixels(actual).astype(int)-pixels(expected).astype(int))
    assert error.max() <= 2
    assert error.mean() < 0.6


@pytest.mark.parametrize('name', list(postprocess._FX))
@pytest.mark.parametrize('strength', [0.07, 0.6])
def test_effect_matches_cpu(stage, name, strength):
    original = sample()
    spectrum = [i/24 for i in range(24)]
    config = {'enabled': True, 'effects': {name: {'on': True, 'level': strength*100}}}
    expected, changed = postprocess.postfx_effects_bgr(
        None, original[:, :, :3].copy(), config, seed=47, spectrum=spectrum,
        reset_trails=True, trail_key='gpu-test')
    assert changed
    actual = stage.compose(scene(image(original), postfx={
        'effects': [(name, strength)], 'seed': 47, 'spectrum': spectrum, 'reset_trails': True}))
    assert stage.available, stage.last_error
    arr = pixels(actual)
    error = np.abs(arr[:, :, :3].astype(int)-expected.astype(int))
    assert error.max() <= 3, (name, error.max(), error.mean())
    assert error.mean() < 0.7, (name, error.max(), error.mean())
    np.testing.assert_array_equal(arr[:, :, 3], original[:, :, 3])


def test_preview_readback_keeps_orientation_and_full_output(stage):
    original = sample(128, 80)
    config = scene(image(original), out_w=256, out_h=160)
    assert stage.compose(config, readback=False) is None
    assert stage.stats()['readback_bytes'] == 0
    small = stage.read_image(128, 80)
    assert stage._fbo_out.size == (256, 160)
    assert stage.stats()['readback_bytes'] == 128*80*4
    # Upscale then downscale is not identity; compare against the full result's
    # corresponding GL pixel centers and check top/bottom asymmetry explicitly.
    assert small.size().width() == 128
    constant = original.copy()
    constant[:40, :, :3] = (20, 40, 80)
    constant[40:, :, :3] = (180, 160, 120)
    stage.compose(scene(image(constant)), readback=False)
    result = pixels(stage.read_image(64, 40))
    np.testing.assert_array_equal(result[0, 0], constant[0, 0])
    np.testing.assert_array_equal(result[-1, 0], constant[-1, 0])


def test_trails_history_and_reset(stage):
    def render(value, reset=False):
        source = np.full((32, 32, 4), value, np.uint8)
        source[:, :, 3] = 255
        return pixels(stage.compose(scene(image(source), postfx={
            'effects': [('trails', 0.6)], 'reset_trails': reset})))
    assert render(200, True)[0, 0, 0] == 200
    assert render(0)[0, 0, 0] == 110
    assert render(0, True)[0, 0, 0] == 0


def test_shared_effect_levels_keep_legacy_scaling_and_order():
    config = {'effects': {'exposure': {'on': True, 'level': 0.4},
                          'bloom': {'on': True, 'level': 1}}}
    assert postprocess.effect_strengths(config, {'exposure': 0.5}) == [
        ('exposure', 0.2), ('bloom', 0.01)]
    assert postprocess.effect_strengths(config, effects_override={
        'chromatic': {'on': True, 'level': 100}}) == [('chromatic', 1.0)]


def test_lut_then_effects_matches_stored_alpha_channels(stage):
    original = sample(alpha=True)
    ramp = np.arange(256, dtype=np.uint8)
    lut = np.stack((ramp//2, 255-ramp, ramp, np.full(256, 255, np.uint8)), axis=1)
    lut_image = QImage(lut.data, 256, 1, 1024, QImage.Format_RGBA8888).copy()
    expected = original.copy()
    for channel in range(3):
        expected[:, :, channel] = lut[original[:, :, channel], 2-channel]
    expected[:, :, :3] = postprocess.fx_chromatic(expected[:, :, :3], 0.4)
    actual = stage.compose(scene(image(original), lut=lut_image,
                                 postfx={'effects': [('chromatic', 0.4)]}))
    np.testing.assert_array_equal(pixels(actual), expected)


def test_preview_targets_are_reused_and_bounded(stage):
    stage.compose(scene(image(sample())), readback=False)
    for size in [(320,180), (480,270)]*3:
        stage.read_image(*size)
    assert len(stage._preview_fbos) == 2
    first = stage._preview_fbos[(320,180)].glo
    stage.read_image(320,180)
    assert stage._preview_fbos[(320,180)].glo == first
    stage.read_image(64,32)
    assert len(stage._preview_fbos) == 2


@pytest.mark.parametrize("scale", [1, 2])
def test_mapping_alpha_retains_black_and_partial_coverage_in_output_and_preview(stage, scale):
    import mapping_render
    # All three black regions look identical on their own. Only alpha can
    # distinguish a hole, a translucent shadow and an opaque black graphic.
    top = np.zeros((32, 64, 4), np.uint8)
    top[:, 16:32, 3] = 128
    top[:, 32:48, 3] = 255
    top[:, 48:] = (0, 0, 128, 128)
    plan = scene(image(top), mapping_alpha=True, out_w=64*scale, out_h=32*scale)
    plan["alpha"] = False  # physical output itself is opaque
    frame = stage.compose(plan)
    for img in (frame, stage.read_image(32, 16)):
        assert img.format() == QImage.Format_ARGB32_Premultiplied
        w, h = img.width(), img.height()
        samples = np.arange(1, 8, 2) * w // 8
        np.testing.assert_array_equal(pixels(img)[h//2, samples], top[16, 8::16])
        canvas = image(np.full((h, w, 4), (200, 0, 0, 255), np.uint8))
        placement = mapping_render.Placement(
            "overlay", (0, 0, w, h), "normal", 100, (0, 0, 0, 0), 0, False, False)
        mapping_render.compose(canvas, [placement], {"overlay": img})
        np.testing.assert_allclose(pixels(canvas)[h//2, samples],
            [(200, 0, 0, 255), (100, 0, 0, 255), (0, 0, 0, 255), (100, 0, 128, 255)], atol=1)
    # Reused FBOs must switch back to an opaque clear for independent routes.
    plan["mapping_alpha"] = False
    assert np.all(pixels(stage.compose(plan))[:, :, 3] == 255)


@pytest.mark.parametrize("treatment", ["lut", "postfx"])
def test_mapping_preview_is_premultiplied_after_lift_or_spatial_fx(stage, treatment):
    top = np.zeros((32, 64, 4), np.uint8)
    top[:, 24:32] = (0, 32, 0, 32)
    top[:, 32:] = (255, 255, 255, 255)
    plan = scene(image(top), mapping_alpha=True)
    if treatment == "lut":
        lut = np.full((1, 256, 4), 192, np.uint8)
        plan["lut"] = QImage(lut.data, 256, 1, 1024, QImage.Format_RGBA8888).copy()
    else:
        plan["postfx"] = {"effects": [("chromatic", 1.0)]}
    frame = stage.compose(plan)
    np.testing.assert_array_equal(pixels(frame)[:, :, 3], top[:, :, 3])
    for img in (frame, stage.read_image(32, 16)):
        result = pixels(img)
        assert np.all(result[:, :, :3] <= result[:, :, 3:])
        assert np.all(result[:, :img.width()//4] == 0)


@pytest.mark.parametrize("fmt", [QImage.Format_RGBA8888, QImage.Format_ARGB32])
def test_mapping_resizes_straight_alpha_without_sampling_hidden_colors(stage, fmt):
    from PySide6.QtGui import QColor
    src = QImage(2, 1, fmt)
    src.setPixelColor(0, 0, QColor(255, 0, 0, 0))
    src.setPixelColor(1, 0, QColor(0, 0, 255, 255))
    config = dict(w=64, h=32, layers=[dict(img=src, w=64, h=32, slot="edge")])
    stage.compose(config)  # same texture slot as a preceding non-mapped scene
    config["mapping_alpha"] = True
    frame = stage.compose(config)
    for result in (frame, stage.read_image(32, 16)):
        bgra = pixels(result)
        assert np.any((bgra[:, :, 3] > 0) & (bgra[:, :, 3] < 255))
        assert not np.any(bgra[:, :, 2])
        np.testing.assert_array_equal(bgra[:, :, 0], bgra[:, :, 3])


def test_collection_accepts_alpha_lighten_and_reports_other_limits():
    from gpu_compose_layers import collect
    img = image(sample(alpha=True))
    layer = SimpleNamespace(lid='alpha', blend='lighten', opacity=0.4,
                            player=SimpleNamespace(current=lambda: img),
                            cur=-1, clips=[])
    host = SimpleNamespace(cfg={'auto': {}, 'mode': {}}, _cp_cfg=None)
    assert collect(host, [layer], {}, 103,67)[0]['opacity'] == 0.4
    layer.opacity = 0.0
    assert collect(host, [layer], {}, 103,67)[0]['opacity'] == 0.0
    layer.blend = 'difference'
    reasons = []
    assert collect(host, [layer], {}, 103,67, diagnostics=reasons) is None
    assert 'layer=alpha blend=difference unsupported' in reasons


@pytest.mark.parametrize('strength', [1.0, 0.63])
def test_subtract_matches_cpu_after_all_normal_layers(stage, strength):
    from engine import AutoVJEngine
    from gpu_compose_layers import collect
    def layer(name, img, blend, opacity=1.0):
        return SimpleNamespace(lid=name, blend=blend, opacity=opacity, cur=-1, clips=[],
                               player=SimpleNamespace(current=lambda: img))
    base, taken, over = image(sample()), image(np.roll(sample(alpha=True), 5, axis=1)), image(
        np.roll(sample(alpha=True), 11, axis=0))
    # The subtracting layer lies in the middle, yet the CPU applies it last.
    layers = [layer('over', over, 'normal'), layer('taken', taken, 'subtract', strength),
              layer('base', base, 'normal')]
    host = SimpleNamespace(cfg={'auto': {}, 'mode': {}}, _cp_cfg=None)
    expected = base.copy()
    painter = QPainter(expected)
    painter.drawImage(0, 0, over)
    painter.end()
    operand = QImage(base.size(), QImage.Format_ARGB32)
    operand.fill(0)
    painter = QPainter(operand)
    painter.setOpacity(strength)
    painter.drawImage(0, 0, taken)
    painter.end()
    AutoVJEngine._apply_subtract(SimpleNamespace(_np_view=AutoVJEngine._np_view), expected,
                                 [(operand, strength)])
    actual = pixels(stage.compose(dict(w=103, h=67, alpha=True, layers=collect(host, layers, {}, 103, 67))))
    assert stage.available, stage.last_error
    solid = pixels(operand)[:, :, 3] > 40     # straight colour is undefined where alpha vanishes
    error = np.abs(actual.astype(int) - pixels(expected).astype(int))[solid]
    assert error.mean() < 1 and np.percentile(error, 99) <= 4, (error.mean(), error.max())


def test_duotone_matches_cpu(stage):
    from colorfx import ColorRenderer
    from engine import AutoVJEngine
    original = sample()
    colors = ColorRenderer()
    colors.color = (168.0, 85.0, 247.0)
    expected = colors.apply_to_bgr(original[:, :, :3].copy(), 'duotone', strength=0.8)
    lut = AutoVJEngine._make_lut_image(None, colors, {'mode': 'duotone'}, 0.8)
    actual = pixels(stage.compose(scene(image(original), lut=lut, lut_gray=True)))
    error = np.abs(actual[:, :, :3].astype(int) - expected.astype(int))
    assert error.max() <= 3 and error.mean() < 0.5, (error.max(), error.mean())


def test_cue_crop_is_a_fraction_of_the_picture():
    from gpu_compose_layers import collect
    img = image(sample(100, 60))
    state = SimpleNamespace(active=True, missing=False, clip_path='x', opacity=1.0, alpha=1.0,
                            xform=None, trans='cut', trans_p=1.0, crop=[0.05, 0.5, 0.9, 0.5])
    layer = SimpleNamespace(lid='cue', is_cuesheet=True, cs_active=True, opacity=1.0, cs_states=[state])
    host = SimpleNamespace(cfg={'auto': {}, 'mode': {}}, _cp_cfg=None,
                           _cue_frame=lambda lay, ps, gpu: img, _cue_item=lambda *a: None)
    cropped = collect(host, [layer], {}, 100, 60)[0]['img']
    np.testing.assert_array_equal(pixels(cropped), pixels(img)[30:60, 5:95])


def test_scene_retry_does_not_restart_children_on_every_frame():
    from engine import AutoVJEngine
    calls = []
    host = SimpleNamespace(_render_active=True, _render_note=calls.append)
    def close(reason):
        calls.append('close: '+reason)
        host._render_active = False
    host._close_render_client = close
    AutoVJEngine._defer_render_scene(host, 'unsupported blend')
    first_retry = host._render_retry_at
    AutoVJEngine._defer_render_scene(host, 'unsupported blend')
    assert len([line for line in calls if line.startswith('close:')]) == 1
    assert host._render_retry_at >= first_retry > time.perf_counter()


def test_supported_scene_recovers_after_temporary_fallback(monkeypatch):
    from engine import AutoVJEngine
    import gpu_render_client
    submissions = []
    class Client:
        def __init__(self, **kwargs):
            self._proc = SimpleNamespace(pid=123)
        def alive(self): return True
        def start(self): return True
        def submit(self, scenes):
            submissions.extend(scenes)
            return True
        def close(self): pass
    monkeypatch.setattr(gpu_render_client,'GpuRenderClient',Client)
    img = image(sample(32,32,alpha=True))
    layer = SimpleNamespace(lid='alpha',blend='difference',opacity=0.37,
                            player=SimpleNamespace(current=lambda: img),cur=-1,clips=[])
    plan = {'mode':'multi','screens':[{'id':'main','type':'main','display':-2,
                                     'width':32,'height':32}]}
    host = SimpleNamespace(_render_active=True,_render_clients={},_render_clients_cfg={},
        _render_client=None,_out_cfg=plan,layers=[layer],canvas=img,
        cfg={'auto':{},'mode':{},'color':{}},_cp_cfg=None,running=True,
        _route_specs=lambda:[],_consumed_sources=lambda:{'main'},
        _main_screen_layers=lambda:[layer],_cue_sheet_view=lambda w,h:None,
        _render_note=lambda msg:None,native_display_changed=SimpleNamespace(emit=lambda on:None),
        _apply_color=lambda *args,**kwargs:None,_prepare_postfx=lambda *args,**kwargs:None)
    host._close_render_client = lambda reason: AutoVJEngine._close_render_client(host,reason)
    host._defer_render_scene = lambda reason: AutoVJEngine._defer_render_scene(host,reason)
    # 2026-12-01：`_render_proc_tick()` 新增「原生显示接管后仍要回传哪些屏」的判定
    # （见 engine._render_engine_frame_sids），假宿主需要绑定真实实现。
    host._render_engine_frame_sids = MethodType(
        AutoVJEngine._render_engine_frame_sids, host)
    assert not AutoVJEngine._render_proc_tick(host,{})
    assert not host._render_active and host._render_retry_at > 0
    assert not submissions
    layer.blend = 'lighten'
    assert AutoVJEngine._render_proc_tick(host,{})
    assert host._render_active and host._render_retry_at == 0
    assert len(submissions) == 1 and submissions[0]['layers'][0]['blend'] == 'lighten'


def test_lost_renderer_restarts_and_takes_over_only_when_ready(monkeypatch):
    from engine import AutoVJEngine
    import gpu_render_client
    clients = []
    class Client:
        def __init__(self, **kwargs):
            self._proc = SimpleNamespace(pid=123)
            self.scenes, self.is_ready, self.accepts = [], False, True
            clients.append(self)
        def alive(self): return True
        def start(self): return True
        def ready(self): return self.is_ready
        def submit(self, scenes):
            self.scenes.extend(scenes)
            return self.accepts
        def close(self, wait=1.0): pass
    monkeypatch.setattr(gpu_render_client, 'GpuRenderClient', Client)
    img = image(sample(32, 32, alpha=True))
    layer = SimpleNamespace(lid='a', blend='normal', opacity=1.0,
                            player=SimpleNamespace(current=lambda: img), cur=-1, clips=[])
    plan = {'mode': 'multi', 'screens': [{'id': 'main', 'type': 'main', 'display': -2,
                                          'width': 32, 'height': 32}]}
    host = SimpleNamespace(_render_active=True, _render_clients={}, _render_clients_cfg={},
        _render_ok_at=time.perf_counter(), _render_client=None, _out_cfg=plan, layers=[layer],
        canvas=img, cfg={'auto': {}, 'mode': {}, 'color': {}}, _cp_cfg=None, running=True,
        _route_specs=lambda: [], _consumed_sources=lambda: {'main'},
        _main_screen_layers=lambda: [layer], _cue_sheet_view=lambda w, h, *a: None,
        _cue_layer_for_screen=lambda sid: None,
        _render_note=lambda msg: None, native_display_changed=SimpleNamespace(emit=lambda on: None),
        _apply_color=lambda *a, **k: None, _prepare_postfx=lambda *a, **k: None)
    for name in ('_close_render_client', '_defer_render_scene', '_render_engine_frame_sids',
                 '_render_lost', '_render_warm'):
        setattr(host, name, MethodType(getattr(AutoVJEngine, name), host))
    tick = lambda: AutoVJEngine._render_proc_tick(host, {})
    assert tick() and len(clients) == 1
    clients[0].accepts = False
    assert not tick() and not host._render_active       # CPU takes over
    assert not tick() and len(clients) == 1             # and holds until the delay is over
    host._render_retry_at = time.perf_counter()
    assert not tick() and len(clients) == 2
    assert not tick() and not host._render_active       # child is not ready yet
    assert [s['layers'] for s in clients[1].scenes] == [[]]
    clients[1].is_ready = True
    assert tick() and host._render_active and len(clients) == 2
    assert clients[1].scenes[-1]['layers']


def test_shared_controls_keep_auto_effects_and_per_screen_stop_resets():
    from engine import AutoVJEngine
    cfg = {'postfx':{'enabled':True,'mode':'auto','global_level':60}}
    host = SimpleNamespace(canvas=image(sample(32,32)),cfg=cfg,_cp_cfg=None,running=True,
        _canvas_screen=lambda cv:None,_cuesheet_on=lambda sc:False,
        _kv_for_screen=lambda sc:None,_postfx_reset_trails=lambda key:None)
    host._auto_pick_effects = lambda snap: AutoVJEngine._auto_pick_effects(host,snap)
    first = AutoVJEngine._prepare_postfx(host,{'energy':0.8},state_key='main')
    names = [name for name,_ in postprocess.effect_strengths(
        first['postfx_cfg'],first['mods'],first['effects_override'])]
    assert names == ['bloom','chromatic','exposure']
    assert not first['reset_trails']
    AutoVJEngine._prepare_postfx(host,{'energy':0.8},state_key='side')
    host.running = False
    for key in ['main','side']:
        assert AutoVJEngine._prepare_postfx(host,{},state_key=key)['reset_trails']
        assert not AutoVJEngine._prepare_postfx(host,{},state_key=key)['reset_trails']


@pytest.mark.parametrize('capture', [False, True])
@pytest.mark.parametrize('flash', [0, 225])
def test_render_process_preserves_small_preview_and_full_capture(capture, flash):
    from gpu_render_client import GpuRenderClient
    client = GpuRenderClient()
    assert client.start()
    process = client._proc
    try:
        original = np.full((48,64,4), (30,60,90,255), dtype=np.uint8)
        config = scene(image(original), out_w=128, out_h=96,
                       postfx={'effects': [('exposure', 0.2)]},
                       sid='test', preview=True, capture=capture, flash=flash)
        config['layers'].insert(0, dict(img=config['layers'][0]['img'],
            w=64, h=24, y=24, opacity=1., blend='normal', slot='bottom-half'))
        assert client.submit([config])
        deadline = time.monotonic()+15
        preview = None
        frames = {}
        while time.monotonic() < deadline:
            preview = client.poll_preview() or preview
            frames.update(client.poll_route_frames())
            if preview is not None and (not capture or frames):
                break
            assert client.alive()
            time.sleep(0.02)
        assert preview is not None
        assert (preview.width(), preview.height()) == (480,270)
        expected = postprocess.fx_exposure(original[:,:,:3],0.2)[0,0]
        expected = np.rint(expected * (1-flash/255) + flash).astype(np.uint8)
        np.testing.assert_allclose(pixels(preview)[:, :, :3], np.broadcast_to(expected, (270,480,3)), atol=1)
        assert bool(client._sinks) is capture
        if capture:
            assert (frames['test'].width(),frames['test'].height()) == (128,96)
            np.testing.assert_allclose(pixels(frames['test'])[:, :, :3], np.broadcast_to(expected, (96,128,3)), atol=1)
    finally:
        client.close()
    assert not process.is_alive()
