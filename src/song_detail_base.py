# -*- coding: utf-8 -*-
"""歌曲详情对话框共享基类（演出端 MusicDetailDialog 与 ERLIB ErlibDetailDialog 共用）。

UI 布局、波形交互、BPM 分段右键菜单、试听播放与异步重新分段逻辑统一收口在此模块，
子类只实现各自数据源（本地 `music_meta` 与 `.eravjlib` 工作库）的读写适配器。
"""
from __future__ import annotations

from copy import deepcopy
import os
import sys

from PySide6.QtCore import QEvent, QSettings, QThread, QTimer, Signal, Qt
from PySide6.QtWidgets import (
    QDialog, QDoubleSpinBox, QFormLayout, QFrame, QHBoxLayout,
    QInputDialog, QLabel, QMenu, QMessageBox, QPushButton,
    QVBoxLayout, QWidget, QSlider,
)

_SRC = os.path.dirname(os.path.abspath(__file__))
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from i18n import T, Tf
import sections as S                                        # noqa: E402
from section_ui import EnergySectionDialog                   # noqa: E402


def _spin_silent(spin, val):
    """静默设置 QDoubleSpinBox 数值，避免回填期间触发 edited 信号。"""
    try:
        spin.blockSignals(True)
        spin.setValue(float(val))
    except (TypeError, ValueError):
        pass
    finally:
        try:
            spin.blockSignals(False)
        except Exception:                                        # noqa: BLE001
            pass


def _lazy_waveform(path, decode_fn=None):
    """读取 .wj 波形缓存；缺失时使用指定解码器计算并回写缓存。"""
    if not path or not os.path.isfile(path):
        return None
    try:
        import waveform as _wf
    except Exception:                                            # noqa: BLE001
        return None
    try:
        wf = _wf.waveform_load(path)
        if wf:
            return wf
    except Exception:                                            # noqa: BLE001
        pass
    try:
        if decode_fn is None:
            from erlib.scanner import decode as decode_fn
        sig, sr, _dur = decode_fn(path)
        wf = _wf.waveform_from_signal(sig, sr)
        if wf:
            try:
                _wf.waveform_save(path, wf)
            except Exception:                                    # noqa: BLE001
                pass
        return wf
    except Exception:                                            # noqa: BLE001
        return None


class _ResegmentWorker(QThread):
    """后台解码与重算能量段落，避免阻塞 UI 线程。"""

    done = Signal(object)
    failed = Signal(str)

    def __init__(self, path, bpm, anchor, decode_fn=None, parent=None, *,
                 grid=None, file_size=None, file_md5=None):
        super().__init__(parent)
        self._path = str(path)
        self._bpm = float(bpm)
        self._anchor = float(anchor)
        self._decode_fn = decode_fn
        self._grid = deepcopy(grid or {})
        self._file_size = file_size
        self._file_md5 = file_md5

    def run(self):
        try:
            if self.isInterruptionRequested():
                return
            before = os.stat(self._path)
            if self._file_size and int(self._file_size) != before.st_size:
                raise ValueError("音频已变化，请重新定位")
            if self._file_md5:
                from fp import file_md5
                if file_md5(self._path).lower() != str(self._file_md5).lower():
                    raise ValueError("音频已变化，请重新定位")
            if self.isInterruptionRequested():
                return
            if self._decode_fn is not None:
                sig, sr, dur = self._decode_fn(self._path)
            else:
                from audio_decode import decode_mono
                sig, sr, dur = decode_mono(self._path, maxsec=None)
            if self.isInterruptionRequested():
                return
            from erlib.dj2106.scan16 import analyze
            self._grid.update(anchor=self._anchor, beat_len=60.0 / self._bpm, bpm=self._bpm)
            updated = analyze(self._path, sig, sr, dur, self._grid)
            # Match LIB's BPM-only action. Automatic performance candidates
            # and model-side grid edits must not replace the user's markers.
            got = updated["sections"]
            raw = updated["sections_raw"] or got
            after = os.stat(self._path)
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise ValueError("扫描期间音频文件已变更")
            if not got:
                raise ValueError("特征不足，保留原段落")
        except Exception as exc:                                 # noqa: BLE001
            if not self.isInterruptionRequested():
                self.failed.emit("%s: %s" % (type(exc).__name__, exc))
            return
        if not self.isInterruptionRequested():
            self.done.emit({
                "bpm": self._bpm,
                "anchor": self._anchor,
                "got": got,
                "raw": raw,
            })


class SongDetailDialogBase(QDialog):
    """歌曲详情通用编辑对话框；由子类提供加载与持久化实现。"""

    ENABLE_BUILD_UP = False
    SHOW_AUTO_SRC = True

    def __init__(self, parent=None, info_text=""):
        super().__init__(parent)
        self.path = ""
        self._info_text = str(info_text or "")
        self._meta = {}
        self._grid = {}
        self._grid_auto = {}
        self._manual = None
        self._wf = None
        self._auto_bpm = 0.0
        self._bpm_user_edited = False
        self._bpm_auto_shown = 0.0
        self._player = None
        self._tick = None
        self._playing = False
        self._pending_play = False
        self._resec_worker = None
        self._resec_close_pending = False
        self._dirty = False

    # ---------------- UI 构建 ----------------
    def _build(self):
        self.setWindowTitle("歌曲详情")
        self.resize(1080, 640)
        v = QVBoxLayout(self)

        top = QHBoxLayout()
        self.lbl_title = QLabel("—")
        self.lbl_title.setStyleSheet("font-weight:bold;font-size:15px;")
        top.addWidget(self.lbl_title)
        top.addStretch(1)
        self.lbl_auto = QLabel("自动 BPM：—")
        top.addWidget(self.lbl_auto)
        v.addLayout(top)

        self._info_box = QFrame()
        self._info_box.setFrameShape(QFrame.StyledPanel)
        bl = QVBoxLayout(self._info_box)
        bl.setContentsMargins(8, 6, 8, 6)
        self.lbl_info = QLabel(self._info_text or "—")
        self.lbl_info.setWordWrap(True)
        self.lbl_info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lbl_info.setStyleSheet("color:palette(mid);")
        bl.addWidget(self.lbl_info)
        self._info_box.setVisible(bool(self._info_text))
        v.addWidget(self._info_box)

        form = QFormLayout()
        self.spin_bpm = QDoubleSpinBox()
        self.spin_bpm.setRange(30.0, 300.0)
        self.spin_bpm.setDecimals(1)
        self.spin_bpm.setSingleStep(0.5)
        self.spin_bpm.setToolTip("改动这个值即为手动覆盖（与自动值相同则仍走自动）")
        self.spin_bpm.valueChanged.connect(self._on_bpm_edited)
        form.addRow("BPM", self.spin_bpm)
        v.addLayout(form)

        from waveform_mark import WaveformMarkWidget
        self.wave = WaveformMarkWidget()
        self.wave.segmentsChanged.connect(self._on_segments_changed)
        self.wave.playheadMoved.connect(self._on_playhead_moved)
        self.wave.contextMenuRequested.connect(self._on_wave_context_menu)
        if self.ENABLE_BUILD_UP:
            self.wave.buildUpChanged.connect(self._on_build_up_changed)
            self.wave.buildUpCancelled.connect(self._on_build_up_cancelled)
        self.wave.setToolTip(
            "Ctrl+滚轮 缩放 · Shift+滚轮 / 普通滚轮 平移 · "
            "拖动可移动播放头（播放从这里开始） · 右键编辑 BPM 分段")

        bar = QHBoxLayout()
        self.wave.set_mode("select")
        self.btn_play = QPushButton("▶ 播放")
        self.btn_play.setToolTip("从播放头竖线所在位置开始播放；播放中再点就是暂停")
        self.btn_play.clicked.connect(self._on_play_toggle)
        bar.addWidget(self.btn_play)
        from app_paths import data_root
        from audio_playback import DEFAULT_PREVIEW_VOLUME
        self._preview_settings = QSettings(str(data_root() / "audition.ini"), QSettings.Format.IniFormat)
        try:
            volume = int(self._preview_settings.value("volume_percent", DEFAULT_PREVIEW_VOLUME))
        except (ValueError, TypeError, OverflowError):
            volume = DEFAULT_PREVIEW_VOLUME
        self.preview_volume = QSlider(Qt.Horizontal)
        self.preview_volume.setObjectName("songPreviewVolume")
        self.preview_volume.setRange(0, 100)
        self.preview_volume.setFixedWidth(94)
        self.preview_volume.setAccessibleName(T("试听音量"))
        self.preview_volume.setToolTip(T("仅调整歌曲试听音量，所有歌曲共用。"))
        self.preview_volume.setValue(volume if 0 <= volume <= 100 else DEFAULT_PREVIEW_VOLUME)
        self.volume_label = QLabel(f"{self.preview_volume.value()}%")
        self.volume_label.setFixedWidth(self.volume_label.fontMetrics().horizontalAdvance("100%") + 6)
        self.volume_label.setProperty("_i18nDynamic", True)
        self.preview_volume.valueChanged.connect(self._set_preview_volume)
        bar.addWidget(QLabel(T("试听音量")))
        bar.addWidget(self.preview_volume)
        bar.addWidget(self.volume_label)
        self.lbl_pos = QLabel("位置 0.00s")
        self.lbl_pos.setMinimumWidth(150)
        bar.addWidget(self.lbl_pos)
        bar.addStretch(1)

        self.btn_resec = QPushButton("按 BPM 重新分段")
        self.btn_resec.setToolTip(
            "用上面 BPM 框里的值重算能量段落（前奏/中段/Drop/尾奏）。\n"
            "只重算这一首，不重扫曲库；会同时把这个 BPM 记为手动值。\n"
            "自动 BPM 差半拍、或半速/倍速判错导致分段碎掉时点它。")
        self.btn_resec.clicked.connect(lambda: self._resegment_by_bpm(ask=True))
        bar.addWidget(self.btn_resec)

        if self.ENABLE_BUILD_UP:
            self.btn_build = QPushButton(T("标记 Build Up 演出"))
            self.btn_build.setCheckable(True)
            self.btn_build.setToolTip(
                "点一下后在波形上移动：洋红色 32 拍段落会跟随鼠标并吸附八拍线；\n"
                "在波形上单击确定（一次只放一个）；要标多个就再点一次按钮；\n"
                "双击已标记的段落可取消该段；点其他位置或 Esc 取消。\n只有带 Build Up 演出标记的段落才会触发所选效果。")
            self.btn_build.clicked.connect(self._toggle_build_up)
            bar.addWidget(self.btn_build)
            self.lbl_build_hint = QLabel("（双击标记可取消）")
            self.lbl_build_hint.setStyleSheet("color:#888;font-size:11px;")
            bar.addWidget(self.lbl_build_hint)
            self.lbl_build = QLabel(T("Build Up 演出：未标记"))
            self.lbl_build.setStyleSheet("color:#ff6ae6;")
            bar.addWidget(self.lbl_build)
        v.addLayout(bar)

        body = QHBoxLayout()
        body.addWidget(self.wave, 1)
        v.addLayout(body, 1)

        bot = QHBoxLayout()
        bot.addStretch(1)
        self.btn_revert = QPushButton("回退自动")
        self.btn_revert.clicked.connect(self._revert)
        bot.addWidget(self.btn_revert)
        self.btn_save = QPushButton("保存")
        self.btn_save.setDefault(True)
        self.btn_save.clicked.connect(self._save)
        bot.addWidget(self.btn_save)
        self.btn_close = QPushButton("关闭")
        self.btn_close.clicked.connect(self.close)
        bot.addWidget(self.btn_close)
        v.addLayout(bot)

        if self.ENABLE_BUILD_UP:
            try:
                self.installEventFilter(self)
                for w in self.findChildren(QWidget):
                    w.installEventFilter(self)
            except Exception:                                    # noqa: BLE001
                pass

        self._dirty = False
        self._update_title()

    # ---------------- 子类数据适配钩子 ----------------
    def _load_track_data(self):
        """子类实现：返回载入详情页所需的数据字典；失败返回 None。"""
        raise NotImplementedError

    def _reseg_decode_fn(self):
        """子类可覆盖重算分段使用的音频解码回调；None 表示默认 audio_decode.decode_mono。"""
        return None

    def _write_manual(self, manual):
        raise NotImplementedError

    def _save_sections_now(self, out, raw=None):
        raise NotImplementedError

    def _apply_reseg_storage(self, bpm, got, raw):
        raise NotImplementedError

    def _after_build_up_saved(self):
        pass

    def _save_build_ups(self, lst):
        raise NotImplementedError

    def _missing_audio_message(self):
        return ""

    # ---------------- 数据加载与状态同步 ----------------
    def _load(self):
        self._shutdown_audio()
        payload = self._load_track_data()
        if not payload:
            return
        self._meta = dict(payload.get("meta") or {})
        self.path = str(payload.get("audio_path") or "")
        self._grid_auto = dict(payload.get("grid_auto") or {})
        manual = payload.get("manual")
        self._manual = dict(manual) if isinstance(manual, dict) else None
        try:
            import beatgrid as _bg
            self._grid = _bg.effective_grid(self._grid_auto, self._manual, self._meta)
        except Exception:                                        # noqa: BLE001
            self._grid = dict(self._grid_auto)

        self._auto_bpm = float(self._grid_auto.get("bpm") or 0.0)
        self.lbl_title.setText(str(payload.get("title_text") or "—"))

        self._wf = payload.get("waveform")
        dur = float(payload.get("dur") or 0.0)
        if not dur:
            for src_val in (self._meta.get("duration"), self._grid.get("dur"),
                            (self._wf or {}).get("dur")):
                try:
                    if src_val:
                        dur = float(src_val)
                        break
                except (TypeError, ValueError):
                    continue
        if self._wf:
            try:
                dur = float(self._wf.get("dur") or dur)
            except (TypeError, ValueError):
                pass
        try:
            dtext = "%d:%02d" % (int(dur) // 60, int(dur) % 60)
        except (TypeError, ValueError):
            dtext = "—"

        bpm_txt = (" %.1f" % self._auto_bpm) if self._auto_bpm else "—"
        wf_txt = "" if self._wf else " · 无波形"
        if self.SHOW_AUTO_SRC:
            src_txt = self._grid.get("src") or "—"
            self.lbl_auto.setText("自动 BPM：%s（%s）· %s%s" % (bpm_txt, src_txt, dtext, wf_txt))
        else:
            self.lbl_auto.setText("自动 BPM：%s · %s%s" % (bpm_txt, dtext, wf_txt))

        info = payload.get("info_text")
        if info is not None:
            self._info_text = str(info or "")
        if self._info_text:
            self.lbl_info.setText(self._info_text)
            self._info_box.show()
        else:
            self._info_box.hide()

        mm = self._manual or {}
        try:
            bpm_m = float(mm.get("bpm_manual") or 0.0)
        except (TypeError, ValueError):
            bpm_m = 0.0
        _spin_silent(self.spin_bpm, bpm_m if bpm_m > 0 else (self._auto_bpm or 120.0))
        self._bpm_user_edited = False
        self._bpm_auto_shown = float(self._auto_bpm or 0.0)

        self.wave.set_waveform(self._wf)
        self.wave.set_grid(self._grid)
        self.wave.set_manual(mm)
        if self.ENABLE_BUILD_UP:
            self.wave.set_build_ups(payload.get("build_ups"))
            self._update_build_label()
        if not mm.get("segments") and (self._grid or {}).get("segments"):
            self.wave.set_segments(self._grid["segments"])
        try:
            self.wave.set_energy_sections(self._energy_rows())
        except Exception:                                        # noqa: BLE001
            pass
        self.wave.set_playhead(0.0)
        self._dirty = False
        self._refresh_lists()
        self._update_title()

    def _effective_manual(self):
        """归一化当前手动编辑状态；与自动一致则返回 None。"""
        try:
            bpm_now = float(self.spin_bpm.value())
        except (TypeError, ValueError):
            bpm_now = 0.0
        auto = float(getattr(self, "_bpm_auto_shown", 0.0) or 0.0)
        try:
            had_m = float((self._manual or {}).get("bpm_manual") or 0.0)
        except (TypeError, ValueError):
            had_m = 0.0
        if not getattr(self, "_bpm_user_edited", False) and had_m <= 0.0:
            bpm_m = 0.0
        else:
            bpm_m = bpm_now if (bpm_now > 0 and (auto <= 0 or abs(bpm_now - auto) > 0.05)) else 0.0
        anchors = self.wave.anchors()
        segments = self.wave.segments()
        auto_segs = (getattr(self, "_grid_auto", None) or {}).get("segments") or []
        if auto_segs and self._segments_equal(segments, auto_segs):
            segments = []
        m = {
            "bpm_manual": round(float(bpm_m), 3),
            "anchors": [round(a, 4) for a in anchors],
            "segments": segments,
        }
        if m["bpm_manual"] <= 0 and not m["anchors"] and not m["segments"]:
            return None
        return m

    @staticmethod
    def _segments_equal(a, b, tol=0.01):
        try:
            if len(a) != len(b):
                return False
            for x, y in zip(a, b):
                if abs(float(x.get("t0") or 0.0) - float(y.get("t0") or 0.0)) > tol:
                    return False
                bx, by = float(x.get("bpm") or 0.0), float(y.get("bpm") or 0.0)
                if abs(bx - by) > max(0.05, tol * max(bx, by)):
                    return False
                ax, ay = float(x.get("anchor") or 0.0), float(y.get("anchor") or 0.0)
                if abs(ax - ay) > max(0.005, tol * max(1.0, abs(ax), abs(ay))):
                    return False
            return True
        except (TypeError, ValueError, AttributeError):
            return False

    def _update_title(self):
        self.setWindowTitle("歌曲详情%s" % (" *" if self._dirty else ""))

    def _mark_dirty(self, *_):
        self._dirty = True
        self._update_title()

    def _refresh_lists(self):
        return

    def _beat_len_now(self):
        try:
            bl = float((self._grid or {}).get("beat_len") or 0.0)
            if bl > 0:
                return bl
        except Exception:                                        # noqa: BLE001
            pass
        try:
            b = float((self._grid or {}).get("bpm") or 0.0)
            return 60.0 / b if b > 0 else 0.0
        except Exception:                                        # noqa: BLE001
            return 0.0

    def _refresh_grid_preview(self):
        try:
            import beatgrid as _bg
            m = self._effective_manual()
            self._grid = _bg.effective_grid(self._grid_auto or {}, m, self._meta)
            self.wave.set_grid(self._grid)
        except Exception:                                        # noqa: BLE001
            pass

    def _on_segments_changed(self):
        self._mark_dirty()

    # ---------------- 波形右键：BPM 分段与能量段落 ----------------
    def _segments_now(self):
        segs = [dict(x) for x in (self.wave.segments() or []) if isinstance(x, dict)]
        if segs:
            return segs
        auto = (self._grid or {}).get("segments") or []
        return [dict(x) for x in auto if isinstance(x, dict)]

    def _seg_at(self, sec):
        segs = self._segments_now()
        idx = 0
        for i, s in enumerate(segs):
            try:
                if float(s.get("t0") or 0.0) <= sec:
                    idx = i
            except (TypeError, ValueError):
                pass
        if not segs:
            return 0, {"t0": 0.0, "bpm": float(self.spin_bpm.value() or 0.0)}
        return idx, segs[idx]

    def _apply_segments(self, segs):
        segs = [dict(x) for x in segs if isinstance(x, dict)]
        segs.sort(key=lambda x: float(x.get("t0") or 0.0))
        if segs:
            segs[0]["t0"] = 0.0
        try:
            base_anchor = float((self._grid or {}).get("anchor") or 0.0)
        except (TypeError, ValueError):
            base_anchor = 0.0
        for x in segs:
            if x.get("anchor") is None:
                x["anchor"] = round(base_anchor, 4)
            try:
                b = float(x.get("bpm") or 0.0)
            except (TypeError, ValueError):
                b = 0.0
            if b > 0:
                x["beat_len"] = round(60.0 / b, 6)
        self.wave.set_segments(segs)
        self._refresh_grid_preview()
        self._mark_dirty()

    def _nudge_grid(self, beats):
        try:
            bl = float(self._beat_len_now() or 0.0)
        except Exception:                                        # noqa: BLE001
            bl = 0.0
        if bl <= 0.0:
            QMessageBox.information(self, "八拍线微调", "还没有可用的 BPM / 拍长。")
            return False
        d = float(beats) * bl
        segs = self.wave.segments()
        if segs:
            for s in segs:
                try:
                    seg_bl = float(s.get("beat_len") or 0.0)
                except (TypeError, ValueError):
                    seg_bl = 0.0
                if seg_bl <= 0.0:
                    try:
                        seg_b = float(s.get("bpm") or 0.0)
                    except (TypeError, ValueError):
                        seg_b = 0.0
                    seg_bl = (60.0 / seg_b) if seg_b > 0 else bl
                try:
                    s["anchor"] = round(float(s.get("anchor") or 0.0) + float(beats) * seg_bl, 4)
                except (TypeError, ValueError):
                    pass
            self.wave.set_segments(segs)
        else:
            a = float((self._grid or {}).get("anchor") or 0.0)
            span = 8.0 * bl
            ans = [float(x) for x in (self.wave.anchors() or [])]
            if ans:
                self.wave.set_anchors([round((x + d) % span, 4) for x in ans])
            else:
                self.wave.set_anchors([round((a + d) % span, 4)])
        self._refresh_grid_preview()
        self._mark_dirty()
        return True

    def _shift_tail(self, sec, beats):
        try:
            bl = float(self._beat_len_now() or 0.0)
        except Exception:                                        # noqa: BLE001
            bl = 0.0
        if bl <= 0.0:
            QMessageBox.information(self, "尾巴平移", "还没有可用的 BPM / 拍长。")
            return False
        rows = [dict(x) for x in self._energy_rows()]
        if len(rows) < 2:
            QMessageBox.information(self, "尾巴平移", "这首歌还没有能量段落，先「按 BPM 重新分段」。")
            return False
        d = float(beats) * bl
        eps = 1e-6
        out = [dict(x) for x in rows]
        for x in out[:-1]:
            try:
                t = float(x.get("t1") or 0.0)
            except (TypeError, ValueError):
                continue
            if t > sec + eps:
                x["t1"] = t + d
        for x in out[1:]:
            try:
                t = float(x.get("t0") or 0.0)
            except (TypeError, ValueError):
                continue
            if t > sec + eps:
                x["t0"] = t + d
        out[0]["t0"] = 0.0
        if len(out) >= 2:
            try:
                tail_len = float(out[-1]["t1"]) - float(out[-1]["t0"])
            except (TypeError, ValueError):
                tail_len = 0.0
            if tail_len <= max(0.05, 1.0 * bl):
                out[-2]["t1"] = out[-1]["t1"]
                out.pop()
        for i in range(1, len(out)):
            a0 = float(out[i - 1]["t1"])
            t0 = float(out[i]["t0"])
            if t0 < a0 - 1e-3:
                out[i]["t0"] = a0
            if float(out[i]["t1"]) <= float(out[i]["t0"]):
                out[i]["t1"] = float(out[i]["t0"]) + 1e-3
        return self._save_sections_now(out)

    def _rename_section(self, sec):
        rows = [dict(x) for x in self._energy_rows()]
        if not rows:
            QMessageBox.information(self, "编辑本段名称", "这首歌还没有能量段落。")
            return False
        idx = 0
        for i, x in enumerate(rows):
            try:
                if float(x.get("t0") or 0.0) <= sec:
                    idx = i
            except (TypeError, ValueError):
                pass
        old = str(rows[idx].get("name") or "")
        name, ok = QInputDialog.getText(self, "编辑本段名称", "段名：", text=old)
        if not ok:
            return False
        name = str(name or "").strip()
        if not name:
            return False
        rows[idx]["name"] = name
        return bool(self._save_sections_now(rows, raw=(self._meta or {}).get("sections_raw")))

    def _requantize_tail_8(self, sec):
        rows = [dict(x) for x in self._energy_rows()]
        if len(rows) < 2:
            QMessageBox.information(self, "整段重排", "这首歌还没有能量段落。")
            return False
        g = self._grid_for_snap() or {}
        try:
            a = float(g.get("anchor") or 0.0)
            bl = float(g.get("beat_len") or 0.0)
        except (TypeError, ValueError):
            a, bl = 0.0, 0.0
        if bl <= 0.0:
            QMessageBox.information(self, "整段重排", "还没有可用的 BPM / 拍长。")
            return False
        step = 8.0 * bl
        eps = 1e-6
        try:
            dur = float(self._dur_now() or 0.0)
        except (TypeError, ValueError):
            dur = 0.0
        prev = 0.0
        for i in range(1, len(rows)):
            try:
                t = float(rows[i].get("t0") or 0.0)
            except (TypeError, ValueError):
                t = prev
            if t <= sec + eps:
                prev = float(rows[i].get("t1") or t)
                continue
            try:
                nxt = float(rows[i + 1].get("t0") or 0.0) if i + 1 < len(rows) else dur
            except (TypeError, ValueError):
                nxt = dur
            k = round((t - a) / step)
            nt = a + k * step
            while nt <= prev + 0.5 * bl:
                nt += step
            if (nxt > 0 and nt >= nxt - 0.05) or (dur > 0 and nt >= dur):
                nt = t
            rows[i]["t0"] = round(nt, 3)
            rows[i - 1]["t1"] = rows[i]["t0"]
            prev = rows[i]["t0"]
        try:
            last = float(rows[-1].get("t1") or 0.0)
        except (TypeError, ValueError):
            last = 0.0
        rows[-1]["t1"] = dur if dur > 0 else max(last, rows[-1]["t0"] + 0.05)
        return bool(self._save_sections_now(rows))

    def _build_seg_menu(self, sec):
        segs = self._segments_now()
        idx, cur = self._seg_at(sec)
        try:
            cur_bpm = float(cur.get("bpm") or 0.0)
        except (TypeError, ValueError):
            cur_bpm = 0.0
        if cur_bpm <= 0:
            cur_bpm = float(self.spin_bpm.value() or 0.0)

        menu = QMenu(self)
        acts = {}
        acts["esec"] = menu.addAction("编辑能量段落（演出到点直接切池）…")
        acts["rename"] = menu.addAction("编辑本段名称…")
        acts["rename"].setEnabled(bool(self._energy_rows()))
        menu.addSeparator()
        acts["cut"] = menu.addAction("在 %.2fs 处切分（输入该段 BPM）…" % sec)
        acts["edit"] = menu.addAction("修改本段 BPM（当前 %.1f）…" % cur_bpm)
        acts["del"] = menu.addAction(
            "删除本段（%.2fs 起，%.1f BPM）" % (float(cur.get("t0") or 0.0), cur_bpm))
        menu.addSeparator()
        acts["half"] = menu.addAction("整段 ÷2 BPM（半速歧义）")
        acts["dbl"] = menu.addAction("整段 ×2 BPM（倍速歧义）")
        menu.addSeparator()
        acts["nudge_p1"] = menu.addAction("八拍线延后 1 拍（+1）")
        acts["nudge_m1"] = menu.addAction("八拍线提前 1 拍（−1）")
        acts["nudge_p4"] = menu.addAction("八拍线延后 4 拍（+4）")
        acts["nudge_m4"] = menu.addAction("八拍线提前 4 拍（−4）")
        acts["reset_phase"] = menu.addAction("八拍线恢复自动相位")
        acts["reset_phase"].setEnabled(
            bool(self.wave.anchors())
            or bool(self.wave.segments())
            or bool((self._meta or {}).get("grid_flip")))
        acts["tail_p8"] = menu.addAction("从 %.1fs 起整条尾巴后移 8 拍" % float(sec))
        acts["tail_m8"] = menu.addAction("从 %.1fs 起整条尾巴前移 8 拍" % float(sec))
        n_esec = len(self._energy_rows())
        acts["tail_p8"].setEnabled(n_esec >= 2)
        acts["tail_m8"].setEnabled(n_esec >= 2)
        acts["requant8"] = menu.addAction("从 %.1fs 起整段重排成 8 拍" % float(sec))
        acts["requant8"].setEnabled(n_esec >= 2)
        menu.addSeparator()
        acts["clear"] = menu.addAction("清除全部分段（回到自动网格）")
        acts["del"].setEnabled(len(segs) >= 2 and idx > 0)
        acts["edit"].setEnabled(bool(segs) or cur_bpm > 0)
        acts["clear"].setEnabled(len(segs) >= 2 or bool(self.wave.segments()))
        return menu, acts, idx, segs, cur_bpm

    def _run_seg_action(self, key, idx, segs, cur_bpm, sec):
        if key == "esec":
            return self._edit_energy_sections(sec)
        if key == "rename":
            return self._rename_section(sec)
        if key == "cut":
            if sec < 1.0:
                QMessageBox.information(self, "切分分段", "切分点太靠前（< 1 秒），网格必须从 0 开始。")
                return False
            bpm, ok = QInputDialog.getDouble(
                self, "切分分段",
                "从 %.2fs 起改用哪个 BPM？（该点之前那段保持不变）" % sec,
                cur_bpm or 128.0, 30.0, 300.0, 1)
            if not ok:
                return False
            base = [dict(x) for x in segs] or [{"t0": 0.0, "bpm": cur_bpm}]
            new = [x for x in base if float(x.get("t0") or 0.0) < sec - 1e-6]
            new.append({"t0": sec, "bpm": float(bpm)})
            self._apply_segments(new)
            return True
        if key == "edit":
            bpm, ok = QInputDialog.getDouble(
                self, "修改本段 BPM", "本段 BPM：", cur_bpm or 128.0, 30.0, 300.0, 1)
            if not ok:
                return False
            if segs:
                segs[idx]["bpm"] = float(bpm)
                self._apply_segments(segs)
            else:
                self._spin_set(bpm)
                self._refresh_grid_preview()
                self._mark_dirty()
            return True
        if key == "del":
            if len(segs) >= 2 and idx > 0:
                segs.pop(idx)
                self._apply_segments(segs)
                return True
            return False
        if key in ("half", "dbl"):
            factor = 0.5 if key == "half" else 2.0
            if segs:
                nb = max(30.0, min(300.0, cur_bpm * factor))
                segs[idx]["bpm"] = round(nb, 2)
                self._apply_segments(segs)
            else:
                nb = max(30.0, min(300.0, float(self.spin_bpm.value() or cur_bpm) * factor))
                self._spin_set(nb)
                self._refresh_grid_preview()
                self._mark_dirty()
            return True
        if key == "nudge_p1":
            return self._nudge_grid(+1)
        if key == "nudge_m1":
            return self._nudge_grid(-1)
        if key == "nudge_p4":
            return self._nudge_grid(+4)
        if key == "nudge_m4":
            return self._nudge_grid(-4)
        if key == "reset_phase":
            self.wave.set_anchors([])
            if self.wave.segments():
                segs2 = [dict(x) for x in self.wave.segments()]
                base_a = float((self._grid_auto or {}).get("anchor") or 0.0)
                for s in segs2:
                    s["anchor"] = round(base_a, 4)
                self.wave.set_segments(segs2)
            self._refresh_grid_preview()
            self._mark_dirty()
            return True
        if key == "tail_p8":
            return self._shift_tail(sec, +8)
        if key == "tail_m8":
            return self._shift_tail(sec, -8)
        if key == "requant8":
            return self._requantize_tail_8(sec)
        if key == "clear":
            self.wave.set_segments([])
            self._refresh_grid_preview()
            self._mark_dirty()
            return True
        return False

    def _on_wave_context_menu(self, sec, gpos):
        try:
            sec = float(sec)
        except (TypeError, ValueError):
            sec = 0.0
        menu, acts, idx, segs, cur_bpm = self._build_seg_menu(sec)
        act = menu.exec(gpos)
        if act is None:
            return
        for k, a in acts.items():
            if a is act:
                self._run_seg_action(k, idx, segs, cur_bpm, sec)
                return

    # ---------------- BPM 输入 ----------------
    def _spin_set(self, val):
        _spin_silent(self.spin_bpm, val)

    def _on_bpm_edited(self, _v=None):
        self._bpm_user_edited = True
        self._refresh_grid_preview()
        self._mark_dirty()

    # ---------------- 试听播放 ----------------
    def _set_preview_volume(self, percent):
        self.volume_label.setText(f"{percent}%")
        if self._player is not None:
            self._player.set_volume(percent)
        self._preview_settings.setValue("volume_percent", percent)

    def _ensure_player(self):
        if self._player is not None:
            return self._player
        try:
            from audio_playback import AudioPlayer
        except Exception as e:                                   # noqa: BLE001
            self.lbl_pos.setText("无法播放：音频模块不可用（%s）" % e)
            return None
        try:
            self._player = AudioPlayer()
            self._player.set_volume(self.preview_volume.value())
        except Exception as e:                                   # noqa: BLE001
            self.lbl_pos.setText("无法播放：%s" % e)
            return None
        self._tick = QTimer(self)
        self._tick.setInterval(50)
        self._tick.timeout.connect(self._on_tick)
        self._tick.start()
        return self._player

    def _on_playhead_moved(self, sec):
        try:
            self.lbl_pos.setText("位置 %.2fs" % float(sec))
        except (TypeError, ValueError):
            pass
        if self._player is not None and self._player.loaded:
            self._player.seek(sec)

    def _on_play(self):
        if not self.path:
            msg = self._missing_audio_message()
            if msg:
                self.lbl_pos.setText(msg)
                return
        p = self._ensure_player()
        if p is None:
            return
        if p.is_playing():
            return
        if not p.available:
            self.lbl_pos.setText("无法播放：%s" % (p.error or "没有可用的音频输出设备"))
            return
        pos = float(self.wave.playhead_sec())
        if not (p.loaded and p.loaded_path == self.path):
            self._pending_play = True
            self.lbl_pos.setText("准备音频…（从 %.2fs 起播）" % pos)
            if not p.load(self.path):
                self._pending_play = False
                self.lbl_pos.setText("无法播放：%s" % (p.error or "音频文件不可用"))
            return
        self._pending_play = False
        if p.play(pos):
            self._playing = True
            self.btn_play.setText("▶ 播放中")
            self.lbl_pos.setText("播放中（从 %.2fs）" % pos)
        else:
            self.lbl_pos.setText("无法播放：%s" % (p.error or "未知原因"))

    def _on_play_toggle(self):
        p = self._player
        if self._playing and p is not None and p.is_playing():
            p.pause()
            self._playing = False
            self._pending_play = False
            self.btn_play.setText("▶ 播放")
            pos = p.position_sec()
            self.wave.set_playhead(pos)
            self.lbl_pos.setText("已暂停 %.2fs" % pos)
            return
        self._on_play()

    def _on_tick(self):
        p = self._player
        if p is None:
            return
        if self._pending_play and p.loaded and p.loaded_path == self.path:
            self._pending_play = False
            pos = float(self.wave.playhead_sec())
            if p.play(pos):
                self._playing = True
                self.btn_play.setText("▶ 播放中")
                self.lbl_pos.setText("播放中（从 %.2fs）" % pos)
            else:
                self.lbl_pos.setText("无法播放：%s" % (p.error or "未知原因"))
                return
        if self._playing and p.is_playing():
            pos = p.position_sec()
            self.wave.set_playhead(pos)
            self.lbl_pos.setText("位置 %.2fs / %.2fs" % (pos, p.duration_sec))
        elif self._playing and not p.is_playing():
            self._playing = False
            self.btn_play.setText("▶ 播放")
            pos = p.position_sec()
            self.wave.set_playhead(pos)
            self.lbl_pos.setText("播放结束 %.2fs%s" % (pos, ("（%s）" % p.error) if p.error else ""))

    def _shutdown_audio(self):
        self._playing = False
        self._pending_play = False
        t = self._tick
        self._tick = None
        if t is not None:
            try:
                t.stop()
                t.deleteLater()
            except Exception:                                    # noqa: BLE001
                pass
        p = self._player
        self._player = None
        if p is not None:
            try:
                p.stop()
            except Exception:                                    # noqa: BLE001
                pass
            try:
                p.close()
            except Exception:                                    # noqa: BLE001
                pass

    # ---------------- 能量段落 ----------------
    def _energy_rows(self):
        meta = self._meta or {}
        if meta.get("sections_auto", True) is not False:
            sec = meta.get("sections") or []
            if sec:
                return S.normalize(sec, self._dur_now(), None)
        raw = meta.get("sections_raw") or meta.get("sections") or []
        if not raw:
            return []
        return S.normalize(raw, self._dur_now(), self._grid_for_snap() or None)

    def _dur_now(self):
        try:
            d = float((self._wf or {}).get("dur") or 0.0)
        except (TypeError, ValueError):
            d = 0.0
        if d > 0:
            return d
        try:
            return float((self._grid or {}).get("dur") or 0.0)
        except (TypeError, ValueError):
            return 0.0

    def _grid_for_snap(self):
        g = self._grid or {}
        try:
            bl = float(g.get("beat_len") or 0.0)
        except (TypeError, ValueError):
            bl = 0.0
        if bl <= 1e-6:
            try:
                bpm = float(g.get("bpm") or 0.0)
            except (TypeError, ValueError):
                bpm = 0.0
            bl = 60.0 / bpm if bpm > 0 else 0.0
        if bl <= 1e-6:
            return {}
        try:
            a = float(g.get("anchor") or 0.0)
        except (TypeError, ValueError):
            a = 0.0
        return {"anchor": a, "beat_len": bl}

    def _resec_busy(self):
        w = getattr(self, "_resec_worker", None)
        try:
            return w is not None and w.isRunning()
        except Exception:                                        # noqa: BLE001
            return False

    def _set_resec_busy(self, busy):
        for name in ("btn_resec", "spin_bpm", "btn_save", "btn_revert"):
            w = getattr(self, name, None)
            if w is not None:
                try:
                    w.setEnabled(not busy)
                except Exception:                                # noqa: BLE001
                    pass
        try:
            self.btn_resec.setText("正在重新分段…" if busy else "按 BPM 重新分段")
        except Exception:                                        # noqa: BLE001
            pass

    def _resegment_by_bpm(self, ask=False):
        if self._resec_busy():
            return False
        if not self.path:
            QMessageBox.information(self, "重新分段", "本机找不到这个音频文件，无法重新分段。")
            return False
        try:
            bpm = float(self.spin_bpm.value() or 0.0)
        except (TypeError, ValueError):
            bpm = 0.0
        if bpm <= 0:
            QMessageBox.information(self, "重新分段", "BPM 无效（必须 > 0）。")
            return False
        if ask:
            ret = QMessageBox.question(
                self, "按 BPM 重新分段",
                "按当前 BPM %.1f 重新计算这首歌的能量段落（前奏/中段/Drop/尾奏）？\n\n"
                "· 只重算这一首，不重扫曲库\n"
                "· 这个 BPM 会一并记为手动值\n"
                "· 手动编辑过的段落会被覆盖" % bpm,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes)
            if ret != QMessageBox.StandardButton.Yes:
                return False
        try:
            anchor = float((self._grid or {}).get("anchor") or 0.0)
        except (TypeError, ValueError):
            anchor = 0.0

        self._shutdown_audio()
        self._resec_close_pending = False
        meta = self._meta or {}
        w = _ResegmentWorker(self.path, bpm, anchor,
                             decode_fn=self._reseg_decode_fn(), parent=self,
                             grid=self._grid, file_size=meta.get("file_size"),
                             file_md5=meta.get("file_md5"))
        self._resec_worker = w
        w.done.connect(self._on_reseg_done)
        w.failed.connect(self._on_reseg_failed)
        w.finished.connect(self._on_reseg_finished)
        self._set_resec_busy(True)
        self.lbl_pos.setText("正在按 %.1f BPM 重新分段…" % bpm)
        w.start(QThread.LowPriority)
        return True

    def _on_reseg_done(self, payload):
        if self._resec_close_pending:
            return
        try:
            bpm = float((payload or {}).get("bpm") or 0.0)
            got = list((payload or {}).get("got") or [])
            raw = list((payload or {}).get("raw") or [])
            anchor = float((payload or {}).get("anchor") or 0.0)
        except Exception:                                        # noqa: BLE001
            bpm, got, raw, anchor = 0.0, [], [], 0.0
        if bpm <= 0 or not got:
            self.lbl_pos.setText("重新分段失败：算不出段落")
            QMessageBox.information(self, "重新分段", "这首算不出段落（特征不足）。")
            return
        self._apply_resegment(bpm, got, raw, anchor)

    def _on_reseg_failed(self, msg):
        if self._resec_close_pending:
            return
        self.lbl_pos.setText("重新分段失败")
        QMessageBox.warning(self, "重新分段", "重算失败：%s" % msg)

    def _on_reseg_finished(self):
        w = getattr(self, "_resec_worker", None)
        self._resec_worker = None
        if w is not None:
            try:
                w.deleteLater()
            except Exception:                                    # noqa: BLE001
                pass
        self._set_resec_busy(False)
        if self._resec_close_pending:
            self._resec_close_pending = False
            QTimer.singleShot(0, self.close)

    def _apply_resegment(self, bpm, got, raw, anchor=0.0):
        grid = {
            "anchor": float(anchor or 0.0),
            "beat_len": round(60.0 / float(bpm), 6),
            "bpm": float(bpm),
        }
        rec, gm = self._apply_reseg_storage(bpm, got, raw)
        if rec is None:
            self.lbl_pos.setText("重新分段失败：写盘失败")
            return False
        self._meta = rec
        self._manual = gm
        try:
            import beatgrid as _bg2
            self._grid = _bg2.effective_grid(self._grid_auto or {}, gm, rec)
        except Exception:                                        # noqa: BLE001
            self._grid = dict(grid)
        for fn in (lambda: self.wave.set_grid(self._grid),
                   lambda: self.wave.set_energy_sections(self._energy_rows()),
                   self._refresh_lists):
            try:
                fn()
            except Exception:                                    # noqa: BLE001
                pass
        self._dirty = False
        self._update_title()
        n_hi = sum(1 for x in got if x.get("tier") == "high")
        self.lbl_pos.setText("%.1f BPM · %d 段（drop %d）" % (bpm, len(got), n_hi))
        return True

    def _edit_energy_sections(self, sec):
        meta = self._meta or {}
        raw = meta.get("sections_raw") or meta.get("sections") or []
        dlg = EnergySectionDialog(
            self, sections=raw, dur=self._dur_now(),
            grid=self._grid_for_snap(), cur_sec=float(sec or 0.0))
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return False
        got = dlg.sections()
        if not got:
            if not self._save_sections_now([], raw=[]):
                return False
        else:
            norm_raw = S.normalize([dict(x) for x in got], self._dur_now(), None)
            if not self._save_sections_now(got, raw=norm_raw):
                return False
        try:
            self.wave.set_energy_sections(got)
        except Exception:                                        # noqa: BLE001
            pass
        self._mark_dirty()
        return True

    # ---------------- Build Up ----------------
    def _toggle_build_up(self, checked):
        if not self.ENABLE_BUILD_UP:
            return
        if not checked:
            self.wave.cancel_build_up()
            self.btn_build.setText(T("标记 Build Up 演出"))
            return
        if self.wave._beat_len() <= 0:
            self.btn_build.setChecked(False)
            QMessageBox.information(
                self, T("Build Up 演出"),
                "这首歌还没有节拍网格，无法对齐八拍线。请先扫描分析。")
            return
        self.wave.begin_build_up(32)
        self.btn_build.setText(T("点击波形确定…"))
        self.lbl_build.setText(T("Build Up 演出：移动鼠标选起点，单击波形确定；Esc 取消"))
        self.lbl_build.setStyleSheet("color:#ffd166;")

    def _on_build_up_cancelled(self):
        if not self.ENABLE_BUILD_UP:
            return
        self.btn_build.setChecked(False)
        self.btn_build.setText(T("标记 Build Up 演出"))
        self._update_build_label()

    def _on_build_up_changed(self, bu):
        if not self.ENABLE_BUILD_UP:
            return
        lst = self.wave._norm_build_ups(bu)
        if not self._save_build_ups(lst):
            return
        self._after_build_up_saved()
        self.wave.set_build_ups(lst)
        self.btn_build.setChecked(False)
        self.btn_build.setText(T("标记 Build Up 演出"))
        self._update_build_label()

    def _update_build_label(self):
        if not self.ENABLE_BUILD_UP:
            return
        lst = self.wave.build_ups()
        if not lst:
            self.lbl_build.setText(T("Build Up 演出：未标记"))
            self.lbl_build.setStyleSheet("color:#ff6ae6;")
            return

        def _fmt_time(bu):
            s = max(0.0, float(bu.get("start") or 0.0))
            return "%d:%04.1f" % (int(s) // 60, s - (int(s) // 60) * 60)

        if len(lst) == 1:
            bu = lst[0]
            self.lbl_build.setText(Tf("Build Up 演出：{} · {}拍",
                                      _fmt_time(bu), int(bu.get("beats") or 32)))
        else:
            self.lbl_build.setText(Tf("Build Up 演出：{} 个标记（{} … {}）",
                                      len(lst), _fmt_time(lst[0]), _fmt_time(lst[-1])))
        self.lbl_build.setStyleSheet("color:#ff6ae6;")

    def eventFilter(self, obj, ev):
        if self.ENABLE_BUILD_UP:
            try:
                if (ev.type() == QEvent.Type.MouseButtonPress
                        and self.wave.mode() == "buildup"
                        and obj is not self.wave and obj is not self.btn_build):
                    self.wave.cancel_build_up()
                    self.btn_build.setChecked(False)
                    self.btn_build.setText(T("标记 Build Up 演出"))
            except Exception:                                    # noqa: BLE001
                pass
        return super().eventFilter(obj, ev)

    def keyPressEvent(self, ev):
        if (self.ENABLE_BUILD_UP
                and ev.key() == Qt.Key.Key_Escape
                and self.wave.mode() == "buildup"):
            self.wave.cancel_build_up()
            self.btn_build.setChecked(False)
            self.btn_build.setText(T("标记 Build Up 演出"))
            ev.accept()
            return
        super().keyPressEvent(ev)

    # ---------------- 保存 / 回退 / 关闭 ----------------
    def _save(self):
        manual = self._effective_manual()
        if not self._write_manual(manual):
            return
        self._manual = manual
        if manual:
            self._meta["grid_manual"] = manual
        else:
            self._meta.pop("grid_manual", None)
        self._dirty = False
        self._update_title()
        QMessageBox.information(self, "歌曲详情", "已保存手工标注。")

    def _revert(self):
        if not self._write_manual(None):
            return
        self._load()

    def closeEvent(self, ev):
        if self._resec_busy():
            self._resec_close_pending = True
            try:
                self._resec_worker.requestInterruption()
            except Exception:                                    # noqa: BLE001
                pass
            self.lbl_pos.setText("正在取消重新分段…")
            ev.ignore()
            return
        if self._dirty:
            ret = QMessageBox.question(
                self, "歌曲详情", "有未保存的修改，仍要关闭吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if ret != QMessageBox.StandardButton.Yes:
                ev.ignore()
                return
        self._shutdown_audio()
        super().closeEvent(ev)

    def done(self, r):                                           # noqa: D401
        if self._resec_busy():
            self._resec_close_pending = True
            try:
                self._resec_worker.requestInterruption()
            except Exception:                                    # noqa: BLE001
                pass
            self.lbl_pos.setText("正在取消重新分段…")
            return
        self._shutdown_audio()
        super().done(r)
