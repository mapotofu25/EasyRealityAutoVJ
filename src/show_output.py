"""Compose once and publish through the selected output path while locked."""
import time

import numpy as np

import output_model
from build_up_fx import DEFAULT_EFFECT, FLASH_MODE, apply_strength


def prepare(self, snap):
    # 合成
    self._phase_set("compose")
    self._split_cache = {}       # ★ 性能：split 裁切按帧缓存，帧首清空
    self._overlay_cache = {}     # multi-route overlay composites rebuilt per tick
    # ★ 2026-11-26：Build Up 闪白每 tick 只算一次；GPU 渲染进程也要拿到它。
    #   以前只在 CPU 合成末尾画白，GPU 一屏一进程模式下画面由子进程出，
    #   所以“Build Up 段有切换、但不闪白”。
    self._bu_effect = None
    data = getattr(self.cfg, "data", self.cfg)
    self._bu_flash_alpha = self._build_up_flash_alpha(
        snap, data.get("build_up_effect", DEFAULT_EFFECT))
    if self._bu_flash_alpha:
        # Paint classic flash inside eligible layers as well, before compositing.
        self._bu_effect = (FLASH_MODE, 0., self._bu_flash_alpha / 255., 0., 0., 1., 0.)
        self._bu_flash_alpha = 0
    self._bu_effect = apply_strength(self._bu_effect, data)
    # ★ 多屏输出：配置变更必须先重建画布/发送端，再合成主屏（主屏分辨率可能变了）
    if self._out_cfg is not None and self._plan_rev != getattr(self, "_plan_rev_ready", -1):
        self._phase_set("output_plan")
        self._rebuild_output_plan()
        self._phase_set("compose")


def compose(self, snap):
    # ★★★ 2026-11-26：完整 GPU 场景合成（moderngl 独立上下文 + FBO + 读回）。
    #   旧 PySide GL 版会长时间持 GIL；新后端不依赖 Qt，默认启用，失败自动回退 CPU。
    _gpu_done = False
    _render_done = False
    _legacy_render_done = False
    _render_retry = float(getattr(self, "_render_retry_at", 0.0))
    if self._out_cfg is None:
        if self._legacy_gpu_enabled():
            self._phase_set("gpu_render")
            try:
                _legacy_render_done = bool(self._legacy_gpu_tick(snap))
            except Exception as _e:                        # noqa: BLE001
                self._render_note("单屏 GPU tick 异常，回退 CPU：%s" % _e)
                self._legacy_gpu_fail("tick exception")
                _legacy_render_done = False
            _render_done = _legacy_render_done
            _gpu_done = _legacy_render_done
    elif (getattr(self, "_render_active", False)
            or (_render_retry > 0 and time.perf_counter() >= _render_retry)):
        self._phase_set("gpu_render")
        try:
            _render_done = bool(self._render_proc_tick(snap))
            _gpu_done = _render_done
        except Exception as _e:                            # noqa: BLE001
            self._render_note("渲染进程 tick 异常，回退 CPU：%s" % _e)
            self._close_render_client("tick exception")
            _gpu_done = False
            _render_done = False
    if not _gpu_done and self._gpu_compose_now():
        self._phase_set("gpu_scene")
        try:
            _gpu_done = bool(self._gpu_compose_tick(snap))
        except Exception as _e:                            # noqa: BLE001
            self._gpu_stage_note("[GPU] 合成异常，回退 CPU：%s" % _e)
            _gpu_done = False
    if not _gpu_done:
        self._display_scenes = {}
    # ★ BUG-D 波1：主屏合成前先把**主屏**的生效参数挂上（有 override 才挂；
    #   没有 ⇒ None ⇒ 读全局 ⇒ 与改动前逐字等价）。
    self._cp_cfg = None
    if not _gpu_done:
        try:
            if self._out_cfg:
                _main = output_model.main_screen(self._out_cfg)
                if _main and _main.get("params"):
                    self._cp_cfg = output_model.effective_params(self.cfg, _main)
        except Exception as _e:                                # noqa: BLE001
            self._cp_cfg = None
            self._section_log("主屏参数读取失败（回落全局）：%s" % _e)
        self._compose(snap)
    # ★★★ 2026-11-11（用户：多屏预览卡 + CPU 30%+）：**复用主屏合成**。
    #   `dj` 这类 follow_main 的从屏，图层集合/尺寸和主屏完全相同，只差
    #   color / 强度参数；旧实现每帧把 10 层 + 码表**再合成一遍**（ci 8~88ms）。
    #   这里在**主屏染色之前**把未染色的主画布复制给它，后面只套它自己的
    #   颜色 LUT（~2ms），省掉整次重合成。
    #   ⚠ 仅允许 params 里只有 color/auto.intensity（postfx 关闭时）；
    #     强度脉冲沿用主屏（差异 <3%，换来一半合成开销）。
    self._reused_screens = set()
    if not _gpu_done:
        try:
            self._copy_main_for_reused_screens(snap)
        except Exception:                                      # noqa: BLE001
            self._reused_screens = set()
    # ★ 2026-11-11（用户：「操作非常卡」）：主合成/多屏合成/缩略图发布都是
    #   单次几毫秒~几十毫秒的 Qt C++ 调用，PySide 在这些调用期间**不释放 GIL**
    #   （py-spy 实测引擎线程占 GIL 54%，主线程只有 7.5%）。每个重阶段后主动
    #   让出一次 GIL，GUI 才有机会处理点击/重绘，而不是等整帧结束。
    #   `time.sleep(0)` = Sleep(0)：只让出时间片，不引入固定延时。
    try:
        if not bool(getattr(self, "_gui_covered", False)):
            time.sleep(0)
    except Exception:                                      # noqa: BLE001
        pass
    return _gpu_done, _render_done, _legacy_render_done


def apply_postfx(self, snap, _gpu_done, _legacy_render_done, _limit_mapping_rgb):
    # ★ 2026-10-28（性能）：合并成一个入口，**整帧只读回/写回一次**。
    #   原来两段各做一次 `_np_view_bgr` + `write_back_bgr`（1280×720 共 3.7 MB），
    #   实测每帧白搬 1.43 ms ≈ 4.3% 单核（用户报 5800X 30%）。
    #   顺序不变：颜色先、后处理后 —— 辉光/色差等仍吃到调色后的画面。
    # ★ 2026-11-26：段落切换 / 闪白高峰时跳过最贵的后处理链，
    #   避免 合成 + 调色 + postfx 叠加超过 33ms 造成掉帧。
    _pre_phase = str(getattr(self, "_phase", "") or "")
    _heavy_flash = self._bu_flash_alpha >= 160
    _skip_post = (_pre_phase == "section_switch")
    self._phase_set("postfx")
    # ★ 2026-11-25：GPU 输出视图接管调色 ⇒ 引擎只推进颜色状态并生成 LUT，
    #   不再对 1080p 画布做 CPU LUT（实测省 ~8ms/帧）。
    _gpu_color = bool(getattr(self, "_gpu_color_offload", False)
                      and getattr(self, "_gui_covered", False))
    self._gpu_luts = {}
    if _gpu_done:
        # GPU 合成 + LUT 已在子进程里完成；这里只补未走子进程时的闪白。
        if not _legacy_render_done and self._bu_flash_alpha:
            self._paint_build_up_flash(self.canvas, self._bu_flash_alpha)
        self._cp_cfg = None
    else:
        if self._frame_fx_active():
            _plan = None
            if _heavy_flash:
                self._gpu_lut_img = None
            else:
                try:
                    _bgr = self._apply_color(snap, bgr=None, write=False,
                                             canvas=self.canvas, advance=True,
                                             lut_only=False)
                except Exception:                      # noqa: BLE001
                    _bgr = None
                if _bgr is not None:
                    try:
                        from postprocess import write_back_bgr as _wb
                        _wb(self.canvas, _bgr)
                        _limit_mapping_rgb(getattr(self, "_out_cfg", None), self.canvas)
                    except Exception:                  # noqa: BLE001
                        pass
                if not _skip_post:
                    try:
                        _plan = self._prepare_postfx(snap, canvas=self.canvas,
                                                     state_key=None)
                    except Exception:                  # noqa: BLE001
                        _plan = None
            self._cp_cfg = None
            # 闪白由 pipeline 在特效之后叠加，保持原来的「合成→调色→特效→闪白」顺序。
            self._frame_fx_submit(
                self.canvas, None if _heavy_flash else _plan,
                flash=int(getattr(self, "_bu_flash_alpha", 0) or 0))
        else:
            if _heavy_flash:
                self._gpu_lut_img = None
            if _gpu_color:
                if not _heavy_flash:
                    self._apply_color_postfx(snap, lut_only=True)
                    try:
                        _main = output_model.main_screen(self._out_cfg) or {}
                        _msid = str(_main.get("id") or "")
                        if _msid and getattr(self, "_gpu_lut_img", None) is not None:
                            self._gpu_luts[_msid] = self._gpu_lut_img
                    except Exception:                  # noqa: BLE001
                        pass
            else:
                if not _heavy_flash:
                    self._apply_color_postfx(snap, skip_post=_skip_post)
            # ★ 2026-11-24：Build Up 闪白（主屏；多屏在 _compose_independent 后补）
            #   闪白高峰帧已经在上面跳过调色/后处理，这里只叠白。
            if (self._bu_flash_alpha
                    and not (getattr(self, "_gpu_color_offload", False)
                             and getattr(self, "_gui_covered", False))):
                self._paint_build_up_flash(self.canvas, self._bu_flash_alpha)
            self._cp_cfg = None  # ★ BUG-D：主屏这段用完就复位，别漏到别的屏


def publish(self, snap, _gpu_done, _render_done, _legacy_render_done,
            _combined_preview_due, frame_factory):
    self._phase_set("copy")
    if _render_done:
        if _legacy_render_done:
            self._legacy_gpu_publish()
            self._phase_set("spout")
            self._spout_send()
            self._phase_set("ndi")
            self._ndi_send()
        else:
            # 独立渲染进程已经上屏；这里把 480p 预览搬回 GUI，并把成品帧
            # 交给引擎里已验证的 SpoutOut/NDIOutput 发送线程。
            _single_m = str((self._out_cfg or {}).get("mode") or "multi") == "single"
            self._publish_render_preview(emit_preview=not _single_m)
            _combined_ready = _single_m and self._gpu_single_publish(snap)
            self._phase_set("routes")
            self._send_multi_routes()
            if (_combined_ready and self._gpu_frame_consumers
                    and _combined_preview_due(self, self._combined_canvas)):
                self._phase_set("gui_preview")
                try:
                    self._publish_combined_preview(self._combined_canvas)
                except Exception as e:
                    self._render_note("单路预览异常：%s" % e)
    elif self._out_cfg is not None:
        # ---- 多屏输出 ----
        mode = str(self._out_cfg.get("mode") or "multi")
        if mode == "single":
            self._phase_set("copy_indep")
            # ★ BUG-B（2026-11-10）：单路下**必须先合成独立屏**，否则
            #   `_build_combined()` 通过 `_route_frame()` 取到的独立屏画布
            #   只有 `_rebuild_output_plan()` 里的一次 clear ⇒ 预览里永远黑。
            #   顺序不能反：切分屏的源可能就是独立屏。
            #   每屏 color/postfx 已在 `_compose_independent()` 里各套一次（B2）。
            if not _gpu_done:
                self._compose_independent(snap)
            if _gpu_done or not (getattr(self, "_gpu_color_offload", False)
                                 and getattr(self, "_gui_covered", False)):
                self._paint_screen_flashes(getattr(self, "_bu_flash_alpha", 0))
            self._phase_set("copy_comb")
            self._build_combined(snap)
            try:
                time.sleep(0)      # 5 屏拼接后主动让 GIL，避免主线程停顿
            except Exception:                                  # noqa: BLE001
                pass
        else:
            if not _gpu_done:
                self._compose_independent(snap)
            if _gpu_done or not (getattr(self, "_gpu_color_offload", False)
                                 and getattr(self, "_gui_covered", False)):
                self._paint_screen_flashes(getattr(self, "_bu_flash_alpha", 0))
            self._phase_set("copy_comb")
        self._phase_set("copy_pub")
        self._publish_multi_frame()
        try:
            time.sleep(0)
        except Exception:                                  # noqa: BLE001
            pass
        self._phase_set("routes")
        self._send_multi_routes()
        try:
            time.sleep(0)          # 路由发送后让出时间片（Spout/NDI 入队也是 Python 侧拷贝）
        except Exception:                                      # noqa: BLE001
            pass
    else:
        # ---- 旧的单路输出（没有配置时保持原逻辑）----
        if self._frame_fx_active():
            # 发布上一 tick 的异步后处理结果（独立 QImage，可同时给
            # GUI 输出窗、预览和 Spout/NDI 复用，不再整帧拷贝）。
            frame = getattr(self, "_frame_fx_ready", None)
            _primed = False
            if frame is None:
                seq = getattr(self, "_frame_fx_pending_seq", None)
                if seq is not None and self._frame_fx_pipe is not None:
                    try:
                        frame = self._frame_fx_pipe.collect(seq, timeout=0.25)
                    except Exception:                      # noqa: BLE001
                        frame = None
                    self._frame_fx_pending_seq = None
                _primed = False
            else:
                _primed = True
            self._frame_fx_ready = None
            if frame is None:
                try:
                    frame = self.canvas.copy()
                except Exception:                          # noqa: BLE001
                    frame = None
            if frame is not None:
                self._out_snap_cache = (
                    getattr(self, "_out_snap_token", None), self.canvas, frame)
                if self._gpu_frame_consumers:
                    self._latest_frame = frame
                    self._latest_output_frame = (frame if self._single_out_full
                                                 else None)
                    self._frame_seq += 1
                    self.frame_ready.emit(self._frame_seq)
                if not _primed:
                    # First frame / after flush: re-arm so the next tick
                    # already has the previous result to publish.
                    self._frame_fx_submit(
                        self.canvas,
                        getattr(self, "_frame_fx_last_plan", None),
                        flash=getattr(self, "_frame_fx_last_flash", 0))
        elif self._gpu_frame_consumers:
            # 深拷贝一帧再发射：GUI 只读这份独立数据，worker 不再碰它，彻底消除跨线程抢画布竞态
            # ★ 没有 GUI/输出窗口消费者时（预览关闭且独立输出窗口隐藏），这次整帧拷贝
            #   和跨线程信号是纯浪费；Spout/NDI 直接读 canvas，不需要它。
            w, h = self.canvas.width(), self.canvas.height()
            frame = frame_factory(w, h, self.canvas.format())
            # ★ 2026-10-19 性能：**删掉整幅清零**。下面紧接着就对整幅做 copy，
            #   这次 fill(0) 是纯浪费 —— 实测 1080p 3.33ms/帧、4K 18.03ms/帧（同内容 memcpy 仅 0.64ms）。
            #   这里故意不清零，别以为漏了又加回来。
            try:
                np.copyto(np.frombuffer(frame.bits(), np.uint8, frame.sizeInBytes()),
                          np.frombuffer(self.canvas.constBits(), np.uint8, self.canvas.sizeInBytes()))
            except Exception:
                frame = self.canvas.copy()
            # ★ 只保留最新帧 + 投递一个轻量序号：队列里再也不会堆 8MB 的图
            self._latest_frame = frame
            # ★ 2026-11-29（单屏模式收敛后的回归）：legacy 单路下画布本身就是
            #   “满尺寸输出帧”，必须同步给 `_latest_output_frame`。以前只有
            #   渲染子进程分支（`_publish_gui_frame`）会写它，单屏模式下输出窗
            #   `latest_output_frame()` 恒为 None ⇒ 窗口一直是黑的（v1.3 老逻辑
            #   里没有 `_single_out_full`/`_latest_output_frame` 这套）。 
            if self._single_out_full:
                # 直接引用即可：`frame` 是本 tick 新建的独立副本（不再是共享内存
                # 缓冲），引擎下一 tick 会新建另一张，绝不会原地改写它 ⇒ 少一次
                # 1080p 全帧拷贝（约 8MB/帧）。
                self._latest_output_frame = frame
            else:
                self._latest_output_frame = None
            self._frame_seq += 1
            self.frame_ready.emit(self._frame_seq)
        # ★ 2026-11-08（用户：显示器输出码表演出仍掉帧）：把 "copy" 拆开记录。
        #   `copy` 同时覆盖帧拷贝 / Spout 入队 / NDI 发送，现场 `阶段=copy` 无法定位；
        #   Spout 发送线程的 sendImage 有可能偶发持 GIL ⇒ 单独标成 spout/ndi 便于取证。
        self._phase_set("spout")
        self._spout_send()
        self._phase_set("ndi")
        self._ndi_send()
