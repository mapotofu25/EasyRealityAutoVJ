"""In-lock frame stages. The engine owns the lock and the live state.

Each stage sees the same audio snapshot. No stage dispatches a render or
publishes a frame. Callbacks keep timing and audio policy independent of Qt.
"""
import math
import os
import time

import output_model
from layer_policy import (effect_target, layer_solo_on_screen,
                          layer_visible_on_any_screen,
                          layer_visible_on_screen, routed_layer_ids,
                          screen_has_solo)


def begin(self):
    self._ptrace = []
    self._seg_reset()
    _ffx_act = self._frame_fx_active()
    if getattr(self, "_frame_fx_pending_seq", None) is not None:
        self._frame_fx_collect()
    if not _ffx_act:
        self._frame_fx_ready = None
    # ★ 2026-11-29（用户：「每次自动图层切素材都掉一下帧」）：
    #   段落边界/小节线时往往 2~3 个自动层在**同一帧**一起切，一帧里连开
    #   三个解码器 + 三组过渡，尖峰能到 200ms 以上，GUI 跟着卡掉 3~6 帧。
    #   这里每个 tick 只放行 1 次真正的图层切换，其余排队到后续 tick（约
    #   1~2 帧后），把一次尖峰摊平成两三次小抖动，画面基本看不出。
    self._sw_budget = 1
    self._sw_budget_on = True
    # ★ 2026-11-25：本 tick 的「输出快照」令牌 —— NDI/Spout 共用同一张
    #   QImage 快照（见 `_get_output_snapshot`），每 tick 失效一次。
    self._out_snap_token = object()
    self._out_snap_cache = None
    try:
        self._hidden_sids = self._hidden_screen_ids()
    except Exception:                                      # noqa: BLE001
        self._hidden_sids = set()
    # 仅在全屏输出窗完全覆盖 GUI 时将引擎线程提升至 ABOVE_NORMAL (1)；
    # 主界面可见时保持 NORMAL (0)，避免引擎线程优先级高于 GUI 主线程导致
    # 主线程饥饿及 time.sleep(0) 礼让失效。可通过 AUTOVJ_ENGINE_PRIO 显式覆写。
    try:
        if bool(getattr(self, "running", False)):
            _env_prio = os.environ.get("AUTOVJ_ENGINE_PRIO")
            _want_prio = None
            if _env_prio is not None and _env_prio.strip() != "":
                try:
                    _want_prio = int(_env_prio.strip())
                except ValueError:
                    _want_prio = None
            if _want_prio is None:
                _want_prio = 1 if bool(getattr(self, "_gui_covered", False)) else 0
        else:
            _want_prio = 0
        _prev_prio = getattr(self, "_last_engine_prio", getattr(self, "_thread_prio", 0))
        if _prev_prio is None or int(_want_prio) != int(_prev_prio):
            from output_thread_priority import set_current_priority
            set_current_priority(int(_want_prio))
            self._last_engine_prio = int(_want_prio)
            self._thread_prio = int(_want_prio)
    except Exception:                                      # noqa: BLE001
        pass


def read_inputs(self, _snap_has_sound):
    self._phase_set("tick")
    _prof_m = bool(os.environ.get("AUTOVJ_RENDER_PROFILE"))
    _snap_try = getattr(self.audio, "snapshot_try", None)
    snap = _snap_try() if _snap_try is not None else None
    if snap is None:
        snap = getattr(self, "_last_audio_snap", None)
        if snap is None:
            snap = self.audio.snapshot()
    self._last_audio_snap = snap
    if _prof_m:
        self._ptrace.append(("p_snap", time.perf_counter()))
    # ★ 倍频修正：把原始 BPM 折算到常用范围（÷2 / ×2），只改数值不接管拍位。
    snap = self._octave_snapshot(snap)
    if _prof_m:
        self._ptrace.append(("p_oct", time.perf_counter()))
    self._apply_beat_sync(snap)
    dj_clock = getattr(self, "dj_clock", None)
    if dj_clock is not None:
        dj_clock.merge(snap)
    # 换歌保护：song id 变化后的短暂窗口内只允许段落路径做一次换池/切换。
    # 否则拍位重置、旧排期与段落切换会在同一秒各切一刀，两层解码器被连续
    # 冷启动/叠多层过渡，切歌瞬间就会掉到很低的帧率。
    _song_guard = self._song_guard_tick(snap)
    if not _song_guard:
        self._drain_deferred_switches()
    if _prof_m:
        self._ptrace.append(("p_guard", time.perf_counter()))
    if snap.get("dj_active") and not self.pause_auto and not self.manual_switch_mode():
        self._dj_gain = snap.get("dj_gain", 1.0)
    else:
        self._dj_gain = 1.0
    self._sync_media_availability()
    if _prof_m:
        self._ptrace.append(("p_media", time.perf_counter()))
    # ★★★ 2026-11-12（用户：没声音待机仍有 25~35% CPU）：
    #   运行中但长时间无音频时，播放器仍在按源帧率解码、5 屏整合/Spout/GUI
    #   仍按 30fps 跑。这里进入"静音待机"：解码/合成/GUI 全部降到
    #   `perf.silent_standby_fps`（默认 2fps），并且不激活任何播放器。
    #   音频一回来下一 tick 就恢复，画面停在上一次合成帧。
    try:
        _sil = float(snap.get("silent_sec", 0.0) or 0.0)
    except (TypeError, ValueError):
        _sil = 0.0
    try:
        _perf = self.cfg["perf"] or {}
        _ss_sec = float(_perf.get("silent_standby_sec", 8.0) or 8.0)
        _ss_lvl = float(_perf.get("silent_standby_level", 0.002) or 0.002)
    except (TypeError, ValueError, KeyError):
        _ss_sec, _ss_lvl = 8.0, 0.002
    # `silent_sec` 在采集线程停住/零块时可能不增长（实测卡在 4.3s），
    # 所以引擎侧再用挂钟累计“连续低电平”时长，作为第二判据。
    _now_s = time.perf_counter()
    _ss_db = 20.0 * math.log10(max(1e-5, _ss_lvl))
    if not _snap_has_sound(snap, _ss_db, max(0.0, _ss_lvl)):
        if self._silent_low_since <= 0.0:
            self._silent_low_since = _now_s
    else:
        self._silent_low_since = 0.0
    _low_dur = (_now_s - self._silent_low_since) if self._silent_low_since > 0.0 else 0.0
    self._silent_standby = bool(
        self.running and not self.freeze and not self.blackout
        and not str(snap.get("error", "") or "")
        and max(_sil, _low_dur) >= max(2.0, _ss_sec))
    # ★★ 2026-11-17（用户：Kv 图层淡入时画面掉帧）：
    #   Kv 的淡入/淡出只有 1.5s，而静音待机把引擎降到 2fps ⇒ 整段淡入只有
    #   3 帧，看起来就是"一卡一卡"。这里在 Kv **正在或即将**过渡时禁止进待机
    #   （只在过渡那一两秒保持正常帧率，静音待机的省 CPU 目的不受影响）。
    try:
        self._kv_anim = bool(self._kv_transition_pending())
    except Exception:                                      # noqa: BLE001
        self._kv_anim = False
    if self._kv_anim or snap.get("dj_active"):
        self._silent_standby = False
    self._auto_fps_tick()
    if _prof_m:
        self._ptrace.append(("p_fps", time.perf_counter()))
    return snap, _song_guard, _prof_m


def select_layers(self, snap, _song_guard, _prof_m, content_speed):
    # ★ 「无声音时隐藏本层」0.5s 防抖：**必须在本帧任何读取 silent 的代码之前**算一次，
    #   写入 `self._silent_now_debounced`；`hide_silent`（合成 `_compose`）与
    #   `pause_silent`（下方活跃标记）两处都读它，保证同帧判据一致。
    #   冻结时早退（上面）⇒ 不推进防抖计时；解冻后 dt 被 `_silent_hide_tick` 钳到 0.5，
    #   状态不会被一个巨大 dt 瞬间跨过去（与 `_kv_tick` 同策略）。
    self._silent_hide_tick(snap)
    if _prof_m:
        self._ptrace.append(("p_hide", time.perf_counter()))
    # 注意：输出/预览始终实时渲染（不受开始-停止影响）；停止只停止"自动切换"

    beat_event = snap["beat_count"] != self._last_beat_count
    self._last_bar_count = snap["bar_count"]
    self._last_beat_count = snap["beat_count"]

    # 长静音（>3s，跟音频侧的"换歌"判据一致）后手动重定义的小节头失效：
    # 换歌了，用户手动对齐的相位不再代表新歌的小节线，交回给音频识别的 downbeat。
    if self._bar_off_user is not None and snap.get("silent_sec", 0.0) > 3.0:
        self._bar_off_user = None
        self._beat_sync_pinned = False
        self._next_due = None

    # 静音待机：没有音频时不推进自动换素材/模式/Kv，避免不断打开新播放器
    # （即使它们随后被挂起，开容器+解首帧也会造成 CPU 尖峰）。
    _standby = bool(getattr(self, "_silent_standby", False))
    # 行为模式：每秒评估一次（自动打分或手动强制）
    if self.running and not _standby:
        self._update_mode(snap)
    if _prof_m:
        self._ptrace.append(("p_mode", time.perf_counter()))

    # 自动匹配：曲风变化时重算自动图层素材池
    if not _standby:
        self._refresh_auto_layers(snap)
    if _prof_m:
        self._ptrace.append(("p_pool", time.perf_counter()))

    # ★ 2026-10-25「手动切换素材」：**一次性关掉本帧所有自动切换入口**。
    #   为什么用同一个布尔而不是各分支各写一遍：切换入口一共 3 个
    #   （能量跨档 / 按拍位 / 逐拍交替），漏掉任何一个都会变成
    #   "选了手动却还在偷偷换素材"。`pause_auto`（热键 P）语义相同，天然合并。
    #   ⚠ 这里**不能**顺带 gating 下面这些：Kv 待机层（_kv_tick，静音进出）、
    #     码表（_cuesheet_tick，跟拍驱动）、自愈看门狗 —— 它们与"自动换素材"无关。
    _no_auto_switch = (self.pause_auto or self.manual_switch_mode()
                       or snap.get("dj_action") in ("fade", "hold"))

    # 能量跨档即时切换：能量从高/低跨过阈值（带防抖）时立即换素材动态档，
    # 不等到下一个拍位切换点（否则能量变了十几秒素材动态还换不过来）。
    if (self.running and not _no_auto_switch and not _standby and not _song_guard
            and self.mode != "beat"):
        self._energy_tier_switch(snap)

    # BPM 速度同步
    # ★★★ 2026-11-02（用户直播：「200+ BPM 的歌，素材速度没跟上来、很慢」）：
    #   **认到歌时优先用库内 BPM**，而不是拍钟那个实时估计值。
    #   为什么：库内 BPM 是离线整曲细扫（`audio_engine` 自己的注释写着
    #   "比实时自相关准一个量级"），而实时值可能**卡在上一首**——
    #   现场取证见 `_bpm_relock_after_veto`：14 分钟里 `bpm=133.5` 一条没变，
    #   200BPM 那首的素材因此跑 `133.5/128 = 1.04×` 而不是 `1.56×`（慢 1.5 倍），
    #   切换间隔也被拖成 10.8s（应 7.2s）。用户看到的"素材速度没跟上来"就是这个。
    #   ⚠ 只在 `lib_bpm > 0`（= 认到歌且库里有 BPM）时换基准；
    #     没认到歌时逐值同改前（仍走 `snap["bpm"]`）。
    speed = content_speed(snap, bool(self.cfg["auto"].get("bpm_speed_sync")))
    try:
        # 逐屏「视频速度跟随音乐」：缓存开/关两种基础倍速，按图层所在屏幕取用。
        self._tick_speed_bpmsync = {True: content_speed(snap, True),
                                    False: content_speed(snap, False)}
    except Exception:                                          # noqa: BLE001
        self._tick_speed_bpmsync = None

    # 非逐拍模式的按拍位切换
    if (self.running and not _no_auto_switch and not _standby and not _song_guard
            and self.mode != "beat"):
        self._auto_switch_tick(snap)
    if _prof_m:
        self._ptrace.append(("p_auto", time.perf_counter()))

    # 逐拍交替：独立开关（只接管前景层；只在 drop 段生效）
    if self.running and not _no_auto_switch and not _standby and not _song_guard:
        self._beat_tick(snap)
    if _prof_m:
        self._ptrace.append(("p_beat", time.perf_counter()))

    # 预热：把「下一个要切的素材」提前打开容器+解首帧（切到时零延迟，见 warm_up）
    if not getattr(self, "_silent_standby", False):
        self._process_warms(snap)
    if _prof_m:
        self._ptrace.append(("p_warm", time.perf_counter()))
    return speed, _standby


def update_kv(self, snap, _prof_m):
    # Kv 待机层：静音切入 / 有声切出（独立于所有其它设置，不受 pause_auto 影响）
    # ★ 2026-11-12：**静音待机时也必须继续 tick** —— 它负责“没音乐时把 Kv 图
    #   淡入”。之前跟着 `_standby` 一起跳过，结果 Kv 在音乐停止时永远不显示。
    if self.running and not self.locked:
        self._kv_tick(snap)

    # 异步编码探测发现当前素材其实是 DXV 时，把临时软解播放器升级为 GPU 播放器
    try:
        self._upgrade_soft_players()
    except Exception:
        pass
    if _prof_m:
        self._ptrace.append(("p_kv", time.perf_counter()))


def update_players(self, snap, speed, _standby):
    # 视频速度 + 活跃标记（两阶段跨层聚合，确保多屏共享同一解码器时，
    # 隐藏/非输出层绝不会把另一可见屏正在播的解码器误挂起）。
    # ★ 静音判据统一读防抖结果（`_tick_locked` 开头 `_silent_hide_tick` 已算好）：
    #   与 `_compose` 里的 `hide_silent` 同帧同值，避免 hide 和 pause 的时机不一致。
    silent_now = self._silent_now_debounced
    out_ids = self._output_layer_ids()
    all_ids = [str(getattr(l, "lid", "")) for l in self.layers]
    _plan = getattr(self, "_out_cfg", None)
    _main_scr = None
    try:
        if not _plan:
            _active = output_model.active_config(getattr(self, "cfg", {}))
            _main_scr = output_model.main_screen(_active) if _active else None
    except Exception:                                          # noqa: BLE001
        _main_scr = None
    _screen_sync = []
    _main_sync = None
    try:
        if _plan:
            _hidden = set(getattr(self, "_hidden_sids", None) or ())
            for _scr in (_plan.get("screens") or []):
                if not isinstance(_scr, dict):
                    continue
                if str(_scr.get("type") or "") not in ("main", "independent"):
                    continue
                if _scr.get("include", True) is False:
                    continue
                if str(_scr.get("id") or "") in _hidden:
                    continue
                _ids = set(routed_layer_ids(_plan, _scr, all_ids))
                _eff = output_model.effective_params(getattr(self, "cfg", {}), _scr)
                _screen_sync.append(
                    (_scr, _ids, bool(((_eff.get("auto") or {}).get(
                        "bpm_speed_sync", True)))))
        else:
            # 普通演出台（未启用多屏）面板编辑的是全局值，引擎也必须读全局。
            _main_sync = bool((self.cfg.get("auto") or {}).get(
                "bpm_speed_sync", True))
    except Exception:                                          # noqa: BLE001
        _screen_sync, _main_sync = [], None
    _spd_map = getattr(self, "_tick_speed_bpmsync", None)
    _sync_shared = getattr(self, "_sync_shared_player_key", None)
    players_by_id = {}
    want_active = {}
    active_speed = {}
    for lay in self.layers:
        if callable(_sync_shared):
            try:
                _sync_shared(lay)
            except Exception:                                  # noqa: BLE001
                pass
        # ★★ 活跃标记必须按**身份**遍历 `cache ∪ {lay.player, lay.prev_player}`，
        #   不能只遍历 `lay.cache`：`lay.player` 并不保证在缓存里。
        # 按屏显隐：任一屏可见（单屏模式看主屏）就保持解码器活跃。
        try:
            vis_any = (layer_visible_on_any_screen(_plan, lay, all_ids)
                       if _plan else layer_visible_on_screen(_main_scr, lay))
        except Exception:                                      # noqa: BLE001
            vis_any = bool(getattr(lay, "visible", True))
        # Hidden layers cannot finish a transition in compose. Release their decoders here.
        if not vis_any:
            try:
                lay.trans_active = False
            except Exception:
                pass
        vis_now = (vis_any
                   or bool(getattr(lay, "trans_active", False)))
        # 不在这份输出配置里的层（单屏下属于其他屏幕）既不合成也不解码。
        if str(getattr(lay, "lid", "")) not in out_ids:
            vis_now = False
        try:
            _op_now = float(getattr(lay, "opacity", 1.0) or 0.0)
        except (TypeError, ValueError):
            _op_now = 1.0
        if _op_now <= 0.002:
            vis_now = False
        if effect_target(lay) and getattr(lay, "hide_silent", False) and silent_now:
            vis_now = False
        # 逐屏「视频速度跟随音乐」：取本层可见屏幕的生效设置；多屏共用同一层时
        # 任一可见屏开启即跟随（单解码器无法同时用两种速度）。
        _lay_sync = None
        if _screen_sync:
            _lid = str(getattr(lay, "lid", "") or "")
            _vals = []
            for _sc, _ids, _s in _screen_sync:
                if _lid not in _ids or _op_now <= 0.002:
                    continue
                if not layer_visible_on_screen(_sc, lay):
                    continue
                _stack = [ls for ls in self.layers
                          if str(getattr(ls, "lid", "") or "") in _ids]
                if screen_has_solo(_sc, _stack) and not layer_solo_on_screen(_sc, lay):
                    continue
                _vals.append(bool(_s))
            if _vals:
                _lay_sync = any(_vals)
        if _lay_sync is None:
            _lay_sync = (_main_sync if _main_sync is not None
                         else bool(self.cfg["auto"].get("bpm_speed_sync", True)))
        _base_speed = (_spd_map.get(bool(_lay_sync), speed)
                       if isinstance(_spd_map, dict) else speed)
        # Kv 待机层不受 BPM 速度同步影响（保持原速播放）
        lsp = 1.0 if getattr(lay, "is_kv", False) else _base_speed
        lay_speed = max(0.1, min(4.0, lsp * float(getattr(lay, "speed", 1.0) or 1.0)))
        seen_in_lay = set()
        for p in list((getattr(lay, "cache", None) or {}).values()) + [lay.player, lay.prev_player]:
            if p is None:
                continue
            pid = id(p)
            if pid in seen_in_lay:
                continue
            seen_in_lay.add(pid)
            players_by_id[pid] = p
            # Previous clip stays on its last frame during fade; decoding it
            # too would put 4 streams through the single GPU worker.
            active = (p is lay.player and vis_now
                      and not getattr(self, "blackout", False)
                      and (not getattr(self, "_silent_standby", False)
                           or (getattr(lay, "is_kv", False)
                               and float(getattr(lay, "kv_on", 0.0) or 0.0) > 0.01)))
            # 静音时暂停：保持当前画面不动（解码线程挂起，最后一帧仍在显示）
            # 仅在 VJ 运行中生效；停止时预览要保持实时，不能挂起
            if active and effect_target(lay) and lay.pause_silent and silent_now and self.running:
                active = False
            want_active[pid] = want_active.get(pid, False) or active
            if active and pid not in active_speed:
                active_speed[pid] = lay_speed

    # 第二阶段：每个去重后的播放器只调用 1 次 set_active，活跃时调用 1 次 set_speed。
    for pid, p in players_by_id.items():
        act = bool(want_active.get(pid, False))
        try:
            p.set_active(act)
        except Exception:
            pass
        if act:
            try:
                p.set_speed(active_speed[pid])
            except Exception:
                pass

    # ★ 卡帧看门狗：活跃播放器超过 `_STALL_SECS` 没有新帧 ⇒ 关掉、从缓存摘除、重建。
    #   共享解码器在 `_replace_shared_player` 内原子替换所有引用层，避免同帧重复自愈。
    if _standby:
        for lay in self.layers:
            lay._silent_inactive_since = 0.0
            lay._silent_noframe_since = 0.0
    else:
        healed_stalled_pids = set()
        for lay in self.layers:
            cur_p = getattr(lay, "player", None)
            pid = id(cur_p) if cur_p is not None else None
            if pid is None or pid not in healed_stalled_pids:
                self._heal_stalled(lay)
                if pid is not None and getattr(lay, "player", None) is not cur_p:
                    healed_stalled_pids.add(pid)
            # ★ 静默冻帧兜底：`_heal_stalled` 看不见的那几类（player 不在缓存 ⇒ 永不被激活 /
            #   player is None / 有帧前就 ended）在这里恢复并留下日志，避免"画面冻住而日志沉默"。
            #   传 `snap` 供"无帧封顶后跳到下一个素材"复用 `_candidate_indices`。
            self._heal_silent(lay, snap)

    # ★ 每层健康快照（每秒 1 行，只在 running 时）—— 卡了能直接回看那一刻每层状态。
    self._health_tick()


def advance_sections(self, snap, _prof_m, apply_position):
    # 码表：先把「本帧拍位」解释成「每个码表图层该显示什么」（**只算，不画**）。
    # · 没有码表图层时直接返回（实测 0.41µs/帧，见 tools/cue_tick_test.py）；
    # · 内部异常已被吞掉（清空本帧 + 限流记日志），绝不影响下面的合成。
    self._dj_loop_active = bool(snap.get("dj_loop"))
    if not apply_position(self, snap):
        if _prof_m:
            self._ptrace.append(("p_dj", time.perf_counter()))
        self._cue_auto_position()
    if _prof_m:
        self._ptrace.append(("p_cue", time.perf_counter()))
    # ★ 2026-10-28（能量段落）：按曲库预设的段落表推进档位。
    #   必须放在 `_cue_auto_position()` **之后** —— 它要先有可信的原曲秒。
    #   改到前面会让段落判定永远晚 0.2s（用的是上一次的位置）。
    self._phase_set("section")
    if snap.get("dj_action") not in ("hold", "fade"):
        self._section_tick(snap)
        self._cuesheet_tick(snap)
    else:
        self._dip_gain = None


def _song_beats(self, sid, pos, end):
    # Positions and grid lengths are both in original seconds. Do not apply DJ pitch.
    grid = (getattr(self, "_song_grid_lookup", None) or {}).get(sid) or {}
    bl = float(grid.get("beat_len") or getattr(self, "_sec_grid_bl", 0.) or 0.)
    beats = 0.
    for segment in grid.get("segments") or ():
        start = float(segment["t0"])
        if start >= end:
            break
        if start > pos:
            if not math.isfinite(bl) or bl <= 0:
                return None
            beats += (start - pos) / bl
            pos = start
        bl = float(segment.get("beat_len") or bl)
    if not math.isfinite(bl) or bl <= 0:
        return None
    beats += (end - pos) / bl
    return beats


def jump_break_beats(self, sid, rows, i):
    """An independent short Break before a high Drop, never a Drop intro."""
    if not 0 < i < len(rows) - 1:
        return None
    prev, row, nxt = rows[i-1:i+2]
    if (row.get("type") != "break" or prev.get("type") != "build"
            or row.get("tier") not in ("low", "mid")
            or nxt.get("type") != "drop" or nxt.get("tier") != "high"
            or nxt.get("dip_beats") == 8):
        return None
    try:
        length = _song_beats(self, sid, float(row["t0"]), float(row["t1"]))
        # Allow rounded section timestamps, not a different phrase length.
        if length is not None and min(abs(length - 8), abs(length - 16)) <= .125:
            return length
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        # Invalid legacy grids keep the ordinary Break policy.
        return None
    return None


def _beat_pulse(beats):
    return .65 + .35 * math.cos(math.tau * beats)


def jump_break_gain(self, sid, rows, i, pos):
    """Use the weak Drop pulse for the entire independent Break, up to the Drop."""
    if not getattr(self, "running", False) or getattr(self, "blackout", False):
        return None
    length = jump_break_beats(self, sid, rows, i)
    if length is None:
        return None
    start = float(rows[i]["t0"])
    if not start <= pos < float(rows[i]["t1"]):
        return None
    elapsed = _song_beats(self, sid, start, pos)
    if elapsed is None or not 0 <= elapsed < length:
        return None
    return _beat_pulse(elapsed)


def drop_dip_gain(self, sid, row, pos):
    """One smooth opacity pulse per original song beat, independent of output FPS."""
    if (row.get("type") != "drop" or row.get("dip_beats") != 8
            or not getattr(self, "running", False) or getattr(self, "blackout", False)):
        return None
    try:
        start = float(row["t0"])
        if not start <= pos < float(row["t1"]):
            return None
        beats = _song_beats(self, sid, start, pos)
        if beats is None:
            return None
        if 0 <= beats < 8 - 1e-9:
            return _beat_pulse(beats)
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        pass
    return None


def section_countdown(self, snap):
    """Original-song beats to the next section, independent of clip scheduling."""
    if snap.get("dj_loop") or snap.get("dj_action") in ("hold", "fade"):
        return None
    info = getattr(self, "_sec_info", None)
    if not isinstance(info, dict) or info.get("state") != "ok":
        return None
    try:
        sid = info["sid"]
        if sid < 0 or sid != self._sec_last_song_id:
            return None
        i = self._sec_idx
        if not 0 <= i < len(self._sec_list) - 1:
            return None
        pos = float(self._sec_last_sec)
        end = float(self._sec_list[i + 1]["t0"])
        if not 0 <= pos < end or not math.isfinite(end):
            return None

        beats = _song_beats(self, sid, pos, end)
        if beats is None:
            return None
        return max(1, math.ceil(beats - 1e-9))
    except (AttributeError, KeyError, IndexError, TypeError, ValueError, OverflowError):
        # A malformed legacy grid must not prevent publishing other UI fields.
        return None


def snapshot_ui(self, snap):
    self._phase_set("ui_snap")
    # ★ 算好「GUI 状态快照」放 `self._ui_snap`，供 GUI 无锁读取（`ui_snapshot`）。
    #   见 FINAL_REPORT P1-1：GUI 的 `_update_status`（500ms）原先把 4 个 @_locked 方法全调
    #   一遍 ⇒ 每 500ms 抢一次渲染锁，慢帧时会等满超时、界面一秒一顿。现改为引擎线程算好、
    #   GUI 只读快照。本函数此刻已持 `_tick_lock`（RLock，**可重入**）⇒ 这里再调那几个
    #   @_locked 方法不会死锁；`_beat_pos` 按时间戳重算且幂等（见其注释），额外调用不改行为。
    try:
        # ★★ 2026-11-11（用户：播放音乐多屏输出时界面/预览非常卡）：
        #   `ui_snap` 里的 switch/phrase/grid 计算每帧都做，且现场 stall 日志
        #   978/991 次都停在 `阶段=ui_snap`。HUD 本身 500ms 才刷新一次，
        #   这里降到 10Hz（0.1s）已经足够，渲染线程每帧省下这组计算/锁竞争。
        _now_ui = time.perf_counter()
        if (not self._ui_snap
                or (_now_ui - float(getattr(self, "_ui_calc_t", 0.0) or 0.0)) >= 0.1):
            _ui = {"switch_cd": self.switch_countdown(snap),
                   # 引擎 tick 实测（供输出侧 [OUT] 卡顿日志关联）
                   "section_cd": section_countdown(self, snap),
                   "build_up_cd": getattr(self, "_bu_countdown", None),
                   "tick_ms": round(float(getattr(self, "_tick_ms", 0.0) or 0.0), 1),
                   "tick_gap_ms": round(float(getattr(self, "_tick_gap_ms", 0.0) or 0.0), 1),
                   # ★ 2026-11-06：告诉 HUD 这次是"段落接管"（用段落措辞）还是"按拍"
                   "switch_kind": getattr(self, "_due_kind", None),
                   # ★ 2026-11-06：当前段落名（设置页「当前节奏」直接显示"跟随段落「X」"）
                   "sec_name": str((getattr(self, "_sec_info", None) or {}).get("name") or ""),
                   "phrase_cd": self.phrase_countdown(snap),
                   "grid_view": self.beat_grid_view(snap),
                   # ★ T05②：当前段/多锚（有分段/多锚才有值，否则 None ⇒ HUD 一字不变）
                   "grid_seg": self.grid_segment_info(snap)}
            # ★★ 2026-11-11：`next_clips` 功能已随「下一个素材」开关一起删除，
            #   不再为 10 个图层每 0.25s 调 `next_clip_for()`（现场 ui_snap 205ms 的元凶）。
            _ui["next_clips"] = {}
            # Publish the selected clock, without passing any deck metadata to the GUI.
            if snap.get("dj_active"):
                _ui["dj_action"] = snap.get("dj_action")
                if snap.get("dj_action") == "follow" and snap.get("bpm_locked"):
                    _ui["dj_bpm"] = snap.get("bpm")
            # ★ 倍频修正状态（GUI 读它显示「÷2 → 140.0 / 等待 BPM / 确认中」）。
            _oct = getattr(self, "_octave_status", None)
            _ui["octave"] = dict(_oct) if isinstance(_oct, dict) else {}
            self._ui_calc_t = _now_ui
            self._ui_snap = _ui          # 整体赋值（GIL 下原子）
    except Exception:
        pass
