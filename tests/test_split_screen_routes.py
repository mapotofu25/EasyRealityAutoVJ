"""切分屏（type="split"）路由发送 / 预览缩略图的回归测试。

2026-11-30 用户现场：3 屏工程（main / independent / split）里切分屏 `logo`
的演出台预览卡全黑、OBS 的 Spout 列表里也没有它。根因是 GPU 渲染子进程只为
`main` / `independent` 出帧，切分屏**没有自己的成品帧和缩略图**：

* `_send_multi_routes()` 里 `_render_route_frames` 取不到 split 的 sid ⇒ 跳过发送；
* 输出页卡片只读 `_route_thumbs` ⇒ split 卡片永远没有图。

修复后切分屏一律「源屏成品帧按本屏 `uv` 裁切」，发送与缩略图共用同一套裁剪，
并且多屏模式只看每块屏自己的 `spout` / `ndi`，不依赖旧的全局字段。
"""
from types import MethodType, SimpleNamespace
from time import perf_counter

from PySide6.QtGui import QColor, QImage, QPainter

import engine
import output_model
from engine import AutoVJEngine, split_crop_rect


# ---------------------------------------------------------------- 夹具

def plan():
    """3 屏工程：主屏 / 独立屏 / 主屏左上角的切分屏（尺寸接近用户现场）。"""
    return {
        "mode": "multi",
        "screens": [
            {"id": "main", "type": "main", "name": "EasyRealityAutoVJ",
             "spout": True, "ndi": False, "include": True},
            {"id": "dj", "type": "independent", "name": "dj",
             "spout": True, "ndi": False, "include": True},
            {"id": "logo", "type": "split", "name": "logo",
             "source_id": "main", "uv": [0.25, 0.5, 0.75, 0.75],
             "spout": True, "ndi": False, "include": True},
        ],
    }


def image(width=400, height=200, color=(0, 0, 255)):
    img = QImage(int(width), int(height), QImage.Format_ARGB32)
    img.fill(QColor(*color))
    return img


def fill_rect(img, x, y, w, h, color):
    p = QPainter(img)
    p.fillRect(int(x), int(y), int(w), int(h), QColor(*color))
    p.end()


def fake_spout():
    """记录 send_image 的假 Spout 发送端（不打真实设备）。"""

    class _Spout:
        def __init__(self):
            self.frames = []

        def is_dead(self):
            return False

        def last_error(self):
            return None

        def stats(self):
            return {"sent": len(self.frames)}

        def send_image(self, snap):
            self.frames.append(snap.copy())
            return True

    return _Spout()


def route_host(**attrs):
    """把引擎路由方法绑定到一个 SimpleNamespace 上（不需要 QApplication）。"""
    host = SimpleNamespace(**attrs)
    for name in ("_route_specs", "_route_source_frame", "_split_route_frame",
                 "_make_output_snapshot", "_preview_thumb_side"):
        setattr(host, name, MethodType(getattr(AutoVJEngine, name), host))
    host._route_heartbeat = lambda now: None
    return host


# ---------------------------------------------------------------- UV 换算

def test_split_crop_rect_uses_uv_and_clamps():
    # 用户现场 uv 对 1280x720 主屏 ⇒ 362x141 的 logo 卡片
    assert split_crop_rect([0.3562, 0.0, 0.6394, 0.1953], 1280, 720) == (
        456, 0, 362, 141)
    # 缩略图（320x180）用同一套比例
    assert split_crop_rect([0.3562, 0.0, 0.6394, 0.1953], 320, 180) == (
        114, 0, 91, 35)
    # 缺省/非法 UV ⇒ 整幅；非法尺寸 ⇒ 空
    assert split_crop_rect(None, 400, 200) == (0, 0, 400, 200)
    assert split_crop_rect([0.1], 400, 200) == (0, 0, 400, 200)
    assert split_crop_rect(["x", 0, 1, 1], 400, 200) == (0, 0, 400, 200)
    assert split_crop_rect([0, 0, 1, 1], 0, 200) == (0, 0, 0, 0)
    # 越界 UV 被夹取，裁出的矩形始终落在帧内
    assert split_crop_rect([0.9, 0.0, 1.4, 1.3], 400, 200) == (360, 0, 40, 200)


# ---------------------------------------------------------------- 帧来源

def test_split_route_frame_crops_source_screen_in_render_mode():
    src = image()
    fill_rect(src, 100, 100, 200, 100, (255, 0, 0))        # 红块 = uv 区域
    host = route_host(_render_active=True,
                      _render_route_frames={"main": src})

    out = AutoVJEngine._split_route_frame(host, plan(), "logo")
    assert out is not None and not out.isNull()
    assert (out.width(), out.height()) == (200, 50)         # uv 0.5x0.25
    assert QColor(out.pixelColor(100, 25)) == QColor(255, 0, 0)


def test_split_route_frame_falls_back_to_main_when_source_not_ready():
    main = image(400, 200, (0, 0, 255))
    fill_rect(main, 100, 100, 200, 100, (255, 0, 0))
    cfg = plan()
    cfg["screens"][2]["source_id"] = "dj"                   # 独立屏还没出帧
    host = route_host(_render_active=True,
                      _render_route_frames={"main": main})

    out = AutoVJEngine._split_route_frame(host, cfg, "logo")
    assert out is not None and (out.width(), out.height()) == (200, 50)
    assert QColor(out.pixelColor(100, 25)) == QColor(255, 0, 0)


def test_split_route_frame_never_uses_transparent_cpu_canvas_in_render_mode():
    """渲染模式下 CPU 画布是透明的；取不到子进程成品帧就返回 None，不能发黑帧。"""
    host = route_host(_render_active=True, _render_route_frames={},
                      _route_frame=lambda cfg, sid, kind: image())
    assert AutoVJEngine._split_route_frame(host, plan(), "logo") is None


# ---------------------------------------------------------------- 计划/路由

def test_route_specs_include_split_screen():
    host = route_host(_out_cfg=plan())
    specs = AutoVJEngine._route_specs(host)
    assert [s[0] for s in specs] == ["main", "dj", "logo"]
    by_sid = {s[0]: s for s in specs}
    assert by_sid["logo"][1] == "split"
    assert by_sid["logo"][2] == "logo"
    assert by_sid["logo"][3] is True and by_sid["logo"][4] is False


def test_include_false_screen_is_not_routed():
    cfg = plan()
    cfg["screens"][2]["include"] = False
    host = route_host(_out_cfg=cfg)
    assert [s[0] for s in AutoVJEngine._route_specs(host)] == ["main", "dj"]


# ---------------------------------------------------------------- 真实发送

def test_send_multi_routes_sends_split_frame_to_its_spout():
    """端到端：渲染模式只有 main 的成品帧时，split 路由仍要按 uv 裁切后发送。"""
    src = image()
    fill_rect(src, 100, 100, 200, 100, (255, 0, 0))
    main_sender = fake_spout()
    logo_sender = fake_spout()
    failures = []
    host = route_host(
        running=True, _out_cfg=plan(), _render_active=True,
        _render_clients={}, _render_route_frames={"main": src},
        _route_state={}, _stage_spout_sids=set(), _rate_spout=0,
        _route_senders={"main": {"spout": main_sender},
                        "logo": {"spout": logo_sender}},
        _route_hb_t=perf_counter(),
    )
    host._route_fail = lambda *a, **k: failures.append(a)

    AutoVJEngine._send_multi_routes(host)

    assert not failures
    assert len(main_sender.frames) == 1
    assert len(logo_sender.frames) == 1
    logo = logo_sender.frames[0]
    assert (logo.width(), logo.height()) == (200, 50)
    assert QColor(logo.pixelColor(100, 25)) == QColor(255, 0, 0)


def test_send_multi_routes_still_skips_split_without_any_frame():
    host = route_host(
        running=True, _out_cfg=plan(), _render_active=True,
        _render_clients={}, _render_route_frames={},
        _route_state={}, _stage_spout_sids=set(), _rate_spout=0,
        _route_senders={"logo": {"spout": fake_spout()}},
        _route_hb_t=perf_counter(),
    )
    host._route_fail = lambda *a, **k: None
    AutoVJEngine._send_multi_routes(host)          # 不抛异常即可
    assert host._route_senders["logo"]["spout"].frames == []


# ---------------------------------------------------------------- 预览缩略图

def test_publish_render_preview_adds_split_thumbnail_and_keeps_others(monkeypatch):
    monkeypatch.setattr(engine, "_output_health_write", lambda line: None)
    src = image()
    fill_rect(src, 100, 100, 200, 100, (255, 0, 0))
    old_dj = image(64, 36)

    class _Cli:
        def poll_thumbs(self):
            return {"main": image(320, 180, (0, 255, 0))}

        def poll_route_frames(self, pooled=False):
            return {"main": src}

        def poll_preview(self):
            return None

    host = route_host(
        _out_cfg=plan(), _render_client=None,
        _render_clients={"main": _Cli()},
        _single_out_full=False, _display_route_ids=set(),
        _route_thumb_consumers=True, _gui_covered=False,
        _route_thumbs={"dj": old_dj}, _route_thumb_rev=7,
        _latest_output_frame=None, _preview_res=1.0,
        _render_route_frames={}, _display_frames={},
        _frame_seq=0, frame_ready=SimpleNamespace(emit=lambda *_: None),
    )

    AutoVJEngine._publish_render_preview(host)

    thumbs = host._route_thumbs
    assert set(thumbs) == {"main", "dj", "logo"}      # 合并，不丢旧卡片
    assert thumbs["dj"] is old_dj
    assert (thumbs["logo"].width(), thumbs["logo"].height()) == (200, 50)
    assert QColor(thumbs["logo"].pixelColor(100, 25)) == QColor(255, 0, 0)
    assert host._route_thumb_rev == 8
    assert host._render_route_frames["main"] is host._latest_output_frame


# ---------------------------------------------------------------- 多屏不看全局开关

def test_global_spout_switch_does_not_gate_legacy_sender_when_plan_exists():
    """有计划（多屏）时 `_spout_send` 直接让位给 `_send_multi_routes`，不因全局关而哑火。"""
    host = SimpleNamespace(running=True, _out_cfg={"screens": []}, cfg={})
    assert AutoVJEngine._spout_send(host) is None      # 不读 cfg、不抛异常

    host = SimpleNamespace(running=True, _out_cfg=None,
                           cfg={"output": {"spout_enabled": False}})
    assert AutoVJEngine._spout_send(host) is None


def test_gpu_scene_available_uses_per_screen_outputs_only():
    reasons = []

    def host(plan):
        h = SimpleNamespace(_gpu_scene_mode=True,
                            cfg=SimpleNamespace(data={
                                "perf": {"gpu_decode": True},
                                "postfx": {}, "color": {}}),
                            _out_cfg=plan)
        h._scene_unavailable = lambda why: (reasons.append(why) or False)
        return h

    cfg = plan()
    for s in cfg["screens"]:
        s["spout"] = False
        s["ndi"] = False
    # 仍然残留旧全局字段时，多屏只看每屏自己的开关 ⇒ 可用
    cfg["spout_enabled"] = True
    cfg["ndi_enabled"] = True
    assert AutoVJEngine._gpu_scene_available(host(cfg)) is True
    assert reasons == []

    # 任一屏自己开了 spout ⇒ 场景合成让位（保持既有语义）
    cfg["screens"][2]["spout"] = True
    assert AutoVJEngine._gpu_scene_available(host(cfg)) is False
    assert reasons[-1] == "screen ndi/spout"


# ------------------------------------------------- 显示器输出（Qt 输出窗）喂帧
# 2026-12-01 用户现场：切分屏 `logo` 在 OBS 里（Spout）画面正常，但把它绑到
# 物理显示器后弹出的 Qt 输出窗全黑。根因是渲染子进程只回传 main/independent
# 的成品帧，`_display_frames` 里没有 split 的 sid ⇒ 输出窗 tick 里
# `frames.get(sid)` 恒为 None，窗口建了却从不 `set_frame`。

def test_publish_render_preview_feeds_split_display_window_frame(monkeypatch):
    monkeypatch.setattr(engine, "_output_health_write", lambda line: None)
    src = image()
    fill_rect(src, 100, 100, 200, 100, (255, 0, 0))       # uv 区域 = 红块
    spout_frame = src.copy()                              # 与 Spout 同一份源帧

    class _Cli:
        def __init__(self):
            self.calls = 0

        def poll_thumbs(self):
            return {}

        def poll_route_frames(self, pooled=False):
            self.calls += 1
            return {"main": src} if self.calls == 1 else {}   # 第2次无新帧

        def poll_preview(self):
            return None

    host = route_host(
        _out_cfg=plan(), _render_client=None,
        _render_clients={"main": _Cli()},
        _single_out_full=False, _display_route_ids={"logo"},
        _route_thumb_consumers=False, _gui_covered=False,
        _route_thumbs={}, _route_thumb_rev=0,
        _latest_output_frame=None, _preview_res=1.0,
        _render_route_frames={"_unset": 1}, _display_frames={},
        _frame_seq=0, frame_ready=SimpleNamespace(emit=lambda *_: None),
    )

    AutoVJEngine._publish_render_preview(host)

    df = host._display_frames
    assert set(df) == {"main", "logo"}                    # 实体屏照旧 + 切分屏补齐
    logo = df["logo"]
    assert (logo.width(), logo.height()) == (200, 50)     # uv 0.5x0.25 裁切
    assert logo.pixelColor(100, 25).alpha() == 255        # 有内容 ⇒ 不透明
    assert QColor(logo.pixelColor(100, 25)) == QColor(255, 0, 0)
    # 与 Spout 发送用同一套裁剪（逐字节相同）
    spout = AutoVJEngine._split_route_frame(
        route_host(_render_active=True, _render_route_frames={"main": spout_frame}),
        plan(), "logo")
    assert spout is not None
    assert logo.constBits().tobytes() == spout.constBits().tobytes()

    # 子进程这一 tick 没有回传新帧：切分屏也不能从 `_display_frames` 里消失，
    # 否则输出窗下一 tick 又拿不到图。
    AutoVJEngine._publish_render_preview(host)
    assert "logo" in host._display_frames
    assert (host._display_frames["logo"].width(),
            host._display_frames["logo"].height()) == (200, 50)


def test_display_window_tick_keeps_split_window_under_native_main():
    """主屏由原生 GLFW 窗接管时，切分屏的 Qt 输出窗不能被一起隐藏（否则又黑）。"""
    import settings_output_controller as soc

    class _Win:
        def __init__(self, sid_type):
            self._sid_type = sid_type
            self._sid_display = 0
            self.visible = True
            self.frames = []

        def isVisible(self):
            return self.visible

        def hide(self):
            self.visible = False

        def is_gpu_view(self):
            return True

        def set_frame(self, img, lut, flash):
            self.frames.append(img)

    logo_img = image(200, 50, (255, 0, 0))
    main_win = _Win("main")
    logo_win = _Win("split")

    class _Engine:
        _gpu_color_offload = False
        _gpu_scene_mode = False
        _bu_flash_alpha = 0

        def __init__(self):
            self.routes = None

        def gpu_native_display(self):
            return True

        def display_frames(self):
            return {"logo": logo_img}

        def display_luts(self):
            return {}

        def display_scenes(self):
            return {}

        def set_display_routes(self, ids):
            self.routes = set(ids)

    eng = _Engine()
    mw = SimpleNamespace(
        _closing=False, engine=eng, out_win=None,
        out_wins={"main": main_win, "logo": logo_win}, _ow_last_img={})

    soc.SettingsOutputController._on_display_windows_tick(
        SimpleNamespace(_mw=mw))

    assert main_win.visible is False                       # 原生窗接管 ⇒ 隐藏
    assert logo_win.visible is True                        # 切分屏窗保留
    assert eng.routes == {"logo"}                          # 路由只保留切分屏
    assert logo_win.frames and logo_win.frames[-1] is logo_img

# ---------------------------------------------------------------- 渲染任务隔离

def test_render_tick_never_creates_a_render_job_for_split_screen(monkeypatch):
    """切分屏不单独渲染：一屏一进程只提交 main / independent。

    ★ 2026-12-01 用户硬约束：切分屏幕一定要是切分，不能让它重新渲染一遍素材。
    证据：`_render_proc_tick()` 只为 main 与 `type=="independent"` 建立 job / 子进程，
    切分屏的 sid 既不出现在提交列表里，也不会出现在 `_render_clients` /
    `_render_clients_cfg` 里（因此子进程侧也没有它的 sink；帧只能来自
    `_split_route_frame()` = 源屏成品帧按 uv 裁）。
    """
    submitted = []
    started = []
    host = _render_tick_host(monkeypatch, plan(), submitted, started)

    assert AutoVJEngine._render_proc_tick(host, {}) is True
    assert [s["sid"] for s in submitted] == ["main", "dj"], submitted
    assert "logo" not in [s["sid"] for s in submitted]
    assert "logo" not in host._render_clients
    assert "logo" not in host._render_clients_cfg
    assert host._render_job_sids == {"main", "dj"}
    # 默认 P3/M2 单进程多屏：main + dj 合并进 `__shared__` 单进程；
    # 切 AUTOVJ_RENDER_MULTI_PROC=1 仍回退一屏一进程。
    assert set(host._render_clients) == {"__shared__"}
    assert len(started) == 1

    monkeypatch.setenv("AUTOVJ_RENDER_MULTI_PROC", "1")
    submitted2, started2 = [], []
    host2 = _render_tick_host(monkeypatch, plan(), submitted2, started2)
    assert AutoVJEngine._render_proc_tick(host2, {}) is True
    assert [s["sid"] for s in submitted2] == ["main", "dj"], submitted2
    assert set(host2._render_clients) == {"main", "dj"}
    assert len(started2) == 2


# ------------------------------------------- 原生显示接管后的成品帧回传（2026-12-01）
# 用户现场：多屏模式里把主屏输出设成「显示器 1 全屏」后，主屏那路 Spout 与 logo
# （切分屏）那路 Spout、预览一起冻住，dj（独立屏）正常。两个根因：
# ① `_render_proc_tick()` 的 capture 只认 `_single_out_full or display<0`，主屏被
#    原生 GLFW 窗接管后不再回传成品帧 ⇒ 切分屏按 uv 裁源屏帧时没有新帧；
# ② `_send_multi_routes()` 的「子进程直发 Spout」排除条件写成 `not _render and ...`，
#    渲染模式下失效 ⇒ 引擎又懒建一个同名 SpoutOut（重复 sender），Spout 接收端
#    可能锁到引擎这个已无新帧可发的 sender，画面停住。

def _render_tick_host(monkeypatch, cfg, submitted, started=None, **overrides):
    """`_render_proc_tick()` 的假宿主：不建真实子进程/GL，只记录提交的 scene。"""
    import gpu_render_client

    started = started if started is not None else []

    class Client:
        def __init__(self, **kwargs):
            self._proc = SimpleNamespace(pid=123)

        def alive(self):
            return True

        def start(self):
            started.append(self)
            return True

        def submit(self, scenes):
            submitted.extend(dict(s) for s in scenes)
            return True

        def close(self):
            pass

    monkeypatch.setattr(gpu_render_client, "GpuRenderClient", Client)
    filler = image()
    # collect() 会直接读 lay.cur 选素材（gpu_compose_layers.py:236），给最小字段。
    layer = SimpleNamespace(
        lid="lay", blend="normal", opacity=1.0, cur=-1, clips=[],
        player=SimpleNamespace(current=lambda: filler))
    attrs = dict(
        _render_cpu_handoff=None, _render_active=True, _render_retry_at=0.0,
        _render_clients={}, _render_clients_cfg={}, _render_client=None,
        _out_cfg=cfg, layers=[layer], canvas=image(),
        _screen_canvases={"dj": image()},
        _hidden_sids=set(), _single_out_full=False, _alpha_out=False,
        _screen_alpha={"dj": True}, blackout=False, _bu_flash_alpha=0,
        _thumb_gate=False, _route_thumb_consumers=False, _gui_covered=False,
        _gpu_stage_frames=0, _gpu_stage_ms=0.0, _gpu_lut_img=None, _cp_cfg=None,
        _render_log_t=0.0, _render_retry=0.0,
        cfg={"auto": {}, "mode": {}, "color": {}},
        running=True,
        native_display_changed=SimpleNamespace(emit=lambda on: None),
        _render_note=lambda msg: None,
        _route_specs=lambda: [("main", "main", "EasyRealityAutoVJ", True, False),
                              ("dj", "independent", "dj", True, False),
                              ("logo", "split", "logo", True, False)],
        _main_screen_layers=lambda: [layer],
        _consumed_sources=lambda: {"main", "dj"},
        _cue_layer_for_screen=lambda sid: None,
        _cue_sheet_view=lambda *args, **kwargs: None,
        _apply_color=lambda *args, **kwargs: None,
        _prepare_postfx=lambda *args, **kwargs: None,
        _thumbs_due=lambda: False,
        _canvas_screen=lambda cv: None,
        _cuesheet_on=lambda sc: False,
        _kv_for_screen=lambda sc: None,
        _postfx_reset_trails=lambda key: None,
        _render_job_sids=set(),
        _stage_spout_sids=set(),
        _display_route_ids=set(),
    )
    attrs.update(overrides)
    host = SimpleNamespace(**attrs)
    for name in ("_out_layers_by_ids", "_render_engine_frame_sids"):
        setattr(host, name, MethodType(getattr(AutoVJEngine, name), host))
    host._close_render_client = lambda reason: AutoVJEngine._close_render_client(host, reason)
    host._defer_render_scene = lambda reason: AutoVJEngine._defer_render_scene(host, reason)
    return host


def test_render_engine_frame_sids_keeps_main_for_split_crop():
    """主屏被原生窗接管，但切分屏要裁主屏成品帧 ⇒ 主屏必须继续回传。

    dj 的 Spout 由子进程直发，引擎不需要它的整帧 ⇒ 不在集合里（继续省读回）。
    """
    host = route_host(
        _out_cfg=plan(), _render_active=True, _display_route_ids=set(),
        _stage_spout_sids={"main", "dj"}, _render_job_sids={"main", "dj"},
    )
    need = AutoVJEngine._render_engine_frame_sids(
        host, AutoVJEngine._route_specs(host))
    assert "main" in need
    assert "dj" not in need


def test_render_engine_frame_sids_spares_native_main_without_consumers():
    """切分屏自己不发任何路由、也没有预览/输出窗消费者时，原生主屏仍可省读回。"""
    cfg = plan()
    cfg["screens"][2]["spout"] = False
    host = route_host(
        _out_cfg=cfg, _render_active=True, _display_route_ids=set(),
        _stage_spout_sids={"main", "dj"}, _render_job_sids={"main", "dj"},
        _route_thumb_consumers=False,
    )
    need = AutoVJEngine._render_engine_frame_sids(
        host, AutoVJEngine._route_specs(host))
    assert need == set(), need


def test_send_multi_routes_skips_spout_owned_by_render_process():
    """渲染模式下，子进程直发的屏不能再由引擎建同名 SpoutOut（重复 sender）。

    现场症状：主屏输出切到原生全屏后，引擎这个「没有新帧的旧 sender」仍在
    Spout 注册表里，接收端锁到它就画面停住；切分屏则必须继续由引擎裁完再发。
    """
    src = image()
    fill_rect(src, 100, 100, 200, 100, (255, 0, 0))
    main_sender = fake_spout()
    logo_sender = fake_spout()
    host = route_host(
        running=True, _out_cfg=plan(), _render_active=True,
        _render_clients={}, _render_route_frames={"main": src},
        _route_state={}, _stage_spout_sids={"main", "dj"},
        _render_job_sids={"main", "dj"}, _rate_spout=0,
        _route_senders={"main": {"spout": main_sender},
                        "logo": {"spout": logo_sender}},
        _route_hb_t=perf_counter(),
    )
    host._route_fail = lambda *a, **k: None
    host._close_route_spout = MethodType(
        AutoVJEngine._close_route_spout, host)

    AutoVJEngine._send_multi_routes(host)

    assert main_sender.frames == []                    # 不再重复发
    assert host._route_senders["main"]["spout"] is None  # 旧 sender 被关掉
    assert len(logo_sender.frames) == 1                # 切分屏仍由引擎发
    logo = logo_sender.frames[0]
    assert (logo.width(), logo.height()) == (200, 50)
    assert QColor(logo.pixelColor(100, 25)) == QColor(255, 0, 0)

    # 计划重建晚于渲染启动时 `_stage_spout_sids` 可能是空的：`_render_job_sids`
    # 同样要能挡住引擎重复建 sender（现场就是这条路径在漏）。
    late_main = fake_spout()
    host2 = route_host(
        running=True, _out_cfg=plan(), _render_active=True,
        _render_clients={}, _render_route_frames={"main": src},
        _route_state={}, _stage_spout_sids=set(),
        _render_job_sids={"main", "dj"}, _rate_spout=0,
        _route_senders={"main": {"spout": late_main},
                        "logo": {"spout": fake_spout()}},
        _route_hb_t=perf_counter(),
    )
    host2._route_fail = lambda *a, **k: None
    host2._close_route_spout = MethodType(AutoVJEngine._close_route_spout, host2)
    AutoVJEngine._send_multi_routes(host2)
    assert late_main.frames == []
    assert host2._route_senders["main"]["spout"] is None


def test_render_tick_captures_main_frame_when_split_needs_it(monkeypatch):
    """主屏 display=0（原生接管）时，只要切分屏路由还要画面，主屏就必须 capture。"""
    cfg = plan()
    cfg["screens"][0]["display"] = 0                  # 主屏上「显示器 1 全屏」
    cfg["screens"][1]["display"] = -2
    submitted = []
    host = _render_tick_host(monkeypatch, cfg, submitted,
                            _stage_spout_sids={"main", "dj"},
                            _render_job_sids={"main", "dj"})

    assert AutoVJEngine._render_proc_tick(host, {}) is True
    by_sid = {s["sid"]: s for s in submitted}
    assert by_sid["main"]["display"] is True
    assert by_sid["main"]["capture"] is True           # ★ 回归点：以前是 False
    assert by_sid["dj"]["capture"] is True             # 独立屏未上屏 ⇒ 仍回传


def test_render_tick_spares_native_main_capture_without_consumers(monkeypatch):
    """没有任何引擎侧消费者时，原生主屏仍不回传整帧（保留原省读回优化）。"""
    cfg = plan()
    cfg["screens"][0]["display"] = 0
    cfg["screens"][2]["spout"] = False                 # 切分屏不发路由
    submitted = []
    host = _render_tick_host(
        monkeypatch, cfg, submitted,
        _stage_spout_sids={"main", "dj"}, _render_job_sids={"main", "dj"},
        _route_specs=lambda: [("main", "main", "EasyRealityAutoVJ", True, False),
                              ("dj", "independent", "dj", True, False),
                              ("logo", "split", "logo", False, False)])

    assert AutoVJEngine._render_proc_tick(host, {}) is True
    by_sid = {s["sid"]: s for s in submitted}
    assert by_sid["main"]["display"] is True
    assert by_sid["main"]["capture"] is False          # 原生窗直接上屏，省一次读回
    assert by_sid["dj"]["capture"] is True
