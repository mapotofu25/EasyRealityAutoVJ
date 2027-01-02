# -*- coding: utf-8 -*-
"""全局/分屏参数同步与显示输出路由（显示器/Spout/NDI）控制器。

从 `ui_main.MainWindow` 拆出的组合控制器：通过 `self._mw` 协调引擎参数、
面板控件回填及多输出窗口帧调度，并通过 `_msgbox()` 保持测试 monkeypatch 兼容。
"""
import os
import sys
import time

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QComboBox, QDialog, QLabel, QMessageBox, QVBoxLayout

from config import DEFAULT_NDI_NAME, DEFAULT_SPOUT_NAME
from engine import SWITCH_MANUAL, SWITCH_MODES
from i18n import T, Tf, tr
from output_window import OutputWindow
from ui_widgets import _probe_spout_once, _probe_spout_async, _spout_probe_cached


def _msgbox():
    """动态解析当前 ui_main.QMessageBox，确保 selftest 的 monkeypatch 仍可生效。"""
    mod = sys.modules.get("ui_main")
    return getattr(mod, "QMessageBox", QMessageBox) if mod is not None else QMessageBox


class SettingsOutputController:
    """封装参数迁移与 UI 同步、GPU/后处理切换、以及显示器/Spout/NDI 输出控制。"""

    def __init__(self, mw):
        self._mw = mw

    def _multi_ui_active(self):
        """当前是否真的处于“多屏输出”状态（关闭后不能再用隐藏屏幕参数）。

        不能只看 `output_studio` 是否存在：它一旦建过就不会销毁，关闭多屏后仍留着
        上一次的 `selected_id`。普通演出台必须写全局配置。
        """
        _mw = self._mw
        try:
            return bool((_mw.cfg.data.get("output") or {}).get("multi_enabled", False))
        except Exception:                                      # noqa: BLE001
            return False

    def _migrate_main_screen_params_to_global(self):
        """Merge legacy main-screen params into globals while preserving per-screen keys.

        Per-screen keys allowed on the main screen in multi mode:
        auto.bpm_speed_sync and postfx.effects.spectrum.*
        """
        _mw = self._mw
        try:
            import output_model as _om
            cfg = _om.active_config(_mw.cfg.data)
            main = _om.main_screen(cfg)
            if main is None:
                return
            p = main.get("params") or {}
            if not isinstance(p, dict) or not p:
                if "params" in main:
                    main["params"] = {}
                return
            keep = {}
            for sec, val in p.items():
                if not isinstance(val, dict):
                    try:
                        _mw.cfg[sec] = val
                    except Exception:                          # noqa: BLE001
                        pass
                    continue
                if sec == "postfx":
                    pv = dict(val)
                    effects = pv.get("effects")
                    if isinstance(effects, dict):
                        effects = dict(effects)
                        if "spectrum" in effects:
                            sp = effects.pop("spectrum")
                            if isinstance(sp, dict) and sp:
                                keep.setdefault("postfx", {}).setdefault(
                                    "effects", {})["spectrum"] = dict(sp)
                        if effects:
                            pv["effects"] = effects
                        else:
                            pv.pop("effects", None)
                    for k, v in pv.items():
                        if k == "effects" and isinstance(v, dict):
                            dst = _mw.cfg["postfx"].setdefault("effects", {})
                            for ek, ev in v.items():
                                if isinstance(ev, dict):
                                    dst.setdefault(ek, {}).update(ev)
                                else:
                                    dst[ek] = ev
                        else:
                            _mw.cfg["postfx"][k] = v
                elif sec == "auto":
                    pv = dict(val)
                    if "bpm_speed_sync" in pv:
                        keep.setdefault("auto", {})["bpm_speed_sync"] = pv.pop(
                            "bpm_speed_sync")
                    if pv:
                        try:
                            _mw.cfg["auto"].update(pv)
                        except Exception:                      # noqa: BLE001
                            pass
                else:
                    try:
                        _mw.cfg[sec].update(val)
                    except Exception:                          # noqa: BLE001
                        try:
                            _mw.cfg[sec] = val
                        except Exception:                      # noqa: BLE001
                            pass
            main["params"] = keep
            _mw.cfg.save()
        except Exception:                                      # noqa: BLE001
            pass

    def _params_target_screen(self):
        """★ U7：多屏模式下选中某块屏 ⇒ 返回它（参数按屏存）；否则 None（改全局）。

        ★ 2026-11-26：**主屏幕的设置就是单屏设置**。
          · 单路仅合并最终输出，独立屏仍可设自己的演出参数。
          · 多路输出但还没点选屏幕 → 主屏幕；
          · 多路输出且选中了独立屏/复制屏/切分屏 → 那块屏。
          这样单屏/多屏切换时，主屏幕的 Kv / 演出行为 / 画面效果 / 逐拍交替
          永远是同一份值，不会出现"面板显示关、演出却按开"的错位。
        """
        _mw = self._mw
        try:
            if not _mw._multi_ui_active():
                return None
            import output_model as _om
            cfg = _om.active_config(_mw.cfg.data)
            if not cfg:
                return None
            st = getattr(_mw, "output_studio", None)
            sid = str(getattr(st, "selected_id", "") or "") if st is not None else ""
            sc = _om.screen_by_id(cfg, sid) if sid else None
            return sc if sc is not None else _om.main_screen(cfg)
        except Exception:                                          # noqa: BLE001
            return None

    def store_screen_param(self, sec, key, val):
        """单路：把这次改动写成**当前屏**的 override（与全局相同则自动删键）。返回是否已按屏存。

        ★ 2026-11-26：**主屏幕永远使用全局设置**（单屏/多屏共用同一份）。
          选中主屏幕时返回 False ⇒ 调用方写全局，不再往主屏 params 里塞 override。
          其它新建屏/独立屏仍按屏存。
        """
        _mw = self._mw
        dj_filter = sec == "postfx" and key.startswith("dj_filter_")
        if dj_filter:
            from dj_filter_widget import filter_target
            sc = filter_target(_mw)
            if (sc or {}).get("type") in ("copy", "split"):
                return True  # The source screen owns the binding. Never write global.
        else:
            sc = _mw._params_target_screen()
        if sc is None:
            return False
        if sec == "beat" and sc.get("type") in ("copy", "split"):
            return True  # Drop is rendered on the source. Do not fall back to global.
        if str(sc.get("type") or "") == "main":
            # 多屏下主屏也只对「视频速度跟随音乐」做独立覆盖，其余保持主屏=全局。
            if not (sec == "auto" and key == "bpm_speed_sync"):
                return False
        try:
            import output_model as _om
            cfg = _om.active_config(_mw.cfg.data)
            _om.set_screen_param(sc, sec, key, val, _mw.cfg.data)
            _mw.cfg.save()
            _mw.engine.set_output_config(cfg)
            try:
                _mw._sync_multi_right()      # 刷新"当前 N 块屏各有独立参数"提示
            except Exception:                                  # noqa: BLE001
                pass
            return True
        except Exception as e:                                     # noqa: BLE001
            _mw._log_ui_error("store_screen_param", e)
            return dj_filter or sec == "beat"  # Local edits never fall back to global.

    def _reload_screen_params_ui(self):
        """★ U7 第二步（发版前置）：单路下把**面板回填**成"当前选中屏的生效值"。

        只有写入侧按屏、读取侧还是全局 ⇒ 用户会看到"我改的值没保存"。
        这里对**有控件的键**逐项回填（blockSignals 防止回填触发写回）；多路/未选中屏 ⇒ 不动，
        仍由 `_load_settings_to_ui()` 显示全局值。

        ★ 2026-11-26：普通演出台（无按屏目标）也必须能回填全局值。
          以前 `sc is None` 直接 return ⇒ 从多屏切回普通演出台时，面板还留着
          主屏幕的旧值（例如逐拍交替显示开、实际引擎读全局是关）。
        """
        _mw = self._mw
        sc = _mw._params_target_screen()
        if sc is None:
            # 普通演出台（未启用多屏）：面板就是全局一份。
            try:
                eff = {"auto": _mw.cfg["auto"], "postfx": _mw.cfg["postfx"],
                       "color": _mw.cfg["color"], "kv": _mw.cfg["kv"],
                       "beat": _mw.cfg["beat"], "mode": _mw.cfg["mode"]}
            except Exception as e:                             # noqa: BLE001
                _mw._log_ui_error("_reload_screen_params_ui.global", e)
                return
        else:
            try:
                import output_model as _om
                # 主屏与独立屏都读生效参数（全局 + 该屏 override），支持逐屏独立项。
                eff = _om.effective_params(_mw.cfg.data, sc)
            except Exception as e:                             # noqa: BLE001
                _mw._log_ui_error("_reload_screen_params_ui.eff", e)
                return
        auto = eff.get("auto") or {}
        post = eff.get("postfx") or {}
        col = eff.get("color") or {}

        def _blocked(w, fn):
            if w is None:
                return
            try:
                w.blockSignals(True)
                fn(w)
            except Exception:                                      # noqa: BLE001
                pass
            finally:
                try:
                    w.blockSignals(False)
                except Exception:                                  # noqa: BLE001
                    pass

        st = getattr(_mw, "settings", None)
        if st is not None:
            # 演出行为
            try:
                iv = int(auto.get("intensity", 1))
            except (TypeError, ValueError):
                iv = 1
            _blocked(getattr(st, "intensity", None),
                     lambda w: w.setCurrentIndex(max(0, min(4, iv + 1))))
            tr = str(auto.get("transition") or "")
            _blocked(getattr(st, "transition", None),
                     lambda w: w.setCurrentIndex(
                         ["", "fade", "cut", "slide", "zoom", "glitch"].index(tr)
                         if tr in ["", "fade", "cut", "slide", "zoom", "glitch"] else 0))
            _blocked(getattr(st, "energy_map", None),
                     lambda w: w.setChecked(bool(auto.get("energy_map", True))))
            _blocked(getattr(st, "bpm_sync", None),
                     lambda w: w.setChecked(bool(auto.get("bpm_speed_sync", True))))
            _blocked(getattr(st, "chk_beat_grid", None),
                     lambda w: w.setChecked(bool(auto.get("beat_grid", True))))
            # 调色（Bypass）
            _blocked(getattr(st, "btn_color_bypass", None),
                     lambda w: w.setChecked(bool(col.get("bypass", False))))
            # 逐拍交替（按屏覆盖值；默认关闭）
            bt = eff.get("beat") or {}
            if (sc or {}).get("type") in ("copy", "split"):
                from layer_policy import layer_source
                source = layer_source(_om.active_config(_mw.cfg.data), sc)
                bt = (_om.effective_params(_mw.cfg.data, source).get("beat", {})
                      if source and source.get("type") != "main" else
                      _mw.cfg["beat"] if source else {})
            _blocked(getattr(st, "chk_beat_alt", None),
                     lambda w: w.setChecked(bool(bt.get("enabled", False))))
            _blocked(getattr(st, "beat_pick", None),
                     lambda w: w.setCurrentIndex(
                         1 if str(bt.get("pick_mode") or "seq") == "rand" else 0))
            try:
                _bi = [0.25, 0.5, 1, 2, 4, 8, 16].index(
                    float(bt.get("interval_beats", 1) or 1))
            except Exception:                                  # noqa: BLE001
                _bi = 2
            _blocked(getattr(st, "beat_interval", None),
                     lambda w: w.setCurrentIndex(_bi))
            _blocked(getattr(st, "beat_end", None),
                     lambda w: w.setCurrentIndex(
                         1 if str(bt.get("end_action") or "loop") == "reverse" else 0))
            try:
                st.sync_beat_section()
            except Exception:                                  # noqa: BLE001
                pass
            # ★ BUG-D：素材切换节奏（mode 段）——auto→0 / 8 拍(fast)→1 / 16 拍(normal)→2 /
            #   32 拍→3 / 64 拍→4 / manual→5
            #   ★ 2026-11-30：索引必须**跟着 engine.SWITCH_MODES 的顺序**走，
            #   不能写死映射（改标签顺序时写死的表会把回填错一格）。
            md_ = eff.get("mode") or {}
            try:
                from config import SWITCH_MANUAL as _SM
            except Exception:                                      # noqa: BLE001
                _SM = "manual"
            if bool(md_.get("auto", True)):
                _mi = 0
            elif str(md_.get("manual") or "") == str(_SM):
                _mi = 5
            else:
                _mi = {m: i + 1 for i, m in enumerate(SWITCH_MODES)}.get(
                    str(md_.get("manual") or "normal"), 1)
            _blocked(getattr(st, "mode_combo", None),
                     lambda w: w.setCurrentIndex(max(0, min(5, _mi))))
        # 画面效果（扁平键）
        _blocked(getattr(_mw, "postfx_auto", None),
                 lambda w: w.setChecked(bool(post.get("auto", True))))
        try:
            gl = int(post.get("global_level", 60))
        except (TypeError, ValueError):
            gl = 60
        _blocked(getattr(_mw, "postfx_global", None), lambda w: w.setValue(gl))
        md = str(post.get("mode") or "auto")
        _blocked(getattr(_mw, "postfx_mode", None),
                 lambda w: w.setCurrentIndex(1 if md == "manual" else 0))
        try:
            hb = [0, 8, 16, 32, 64].index(int(post.get("auto_hold_beats", 16) or 16))
        except (ValueError, TypeError):
            hb = 2
        _blocked(getattr(_mw, "postfx_hold", None), lambda w: w.setCurrentIndex(hb))

        # ★★ BUG-F（2026-11-10）：把「颜色渲染」和「后处理」两页的**所有控件**都回填。
        #   以前只回填 mode/强度/几个开关 ⇒ 切屏后看起来"所有屏都一样"。
        #   · 颜色：启用/自动/模式/强度/旁路
        _blocked(getattr(_mw, "chk_color_on", None),
                 lambda w: w.setChecked(bool(col.get("on", True))))
        _blocked(getattr(_mw, "chk_color_auto", None),
                 lambda w: w.setChecked(bool(col.get("auto", True))))
        _blocked(getattr(_mw, "color_mode", None),
                 lambda w: w.setCurrentIndex(1 if str(col.get("mode") or "lut") == "duotone" else 0))
        try:
            _cs = int(col.get("strength", 60) or 60)
        except (TypeError, ValueError):
            _cs = 60
        _blocked(getattr(_mw, "color_strength", None), lambda w: w.setValue(_cs))
        _blocked(getattr(_mw, "btn_color_bypass", None),
                 lambda w: w.setChecked(bool(col.get("bypass", False))))
        #   · 后处理：顶层键（总开关 / 模式 / 整体强度 / 自动联动 / 保持拍数）
        #   ⚠ 这些控件挂在 `self.settings` 上；以前写成 `getattr(self, "chk_postfx_on")`
        #     恒为 None ⇒ 后处理页永远不回填（QA 报的 "chk_postfx_on / postfx_mode 没回填"）。
        _blocked(getattr(st, "chk_postfx_on", None),
                 lambda w: w.setChecked(bool(post.get("enabled", True))))
        _blocked(getattr(st, "postfx_mode", None),
                 lambda w: w.setCurrentIndex(1 if str(post.get("mode") or "auto") == "manual" else 0))
        _blocked(getattr(st, "postfx_auto", None),
                 lambda w: w.setChecked(bool(post.get("auto", True))))
        _blocked(getattr(st, "postfx_global", None),
                 lambda w: w.setValue(gl))
        if getattr(st, "dj_filter", None) is not None:
            st.dj_filter.reload_target()
            st.postfx_auto_page.setVisible(md != "manual")
            st.postfx_manual_page.setVisible(md == "manual")
        try:
            _hb2 = int(post.get("auto_hold_beats", 16) or 16)
        except (TypeError, ValueError):
            _hb2 = 16
        _blocked(getattr(st, "postfx_hold", None),
                 lambda w: w.setCurrentIndex([0, 8, 16, 32, 64].index(_hb2)
                                             if _hb2 in (0, 8, 16, 32, 64) else 2))
        self._reload_spectrum()
        #   · 每个效果：遍历**配置里的 effects 键**（不写死列表），回填 on + level
        try:
            _effs = post.get("effects") or {}
            _checks = getattr(st, "postfx_checks", None) or {}
            _sliders = getattr(st, "postfx_sliders", None) or {}
            for _k, _e in _effs.items():
                if _k == "spectrum":
                    continue
                _on = bool((_e or {}).get("on", False))
                _lv = (_e or {}).get("level", 50)
                _w1 = _checks.get(_k)
                _w2 = _sliders.get(_k)
                if _w1 is not None:
                    _blocked(_w1, lambda w, v=_on: w.setChecked(v))
                if _w2 is not None:
                    try:
                        _lvi = int(_lv or 0)
                    except (TypeError, ValueError):
                        _lvi = 0
                    _blocked(_w2, lambda w, v=_lvi: w.setValue(v))
        except Exception:                                          # noqa: BLE001
            pass

        # ★ #3：Kv 主视觉 / 演出行为 / 色彩渲染 这三组的控件也必须按屏回填，
        #   否则"改的是这块屏、显示的还是全局值" ⇒ 用户看着就是没做。
        #   用一张声明表统一处理（控件属性名, 段, 键, 类型）。
        if st is None:
            return
        kv = eff.get("kv") or {}
        beat = eff.get("beat") or {}

        def _num(sec_d, key, dflt):
            try:
                return float(sec_d.get(key, dflt))
            except (TypeError, ValueError):
                return float(dflt)

        # (属性名, 取值函数, 应用函数)
        #  ×10 类：配置是秒/dB 浮点，滑条是整数（值×10）
        for attr, sec_d, key, dflt in (
                ("kv_db", kv, "db_threshold", -40.0),
                ("kv_silent", kv, "silent_delay", 2.0),
                ("kv_resume", kv, "resume_delay", 1.0),
                ("kv_in_dur", kv, "in_dur", 1.0),
                ("kv_out_dur", kv, "out_dur", 1.0),
                ("kv_switch", kv, "switch_sec", 8.0)):
            _blocked(getattr(st, attr, None),
                     (lambda w, v=int(round(_num(sec_d, key, dflt) * 10)):
                          w.setValue(max(w.minimum(), min(w.maximum(), v)))))
        _blocked(getattr(st, "kv_in_trans", None),
                 lambda w: w.setCurrentIndex(
                     ["fade", "cut", "glitch"].index(str(kv.get("in_trans") or "fade"))
                     if str(kv.get("in_trans") or "fade") in ["fade", "cut", "glitch"] else 0))
        _blocked(getattr(st, "kv_out_trans", None),
                 lambda w: w.setCurrentIndex(
                     ["fade", "cut", "zoom"].index(str(kv.get("out_trans") or "fade"))
                     if str(kv.get("out_trans") or "fade") in ["fade", "cut", "zoom"] else 0))
        # 色彩渲染
        _blocked(getattr(st, "chk_color_on", None),
                 lambda w: w.setChecked(bool(col.get("on", True))))
        _blocked(getattr(st, "chk_color_auto", None),
                 lambda w: w.setChecked(bool(col.get("auto", True))))
        _blocked(getattr(st, "color_mode", None),
                 lambda w: w.setCurrentIndex(1 if str(col.get("mode") or "lut") == "duotone" else 0))
        try:
            _cs = int(col.get("strength", 60) or 60)
        except (TypeError, ValueError):
            _cs = 60
        _blocked(getattr(st, "color_strength", None),
                 lambda w: w.setValue(max(w.minimum(), min(w.maximum(), _cs))))
        try:
            _cr = int(col.get("rotate_sec", 6) or 6)
        except (TypeError, ValueError):
            _cr = 6
        _blocked(getattr(st, "color_rotate", None),
                 lambda w: w.setValue(max(w.minimum(), min(w.maximum(), _cr))))
        _blocked(getattr(st, "chk_color_burst", None),
                 lambda w: w.setChecked(bool(col.get("burst", False))))
        _blocked(getattr(st, "color_flicker", None),
                 lambda w: w.setCurrentIndex(
                     ["on", "off", "random"].index(str(col.get("flicker_mode") or "off"))
                     if str(col.get("flicker_mode") or "off") in ["on", "off", "random"] else 1))
        # 演出行为（逐拍交替已在上面按屏回填）
        # 联动刷新数值标签（blockSignals 挡掉了回调，标签得手动同步）
        try:
            st.kv_db_lbl.setText("%.1f dB" % _num(kv, "db_threshold", -40.0))
            st.kv_silent_lbl.setText("%.1f s" % _num(kv, "silent_delay", 2.0))
            st.kv_resume_lbl.setText("%.1f s" % _num(kv, "resume_delay", 1.0))
            st.kv_in_dur_lbl.setText("%.1f s" % _num(kv, "in_dur", 1.0))
            st.kv_out_dur_lbl.setText("%.1f s" % _num(kv, "out_dur", 1.0))
            st.kv_switch_lbl.setText("%.1f s" % _num(kv, "switch_sec", 8.0))
            st.color_strength_lbl.setText("%d%%" % _cs)
            st.color_rotate_lbl.setText("%d s" % _cr)
        except Exception:                                      # noqa: BLE001
            pass

    def clear_screen_param(self, sec=None):
        """「恢复跟随全局」：清掉当前屏（某一段）的 override。"""
        _mw = self._mw
        sc = _mw._params_target_screen()
        if sc is None:
            return
        try:
            import output_model as _om
            cfg = _om.active_config(_mw.cfg.data)
            _om.clear_screen_params(sc, sec)
            _mw.cfg.save()
            _mw.engine.set_output_config(cfg)
            try:
                _mw._sync_multi_right()
            except Exception:                                  # noqa: BLE001
                pass
        except Exception as e:                                     # noqa: BLE001
            _mw._log_ui_error("clear_screen_param", e)

    def engine_cfg(self, sec, key, val):
        # ★ U7：单路且选中了某块屏 ⇒ 只改这块屏（写 override），不影响其它屏
        _mw = self._mw
        if _mw.store_screen_param(sec, key, val):
            return
        _mw.cfg[sec][key] = val
        _mw.cfg.save()

    def set_energy_scale(self, scale):
        """能量伽马校正（实验性）：实时作用于采集分析器 + 持久化"""
        _mw = self._mw
        _mw.cfg["auto"]["energy_scale"] = scale
        _mw.cfg.save()
        try:
            _mw.audio.energy_scale = scale
        except Exception:
            pass

    def beat_cfg(self, key, val):
        _mw = self._mw
        _mw.engine_cfg("beat", key, val)

    def kv_cfg(self, key, val):
        """Kv 主视觉图层设置：写配置并保存（引擎每帧读 cfg["kv"]）。"""
        _mw = self._mw
        _mw.engine_cfg("kv", key, val)

    def color_cfg(self, key, val):
        """颜色渲染设置：写配置并保存（引擎每帧读 cfg["color"]）。"""
        _mw = self._mw
        _mw.engine_cfg("color", key, val)

    def set_color_palette(self, name):
        """点色卡 = 手动锁定该颜色 10 秒（10 秒后自动回到自动变色）

        ⚠ `manual_t` 必须存**墙钟** `time.time()`：以前存的是 `perf_counter()`
          （进程内相对时钟）却落盘，重启后新进程的 perf_counter 更小 ⇒ 差值为负
          ⇒ 永远"还没到期" ⇒ 一开机就被上次的颜色锁死（用户报"颜色一直不变"）。
        """
        _mw = self._mw
        import time
        _ts = time.time()
        if not _mw.store_screen_param("color", "manual_color", name):
            _mw.cfg["color"]["manual_color"] = name
        # ★ 2026-11-26：manual_t 也要按屏存。以前只把颜色存到屏参数、时间戳写全局，
        #   切屏后"10 秒手动锁定"会按全局时间提前/延后失效。
        if not _mw.store_screen_param("color", "manual_t", _ts):
            _mw.cfg["color"]["manual_t"] = _ts
        _mw.cfg.save()
        _mw.settings.sync_color_palette(name)

    def toggle_color_bypass(self):
        """一键旁路（原片 / 调色 闪切），供热键与按钮共用"""
        _mw = self._mw
        _sc = _mw._params_target_screen()
        if _sc is not None:
            try:
                import output_model as _om
                v = not bool((_om.effective_params(_mw.cfg.data, _sc)
                              .get("color") or {}).get("bypass", False))
            except Exception:                                  # noqa: BLE001
                v = not bool(_mw.cfg["color"].get("bypass", False))
            if not _mw.store_screen_param("color", "bypass", v):
                _mw.cfg["color"]["bypass"] = v
        else:
            v = not bool(_mw.cfg["color"].get("bypass", False))
            _mw.cfg["color"]["bypass"] = v
        _mw.cfg.save()
        _mw.settings.btn_color_bypass.setChecked(v)

    def _reload_spectrum(self):
        from PySide6.QtCore import QSignalBlocker
        import output_model as om
        mw = self._mw
        panel = getattr(mw, "settings", None)
        if getattr(panel, "spectrum_group", None) is None:
            return
        # 与 bpm_speed_sync 同一目标口径：多屏下未选中屏时回退主屏，
        # 不要落到全局把主屏覆盖状态显示/写错。
        screen = self._params_target_screen()
        mirrored = (screen or {}).get("type") in ("copy", "split")
        if mirrored:
            screen = om.source_screen(om.active_config(mw.cfg), screen)
        post = (om.effective_params(mw.cfg, screen)["postfx"]
                if screen is not None else mw.cfg["postfx"])
        values = (post.get("effects") or {}).get("spectrum") or {}
        enabled = bool(values.get("on", False))
        try:
            level = int(values.get("level", 50))
        except (ValueError, TypeError):
            level = 50
        panel.spectrum_group.setEnabled(not mirrored)
        panel.spectrum_group.setTitle(T("音频可视化 · 跟随源屏" if mirrored else "音频可视化"))
        panel.spectrum_group.setToolTip(T("请在源屏调整音频可视化。") if mirrored else "")
        with QSignalBlocker(panel.spectrum_on), QSignalBlocker(panel.spectrum_level):
            panel.spectrum_on.setChecked(enabled)
            panel.spectrum_level.setValue(level)
            panel.spectrum_level.setVisible(enabled)

    def set_postfx(self, key, field, val):
        """后处理特效：更新开关/强度/触发模式/参数并保存。

        ★ BUG-E（2026-11-10）：以前**直接写全局** ⇒ 同一面板里其它开关都按屏存
          （`set_postfx_master/auto/mode/global` 都走 `store_screen_param`），只有
          "具体效果"这一层漏了 ⇒ A 屏勾「光晕」，B 屏也显示勾上（读的是同一份全局）。
          现在优先按屏存（`set_screen_effect_param` 专门处理 `
          postfx.effects[key][field]` 二级键，与全局同值会自动删键）。
        """
        _mw = self._mw
        sc = _mw._params_target_screen()
        if key == "spectrum" and (sc or {}).get("type") in ("copy", "split"):
            return
        if sc is not None and (sc.get("type") != "main" or key == "spectrum"):
            try:
                import output_model as _om
                _om.set_screen_effect_param(sc, key, field, val, _mw.cfg.data)
                _mw.cfg.save()
                _mw.engine.set_output_config(_om.active_config(_mw.cfg.data))
                try:
                    _mw._sync_multi_right()
                except Exception:                              # noqa: BLE001
                    pass
                return
            except Exception as e:                             # noqa: BLE001
                _mw._log_ui_error("set_postfx.screen", e)
                return  # A failed local edit must never change the global value.
        try:
            _mw.cfg["postfx"]["effects"][key][field] = val
        except (KeyError, TypeError):
            return
        _mw.cfg.save()

    def set_postfx_auto(self, on):
        """后处理自动联动总开关"""
        _mw = self._mw
        try:
            if not _mw.store_screen_param("postfx", "auto", bool(on)):
                _mw.cfg["postfx"]["auto"] = bool(on)
        except (KeyError, TypeError):
            return
        _mw.cfg.save()

    def set_postfx_master(self, on):
        _mw = self._mw
        if not _mw.store_screen_param("postfx", "enabled", bool(on)):
            _mw.cfg["postfx"]["enabled"] = bool(on)
        _mw.cfg.save()

    def set_postfx_mode(self, i):
        _mw = self._mw
        _m = "manual" if i == 1 else "auto"
        if not _mw.store_screen_param("postfx", "mode", _m):
            _mw.cfg["postfx"]["mode"] = _m
        _mw.cfg.save()
        st = _mw.settings
        st.postfx_auto_page.setVisible(i == 0)
        st.postfx_manual_page.setVisible(i == 1)

    def set_postfx_global(self, v):
        _mw = self._mw
        if not _mw.store_screen_param("postfx", "global_level", int(v)):
            _mw.cfg["postfx"]["global_level"] = int(v)
        _mw.cfg.save()

    def set_postfx_hold(self, i):
        """自动模式「效果保持拍数」：0 = 实时跟随能量，其余为保持的拍数。

        只影响「多久重新挑一组效果」，与强度无关 ——
        全局强度决定的是效果有多强，不是多久换一次。
        """
        _mw = self._mw
        _hb = [0, 8, 16, 32, 64][max(0, min(4, int(i)))]
        if not _mw.store_screen_param("postfx", "auto_hold_beats", _hb):
            _mw.cfg["postfx"]["auto_hold_beats"] = _hb
        _mw.cfg.save()

    def open_postfx_detail(self, key):
        """单个特效的详细设置对话框：触发模式 / 衰减 / 音频驱动

        ★ 2026-10-30 用户「大砍刀」：曲风识别删除 ⇒ "曲风"触发方式与曲风输入框一并删。
          老配置里 `trigger="genre"` 的会落到引擎的 `else: m = 1.0` ⇒ 退化为常驻。
        """
        _mw = self._mw
        from PySide6.QtWidgets import QDialog, QVBoxLayout, QLabel, QComboBox, \
            QCheckBox, QDialogButtonBox
        # ★ 2026-11-26：详情对话框必须显示**当前屏的生效值**。以前固定读全局
        #   `cfg["postfx"]["effects"]` ⇒ 选中独立屏时看到的是全局/别的屏的参数。
        try:
            _sc = _mw._params_target_screen()
            if _sc is not None and str(_sc.get("type") or "") != "main":
                import output_model as _om
                e = (((_om.effective_params(_mw.cfg.data, _sc)
                       .get("postfx") or {}).get("effects") or {}).get(key) or {})
            else:
                e = _mw.cfg["postfx"]["effects"].get(key) or {}
        except Exception:                                      # noqa: BLE001
            e = _mw.cfg["postfx"]["effects"].get(key) or {}
        name = _mw.settings.postfx_checks.get(key)
        dlg = QDialog(_mw)
        dlg.setWindowTitle(f"效果设置 - {name.text() if name else key}")
        lay = QVBoxLayout(dlg)
        lay.addWidget(QLabel("触发模式"))
        trig = QComboBox()
        trig.addItems(["常驻", "事件"])
        _trig = e.get("trigger", "constant")
        trig.setCurrentIndex(1 if _trig == "event" else 0)    # 老的 "genre" 归到"常驻"
        lay.addWidget(trig)
        lay.addWidget(QLabel("事件衰减时长"))
        dc = QComboBox()
        dc.addItems(["0.5 秒", "1 秒", "1.5 秒", "2 秒", "3 秒", "4 秒"])
        try:
            dc.setCurrentIndex([0.5, 1.0, 1.5, 2.0, 3.0, 4.0].index(float(e.get("decay", 1.5) or 1.5)))
        except ValueError:
            dc.setCurrentIndex(2)
        dc.setVisible(trig.currentIndex() == 1)
        lay.addWidget(dc)
        lay.addWidget(QLabel('音频驱动强度'))
        dr = QComboBox()
        dr.addItems(["无", "低频", "中频", "高频", "总能量"])
        try:
            dr.setCurrentIndex(["off", "bass", "mid", "high", "energy"].index(e.get("drive", "off")))
        except ValueError:
            dr.setCurrentIndex(0)
        lay.addWidget(dr)

        def on_trig(i):
            dc.setVisible(i == 1)     # 0=常驻 / 1=事件（衰减时长只在事件模式有意义）
        trig.currentIndexChanged.connect(on_trig)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        lay.addWidget(bb)
        if dlg.exec() == QDialog.Accepted:
            _mw.set_postfx(key, "trigger", ["constant", "event"][trig.currentIndex()])
            _mw.set_postfx(key, "decay", [0.5, 1.0, 1.5, 2.0, 3.0, 4.0][dc.currentIndex()])
            _mw.set_postfx(key, "drive", ["off", "bass", "mid", "high", "energy"][dr.currentIndex()])

    def set_solo(self, idx, on, screen_id=None):
        """Solo 互斥：多屏模式下按屏幕独立 Solo（不干扰其他屏幕），单屏下保持全局互斥。"""
        _mw = self._mw
        if not (0 <= idx < len(_mw.engine.layers)):
            return
        lay = _mw.engine.layers[idx]
        if screen_id and _mw._multi_ui_active():
            try:
                import output_model as _om
                cfg = _om.active_config(_mw.cfg.data)
                scr = _om.screen_by_id(cfg, str(screen_id)) if cfg else None
                if scr is not None and str(scr.get("type") or "") in ("main", "independent"):
                    lid = str(getattr(lay, "lid", "") or "")
                    scr["solo_layer"] = lid if bool(on) else ""
                    _cleared_legacy = False
                    if not on and bool(getattr(lay, "solo", False)):
                        lay.solo = False
                        _cleared_legacy = True
                    if _cleared_legacy:
                        try:
                            _mw.engine.push_layers_to_cfg_now()
                        except Exception:                          # noqa: BLE001
                            pass
                    _mw.cfg.save()
                    try:
                        _upd = getattr(_mw.engine, "update_screen_layer_state", None)
                        if not (callable(_upd) and _upd(
                                str(screen_id), solo_layer=lid if bool(on) else "")):
                            _mw.engine.set_output_config(cfg)
                    except Exception:                              # noqa: BLE001
                        pass
                    _mw._layers_call("refresh_header")
                    return
            except Exception as e:                                 # noqa: BLE001
                _mw._log_ui_error("set_solo.screen", e)
        for i, item in enumerate(_mw.engine.layers):
            item.solo = bool(on) if i == idx else False
        try:
            import output_model as _om
            cfg = _om.active_config(_mw.cfg.data)
            main = _om.main_screen(cfg) if cfg else None
            if main is not None and "solo_layer" in main:
                main.pop("solo_layer", None)
        except Exception:                                          # noqa: BLE001
            pass
        _mw.save_layers()

    def save_layers(self, idx=None, refresh_playing=True):
        """图层属性变化后持久化。

        `idx` 给定时只刷新该图层的头（多屏下广播到每块屏的同一索引）；
        不给则刷新全部（加/删/换序/改名等结构性变化）。
        `refresh_playing=False` 用于可见性/透明度/混合等**不影响当前素材高亮**的
        轻量属性，省掉每块屏整行重扫。
        """
        _mw = self._mw
        _mw.engine.push_layers_to_cfg_now()
        _mw.cfg.save()
        # ★ 用户第 10 条：多屏模式下有 N 个图层栈（每屏一个）⇒ 任何一处改了图层属性
        #   （可见性/透明度/混合/名称/Solo…）都要**广播**刷新，不能只刷当前那块。
        #   这里是最集中的收口（`_set` / `_set_opacity` / `_set_blend` / 改名都走它）。
        try:
            _mw._layers_call("refresh_header", idx)
            if refresh_playing:
                _mw._layers_call("refresh_playing")
        except Exception:                                         # noqa: BLE001
            pass
        try:
            os_obj = getattr(_mw, "output_studio", None)
            if os_obj is not None and os_obj.isVisible():
                # 卡片 chips 只重绘，不删卡重建（多屏下重建是点击卡顿的放大器）。
                os_obj.refresh_layer_chips()
        except Exception:
            pass

    def set_intensity(self, i):
        # 下拉索引 0=关闭 / 1~4=低~极高；配置存 -1 / 0~3
        _mw = self._mw
        try:
            v = max(-1, min(3, int(i) - 1))
        except (TypeError, ValueError):
            v = 1
        _mw.engine_cfg("auto", "intensity", v)

    def set_render_fps(self, i):
        """渲染帧率下拉（0 = 60fps / 1 = 30 / 2 = 20）—— 立即生效，不用重启。

        为什么要给这个开关：素材大多是 25~30fps，按 60fps 合成时有一半左右是把同一帧
        重复合成一遍。4 核老机器上同时开着 VDJ/直播时，这半个核的浪费很值钱。
        """
        _mw = self._mw
        fps = [60, 30, 20][max(0, min(2, int(i)))]
        try:
            _mw.cfg.set("perf", "render_fps", fps)   # Config 的对外写接口（内部 setdefault）
            _mw.cfg.save()
        except Exception:
            pass
        try:
            _mw.engine.set_render_fps(fps)
        except Exception:
            pass

    def set_gpu_decode(self, s):
        """GPU 解码（实验）开关 —— 立即生效，但只作用于**新开的播放器**：
        已在播的素材要等下一次切换才会换到 GPU 路径（不打断正在进行的演出）。
        只作用于普通图层，Kv 待机层不受影响（铁律）。
        工具条按钮与设置面板勾选框**双向同步**，从哪边切都行。
        """
        _mw = self._mw
        if bool(getattr(_mw.engine, "running", False)):
            # 运行中禁止切 GPU 路径（和「多屏输出」同一条现场规则）
            for ctl in (getattr(_mw, "btn_gpu", None),
                        getattr(getattr(_mw, "settings", None), "chk_gpu", None)):
                if ctl is not None:
                    ctl.blockSignals(True)
                    ctl.setEnabled(False)
                    ctl.blockSignals(False)
            return
        import media_manager as mm
        on = bool(s)
        # 同步另一个入口（blockSignals 避免来回触发）
        for ctl in (getattr(_mw, "btn_gpu", None),
                    getattr(getattr(_mw, "settings", None), "chk_gpu", None)):
            if ctl is not None and ctl.isChecked() != on:
                ctl.blockSignals(True)
                ctl.setChecked(on)
                ctl.blockSignals(False)
        try:
            _mw.cfg.set("perf", "gpu_decode", on)
            _mw.cfg.save()
        except Exception:
            pass
        mm.set_gpu_decode(on)
        if not on:
            try:
                eng = _mw.engine
                worker = getattr(eng, "_canvas_fx", None)
                if worker is not None:
                    worker.close()
                    eng._canvas_fx = None
                    eng._canvas_fx_reported = False
            except Exception:
                pass
        if on:
            try:
                _mw.engine.prewarm_gpu_postfx()
            except Exception:
                pass
            try:
                import glctx
                glctx.preinit()      # glfw 的 init 必须在主线程（这里就是 UI 线程）
            except Exception:
                pass
            _mw._start_codec_probe()
            ok, msg = mm.gpu_status()
            if not ok:
                _msgbox().information(
                    _mw, T( T("GPU 加速")),
                    Tf("这台机器暂时用不了 GPU 加速，已自动回退软解：\n{}", msg))

    def set_mode_selection(self, i):
        _mw = self._mw
        if i == 0:
            _mw.engine_cfg("mode", "auto", True)
            _mw.engine_cfg("mode", "manual", "auto")
        elif i == 5:
            # 手动切换：不走自动打分，所有节奏档也不生效。
            # `mode.auto=False` 与固定档一致（都表示"不自动挑节奏"）；
            # `manual` 存 SWITCH_MANUAL，引擎侧由 manual_switch_mode() 统一判定。
            _mw.engine_cfg("mode", "auto", False)
            _mw.engine_cfg("mode", "manual", SWITCH_MANUAL)
        else:
            _mw.engine_cfg("mode", "auto", False)
            mode = SWITCH_MODES[i - 1] if 1 <= i <= len(SWITCH_MODES) else "normal"
            _mw.engine_cfg("mode", "manual", mode)
        _mw.engine.mode = _mw.engine.manual_mode() or _mw.engine.mode
        _mw.settings.sync_beat_section()

    def set_transition(self, i):
        _mw = self._mw
        _mw.engine_cfg("mode", "transition", ["", "fade", "cut", "slide", "zoom", "glitch"][i])

    def _screen_using_display(self, disp, screen):
        """返回**另一块屏**中使用该物理显示器的屏幕 dict；没有 ⇒ None。

        ★ 2026-11-16（用户要求）：多屏多路下每块屏必须用不同显示器。
        """
        _mw = self._mw
        try:
            d = int(disp)
        except (TypeError, ValueError):
            return None
        if d < 0:
            return None
        try:
            import output_model as _om
            cfg = _om.active_config(_mw.cfg.data)
            sid = str((screen or {}).get("id") or "")
            for s in (cfg or {}).get("screens") or []:
                if str(s.get("id") or "") == sid:
                    continue
                try:
                    if int(s.get("display", -2)) == d:
                        return s
                except (TypeError, ValueError):
                    continue
        except Exception:                                          # noqa: BLE001
            pass
        return None

    def _bound_screen_for_output(self):
        """多路且已绑定某块屏 ⇒ 返回它；否则 None（单路/普通演出台全局一份）。"""
        _mw = self._mw
        try:
            if not _mw._multi_ui_active():
                return None
            import output_model as _om
            cfg = _om.active_config(_mw.cfg.data)
            if str((cfg or {}).get("mode") or "multi") != "multi":
                return None
            return getattr(_mw.output_panel, "_screen", None)
        except Exception:                                          # noqa: BLE001
            return None

    def _commit_screen_output(self, screen):
        """把"按屏存"的输出设置落盘并重建路由（Spout/NDI 名字/开关跟着变）。"""
        _mw = self._mw
        try:
            import output_model as _om
            cfg = _om.active_config(_mw.cfg.data)
            # alpha 发送端：引擎按每块屏的 `alpha` 自己算画布格式（见
            # `_rebuild_output_plan`）。这里只维护遗留全局字段给旧路径/界面用，
            # **不再调** `set_alpha_output(any_alpha)` —— 否则主屏 alpha 关着时
            # 会被"任一屏开启"顶成 ARGB32，与按屏语义打架。
            any_alpha = any(bool(x.get("alpha")) for x in (cfg or {}).get("screens") or [])
            _mw.cfg["output"]["alpha_enabled"] = bool(any_alpha)
            _om.sync_legacy_output(_mw.cfg.data)
            _mw.cfg.save()
            _mw.engine.set_output_config(cfg)
        except Exception as e:                                     # noqa: BLE001
            _mw._log_ui_error("_commit_screen_output", e)

    def set_resolution(self, i):
        # ★ BUG-C：用户正在这个可编辑框里打字（敲到与预置项同名）时，
        #   下拉的 currentIndexChanged 也会触发；此时**不要**回填/改写输入框。
        _mw = self._mw
        try:
            _le = _mw.resolution.lineEdit()
            if _le is not None and _le.hasFocus() and _le.isModified():
                return
        except Exception:                                          # noqa: BLE001
            pass
        # U2：多路 + 已绑定屏 ⇒ 直接写该屏分辨率（下拉只是快捷方式）
        _sc = _mw._bound_screen_for_output()
        if _sc is not None and i is not None and 0 <= int(i) <= 3:
            try:
                w, h = [(1280, 720), (1920, 1080), (1080, 1920), (1080, 1080)][int(i)]
            except (IndexError, ValueError):
                return
            _sc["width"], _sc["height"] = int(w), int(h)
            _mw._commit_screen_output(_sc)
            try:
                _mw.output_panel.set_screen(_sc)
            except Exception:                                      # noqa: BLE001
                pass
            return
        # ★ 2026-10-18 审计：可编辑下拉在"用户正在打字"时 currentIndex 会变成 -1，
        #   而 Python 的 [-1] 会取到**最后一项** ⇒ 画布被改成 1080x1080（方形）。
        if i is None or int(i) < 0 or int(i) > 3:
            return
        try:
            w, h = [(1280, 720), (1920, 1080), (1080, 1920), (1080, 1080)][int(i)]
        except (IndexError, ValueError):
            return
        _mw.set_custom_resolution(w, h)

    def set_resolution_text(self, text):
        """手动输入分辨率（宽 x 高）"""
        _mw = self._mw
        import re
        # ⚠ 这里原来有个 `if getattr(self, "_loading_ui", False): return` 守卫，但全库
        #   没有任何一处把它置 True ⇒ 恒不生效的死守卫，删掉。程序化回填时若要抑制，
        #   正确做法是 `blockSignals(True/False)`（见 _load_settings_to_ui 里其它控件的写法）。
        m = re.search(r"(\d{2,5})\s*[xX\u00d7*\s]\s*(\d{2,5})", str(text or ""))
        if not m:
            return
        try:
            w, h = int(m.group(1)), int(m.group(2))
        except ValueError:
            return
        if (w, h) == (_mw.cfg["output"]["width"], _mw.cfg["output"]["height"]):
            return
        # ★ BUG-C：clamp 保留（set_custom_resolution 里做），但**不再**为了回写
        #   同一个输入框去 `refresh_all()` —— 只在失焦/回车时提交，回填由别处的
        #   `set_screen()` 负责，且它会在用户有焦点时跳过。
        _mw.set_custom_resolution(w, h)

    def set_custom_resolution(self, w, h):
        _mw = self._mw
        w = max(160, min(7680, int(w)))
        h = max(120, min(4320, int(h)))
        # ★ 多屏输出：分辨率属于“主屏幕”，同步到活动配置后再让引擎重建画布。
        try:
            import output_model as _om
            cfg = _om.active_config(_mw.cfg.data)
            main = _om.main_screen(cfg) if cfg else None
            if main is not None:
                main["width"], main["height"] = w, h
                _om.sync_legacy_output(_mw.cfg.data)
                _mw.cfg.save()
                multi_on = bool((_mw.cfg.data.get("output") or {}).get("multi_enabled", False))
                if multi_on:
                    _mw.engine.set_output_config(cfg)
                    try:
                        _mw.output_studio.refresh_all()
                    except Exception:
                        pass
                    if int(_mw.cfg["output"].get("screen", -1)) < 0 and _mw.out_win.isVisible():
                        _mw.out_win.apply_window_size()
                    return
        except Exception:
            pass
        _mw.cfg["output"]["width"], _mw.cfg["output"]["height"] = w, h
        _mw.cfg.save()
        # 线程安全：画布尺寸经 engine.set_canvas_size（锁内重建），不再 GUI 直接赋值
        _mw.engine.set_canvas_size(w, h)
        # 窗口模式下按新分辨率重置输出窗口大小
        if int(_mw.cfg["output"].get("screen", -1)) < 0 and _mw.out_win.isVisible():
            _mw.out_win.apply_window_size()

    def set_aspect_lock(self, s):
        _mw = self._mw
        on = bool(s)
        try:
            _mw.out_win.set_aspect_lock(on)
        except Exception:
            _mw.out_win.aspect_lock = on
        _mw.cfg["output"]["aspect_lock"] = on
        _mw.cfg.save()

    def set_borderless(self, s):
        _mw = self._mw
        _mw.out_win.set_borderless(bool(s))
        _mw.cfg["output"]["borderless"] = bool(s)
        _mw.cfg.save()

    def set_always_top(self, s):
        _mw = self._mw
        s = bool(s)
        _mw.out_win.set_always_top(s)
        _mw.cfg["output"]["always_top"] = s
        _mw.cfg.save()
        # 同步复选框（阻止信号避免递归）
        try:
            cb = _mw.output_panel.chk_top
            cb.blockSignals(True)
            cb.setChecked(s)
            cb.blockSignals(False)
        except Exception:
            pass

    def set_output_screen(self, i):
        """Read the stable display identifier; multi-output has no windowed option."""
        _mw = self._mw
        display = _mw.output_panel.screen_combo.itemData(i)
        if display is None:
            return
        display = int(display)
        _mw._user_output_changed = True
        # U2：多路 + 绑定屏 ⇒ 存到该屏（切屏读自己的）
        _sc = _mw._bound_screen_for_output()
        if _sc is not None:
            _new_disp = display
            _other = _mw._screen_using_display(_new_disp, _sc)
            if _other is not None:
                _msgbox().warning(
                    _mw, T("输出显示器已被占用"),
                    Tf("显示器 {} 已经被「{}」占用。\n"
                       "多屏多路下，每块屏幕必须使用不同的输出显示器。",
                       _new_disp + 1, _other.get("name") or _other.get("id") or ""))
                # 把下拉恢复成这块屏原来的选择
                try:
                    _mw.output_panel.set_screen(_sc)
                except Exception:                              # noqa: BLE001
                    pass
                return
            _sc["display"] = _new_disp
            _mw._commit_screen_output(_sc)
            try:
                _mw.output_panel.set_screen(_sc)
            except Exception:                                  # noqa: BLE001
                pass
            try:
                _mw.apply_output_screen(_sc)
            except Exception:                                  # noqa: BLE001
                pass
            return
        _mw.cfg["output"]["screen"] = display
        _mw.cfg.save()
        # ★ 2026-11-11：**始终立即生效**，不再只在 engine.running 时应用。
        #   旧逻辑在停止状态下只写配置 ⇒ 用户在「多屏输出（单路）」里选
        #   「窗口模式（可拖动）」后什么都不弹，看起来就是“没有窗口模式”。
        #   现在选窗口模式/显示器会立刻显示输出窗；选关闭会立刻隐藏。
        try:
            _mw.apply_output_screen()
        except Exception:                                      # noqa: BLE001
            pass

    def _show_spout_unavailable(self, err):
        _mw = self._mw
        _msgbox().warning(
            _mw, T("Spout 不可用"),
            "无法启用 Spout 输出。\n\n%s\n\n"
            "常见原因：显卡驱动不支持共享纹理（GL/DX 互操作）。\n"
            "（NDI 输出不依赖这个，可改用 NDI）" % err)

    def _set_spout_checkbox(self, checked, enabled=None):
        _mw = self._mw
        try:
            chk = _mw.output_panel.chk_spout
            if enabled is not None:
                chk.setEnabled(bool(enabled))
            if checked is not None:
                chk.blockSignals(True)
                chk.setChecked(bool(checked))
                chk.blockSignals(False)
        except (AttributeError, RuntimeError):
            pass

    def _run_spout_probe_then(self, on_result):
        """异步探测 Spout 可用性（命中缓存则零阻塞立即回调；探测期防重入）。"""
        _mw = self._mw
        cached = _spout_probe_cached()
        if cached is not None:
            on_result(cached[0], cached[1])
            return
        if getattr(self, "_spout_probing", False):
            return
        self._spout_probing = True
        self._set_spout_checkbox(None, enabled=False)

        def _done(ok, err):
            self._spout_probing = False
            self._spout_probe_bridge = None
            if getattr(_mw, "_closing", False):
                return
            self._set_spout_checkbox(None, enabled=True)
            on_result(ok, err)

        self._spout_probe_bridge = _probe_spout_async(_done, parent=_mw)

    def set_spout_enabled(self, s):
        _mw = self._mw
        s = bool(s)
        # ★ U2（用户第 2 条）：多路下只改**当前这块屏**（以前永远写主屏 ⇒ 改一屏全变）
        _sc = _mw._bound_screen_for_output()
        if _sc is not None:
            def _apply_bound(ok, err):
                val = bool(s and ok)
                if s and not ok:
                    self._show_spout_unavailable(err)
                    self._set_spout_checkbox(False)
                _sc["spout"] = val
                _mw._commit_screen_output(_sc)

            if s:
                self._run_spout_probe_then(_apply_bound)
            else:
                _apply_bound(True, "")
            return
        # ★ 多屏输出：这个旧开关只代表“主屏幕”的 Spout，写入活动配置后由引擎路由表统一重建。
        try:
            import output_model as _om
            cfg = _om.active_config(_mw.cfg.data)
            main = _om.main_screen(cfg) if cfg else None
            if main is not None and bool((_mw.cfg.data.get("output") or {}).get("multi_enabled", False)):
                def _apply_multi_main(ok, err):
                    val = bool(s and ok)
                    if s and not ok:
                        self._show_spout_unavailable(err)
                    main["spout"] = val
                    _om.sync_legacy_output(_mw.cfg.data)
                    _mw.cfg.save()
                    _mw.engine.set_output_config(cfg)
                    self._set_spout_checkbox(val)
                    try:
                        _mw.output_studio.refresh_all()
                    except Exception:                          # noqa: BLE001
                        pass

                if s:
                    self._run_spout_probe_then(_apply_multi_main)
                else:
                    _apply_multi_main(True, "")
                return
        except Exception:
            pass
        if s:
            # 异步探测 Spout 可用性：避免在 GUI 主线程同步建 WGL 上下文导致界面卡顿。
            def _apply_legacy(ok, err):
                if not ok:
                    self._show_spout_unavailable(err)
                    _mw.cfg["output"]["spout_enabled"] = False
                    self._set_spout_checkbox(False)
                    _mw.cfg.save()
                    return
                _mw.cfg["output"]["spout_enabled"] = True
                _mw.cfg.save()
                _mw.engine._spout_fail = False
                _mw.engine._spout = None   # 名字变了重建 sender

            self._run_spout_probe_then(_apply_legacy)
            return
        else:
            # 取消勾选要把 Spout 源**释放掉**：以前只停发不释放，源会一直挂在系统里
            # （OBS / Resolume 的源列表里仍然看得见，只是没有新帧）。
            sp = getattr(_mw.engine, "_spout", None)
            if sp is not None:
                try:
                    sp.close()
                except Exception:                              # noqa: BLE001
                    pass
                _mw.engine._spout = None
        _mw.cfg["output"]["spout_enabled"] = False
        _mw.cfg.save()
        _mw.engine._spout_fail = False

        _mw.engine._spout = None   # 名字变了重建 sender

    def set_ndi_enabled(self, s):
        _mw = self._mw
        s = bool(s)
        # ★ U2：同上，只改绑定的那块屏
        _sc = _mw._bound_screen_for_output()
        if _sc is not None:
            if s:
                from ndi_out import probe_runtime
                ok, detail = probe_runtime()
                if not ok:
                    _msgbox().warning(
                        _mw, T(T("NDI 不可用")),
                        T("NDI 运行时加载失败，无法启用 NDI 输出。") + "\n\n" + detail)
                    s = False
                    try:
                        _mw.output_panel.chk_ndi.blockSignals(True)
                        _mw.output_panel.chk_ndi.setChecked(False)
                        _mw.output_panel.chk_ndi.blockSignals(False)
                    except Exception:                              # noqa: BLE001
                        pass
            _sc["ndi"] = s
            _mw._commit_screen_output(_sc)
            return
        # ★ 多屏输出：旧开关只代表主屏幕 NDI；运行时探测保留，发送端由引擎路由表创建。
        try:
            import output_model as _om
            cfg = _om.active_config(_mw.cfg.data)
            main = _om.main_screen(cfg) if cfg else None
            if main is not None and bool((_mw.cfg.data.get("output") or {}).get("multi_enabled", False)):
                if s:
                    from ndi_out import probe_runtime
                    ok, detail = probe_runtime()
                    if not ok:
                        _msgbox().warning(
                            _mw, T(T("NDI 不可用")),
                            T("NDI 运行时加载失败，无法启用 NDI 输出。") + "\n\n" +
                            T("运行时是随软件一起提供的，不需要单独安装。"
                              "常见原因是杀毒软件隔离了软件目录里的 Processing.NDI.Lib.x64.dll，"
                              "请把它加入白名单；或者重新解压一次安装包再试。") +
                            "\n\n" + T("错误详情：") + "\n" + detail)
                        s = False
                main["ndi"] = s
                _om.sync_legacy_output(_mw.cfg.data)
                _mw.cfg.save()
                _mw.engine.set_output_config(cfg)
                try:
                    _mw.output_panel.chk_ndi.blockSignals(True)
                    _mw.output_panel.chk_ndi.setChecked(s)
                    _mw.output_panel.chk_ndi.blockSignals(False)
                    from ndi_out import ndi_audio_enabled
                    _mw.audio.state.ndi_audio_on = bool(
                        s and ndi_audio_enabled(_mw.cfg))
                    _mw.output_studio.refresh_all()
                except Exception:
                    pass
                return
        except Exception:
            pass
        if s:
            # 勾选时立即探测 NDI 运行时。**运行时是随 cyndilib 一起打包在软件里的**
            # （实测本机从未安装过 NDI，但 get_ndi_version() 能报出 6.1.1.0 ——
            #  读的就是自带的那份 Processing.NDI.Lib.x64.dll），所以用户**不需要安装任何东西**；
            # 加载失败一般是被杀毒隔离或文件缺失。
            #
            # ⚠⚠ 这里只能调 probe_runtime()，**不能调 ndi._ensure()** —— 后者需要真实分辨率
            # （发送端帧尺寸只能在 open() 之前定死），不给尺寸时它按设计返回 False，
            # 会把用户的勾选误判成失败并自动取消掉。2026-09-25 的回归 bug 就出在这里：
            # 引擎侧的 NDI 已经修好了，但用户一勾选就被这行弹窗挡回去，等于完全打不开。
            from ndi_out import get_ndi, probe_runtime
            ok, detail = probe_runtime()
            if not ok:
                _msgbox().warning(
                    _mw, T( T("NDI 不可用")),
                    T("NDI 运行时加载失败，无法启用 NDI 输出。") + "\n\n" +
                    T("运行时是随软件一起提供的，不需要单独安装。"
                      "常见原因是杀毒软件隔离了软件目录里的 Processing.NDI.Lib.x64.dll，"
                      "请把它加入白名单；或者重新解压一次安装包再试。") +
                    "\n\n" + T("错误详情：") + "\n" + detail)
                _mw.cfg["output"]["ndi_enabled"] = False
                try:
                    _mw.output_panel.chk_ndi.blockSignals(True)
                    _mw.output_panel.chk_ndi.setChecked(False)
                    _mw.output_panel.chk_ndi.blockSignals(False)
                except Exception:
                    pass
                _mw.cfg.save()
                return
            # 运行时没问题 —— 发送端等第一帧来了再按真实分辨率建立（engine._ndi_send）
            from ndi_out import ndi_audio_enabled
            name = _mw.cfg["output"].get("ndi_name") or "EasyRealityAutoVJ"
            ndi = get_ndi(name, enable_audio=ndi_audio_enabled(_mw.cfg))
            _mw.cfg["output"]["ndi_enabled"] = True
            _mw.cfg.save()
            _mw.engine._ndi = ndi
            _mw.engine._ndi_fail = False
            print("[NDI] 已启用输出（运行时 %s），发送端将在第一帧按实际分辨率建立" % detail)
        else:
            _mw.cfg["output"]["ndi_enabled"] = False
            _mw.cfg.save()
            if _mw.engine._ndi is not None:
                _mw.engine._ndi.close()
                _mw.engine._ndi = None
        # NDI 音频：**必须 NDI 输出开着 + ndi_audio_enabled 为真**才发（默认关闭纯视频直出）。
        # 给采集循环同步一个布尔量：False 时它连每块的 asarray/reshape/copy 都省掉。
        try:
            from ndi_out import ndi_audio_enabled
            _mw.audio.state.ndi_audio_on = bool(
                s and ndi_audio_enabled(_mw.cfg))
        except Exception:
            pass

    def set_output_alpha(self, s):
        """Spout/NDI 的 Alpha 输出开关。

        ★ 只切画布格式：开启后引擎用 ARGB32（透明底/直通 alpha），Spout/NDI
          原样发送 BGRA+A；显示器输出仍由输出窗口铺黑底，物理显示器没有 alpha。
        ★ 运行中切换会重建一次画布（可能闪一帧），但不需要重启 Spout/NDI。
        """
        _mw = self._mw
        on = bool(s)
        # U2：多路 + 绑定屏 ⇒ 存到该屏（引擎按屏决定画布格式）
        _sc = _mw._bound_screen_for_output()
        if _sc is None:
            # 多路但当前没绑定屏（例如刚打开多屏页）⇒ 默认改**主屏**，
            # 否则只写遗留全局字段，下一次配置重建时会被按屏标志覆盖。
            try:
                import output_model as _om
                _cfg = _om.active_config(_mw.cfg.data)
                if _cfg and str(_cfg.get("mode") or "multi") == "multi":
                    _sc = _om.main_screen(_cfg)
            except Exception:                                  # noqa: BLE001
                _sc = None
        if _sc is not None:
            _sc["alpha"] = on
            _mw._commit_screen_output(_sc)
            return
        _mw.cfg["output"]["alpha_enabled"] = on
        try:
            _mw.engine.set_alpha_output(on)
        except Exception:
            pass
        _mw.cfg.save()

    def _ndi_audio_feed(self, pcm, sr):
        """把采集到的 PCM 投递给 NDI 发送端（运行在**音频转发线程**里）。

        ⚠ 本方法每秒被调用约 47 次，**绝不能每块都打日志**，因此门控原因用一个
          实例级的一次性去重标志 `self._ndi_audio_gate_logged`：
          只在「门控原因发生变化时」打一次，正常发送时复位。

        ⚠ 历史 BUG（现场"有画面没声音、日志空白"）：原来这里是**静默 return**，
          `ndi is None` 或 `cfg["output"]["ndi_enabled"]` 为假时一个日志都不打，
          导致用户完全无法判断音频到底卡在哪一环。现改为分情况打一次性诊断日志。
        """
        _mw = self._mw
        try:
            from ndi_out import ndi_audio_enabled
            if not ndi_audio_enabled(_mw.cfg):
                return
        except Exception:                                      # noqa: BLE001
            return
        # lazy 初始化一次性去重标志（不依赖 __init__，避免遗漏初始化分支）
        if not hasattr(_mw, "_ndi_audio_gate_logged"):
            _mw._ndi_audio_gate_logged = None
        try:
            ndi = _mw.engine._ndi
        except Exception:                                      # noqa: BLE001
            # engine 尚未就绪：按"发送端未建立"处理，且**不能**让异常冒泡
            ndi = None
        # ★ 2026-11-18：多屏模式没有 legacy `engine._ndi`，NDI 发送端在
        #   `engine._route_senders[sid]["ndi"]`。只喂 legacy 会导致多屏 NDI 静音。
        _ndi_list = []
        if ndi is not None:
            _ndi_list.append(ndi)
        try:
            for _ent in (getattr(_mw.engine, "_route_senders", None) or {}).values():
                _n = _ent.get("ndi") if isinstance(_ent, dict) else None
                if _n is not None:
                    _ndi_list.append(_n)
        except Exception:                                      # noqa: BLE001
            pass
        enabled = False
        try:
            enabled = bool(_mw.cfg["output"].get("ndi_enabled"))
        except Exception:                                      # noqa: BLE001
            enabled = False
        # ★★ 2026-10-07 新增门控：NDI 音频只在「开始自动 VJ」后才推流。
        #   用户要求：「ndi音频输出没有和开始自动vj绑定，没开始时也有输出」。
        #   未开始时**一个样本都不发**（不推静音、不推数据）—— 静音也是一条流，
        #   接收端会以为"有声音只是很轻"，反而更难判断。彻底不发最干净：
        #   接收端连不上音频就不显示音频电平表，语义明确。
        #   ⚠ 用 `getattr` 兜底：早期版本没有 `running` 属性时按"未运行"处理，
        #     但那种情况只可能是引擎还没建好（此时也不该发音频）。
        try:
            vj_running = bool(getattr(_mw.engine, "running", False))
        except Exception:                                      # noqa: BLE001
            vj_running = False
        # 正常路径（三个条件全真才发）
        if _ndi_list and enabled and vj_running:
            # ⚠ 这里**不再**调 `set_audio_rate()`：帧的采样率在 open() 时就被冻结，
            #   现在帧固定 48k、非 48k 的数据由 `feed_audio()` 自己重采样
            #   （原来每块告诉它一次采样率既无效又误导，见 _NDI音频诊断.md §1.3）。
            # ★ 首次喂入时把"开始真正发送"写进取证日志（现场可据此确认音频链路已通）
            if not getattr(_mw, "_ndi_audio_start_logged", False):
                _mw._ndi_audio_start_logged = True
                try:
                    from ndi_out import _health_write
                    _health_write("音频链路已通：开始把采集 PCM 投给 NDI（sr=%s，%d 路）"
                                  % (sr, len(_ndi_list)))
                except Exception:                              # noqa: BLE001
                    pass
            for _n in _ndi_list:
                try:
                    _n.feed_audio(pcm, sr)
                except Exception:                              # noqa: BLE001
                    pass
            # 恢复正常发送 → 复位去重标志，这样下次再被门控会重新报一次
            _mw._ndi_audio_gate_logged = None
            return
        # —— 门控分支：只在原因变化时打一次一次性日志（每秒 ~47 次调用，不能刷屏）——
        if not _ndi_list:
            reason = "sender_missing"
        elif not enabled:
            reason = "output_disabled"
        else:
            reason = "auto_not_running"
        if _mw._ndi_audio_gate_logged != reason:
            _mw._ndi_audio_gate_logged = reason
            _txt = ("[NDI] 音频门控：发送端尚未建立（engine._ndi is None），音频暂不发送"
                    if reason == "sender_missing" else
                    "[NDI] 音频门控：NDI 输出未启用，音频暂不发送"
                    if reason == "output_disabled" else
                    "[NDI] 音频门控：尚未「开始自动VJ」，音频暂不发送（开始后自动恢复）")
            # ⚠⚠ 必须**同时落盘**：打包后是 --windowed，没有控制台，只 print 等于没记
            #   （现场"有画面没声音、日志空白"能拖这么多轮，根因就是诊断全丢了）。
            #   复用 ndi_out 的落盘通道，保证 NDI 两侧取证写进同一个 output_health.log。
            try:
                print(_txt)
            except Exception:                                  # noqa: BLE001
                pass
            try:
                from ndi_out import _health_write
                _health_write(_txt.replace("[NDI] ", ""))
            except Exception:                                  # noqa: BLE001
                pass

    def _sync_frame_consumers(self, *_):
        _mw = self._mw
        try:
            multi_visible = False
            try:
                mp = getattr(_mw, "_multi_page", None)
                multi_visible = bool(
                    mp is not None
                    and getattr(_mw, "perf_stack", None) is not None
                    and _mw.perf_stack.currentWidget() is mp
                    and _mw.pages.currentIndex() == 0)
            except Exception:
                multi_visible = False
            any_out = _mw._any_output_window_visible()
            on = bool(_mw.preview_panel.preview_on()) or any_out or multi_visible
            _mw.engine.set_frame_consumers(on)
            try:
                _mw.engine.set_out_window_live(any_out)
            except Exception:                                  # noqa: BLE001
                pass
        except Exception:
            pass

    def _any_output_window_visible(self):
        _mw = self._mw
        try:
            if _mw.out_win is not None and _mw.out_win.isVisible():
                return True
            return any(w.isVisible() for w in (_mw.out_wins or {}).values())
        except Exception:                                          # noqa: BLE001
            return False

    def _on_display_windows_tick(self):
        """把引擎为每屏复制的最新帧送到各自的输出窗口。"""
        _mw = self._mw
        if getattr(_mw, "_closing", False):
            return
        # GPU 合成器的原生 GLFW 窗已经接管主屏显示。Qt 输出窗若还 Visible，
        # 会继续在 GUI 定时器里上传 1080p，把 engine 的 GPU 合成拖到 10fps。
        try:
            _engine_gpu_out = False
            try:
                _engine_gpu_out = bool(_mw.engine is not None and
                                       _mw.engine.gpu_native_display())
            except Exception:                              # noqa: BLE001
                _engine_gpu_out = False
            if _engine_gpu_out:
                # 旧单路 out_win 也必须隐藏：它是 1280x720 的 CPU 视图，
                # 留在最上层会把原生 1080p 窗挡住，看起来像"只渲染了左上角"。
                try:
                    if _mw.out_win is not None and _mw.out_win.isVisible():
                        _mw.out_win.hide()
                except Exception:                          # noqa: BLE001
                    pass
                # ★ 2026-12-01（用户现场：切分屏绑物理显示器后输出窗全黑）：
                #   原生 GLFW 输出窗只接管「主屏 / 独立屏」——渲染子进程只给这两类
                #   屏出 job，切分屏（`type="split"`）没有自己的原生窗。这里不能
                #   连切分屏的 Qt 输出窗一起隐藏，否则「主屏走原生 GL 窗 + 切分屏绑
                #   物理显示器」时切分屏那个窗又变黑；只保留切分屏等非实体屏窗，
                #   并继续把它们的裁剪帧喂进去。
                _ov_tids = set()
                try:
                    import output_model as _om
                    _ov_tids = set(_om.overlay_targets(_om.active_config(_mw.cfg.data)))
                except Exception:                      # noqa: BLE001
                    _ov_tids = set()
                _keep = set()
                for _sid, _w in list(_mw.out_wins.items()):
                    _t = str(getattr(_w, "_sid_type", "") or "")
                    if _t in ("main", "independent", "combined") and _sid not in _ov_tids:
                        try:
                            if _w.isVisible():
                                _w.hide()
                        except Exception:                  # noqa: BLE001
                            pass
                    else:
                        _keep.add(_sid)
                try:
                    _mw.engine.set_display_routes(_keep)
                except Exception:                          # noqa: BLE001
                    pass
                if not _keep:
                    return
        except Exception:                                      # noqa: BLE001
            pass
        if os.environ.get("AUTOVJ_SCENE_DEBUG") == "1":
            try:
                import stallwatch as _sw
                _fr = _mw.engine.display_frames() if _mw.engine is not None else {}
                _sc = _mw.engine.display_scenes() if _mw.engine is not None else {}
                _sw.log_line("[SCENE] tick wins=%d frames=%d scenes=%d"
                             % (len(_mw.out_wins or {}), len(_fr or {}), len(_sc or {})))
            except Exception:                              # noqa: BLE001
                pass
        try:
            if os.environ.get("AUTOVJ_OW_PROBE") == "1":
                _mw._ow_ticks = int(getattr(_mw, "_ow_ticks", 0)) + 1
            if not _mw.out_wins:
                return
            frames = _mw.engine.display_frames() if _mw.engine is not None else {}
            luts = _mw.engine.display_luts() if _mw.engine is not None else {}
            scenes = _mw.engine.display_scenes() if _mw.engine is not None else {}
            try:
                _flash = float(getattr(_mw.engine, "_bu_flash_alpha", 0) or 0.0) / 255.0
            except Exception:                                  # noqa: BLE001
                _flash = 0.0
            if not frames and not scenes:
                return
            # ★ 2026-11-26：引擎已经完成「GPU 合成 + 最终调色 + 闪白」，
            #   输出窗只负责把成品帧贴到屏幕。旧的「GPU 视图逐层套 LUT」
            #   路径（_gpu_color_offload / _gpu_scene_mode）会造成二次调色和
            #   逐层 LUT 花屏，这里永久关闭。
            try:
                if getattr(_mw.engine, "_gpu_color_offload", False):
                    _mw.engine.set_gpu_color_offload(False)
                if getattr(_mw.engine, "_gpu_scene_mode", False):
                    _mw.engine.set_gpu_scene_mode(False)
                if os.environ.get("AUTOVJ_SCENE_DEBUG") == "1":
                    try:
                        import stallwatch as _sw
                        _sw.log_line(
                            "[SCENE] ui engine-frame mode wins=%d frames=%d"
                            % (len(_mw.out_wins), len(frames or {})))
                    except Exception:                      # noqa: BLE001
                        pass
            except Exception:                              # noqa: BLE001
                pass
            # 引擎已把 LUT/闪白画进帧里；输出窗不能再套一次。
            _flash = 0.0
            # ★ 2026-11-26：主屏优先。多一个 1080p 窗口却没人看时，旧实现会
            #   和主屏抢同一个 GUI 定时器（两个 GL 视图各上传 8MB/帧 ⇒ 主屏
            #   只剩 17~21 帧）。主屏在时，窗口模式(-1)的副屏限 5fps（监视窗）；
            #   没有主屏（只开一块副屏）时不限，保持原来的 30fps。
            _ow_now = time.perf_counter()
            _items = list(_mw.out_wins.items())
            _items.sort(key=lambda kv: (0 if getattr(kv[1], "_sid_type", "") == "main"
                                        else 1))
            _main_vis = any(getattr(w, "_sid_type", "") == "main" and w.isVisible()
                            for _, w in _items)
            _vis_n = sum(1 for _, w in _items if w.isVisible())
            _cap_secondary = bool(_main_vis and _vis_n >= 2)
            _last_t = getattr(_mw, "_ow_sent_t", None)
            if _last_t is None:
                _last_t = {}
                _mw._ow_sent_t = _last_t
            for sid, win in _items:
                if (_cap_secondary
                        and getattr(win, "_sid_type", "") != "main"
                        and int(getattr(win, "_sid_display", -2)) == -1):
                    _dt = _ow_now - float(_last_t.get(sid, 0.0) or 0.0)
                    if _dt < (1.0 / 5.0) * 0.85:
                        continue
                    _last_t[sid] = _ow_now
                scene = scenes.get(sid) if scenes else None
                if scene is not None and win.isVisible() and win.is_gpu_view():
                    try:
                        win.set_scene(scene, scene.get("lut"), _flash)
                        if os.environ.get("AUTOVJ_OW_PROBE") == "1":
                            _mw._ow_n = int(getattr(_mw, "_ow_n", 0)) + 1
                    except Exception:                      # noqa: BLE001
                        pass
                    continue
                img = frames.get(sid)
                if img is not None and win.isVisible():
                    # ★ 2026-11-25（真机：多屏两路 GUI 与引擎抢 GIL，引擎掉到 20 帧）：
                    #   显示帧是 30fps 发布的，但引擎只有 20~30 帧；旧实现每 33ms
                    #   都把**同一张图**再 set_frame/update 一次，白烧 GUI 的 QPainter
                    #   GIL 时间。这里按对象身份判重：没有新帧就不重绘。
                    last = getattr(_mw, "_ow_last_img", None)
                    if last is None:
                        last = {}
                        _mw._ow_last_img = last
                    if last.get(sid) is img:
                        continue
                    last[sid] = img
                    win.set_frame(img, None, _flash)
                    # ★ 2026-11-25：`AUTOVJ_OW_PROBE=1` 时每秒写一行实际喂给
                    #   输出窗口的帧数（真机验收「显示器到底多少帧」用；平时零成本）。
                    if os.environ.get("AUTOVJ_OW_PROBE") == "1":
                        _mw._ow_n = int(getattr(_mw, "_ow_n", 0)) + 1
                        _ns = getattr(_mw, "_ow_n_sid", None)
                        if _ns is None:
                            _ns = {}
                            _mw._ow_n_sid = _ns
                        _ns[sid] = int(_ns.get(sid, 0)) + 1
        except Exception:                                          # noqa: BLE001
            if os.environ.get("AUTOVJ_SCENE_DEBUG") == "1":
                try:
                    import traceback as _tb
                    import stallwatch as _sw
                    _sw.log_line("[SCENE] tick EXC " + _tb.format_exc().splitlines()[-1])
                except Exception:                          # noqa: BLE001
                    pass
        try:
            if os.environ.get("AUTOVJ_OW_PROBE") == "1":
                now = time.perf_counter()
                t0 = float(getattr(_mw, "_ow_t", 0.0) or 0.0)
                if not t0:
                    _mw._ow_t = now
                elif now - t0 >= 1.0:
                    n = int(getattr(_mw, "_ow_n", 0))
                    _tk = int(getattr(_mw, "_ow_ticks", 0))
                    _ns = dict(getattr(_mw, "_ow_n_sid", None) or {})
                    _mw._ow_n = 0
                    _mw._ow_ticks = 0
                    _mw._ow_n_sid = {}
                    _mw._ow_t = now
                    import stallwatch
                    stallwatch.log_line("[OW] set_frame=%d/s ticks=%d windows=%d per=%s"
                                        % (n, _tk, len(_mw.out_wins or {}),
                                           " ".join("%s:%d" % (k[:8], v)
                                                    for k, v in _ns.items())))
        except Exception:                                          # noqa: BLE001
            pass

    def _startup_close_outputs(self):
        """启动时收起所有输出窗口/显示器；NDI、Spout、Alpha 配置保持不变。"""
        _mw = self._mw
        # 用户已经手动点过“输出显示器”→ 后续启动校正定时器不能再把窗口关掉。
        if bool(getattr(_mw, "_user_output_changed", False)):
            return
        # 2026-11-26：不仅“收起”，还要把持久化设置改成「关闭」，
        # 这样下次启动、单屏/多屏都不会再自动弹显示器输出。
        try:
            _mw._force_all_displays_closed()
            _cb = _mw.output_panel.screen_combo
            _cb.blockSignals(True)
            _cb.setCurrentIndex(0)
            _cb.blockSignals(False)
        except Exception:                                      # noqa: BLE001
            pass
        try:
            import output_model as _om
            _c = _om.active_config(_mw.cfg.data)
            if _c is not None:
                _mw.engine.set_output_config(_c)
        except Exception:                                      # noqa: BLE001
            pass
        try:
            _mw.out_win.hide()
        except Exception:                                      # noqa: BLE001
            pass
        try:
            _mw._hide_extra_output_windows()
        except Exception:                                      # noqa: BLE001
            pass
        for win in list(getattr(_mw, "out_wins", {}).values()):
            try:
                win.hide()
            except Exception:                                  # noqa: BLE001
                pass
        try:
            _mw.engine.set_display_routes(set())
        except Exception:                                      # noqa: BLE001
            pass
        try:
            _mw.engine.set_frame_consumers(bool(_mw.preview_panel.preview_on()))
        except Exception:                                      # noqa: BLE001
            pass

    def _hide_extra_output_windows(self):
        """收起并销毁非主屏输出窗口（切回单路/普通演出台时）。"""
        _mw = self._mw
        try:
            _mw.engine.set_display_routes(set())
        except Exception:                                          # noqa: BLE001
            pass
        for sid, win in list(getattr(_mw, "out_wins", {}).items()):
            try:
                win.hide()
            except Exception:                                      # noqa: BLE001
                pass
            if win is not getattr(_mw, "out_win", None):
                try:
                    win.deleteLater()
                except Exception:                                  # noqa: BLE001
                    pass
        _mw.out_wins = {}
        _mw._out_win_state = {}

    def _on_native_display_changed(self, on):
        """GPU 合成器接管/释放原生主屏输出窗时，同步 Qt 输出窗。"""
        _mw = self._mw
        if getattr(_mw, "_closing", False):
            return
        try:
            if on:
                # 原生 GLFW 窗只接管主屏/独立屏；叠加目标仍由引擎合成，需要 Qt 输出窗。
                try:
                    _mw.engine.set_display_routes(set())
                except Exception:                          # noqa: BLE001
                    pass
                _mw._ensure_multi_output_windows()
                return
            _mw.apply_output_screen()
        except Exception:                                      # noqa: BLE001
            pass

    def _ensure_multi_output_windows(self):
        """多屏多路：每块屏一个输出窗口，各自全屏到自己的 `display` 显示器。

        ★ 2026-11-16（用户原话）：A 屏设了主屏幕输出，点 B 屏后主屏输出又变成 B 屏，
        没法给不同屏幕设不同输出。根因是以前**只有一个** `out_win`，切屏只是把
        同一个窗口搬到新显示器。现在主屏继续用 `out_win`，其余屏各建一个窗口。
        """
        _mw = self._mw
        if getattr(_mw, "_closing", False):
            return
        try:
            import output_model as _om
            cfg = _om.active_config(_mw.cfg.data)
        except Exception:                                          # noqa: BLE001
            cfg = None
        if not cfg:
            return
        overlay_targets = set(_om.overlay_targets(cfg))
        screens = [s for s in (cfg.get("screens") or [])
                   if s.get("include", True) is not False
                   and str(s.get("type") or "") != "copy"]
        # GPU 合成器已经用原生 GLFW 窗口接管主屏显示；不要再开 Qt 主输出窗
        # （两个窗口会互相遮挡，而且 Qt 窗口的 GL 上传正是慢帧来源）。
        try:
            _native_main = bool(_mw.engine.gpu_native_display())
            _native_render = bool(getattr(_mw.engine, "render_process_active", lambda: False)())
        except Exception:                                      # noqa: BLE001
            _native_main = False
            _native_render = False
        qscreens = QGuiApplication.screens()
        wanted = {}
        used_disp = {}
        for s in screens:
            sid = str(s.get("id") or "")
            if not sid:
                continue
            try:
                disp = int(s.get("display", -2))
            except (TypeError, ValueError):
                disp = -2
            if disp < 0 or disp >= len(qscreens):
                continue
            if _native_main and str(s.get("type") or "") == "main" and sid not in overlay_targets:
                continue
            # Each physical main/independent screen has its own GLFW renderer.
            # Opening another Qt window on that monitor causes duplicate uploads
            # and competing fullscreen windows, even if the main screen is off.
            if (_native_render and disp >= 0
                    and s.get("type") in ("main", "independent")
                    and sid not in overlay_targets):
                continue
            # Legacy windowed or duplicate routes stay closed in multi-output.
            if disp >= 0:
                if disp in used_disp:
                    continue
                else:
                    used_disp[disp] = sid
            wanted[sid] = (s, disp)
        # 收起/销毁已经关闭或已经不存在的屏
        for sid, win in list(_mw.out_wins.items()):
            if sid in wanted:
                continue
            try:
                win.hide()
            except Exception:                                      # noqa: BLE001
                pass
            if win is not _mw.out_win:
                try:
                    win.deleteLater()
                except Exception:                              # noqa: BLE001
                    pass
            _mw.out_wins.pop(sid, None)
        for sid, (s, disp) in wanted.items():
            win = _mw.out_wins.get(sid)
            if win is None:
                if str(s.get("type") or "") == "main":
                    win = _mw.out_win
                else:
                    win = OutputWindow(_mw.cfg)
                    try:
                        win.visibility_changed.connect(_mw._sync_frame_consumers)
                    except Exception:                          # noqa: BLE001
                        pass
                _mw.out_wins[sid] = win
            try:
                # ★ 2026-11-25：多路输出 + GPU 加速开 ⇒ 强制新纹理视图；
                #   单路仍旧按原规则（1:1 CPU，明显放大才 GPU），不动现有多屏单路。
                _gpu_on = True
                try:
                    _gpu_on = bool((_mw.cfg.get("perf") or {}).get(
                        "gpu_decode", True))
                except Exception:                          # noqa: BLE001
                    _gpu_on = True
                # 2026-11-26：主屏 / 全屏副屏仍用 GLTextureView（真机单窗实测
                #   引擎 31、输出 30；CPU 视图会因 QPainter 持 GIL 把引擎拖到
                #   27）。窗口模式(-1)的副屏用 CPU 视图，并由 `_on_display_-
                #   windows_tick` 限到 5fps —— 它只是监视窗，不能和主屏抢 GUI。
                try:
                    _sid_type = str(s.get("type") or "")
                    _sid_disp = int(disp)
                except Exception:                              # noqa: BLE001
                    _sid_type, _sid_disp = "", -2
                _force = bool(_gpu_on and len(wanted) > 1
                              and (_sid_type == "main" or _sid_disp >= 0)
                              and os.environ.get("AUTOVJ_FORCE_CPU_VIEW") != "1")
                win._force_gl = bool(_force
                                     or os.environ.get("AUTOVJ_FORCE_GL_VIEW") == "1")
                win._sid_type = _sid_type
                win._sid_display = _sid_disp
                try:
                    win._sync_view_backend()
                except Exception:                          # noqa: BLE001
                    pass
            except Exception:                                 # noqa: BLE001
                pass
            try:
                win._alpha_screen = bool(s.get("alpha"))
            except Exception:                                  # noqa: BLE001
                pass
            title = "Easy Reality Output - %s" % (s.get("name") or sid)
            try:
                if win.windowTitle() != title:
                    win.setWindowTitle(title)
            except Exception:                                  # noqa: BLE001
                pass
            # ★ 2026-11-17：状态没变就**不要**再 showFullScreen。
            #   这个调用会触发 Windows 窗口激活/几何重排；多屏时每切一次屏
            #   都把全部窗口重新全屏一遍 ⇒ 用户看到 UI 按键要等几秒。
            # ★ 2026-12-01（用户现场）：切分屏也走**同一条**全屏创建路径，
            #   只是帧来源不同（源屏成品帧按 uv 裁，见 engine._split_route_frame）；
            #   区别仅在 topmost=False：输出窗不置顶、不抢前台，主程序能盖上去。
            _state = ("full", disp)
            _target = qscreens[disp]
            _same = False
            try:
                _same = (_mw._out_win_state.get(sid) == _state
                         and win.isVisible()
                         and win.is_output_fullscreen()
                         and win.screen() == _target)
            except Exception:                                  # noqa: BLE001
                _same = False
            if not _same:
                # Borderless full-screen uses WindowNoState, not Qt.FullScreen.
                # ★ 2026-12-01：切分屏与主屏/独立屏共用这一条创建分支，唯一差异
                #   是切分屏传 topmost=False（它没有原生 GLFW 窗，只能由这条
                #   Qt 窗路径创建，因此不能置顶/抢前台）。主屏/独立屏仍按原签名
                #   调用，输出行为一行未变。
                if str(s.get("type") or "") == "split":
                    win.show_fullscreen_on(_target, topmost=False)
                else:
                    win.show_fullscreen_on(_target)
                _mw._out_win_state[sid] = _state
        # 清掉已经不在 wanted 里的旧状态
        for sid in list(_mw._out_win_state.keys()):
            if sid not in wanted:
                _mw._out_win_state.pop(sid, None)
        try:
            _mw.engine.set_display_routes(set(wanted))
        except Exception:                                      # noqa: BLE001
            pass
        _mw._sync_frame_consumers()

    def apply_output_screen(self, screen=None):
        # ★ 2026-11-26：只有**原生 GLFW 输出窗**才需要把 Qt 输出窗藏起来。
        #   GPU 渲染进程已启用但 native=False（窗口模式/未绑定显示器）时，
        #   Qt 输出窗仍应正常显示；以前只判断 render_process_active()，
        #   单屏/窗口模式下会把输出窗一起藏掉，表现为“打不开显示器输出”。
        _mw = self._mw
        if getattr(_mw, "_closing", False):
            return
        try:
            if bool(getattr(_mw.engine, "gpu_native_display", lambda: False)()):
                try:
                    _mw.engine.set_single_out_full(False)
                except Exception:                          # noqa: BLE001
                    pass
                # ★ 2026-12-01：原生 GLFW 窗只接管「主屏 / 独立屏」——渲染子进程
                #   只给这两类屏出 job，切分/复制屏没有自己的原生窗。以前这里把
                #   所有 Qt 输出窗一起藏掉并清空 display 路由，于是「主屏走原生 GL
                #   窗时切分屏打不开显示器输出」。现在只藏实体屏窗口；切分/复制屏
                #   的 Qt 窗继续由多屏创建逻辑打开并保留其 display 路由（喂同一份
                #   裁剪帧）。没有绑定显示器的切分屏仍是关闭状态。
                _ov_tids = set()
                try:
                    import output_model as _om
                    _ov_tids = set(_om.overlay_targets(_om.active_config(_mw.cfg.data)))
                except Exception:                              # noqa: BLE001
                    _ov_tids = set()
                try:
                    for _sid, _w in list((_mw.out_wins or {}).items()):
                        if _w is None:
                            continue
                        _t = str(getattr(_w, "_sid_type", "") or "")
                        if _t in ("split", "copy") or _sid in _ov_tids:
                            continue
                        if _w.isVisible():
                            _w.hide()
                except Exception:                          # noqa: BLE001
                    pass
                try:
                    _main_id = ""
                    try:
                        import output_model as _om2
                        _main_id = str((_om2.main_screen(
                            _om2.active_config(_mw.cfg.data)) or {}).get("id") or "")
                    except Exception:                          # noqa: BLE001
                        _main_id = ""
                    if (_mw.out_win is not None
                            and str(getattr(_mw.out_win, "_sid_type", "") or "")
                            not in ("split", "copy")
                            and _main_id not in _ov_tids):
                        _mw.out_win.hide()
                except Exception:                          # noqa: BLE001
                    pass
                _mw._ensure_multi_output_windows()
                return
        except Exception:                                      # noqa: BLE001
            pass
        # ★ 2026-11-16：多屏**多路**下每块屏一个输出窗口；单路/普通演出台仍用全局一份。
        try:
            import output_model as _om
            cfg = _om.active_config(_mw.cfg.data)
            multi_route = (_mw._multi_ui_active()
                           and str((cfg or {}).get("mode") or "multi") == "multi")
        except Exception:                                          # noqa: BLE001
            multi_route = False
        if multi_route:
            try:
                _mw.engine.set_single_out_full(False)
            except Exception:                                  # noqa: BLE001
                pass
            _mw._ensure_multi_output_windows()
            return
        _mw._hide_extra_output_windows()
        idx = int(_mw.cfg["output"].get("screen", -2))
        screens = QGuiApplication.screens()
        if idx <= -2 or (_mw._multi_ui_active() and idx < 0):
            # ★ S2 #14：「关闭」⇒ 不弹输出窗口（默认行为）。引擎照常合成，
            #   Spout/NDI 发送不受影响（它们不走显示器窗口）。
            try:
                _mw.engine.set_single_out_full(False)
            except Exception:                                  # noqa: BLE001
                pass
            try:
                _mw.out_win.hide()
            except Exception:                                     # noqa: BLE001
                pass
            try:
                _mw.engine.set_frame_consumers(
                    bool(_mw.preview_panel.preview_on()))
            except Exception:                                     # noqa: BLE001
                pass
            return
        if 0 <= idx < len(screens):
            if not (_mw.out_win.isVisible() and _mw.out_win.is_output_fullscreen()
                    and _mw.out_win.screen() == screens[idx]):
                _mw.out_win.show_fullscreen_on(screens[idx])
        else:
            _mw.out_win.show_windowed()
        try:
            _mw.engine.set_single_out_full(True)
        except Exception:                                      # noqa: BLE001
            pass
        try:
            _mw.engine.set_frame_consumers(
                bool(_mw.preview_panel.preview_on()) or _mw.out_win.isVisible())
        except Exception:
            pass

    def reset_window_size(self):
        """手动重置输出窗口大小（输出设置里的按钮）"""
        _mw = self._mw
        _mw.out_win.reset_window_size()

    def _load_settings_to_ui(self):
        # ★ 2026-11-26：主屏幕 = 全局设置。先把旧主屏 params 搬进全局（幂等）。
        _mw = self._mw
        try:
            _mw._migrate_main_screen_params_to_global()
        except Exception:                                      # noqa: BLE001
            pass
        a = _mw.cfg["auto"]
        # 配置 -1=关闭、0~3=低~极高；下拉索引 = 配置值 + 1（0=关闭）。
        # 钳到有效档位，脏配置越界时 setCurrentIndex 会被 Qt 忽略 → 界面与配置对不上
        try:
            _iv = int(a.get("intensity", 1))
        except (TypeError, ValueError):
            _iv = 1
        _mw.settings.intensity.setCurrentIndex(max(0, min(4, _iv + 1)))
        tr_ov = a.get("transition") if isinstance(a.get("transition"), str) else ""
        tr_ov = (_mw.cfg["mode"].get("transition") or tr_ov or "")
        try:
            _mw.settings.transition.setCurrentIndex(["", "fade", "cut", "slide", "zoom", "glitch"].index(tr_ov))
        except ValueError:
            _mw.settings.transition.setCurrentIndex(0)
        _mw.settings.energy_map.setChecked(a.get("energy_map", True))
        _mw.settings.bpm_sync.setChecked(a.get("bpm_speed_sync", True))
        # 节拍网格（八拍乐句对齐）：默认开。setChecked 会触发 stateChanged → engine_cfg 再写一遍
        # 配置（值相同无副作用）。
        _mw.settings.chk_beat_grid.setChecked(a.get("beat_grid", True))
        # 渲染帧率：60 / 30 / 20（脏值一律回落到 60）
        try:
            _rf = int((_mw.cfg["perf"] or {}).get("render_fps", 60) or 60)
        except Exception:
            _rf = 60
        _mw.settings.render_fps.setCurrentIndex({60: 0, 30: 1, 20: 2}.get(_rf, 0))
        # GPU 解码（实验）：配置 → 复选框 + 模块总闸（复选框 setChecked 会触发 stateChanged
        # → set_gpu_decode 再写一遍配置，值相同无副作用）
        try:
            _gd = bool((_mw.cfg["perf"] or {}).get("gpu_decode", False))
        except Exception:
            _gd = False
        # ★★ 2026-10-28（现场：开了 GPU 解码就只剩启动画面、主窗口永不来）：
        #   `chk_gpu` 连的是 `main.set_gpu_decode`（会同步跑 `mm.gpu_status()` 探测）。
        #   启动回填时控件默认 False、config 可能是 True ⇒ 值变了 ⇒ 触发信号 ⇒
        #   在 `__init__` 里同步阻塞（GLWorker 不就绪时直接冻死）。
        #   ⇒ 回填状态必须 blockSignals；真正的 `mm.set_gpu_decode(_gd)` 下面单独调，
        #     探测留给用户手动点开关时再做（那时界面已经起来了）。
        try:
            _mw.settings.chk_gpu.blockSignals(True)
            _mw.settings.chk_gpu.setChecked(_gd)
        finally:
            _mw.settings.chk_gpu.blockSignals(False)
        # 工具条上的同一个开关也要跟上（两个入口共享状态）
        try:
            _mw.btn_gpu.blockSignals(True)
            _mw.btn_gpu.setChecked(_gd)
            _mw.btn_gpu.blockSignals(False)
        except Exception:
            pass
        try:
            import media_manager as mm
            mm.set_gpu_decode(_gd)
            if _gd:
                import glctx
                glctx.preinit()      # 主线程先 init glfw（解码线程只建窗口）
        except Exception:
            pass
        # 能量校正滑条已无 UI（2026-10-18）；配置值在 __init__ 里直接写进 audio.energy_scale。
        m = _mw.cfg["mode"]
        manual = m.get("manual", "auto")
        if str(manual) == SWITCH_MANUAL:
            _mw.settings.mode_combo.setCurrentIndex(5)
        elif m.get("auto", True) or manual in (None, "auto"):
            _mw.settings.mode_combo.setCurrentIndex(0)
        elif manual in SWITCH_MODES:
            _mw.settings.mode_combo.setCurrentIndex(SWITCH_MODES.index(manual) + 1)
        else:
            _mw.settings.mode_combo.setCurrentIndex(0)
        b = _mw.cfg["beat"]
        _mw.settings.chk_beat_alt.setChecked(bool(b.get("enabled", False)))
        _mw.settings.beat_pick.setCurrentIndex(0 if b.get("pick_mode", "seq") == "seq" else 1)
        try:
            _mw.settings.beat_interval.setCurrentIndex(
                [0.25, 0.5, 1, 2, 4, 8, 16].index(float(b.get("interval_beats", 1) or 1)))
        except ValueError:
            _mw.settings.beat_interval.setCurrentIndex(2)
        try:
            _mw.settings.beat_end.setCurrentIndex(["loop", "reverse"].index(b.get("end_action", "loop")))
        except ValueError:
            _mw.settings.beat_end.setCurrentIndex(0)
        try:
            _mw.settings.sync_beat_section()
        except Exception:                                      # noqa: BLE001
            pass
        # Kv 主视觉图层设置回填（此时 signal 已建，setValue 会触发写回，值一致无害）
        k = _mw.cfg["kv"]
        _mw.settings.kv_db.setValue(int(round(float(k.get("db_threshold", -50.0)) * 10)))
        _mw.settings.kv_silent.setValue(int(round(float(k.get("silent_delay", 2.0)) * 10)))
        _mw.settings.kv_resume.setValue(int(round(float(k.get("resume_delay", 2.5)) * 10)))
        _mw.settings.kv_in_dur.setValue(int(round(float(k.get("in_dur", 1.5)) * 10)))
        _mw.settings.kv_out_dur.setValue(int(round(float(k.get("out_dur", 1.5)) * 10)))
        _mw.settings.kv_switch.setValue(int(round(float(k.get("switch_sec", 0.0)) * 10)))
        try:
            _mw.settings.kv_in_trans.setCurrentIndex(
                ["fade", "cut", "glitch"].index(k.get("in_trans", "fade")))
        except ValueError:
            _mw.settings.kv_in_trans.setCurrentIndex(0)
        try:
            _mw.settings.kv_out_trans.setCurrentIndex(
                ["fade", "cut", "zoom"].index(k.get("out_trans", "fade")))
        except ValueError:
            _mw.settings.kv_out_trans.setCurrentIndex(0)
        # 颜色渲染回填
        # 注意：Config 是 dict 风格、没有 .get()，只能 cfg["color"]（内层才是普通 dict）
        col = _mw.cfg["color"]
        _mw.settings.chk_color_on.setChecked(bool(col.get("on", True)))
        _mw.settings.chk_color_auto.setChecked(bool(col.get("auto", True)))
        _mw.settings.color_mode.setCurrentIndex(1 if col.get("mode") == "duotone" else 0)
        _mw.settings.color_strength.setValue(int(col.get("strength", 60)))
        _mw.settings.color_rotate.setValue(int(col.get("rotate_sec", 45)))
        _mw.settings.chk_color_burst.setChecked(bool(col.get("burst", True)))
        fmode = col.get("flicker_mode")
        if fmode is None:                    # 老配置：从旧的 skip_flicker 推断
            fmode = "on" if col.get("skip_flicker", True) else "off"
        try:
            _mw.settings.color_flicker.setCurrentIndex(["on", "off", "random"].index(fmode))
        except ValueError:
            _mw.settings.color_flicker.setCurrentIndex(0)
        _mw.settings.btn_color_bypass.setChecked(bool(col.get("bypass", False)))
        # 手动锁定若已过期就不再高亮（避免看起来像锁着其实已回自动）
        # ⚠ 与 colorfx.tick 同口径：墙钟 + 「0 <= 已过时间 < hold」。
        #   旧配置里存的是 perf_counter，算出来是负数或天文数字 ⇒ 判为已过期（自动迁移）。
        import time as _t
        lock = str(col.get("manual_color", "") or "")
        _el = _t.time() - float(col.get("manual_t", 0.0) or 0.0)
        if lock and not (0.0 <= _el < float(col.get("manual_hold", 10.0) or 10.0)):
            lock = ""
        _mw.settings.sync_color_palette(lock)
        # 后处理特效回填
        p = _mw.cfg["postfx"]
        if getattr(_mw.settings, "dj_filter", None) is not None:
            _mw.settings.dj_filter.reload_target()
        _mw.settings.chk_postfx_on.setChecked(bool(p.get("enabled", True)))
        mi = 1 if p.get("mode", "auto") == "manual" else 0
        _mw.settings.postfx_mode.setCurrentIndex(mi)
        _mw.settings.postfx_auto_page.setVisible(mi == 0)
        _mw.settings.postfx_manual_page.setVisible(mi == 1)
        _mw.settings.postfx_global.setValue(int(p.get("global_level", 60)))
        _mw.settings.postfx_auto.setChecked(bool(p.get("auto", True)))
        try:
            _mw.settings.postfx_hold.setCurrentIndex(
                [0, 8, 16, 32, 64].index(int(p.get("auto_hold_beats", 0) or 0)))
        except ValueError:
            _mw.settings.postfx_hold.setCurrentIndex(0)
        self._reload_spectrum()
        for key, e in (p.get("effects") or {}).items():
            if key == "spectrum":
                continue
            cb = _mw.settings.postfx_checks.get(key)
            sl = _mw.settings.postfx_sliders.get(key)
            if cb is not None:
                cb.setChecked(bool(e.get("on", False)))
            if sl is not None:
                sl.setValue(int(e.get("level", 0)))
        o = _mw.cfg["output"]
        w, h = o.get("width", 1280), o.get("height", 720)
        try:
            _mw.output_panel.resolution.setCurrentIndex(
                [(1280, 720), (1920, 1080), (1080, 1920), (1080, 1080)].index((w, h)))
        except ValueError:
            _mw.output_panel.resolution.setCurrentIndex(0)
        try:
            _le = _mw.output_panel.resolution.lineEdit()
            if _le is not None:
                _le.home(False)
        except Exception:                                          # noqa: BLE001
            pass
        _mw.output_panel.chk_aspect.setChecked(o.get("aspect_lock", True))
        _mw.output_panel.chk_border.setChecked(o.get("borderless", False))
        _mw.output_panel.chk_top.setChecked(o.get("always_top", False))
        # ★ 2026-11-17（用户：启动时自动弹出 Easy Reality Output）：
        #   回填「输出显示器」下拉时**必须 blockSignals**。否则 setCurrentIndex
        #   会触发 `set_output_screen -> apply_output_screen`，把上次选的
        #   窗口模式/显示器在**启动瞬间**直接弹出来。
        #   启动只回填界面；真正显示输出窗口仍然由「开始自动VJ」或用户改设置触发。
        try:
            _cb = _mw.output_panel.screen_combo
            _cb.blockSignals(True)
            try:
                _cb.setCurrentIndex(max(0, _cb.findData(int(o.get("screen", -2)))))
            finally:
                _cb.blockSignals(False)
        except Exception:                                      # noqa: BLE001
            try:
                _cb = _mw.output_panel.screen_combo
                _cb.blockSignals(True)
                _cb.setCurrentIndex(0)
                _cb.blockSignals(False)
            except Exception:                                  # noqa: BLE001
                pass
        # ★ S2 #3/#4/#14：启动时也按当前配置的模式决定「输出设置」显示哪些项
        try:
            import output_model as _om0
            _c0 = _om0.active_config(_mw.cfg.data)
            _mw.output_panel.set_mode(str((_c0 or {}).get("mode", "multi"))
                                      if _mw._multi_ui_active() else "stage")
        except Exception:                                        # noqa: BLE001
            pass
        _mw.output_panel.chk_spout.setChecked(o.get("spout_enabled", False))
        # Alpha 开关：只回填，不触发 set_output_alpha（引擎已按配置初始化画布格式）
        _wa = _mw.output_panel.chk_alpha
        _wa.blockSignals(True)
        _wa.setChecked(bool(o.get("alpha_enabled", False)))
        _wa.blockSignals(False)
        # ★ 2026-10-30（用户：「不要输入框 把名字写死」）：界面已无输入框，
        #   这里把配置里的旧值**统一成常量**，保证 engine 实际用的名字与界面显示一致
        #   （否则旧配置里残留的自定义名会让 OBS 里看到的和界面对不上）。
        o["spout_name"] = DEFAULT_SPOUT_NAME
        # ⚠⚠ NDI：用配置回填 UI **必须屏蔽信号**（2026-10-01 修，现场"没声音"的直接原因）
        #   原来直接 `setChecked(ndi_enabled)` 会触发 `set_ndi_enabled()` 槽，而那个槽里会做
        #   运行时探测 ⇒ 启动时弹「NDI 不可用」/把已存值改写。这里只回填、不触发槽。
        _w = _mw.output_panel.chk_ndi
        _w.blockSignals(True)
        _w.setChecked(bool(o.get("ndi_enabled", False)))
        _w.blockSignals(False)
        o["ndi_name"] = DEFAULT_NDI_NAME
        _mw.output_panel._update_ndi_full()
        # 信号被屏蔽了，槽不会再跑 ⇒ 这里显式同步一次采集侧的布尔量（不要在这里做运行时探测：
        # 启动时弹「NDI 不可用」会很烦；真正的探测交给 set_ndi_enabled）
        try:
            from ndi_out import ndi_audio_enabled
            _mw.audio.state.ndi_audio_on = bool(
                o.get("ndi_enabled") and ndi_audio_enabled(_mw.cfg))
        except Exception:                                          # noqa: BLE001
            pass
        # ⚠ 同样因为信号被屏蔽，原来"靠 setChecked 触发 set_ndi_enabled ⇒ 启动即启用 NDI"
        #   这条路径没了，必须显式补上，否则重启后 NDI 输出不会自动恢复。
        #   这里**不弹窗**（启动弹窗很烦）：运行时不可用就只记日志 + 把勾去掉，
        #   用户手动再勾时会由 set_ndi_enabled 给出完整说明。
        try:
            eng = getattr(_mw, "engine", None)
            if o.get("ndi_enabled") and eng is not None:
                from ndi_out import get_ndi, ndi_audio_enabled, probe_runtime
                _ok, _detail = probe_runtime()
                if _ok:
                    eng._ndi = get_ndi(
                        o.get("ndi_name") or "EasyRealityAutoVJ",
                        enable_audio=ndi_audio_enabled(_mw.cfg))
                    eng._ndi_fail = False
                    print("[NDI] 启动恢复输出（运行时 %s）；发送端等第一帧按实际分辨率建立"
                          % _detail)
                else:
                    print("[NDI] 启动时运行时不可用，NDI 输出未启用：%s" % _detail)
                    _mw.cfg["output"]["ndi_enabled"] = False
                    # ⚠ 同步把 ndi_audio 配置也落回 False：否则 config 里仍是 True，
                    #   下次启动会照旧喂音频（NDI 输出都没开，音频投递必然被门控拦下）。
                    _mw.cfg["output"]["ndi_audio"] = False
                    _mw.output_panel.chk_ndi.blockSignals(True)
                    _mw.output_panel.chk_ndi.setChecked(False)
                    _mw.output_panel.chk_ndi.blockSignals(False)
                    try:
                        _mw.audio.state.ndi_audio_on = False
                    except Exception:                          # noqa: BLE001
                        pass
                    print("[NDI] NDI 运行时不可用 → 已同步关闭 NDI 音频")
        except Exception as _e:                                    # noqa: BLE001
            print("[NDI] 启动恢复 NDI 失败：%s" % _e)
        # Kv 主视觉图层设置区显隐（按当前是否已存在 Kv 图层）
        _mw.settings.sync_kv_section()
