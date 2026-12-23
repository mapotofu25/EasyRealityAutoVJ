# -*- coding: utf-8 -*-
r"""ERLIB 歌曲详情页 —— **整份照搬 ERAVJ 的 `music_detail.MusicDetailDialog`**，
只把"存哪里"换成 erlib 的工作库（`.eravjlib`）。

★ 2026-10-31 用户：「直接按着 eravj 的做 erlib」。
  之前我自己攒了一个版本（右侧三个列表），和 ERAVJ 长得不一样、还少了波形下方的
  段落色带。现在**结构、控件、行为全部沿用 ERAVJ**，只改四处存储/数据来源：
      ① `__init__` 收的是 `(work, sid, root)`，不是 `(cfg, path)`；
      ② `_load` 从 `LibReader.songs()` 读 grid / manual / sections / waveform；
      ③ `_write_manual` 写 `LibWriter.update_manual`；
      ④ 能量段落（`_resegment_by_bpm` / `_edit_energy_sections`）写 `update_sections`。

⚠ 与 `src/music_detail.py` 是**双实现**：那边改 UI 时这里要跟着改（反之亦然），
  否则两个软件的详情页又会长得不一样（这正是这一轮返工的原因）。
"""

from __future__ import annotations

import os
import sys

from PySide6.QtCore import Qt, QEvent, QTimer
from PySide6.QtWidgets import (QDialog, QDoubleSpinBox,
                               QFormLayout, QFrame, QHBoxLayout, QInputDialog,
                               QLabel, QMenu, QMessageBox, QPushButton,
                               QVBoxLayout, QWidget)

_SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

import sections as S                                        # noqa: E402
from erlib.format import LibReader, LibWriter                # noqa: E402
from section_ui import EnergySectionDialog                   # noqa: E402  能量段落编辑框


def _spin_silent(spin, val):

    """静默设置 `QDoubleSpinBox`（不触发 valueChanged）。

    ⚠ 必须 `blockSignals`：否则 `_load` 回填 BPM 时会走 `_on_bpm_edited`，
      把「刚读进来的手动值」当成「用户刚改的」，立刻标脏并弹提示。
    """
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


from PySide6.QtCore import QThread
from PySide6.QtWidgets import QFileDialog


class AnalysisJob(QThread):
    def __init__(self, parent, work):
        super().__init__(parent)
        self.work = work
        self.error = None

    def run(self):
        try:
            self.result = self.work()
        except Exception as exc:
            self.error = str(exc)


def _find_audio(song, root, max_walk=20000):
    from erlib.scanner import same_source
    for candidate in (song.get("src_path"), os.path.join(root, song.get("rel_path") or "") if root else ""):
        if candidate and same_source(song, candidate):
            return candidate
    return ""


def _lazy_waveform(path):
    """取波形：先查本地 `.wj` 缓存，缺失则**懒解码算一次**并写回缓存。失败返回 None。"""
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
        from erlib.scanner import decode
        sig, sr, _dur = decode(path)
        wf = _wf.waveform_from_signal(sig, sr)
        if wf:
            try:
                _wf.waveform_save(path, wf)
            except Exception:                                    # noqa: BLE001
                pass
        return wf
    except Exception:                                            # noqa: BLE001
        return None


def info_text(cfg, path):
    """曲目信息文本（**唯一真源**）。

    原来「此曲目信息」弹窗在 `ui_main.show_music_info()` 里拼，详情页另有一套；
    2026-10-28 用户要求把两个菜单项合并 ⇒ 文本收口到这里，两边都调它。
    """
    import os as _os
    # ⚠ `Config` 没有 `.get()`（全项目一律 `cfg[k]`）；dict 也支持 `[]` ⇒ 统一走下标
    try:
        _mm = cfg["music_meta"] or {}
    except Exception:                                            # noqa: BLE001
        _mm = {}
    m = _mm.get(path) or {}
    dur = "未知"
    sr_txt = ""
    try:
        import soundfile as _sf
        info = _sf.info(path)
        dur = "%.0f 秒" % info.duration
        sr_txt = "%d Hz · %d 声道" % (info.samplerate, info.channels)
    except Exception:                                            # noqa: BLE001
        pass
    # ★ 2026-10-30 用户「大砍刀」：曲风识别删除 ⇒ 信息块不再显示「曲风 / 曲风来源」。
    return (
        "文件：%s\n"
        "歌名：%s\n"
        "艺人：%s\n"
        "时长：%s\n"
        "采样率：%s\n"
        "指纹ID：%s\n"
        "\n完整路径：\n%s"
        % (_os.path.basename(path), m.get("title") or "未知", m.get("artist") or "未知",
           dur, sr_txt or "未知", m.get("song_id") or "-", path)
    )


class ErlibDetailDialog(QDialog):
    """演出端单曲详情编辑对话框（读写 `music_meta[path]["grid_manual"]`）。"""

    def __init__(self, work, sid, root="", parent=None):
        """`work` = `.eravjlib` 路径，`sid` = 工作库里的 song_id，`root` = 曲库根目录。

        ※ UI 与行为**整份照搬 ERAVJ**（`music_detail.MusicDetailDialog`），
          只把数据源从 `cfg["music_meta"][path]` 换成 `.eravjlib` 的 `songs` 表。
        """
        super().__init__(parent)
        self.work = str(work)
        self.sid = int(sid)
        self.root = str(root or "")
        self.path = ""              # 音频绝对路径（_load 里按 rel_path + root 算出来）
        self._song = {}             # 工作库里这一行（songs 表）
        self._info_text = ""
        self._meta = {}             # 兼容 ERAVJ 代码里的 `_meta`（这里 = self._song）
        self._grid = {}
        self._manual = None
        self._wf = None
        self._sections = []
        self._sections_raw = []
        self._auto_bpm = 0.0
        # ---- 试听播放（懒创建：只有点了 ▶ 才去探测声卡 / 解码）----
        self._player = None
        self._tick = None
        self._playing = False
        self._pending_play = False
        self._job = None
        self._closing = False
        self.changed = False
        self._build()
        self._load()
        from erlib.theme import fit_screen
        fit_screen(self, 1080, 640)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, "lbl_build"):
            return
        compact = self.width() < 980
        self.lbl_build_hint.setVisible(not compact)
        self.info_box.setVisible(self.height() >= 570)
        self.btn_resec.setText("重分段" if compact else "按 BPM 重新分段")
        self.edit_state.setVisible(self.width() >= 710)
        self.lbl_build.setVisible(self.width() >= 800)
        self.lbl_pos.setMinimumWidth(60 if compact else 150)

    # ---------------- UI ----------------
    def _build(self):
        self.setWindowTitle("歌曲详情")

        v = QVBoxLayout(self)

        top = QHBoxLayout()
        self.lbl_title = QLabel("—")
        self.lbl_title.setWordWrap(True)
        self.lbl_title.setMaximumHeight(50)
        self.lbl_title.setTextFormat(Qt.PlainText)
        self.lbl_title.setStyleSheet("font-weight:bold;font-size:15px;")
        top.addWidget(self.lbl_title)
        top.addStretch(1)
        self.lbl_auto = QLabel("自动 BPM：—")
        top.addWidget(self.lbl_auto)
        v.addLayout(top)

        # 曲目信息（只读、可选中复制）——原来独立的「此曲目信息」菜单项的内容并到这里
        # ⚠ ERLIB 的文本在 `_load()` 里才生成（要先读工作库）⇒ 这里**无条件**建好控件，
        #   否则 `self._info_text` 为空时框根本不存在，后面 setText 全落空（实测白框都没有）。
        box = self.info_box = QFrame()
        box.setFrameShape(QFrame.StyledPanel)
        bl = QVBoxLayout(box)
        bl.setContentsMargins(8, 6, 8, 6)
        self.lbl_info = QLabel(self._info_text or "—")
        self.lbl_info.setWordWrap(True)
        self.lbl_info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lbl_info.setStyleSheet("color:#516379;")
        bl.addWidget(self.lbl_info)
        v.addWidget(box)

        # ★ 2026-10-28（用户要求「去掉手动覆盖 BPM 这个选项 改了就是手动」）：
        #   不再有勾选框 —— 值一旦与自动值不同就视为手动（见 `_effective_manual`）。
        form = QFormLayout()
        self.spin_bpm = QDoubleSpinBox()
        self.spin_bpm.setRange(30.0, 300.0)
        self.spin_bpm.setDecimals(1)
        self.spin_bpm.setSingleStep(0.5)
        self.spin_bpm.setToolTip("改动这个值即为手动覆盖（与自动值相同则仍走自动）")
        self.spin_bpm.valueChanged.connect(self._on_bpm_edited)
        self.spin_bpm.setMaximumWidth(160)
        self.spin_bpm.setDecimals(3)
        form.addRow("当前 BPM", self.spin_bpm)
        v.addLayout(form)

        # ★ self.wave 必须**先创建**（工具栏 lambda / 吸附 checkbox 在 build 期就引用它）。
        from waveform_mark import WaveformMarkWidget
        self.wave = WaveformMarkWidget()
        self.wave.segmentsChanged.connect(self._on_segments_changed)
        self.wave.playheadMoved.connect(self._on_playhead_moved)
        self.wave.contextMenuRequested.connect(self._on_wave_context_menu)
        self.wave.buildUpChanged.connect(self._on_build_up_changed)
        self.wave.buildUpCancelled.connect(self._on_build_up_cancelled)
        # 操作提示（用户点名要 ERCUE 的键位：Ctrl+滚轮缩放）
        self.wave.setToolTip("Ctrl+滚轮 缩放 · Shift+滚轮 / 普通滚轮 平移 · "
                             "拖动可移动播放头（播放从这里开始） · 右键编辑 BPM 分段")

        # ★ 2026-10-28（用户要求）：
        #   · 去掉「选择/拖动 · 标八拍 · 标分段 · 标 BPM」模式按钮 —— 固定为选择/拖动；
        #   · 播放 / 暂停 / 停止 三个按钮合成**一个切换键**。
        bar = QHBoxLayout()
        self.wave.set_mode("select")
        self.btn_play = QPushButton("▶ 播放")
        self.btn_play.setToolTip("从播放头竖线所在位置开始播放；播放中再点就是暂停")
        self.btn_play.clicked.connect(self._on_play_toggle)
        bar.addWidget(self.btn_play)
        self.lbl_pos = QLabel("位置 0.00s")
        self.lbl_pos.setMinimumWidth(60)
        bar.addWidget(self.lbl_pos, 1)
        self.lbl_pos.setWordWrap(True)

        # ★ 2026-10-30 用户：「把这个吸附先去掉吧 我没搞明白有什么用」+「（重新分段）
        #   放到原来吸附的位置」。⇒ 原来「吸附：拍 / 小节」的位置现在放
        #   「按 BPM 重新分段」按钮。
        #   为什么吸附可以删：它只影响**手动**拖段落/锚点的落点，自动分段和播放光标
        #   都不受它影响（用户一直以为跟光标有关）；而波形控件的默认吸附粒度本来就是
        #   1 拍（`waveform_mark._snap_beats=1`），删掉 UI 后手动编辑的行为与原来
        #   "拍"选中时**完全一致**。
        self.btn_resec = QPushButton("按 BPM 重新分段")
        self.btn_resec.setToolTip(
            "用上面 BPM 框里的值重算**能量段落**（前奏/中段/drop/尾奏）。\n"
            "只重算这一首，不重扫曲库；会同时把这个 BPM 记为手动值。\n"
            "自动 BPM 差半拍、或半速/倍速判错导致分段碎掉时点它。")
        self.btn_resec.clicked.connect(lambda: self._resegment_by_bpm(ask=True))
        bar.addWidget(self.btn_resec)
        self.btn_build = QPushButton("标记 Build Up 演出")
        self.btn_build.setCheckable(True)
        self.btn_build.setToolTip("点一下后在波形上移动：洋红色 32 拍段落会跟随鼠标并吸附八拍线；\n"
                                  "在波形上单击确定（一次只放一个）；要标多个就再点一次按钮；\n"
                                  "双击已标记的段落可取消该段；点其他位置或 Esc 取消。\n保存后的 Build Up 演出标记可随曲库导出。")
        self.btn_build.clicked.connect(self._toggle_build_up)
        bar.addWidget(self.btn_build)
        self.lbl_build_hint = QLabel("B 补标 · 双击取消")
        self.lbl_build_hint.hide()
        self.lbl_build_hint.setStyleSheet("color:#58677b;font-size:11px;")
        bar.addWidget(self.lbl_build_hint)
        self.lbl_build = QLabel("Build Up 演出：未标记")
        self.lbl_build.setStyleSheet("color:#932960;")
        bar.addWidget(self.lbl_build)
        self.lbl_build.hide()
        v.addLayout(bar)

        # ★ 2026-10-28：右侧「八拍起点 / BPM 分段」整块去掉 —— 波形占满宽度；
        #   多 BPM 分段的编辑改到**波形右键菜单**（见 `_on_wave_context_menu`）。
        body = QHBoxLayout()
        body.addWidget(self.wave, 1)
        v.addLayout(body, 1)

        bot = QHBoxLayout()
        self.edit_state = QLabel()
        self.edit_state.hide()
        bot.addWidget(self.edit_state)
        self.locate = QPushButton("重新定位音频")
        self.locate.clicked.connect(self._locate)
        bot.addWidget(self.locate)
        bot.addStretch(1)
        self.btn_revert = QPushButton("回退自动")
        self.btn_revert.clicked.connect(self._revert)
        bot.addWidget(self.btn_revert)
        self.btn_save = QPushButton("保存")
        self.btn_save.setObjectName("primary")
        self.btn_save.setDefault(True)
        self.btn_save.clicked.connect(self._save)
        bot.addWidget(self.btn_save)
        self.btn_close = QPushButton("关闭")
        self.btn_close.clicked.connect(self.close)
        bot.addWidget(self.btn_close)
        v.addLayout(bot)

        # Build Up 放置模式下，点波形以外的任何控件 = 取消（与 ERAVJ 一致）
        try:
            self.installEventFilter(self)
            for _w in self.findChildren(QWidget):
                _w.installEventFilter(self)
        except Exception:                                     # noqa: BLE001
            pass

        self._dirty = False
        self._update_title()

    # ---------------- 数据 ----------------
    def _load(self):
        self._shutdown_audio()             # 重新读数据（含「回退自动」）先停掉试听
        try:
            song, manual, wf = self._read_song()
        except Exception as e:                                   # noqa: BLE001
            QMessageBox.warning(self, "歌曲详情", "读取工作库失败：%s" % e)
            return
        if not song:
            QMessageBox.warning(self, "歌曲详情", "工作库里找不到这首歌（可能被删除）。")
            return
        self._song = song
        self._meta = song
        # 音频路径：本机绝对路径（src_path）优先，其次 曲库根 + 相对路径/文件名
        # ★ 2026-10-31：导出包不带位置，所以这里**只在本机能找到就用**；
        #   找不到也不报错，点 ▶ 时再提示（包在演出机上本来就没有音频文件）。
        self.path = ""
        self._audio_path = self.path

        self._manual = manual if isinstance(manual, dict) else None
        g = song.get("grid") if isinstance(song.get("grid"), dict) else {}
        try:
            import beatgrid as _bg
            self._grid = _bg.effective_grid(g, self._manual, song)
        except Exception:                                        # noqa: BLE001
            self._grid = dict(g)
        self._original_grid = g
        self._auto_bpm = float(g.get("bpm") or 0.0)
        self._relocated = None
        self._edited_sections = False
        self._force_bpm = False
        self._edited_builds = False
        # 能量段落
        self._sections = song.get("sections") or []
        self._sections_raw = song.get("sections_raw") or []
        if isinstance(self._sections, str):
            self._sections = []

        title = song.get("title") or song.get("file_name") or ("song %d" % self.sid)
        artist = song.get("artist") or ""
        dur = 0.0
        for _src in (song.get("duration"), self._grid.get("dur"),
                     (wf or {}).get("dur")):
            try:
                if _src:
                    dur = float(_src)
                    break
            except (TypeError, ValueError):
                continue
        try:
            dtext = "%d:%02d" % (int(dur) // 60, int(dur) % 60)
        except (TypeError, ValueError):
            dtext = "—"
        # ★ 2026-10-31（用户「不要艺人和曲名」）：标题只显示文件名
        self.lbl_title.setText(str(song.get("file_name") or ("song %d" % self.sid)))

        # 波形：优先用**包里带的**（扫描时算好）；没有才懒解码一次
        self._wf = wf
        if self._wf:
            try:
                dur = float(self._wf.get("dur") or dur)
                dtext = "%d:%02d" % (int(dur) // 60, int(dur) % 60)
            except (TypeError, ValueError):
                pass
        # ★ 2026-10-31（用户「bpm 不要写来源」）：只显示数值 + 时长
        self.lbl_auto.setText("自动 BPM：%s · %s"
                              % ((" %.1f" % self._auto_bpm) if self._auto_bpm else "—",
                                 dtext) +
                              ("" if self._wf else " · 无波形"))

        # 曲目信息块（ERAVJ 那边由 music_info_text() 生成，这里按同一版式现造）
        try:
            import soundfile as _sf
            _sr = int(_sf.info(self.path).samplerate) if self.path else 0
        except Exception:                                        # noqa: BLE001
            _sr = 0
        # ★★ 2026-10-31（用户「erlib 不要带文件原位置，dj 和 vj 不是一台电脑」）：
        #   **不显示、也不携带**源文件路径 —— 在 DJ 机上扫的 `<曲库目录>/…` 到演出机上
        #   既没意义又容易让人以为"文件该在这个位置"。包里只留 `rel_path`（相对曲库根），
        #   没有根目录就显示「—」。
        self._info_text = (
            "文件：%s\n"
            "时长：%s    采样率：%s Hz\n"
            "指纹：%s 条    ID：%s"
            % (song.get("file_name") or "—", dtext,
               _sr or "—", song.get("fp_count") or 0, self.sid))
        try:
            self.lbl_info.setText(self._info_text)
        except Exception:                                        # noqa: BLE001
            pass

        mm = self._manual if isinstance(self._manual, dict) else {}
        bpm_m = mm.get("bpm_manual") or 0.0
        try:
            bpm_m = float(bpm_m)
        except (TypeError, ValueError):
            bpm_m = 0.0
        _spin_silent(self.spin_bpm, bpm_m if bpm_m > 0 else (self._auto_bpm or 120.0))
        self._bpm_auto_shown = float(self._auto_bpm or 120.0)

        self.wave.set_waveform(self._wf)
        self.wave.set_grid(self._grid)
        self.wave.set_manual(mm)
        self.wave.set_build_ups(song.get("build_ups") or song.get("build_up"))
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

    # ---------------- 工作库读写（ERLIB 的存储层） ----------------
        self._start_job("正在核对音频…", lambda: self._resolve(song, wf), self._resolved)

    def _resolve(self, song, wf):
        path = _find_audio(song, self.root)
        return path, wf or (_lazy_waveform(path) if path else None)

    def _resolved(self, result):
        self.path, self._wf = result
        self._audio_path = self.path
        self.locate.setVisible(not self.path)
        if self._wf:
            self.wave.set_waveform(self._wf)
            self.lbl_auto.setText(self.lbl_auto.text().replace(" · 无波形", ""))
        if self.path:
            try:
                import soundfile as sf
                self.lbl_info.setText(self._info_text.replace("— Hz", "%d Hz" % sf.info(self.path).samplerate))
            except Exception:
                pass
        self.lbl_pos.setText("右键编辑段落  ·  Ctrl + 滚轮缩放" if self.path else "找不到匹配的源文件，请重新定位")
        self.btn_resec.setEnabled(bool(self.path))
        self.btn_play.setEnabled(bool(self.path))
    def _locate(self):
        path, _ = QFileDialog.getOpenFileName(self, "定位原音频")
        if path:
            def locate():
                from erlib.scanner import same_source
                if not same_source(self._song, path):
                    raise ValueError("文件内容不匹配，已保留原记录")
                return path, self._wf or _lazy_waveform(path)
            self._start_job("正在核对音频…", locate, self._relocate_done)

    def _relocate_done(self, result):
        self._resolved(result)
        self._relocated = result[0]
        self._mark_dirty()

    def _start_job(self, text, work, callback):
        if self._job:
            return
        self._job = AnalysisJob(self, work)
        self._callback = callback
        self._job.finished.connect(self._job_done)
        self.lbl_pos.setText(text)
        for widget in self._controls():
            widget.setEnabled(False)
        self._job.start()

    def _controls(self):
        return (self.btn_play, self.btn_resec, self.btn_revert, self.btn_save,
                self.spin_bpm, self.wave, self.locate, self.btn_build)

    def _job_done(self):
        job, self._job = self._job, None
        for widget in self._controls():
            widget.setEnabled(True)
        job.deleteLater()
        if self._closing:
            self._closing = False
            self.close()
        elif job.error:
            self.lbl_pos.setText(job.error)
        else:
            self._callback(job.result)

    def _read_song(self):
        """返回 `(song_dict, manual, waveform)`。"""
        with LibReader(self.work) as r:
            return r.song(self.sid) or {}, r.manual_of(self.sid), r.waveform(self.sid)

    def _effective_manual(self):
        """把当前控件状态归一化成 grid_manual dict；全空 → None（回退自动）。

        ★ 2026-10-28：没有「手动覆盖」勾选框了 —— **BPM 与自动值不同即为手动**。
          否则每次打开详情页都会把手动值写死一遍，之后重扫也不更新。
        """
        try:
            bpm_now = float(self.spin_bpm.value())
        except (TypeError, ValueError):
            bpm_now = 0.0
        auto = float(getattr(self, "_bpm_auto_shown", 0.0) or 0.0)
        bpm_m = bpm_now if (bpm_now > 0 and (auto <= 0 or abs(bpm_now - auto) > 0.00051)) else 0.0
        if self._force_bpm:
            bpm_m = bpm_now
        anchors = self.wave.anchors()
        segments = self.wave.segments()
        # ★★ 2026-10-28：自动分段「只显示、不落成手动」。
        #   波形控件只有一份 `_segments`，自动结果也画在那里；若原样写进 grid_manual，
        #   `effective_grid` 就会走 manual 分支（src="manual"），之后重扫也不更新。
        #   判据：与自动结果等价 ⇒ 视为「用户没改过」⇒ 不写。
        auto = self._original_grid.get("segments") or []
        if auto and self._segments_equal(segments, auto):
            segments = []
        m = {**(self._manual or {}), "bpm_manual": round(float(bpm_m), 3),
             "anchors": [round(a, 4) for a in anchors],
             "segments": segments}
        if not self._dirty:
            return self._manual
        if m["bpm_manual"] <= 0 and not m["anchors"] and not m["segments"] and len(m)==3:
            return None
        return m

    @staticmethod
    def _segments_equal(a, b, tol=0.01):
        """两串分段是否等价（按 t0+bpm 比，容差 `tol` 秒 / `tol`*bpm）。"""
        try:
            if len(a) != len(b):
                return False
            for x, y in zip(a, b):
                for key, eps in (("t0", .0001), ("anchor", .0001), ("bpm", .0005), ("beat_len", .000001)):
                    if abs(float(x.get(key) or 0)-float(y.get(key) or 0)) > eps:
                        return False
            return True
        except (TypeError, ValueError, AttributeError):
            return False

    def _update_title(self):
        self.edit_state.setText("未保存 · 保存后生效" if self._dirty else "已保存")
        self.setWindowTitle("歌曲详情%s" % (" *" if self._dirty else ""))

    def _mark_dirty(self, *_):
        self._dirty = True
        self._update_title()

    # ---------------- 列表（2026-10-28：右侧列表已删，保留空壳供旧调用点） ----------------
    def _refresh_lists(self):
        return

    def _beat_len_now(self):
        """当前有效拍长（秒）。优先 effective grid，其次手动 BPM。"""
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
        """把当前手动状态重新合成「有效网格」并推给波形（改完立刻能看到线移动）。"""
        try:
            import beatgrid as _bg
            self._mark_dirty()
            m = self._effective_manual()
            self._grid = _bg.effective_grid((self._meta or {}).get("grid") or {}, m,
                                            self._meta)
            self.wave.set_grid(self._grid)
        except Exception:                                        # noqa: BLE001
            pass

    # ★ 2026-10-28：`_nudge_beats` / `_scale_bpm` / `_on_anchors_changed` /
    #   `_del_anchor` / `_del_segment` 随右侧面板一起去掉
    #   （用户要求去掉手工八拍与八拍起点；±1 小节/±1 拍/÷2/×2 改为右键菜单里的
    #   「切分到此处」与「整段 ÷2 / ×2」）。
    def _on_segments_changed(self):
        self._mark_dirty()

    # ---------------- 交互：波形右键 → BPM 分段 ----------------
    def _segments_now(self):
        """当前生效的分段（手动优先，否则自动）；空列表 ⇒ 单段模式。"""
        segs = [dict(x) for x in (self.wave.segments() or []) if isinstance(x, dict)]
        if segs:
            return segs
        auto = self._original_grid.get("segments") or []
        return [dict(x) for x in auto if isinstance(x, dict)]

    def _seg_at(self, sec):
        """返回 (索引, 段) —— `sec` 落在哪一段（按 t0 升序）。"""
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
        """写回分段并立刻刷新预览（首段强制从 0 开始、按 t0 升序）。"""
        segs = [dict(x) for x in segs if isinstance(x, dict)]
        segs.sort(key=lambda x: float(x.get("t0") or 0.0))
        if segs:
            segs[0]["t0"] = 0.0
        for x in segs:
            try:
                b = float(x.get("bpm") or 0.0)
            except (TypeError, ValueError):
                b = 0.0
            if b > 0:
                x["beat_len"] = round(60.0 / b, 6)
        self.wave.set_segments(segs)
        self._refresh_grid_preview()
        self._mark_dirty()

    # ★★★ 2026-11-13（用户「我主要要的是 8 拍和段落边界要对」）：
    #   自动相位判据在个别歌上定不了（Clockwork Vespers 用户说偏 4 拍，四种判据全指向
    #   当前相位）⇒ 手动微调入口：右键 ±1 / ±4 拍，写 `grid_manual.anchors`。
    def _nudge_grid(self, beats):
        """整首八拍线平移 `beats` 拍（写手动 anchors；保存后导出/切分一起跟随）。"""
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
            # 多 BPM 分段：每段自己的 anchor 一起平移（段长不变）
            for s in segs:
                try:
                    step = float(s.get("beat_len") or (60 / float(s["bpm"]) if s.get("bpm") else bl))
                    s["anchor"] = round(float(s.get("anchor") or 0.0) + beats*step, 4)
                except (TypeError, ValueError):
                    pass
            self.wave.set_segments(segs)
        else:
            a = float((self._grid or {}).get("anchor") or 0.0)
            span = 8.0 * bl
            self.wave.set_anchors([round((a + d) % span, 4)])
            # 2026-11-18（用户要求）：不再记录相位校准表，重扫后完全由算法决定。
        self._refresh_grid_preview()
        self._mark_dirty()
        return True

    # ★★★ 2026-11-13（用户「段落边界差 8 拍」+ 偶数八拍规则）：
    #   单条边界挪 8 拍会把两侧段长变成奇数（违反 16 拍整数倍），
    #   所以只提供「从某点起整条尾巴平移 8 拍」—— Cothurnus 的「中段1 后移 8 拍」
    #   正是这类操作；平移后尾巴被挤没就并进前一段。
    #   注意：动的是**能量段落**（songs.sections），不是 BPM 分段。
    def _shift_tail(self, sec, beats):
        """把 `sec` 之后的能量段落边界整体平移 `beats` 拍（写回 songs.sections）。"""
        try:
            bl = float(self._beat_len_now() or 0.0)
        except Exception:                                        # noqa: BLE001
            bl = 0.0
        if bl <= 0.0:
            QMessageBox.information(self, "尾巴平移", "还没有可用的 BPM / 拍长。")
            return False
        secs = [dict(x) for x in (self._sections or [])]
        if len(secs) < 2:
            QMessageBox.information(self, "尾巴平移", "这首歌还没有能量段落，先「按 BPM 重新分段」。")
            return False
        d = float(beats) * bl
        eps = 1e-6
        out = [dict(x) for x in secs]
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
        # 尾巴被挤没：末段 <= 1 拍 ⇒ 并进前一段
        if len(out) >= 2:
            try:
                tail_len = float(out[-1]["t1"]) - float(out[-1]["t0"])
            except (TypeError, ValueError):
                tail_len = 0.0
            if tail_len <= max(0.05, 1.0 * bl):
                out[-2]["t1"] = out[-1]["t1"]
                out.pop()
        # 单调性护栏
        for i in range(1, len(out)):
            a0 = float(out[i - 1]["t1"])
            t0 = float(out[i]["t0"])
            if t0 < a0 - 1e-3:
                out[i]["t0"] = a0
            if float(out[i]["t1"]) <= float(out[i]["t0"]):
                out[i]["t1"] = float(out[i]["t0"]) + 1e-3
        self._auto_resegment = False
        self._edited_sections = True
        self._sections = out
        self._sections_raw = out
        try:
            self.wave.set_energy_sections([dict(x) for x in out])
        except Exception:                                        # noqa: BLE001
            pass
        self._mark_dirty()
        return True

    def _build_seg_menu(self, sec):
        """构造右键菜单（**只构造不弹出** —— 便于单测；`_on_wave_context_menu` 负责 exec）。

        返回 `(menu, {"cut":act, "edit":act, "del":act, "half":act, "dbl":act,
        "clear":act}, idx, segs, cur_bpm)`。
        """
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
        # 能量段落放在最前：它决定**演出时**什么时候换素材池，与 BPM 分段是不同的东西
        acts["esec"] = menu.addAction("编辑能量段落（演出到点直接切池）…")
        menu.addSeparator()
        acts["cut"] = menu.addAction("在 %.2fs 处切分（输入该段 BPM）…" % sec)
        acts["edit"] = menu.addAction("修改本段 BPM（当前 %.1f）…" % cur_bpm)
        acts["del"] = menu.addAction("删除本段（%.2fs 起，%.1f BPM）"
                                     % (float(cur.get("t0") or 0.0), cur_bpm))
        menu.addSeparator()
        acts["half"] = menu.addAction("整段 ÷2 BPM（半速歧义）")
        acts["dbl"] = menu.addAction("整段 ×2 BPM（倍速歧义）")
        menu.addSeparator()
        # ★★★ 2026-11-13（用户「我主要要的是 8 拍和段落边界要对」）：
        #   自动相位判据在个别歌上定不了（如 Clockwork Vespers 用户说整体偏 4 拍，
        #   但重音/连拍/换和弦/kick 四种判据都指向当前相位）⇒ 给八拍线一个手动微调。
        #   写进 `grid_manual.anchors`（`effective_grid` 取 anchors[0]），拍网整体平移；
        #   ±4 拍时 beat 线位置不变、只有八拍线翻半句 —— 正是用户要的效果。
        acts["nudge_p1"] = menu.addAction("八拍线延后 1 拍（+1）")
        acts["nudge_m1"] = menu.addAction("八拍线提前 1 拍（−1）")
        acts["nudge_p4"] = menu.addAction("八拍线延后 4 拍（+4）")
        acts["nudge_m4"] = menu.addAction("八拍线提前 4 拍（−4）")
        acts["reset_phase"] = menu.addAction("八拍线恢复自动相位")
        acts["reset_phase"].setEnabled(bool(self.wave.anchors())
                                       or bool(self.wave.segments()))
        # ★★★ 2026-11-13（「段落边界差 8 拍」）：整条尾巴平移，
        #   单条边界 ±8 拍会破坏偶数段长，这是唯一合法的 8 拍修正。
        acts["tail_p8"] = menu.addAction("从 %.1fs 起整条尾巴后移 8 拍" % float(sec))
        acts["tail_m8"] = menu.addAction("从 %.1fs 起整条尾巴前移 8 拍" % float(sec))
        acts["tail_p8"].setEnabled(len(self._sections or []) >= 2)
        acts["tail_m8"].setEnabled(len(self._sections or []) >= 2)
        menu.addSeparator()
        acts["clear"] = menu.addAction("清除全部分段（回到自动网格）")
        # 首段不能删（网格必须从 0 开始）；单段也没有「删除本段」的意义
        acts["del"].setEnabled(len(segs) >= 2 and idx > 0)
        acts["edit"].setEnabled(bool(segs) or cur_bpm > 0)
        acts["clear"].setEnabled(len(segs) >= 2 or bool(self.wave.segments()))
        return menu, acts, idx, segs, cur_bpm

    def _run_seg_action(self, key, idx, segs, cur_bpm, sec):
        """执行右键菜单里的某一项（`key` 见 `_build_seg_menu` 的 acts）。"""
        if key == "esec":
            return self._edit_energy_sections(sec)
        if key == "cut":
            if sec < 1.0:
                QMessageBox.information(self, "切分分段",
                                        "切分点太靠前（< 1 秒），网格必须从 0 开始。")
                return False
            bpm, ok = QInputDialog.getDouble(
                self, "切分分段",
                "从 %.2fs 起改用哪个 BPM？（该点之前那段保持不变）" % sec,
                cur_bpm or 128.0, 30.0, 300.0, 1)
            if not ok:
                return False
            # ★ 单段（`segs` 为空）时必须先补出「首段」，
            #   否则新段会被 `_apply_segments` 的首段归一化改成 t0=0 ⇒ 等于没切。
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
            f = 0.5 if key == "half" else 2.0
            if segs:
                for x in segs:
                    try:
                        b = float(x.get("bpm") or 0.0)
                    except (TypeError, ValueError):
                        b = 0.0
                    if b > 0:
                        x["bpm"] = max(30.0, min(300.0, b * f))
                self._apply_segments(segs)
            else:
                self._spin_set(max(30.0, min(300.0, cur_bpm * f)))
                self._refresh_grid_preview()
                self._mark_dirty()
            return True
        if key in ("nudge_p1", "nudge_m1", "nudge_p4", "nudge_m4"):
            return self._nudge_grid({"nudge_p1": 1, "nudge_m1": -1,
                                     "nudge_p4": 4, "nudge_m4": -4}[key])
        if key == "reset_phase":
            self.wave.set_anchors([])
            self._refresh_grid_preview()
            self._mark_dirty()
            return True
        if key in ("tail_p8", "tail_m8"):
            return self._shift_tail(sec, 8 if key == "tail_p8" else -8)
        if key == "clear":
            self.wave.set_segments([])
            self._refresh_grid_preview()
            self._mark_dirty()
            return True
        return False

    def _on_wave_context_menu(self, sec, gpos):
        """波形右键：多 BPM 段落的全部编辑入口（用户 2026-10-28 指定）。"""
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

    # ---------------- BPM 输入框（改了就是手动） ----------------
    def _spin_set(self, val):
        """静默设置 BPM（不触发 `_on_bpm_edited` 的脏标记链）。"""
        _spin_silent(self.spin_bpm, val)

    def _on_bpm_edited(self, _v=None):
        """BPM 一改就是手动：立刻重算网格预览（无勾选框）。"""
        self._force_bpm = False
        self._refresh_grid_preview()
        self._mark_dirty()

    # ---------------- 试听播放（起点 = 播放头竖线） ----------------
    def _ensure_player(self):
        """懒创建播放器 + 50ms 轮询定时器（没声卡也绝不抛异常）。"""
        if self._player is not None:
            return self._player
        try:
            from audio_playback import AudioPlayer
        except Exception as e:                                   # noqa: BLE001
            self.lbl_pos.setText("无法播放：音频模块不可用（%s）" % e)
            return None
        try:
            self._player = AudioPlayer()
        except Exception as e:                                   # noqa: BLE001
            self.lbl_pos.setText("无法播放：%s" % e)
            return None
        self._tick = QTimer(self)
        self._tick.setInterval(50)                               # 20fps：够跟手，开销可忽略
        self._tick.timeout.connect(self._on_tick)
        self._tick.start()
        return self._player

    def _on_playhead_moved(self, sec):
        """拖动播放头 → 记位置；正在播放就立即 seek 过去。"""
        try:
            self.lbl_pos.setText("位置 %.2fs" % float(sec))
        except (TypeError, ValueError):
            pass
        if self._player is not None and self._player.loaded:
            self._player.seek(sec)

    def _on_play(self):
        """▶：从播放头竖线所在秒起播（先 seek 再播）。"""
        # ★ 2026-10-31：本机找不到音频文件时**别去动声卡**，直接说明原因
        #   （导出包按需求不带位置，到了演出机上本来就没有对应文件）。
        if not self.path:
            self.lbl_pos.setText(
                "无法播放：本机找不到这个音频文件"
                "（导出包只带文件名、不带位置）")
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
        # 未装载 / 装的是别的歌 → 后台解码，`_on_tick` 里就绪后自动起播
        if not (p.loaded and p.loaded_path == self.path):
            self._pending_play = True
            self.btn_play.setText("取消加载")
            self.lbl_pos.setText("准备音频…（从 %.2fs 起播）" % pos)
            if not p.load(self.path):
                self._pending_play = False
                self.btn_play.setText("▶ 播放")
                self.lbl_pos.setText("无法播放：%s" % (p.error or "音频文件不可用"))
            return
        self._pending_play = False
        if p.play(pos):
            self._playing = True
            self.btn_play.setText("暂停")
            self.lbl_pos.setText("播放中（从 %.2fs）" % pos)
        else:
            self.lbl_pos.setText("无法播放：%s" % (p.error or "未知原因"))

    def _on_play_toggle(self):
        if self._pending_play:
            self._pending_play = False
            self.btn_play.setText("▶ 播放")
            self.lbl_pos.setText("已取消播放")
            return
        """一个键管播放/暂停（用户 2026-10-28 要求三键合一）。"""
        p = self._player
        if self._playing and p is not None and p.is_playing():
            p.pause()
            self._playing = False
            self._pending_play = False
            self.btn_play.setText("▶ 播放")
            pos = p.position_sec()
            self.wave.set_playhead(pos)      # 暂停后竖线留在原位
            self.lbl_pos.setText("已暂停 %.2fs" % pos)
            return
        self._on_play()

    def _on_tick(self):
        """播放中：竖线跟着音频走；就绪后自动补起播；播完复位按钮。"""
        p = self._player
        if p is None:
            return
        if self._pending_play and not p.loaded and not p.loading:
            self._pending_play = False
            self.btn_play.setText("▶ 播放")
            self.lbl_pos.setText(p.error or "音频加载失败")
            return
        if self._pending_play and p.loaded and p.loaded_path == self.path:
            self._pending_play = False
            self.btn_play.setText("▶ 播放")
            pos = float(self.wave.playhead_sec())
            if p.play(pos):
                self._playing = True
                self.btn_play.setText("暂停")
                self.lbl_pos.setText("播放中（从 %.2fs）" % pos)
            else:
                self.lbl_pos.setText("无法播放：%s" % (p.error or "未知原因"))
                return
        if self._playing and p.is_playing():
            pos = p.position_sec()
            self.wave.set_playhead(pos)
            self.lbl_pos.setText("位置 %.2fs / %.2fs" % (pos, p.duration_sec))
        elif self._playing and not p.is_playing():
            # 自然播完（或声卡中途出错）
            self._playing = False
            self.btn_play.setText("▶ 播放")
            pos = p.position_sec()
            self.wave.set_playhead(pos)
            self.lbl_pos.setText("播放结束 %.2fs%s"
                                 % (pos, ("（%s）" % p.error) if p.error else ""))

    def _shutdown_audio(self):
        """关详情页必调：停播 + 停定时器 + 释放声卡流（绝不留后台线程）。"""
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
        """当前曲目的能量段落（`songs.sections` → normalize，带 tier/energy/name）。"""
        raw = self._sections or []
        if not raw:
            return []
        try:
            # ?????????/4 ??????????? 8 ????
            # ?? 4 ??????? 8 ??2026-11-19 Remix??
            from section_ui import editable_rows
            return editable_rows(raw, self._dur_now())
        except Exception:                                        # noqa: BLE001
            return [dict(x) for x in raw if isinstance(x, dict)]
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
        if self.wave.segments():
            return {}
        """给段落吸附用的 `{anchor, beat_len}`；没 BPM 时返回 {}（不吸附）。"""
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

    def _resegment_by_bpm(self, ask=False):
        if self._job or not self.path:
            return False
        bpm = self.spin_bpm.value()
        if ask and QMessageBox.question(self, "重新分段",
                "按当前网格重新计算能量段落？将替换草稿中的手动段落，点击保存后生效。",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return False
        self._shutdown_audio()
        import copy
        grid = copy.deepcopy(self._grid)
        grid.update(bpm=bpm, beat_len=60/bpm)
        path = self.path
        def work():
            from erlib.scanner import decode, same_source
            import scan_core, beatgrid
            if not same_source(self._song, path):
                raise ValueError("音频已变化，请重新定位")
            sig, sr, dur = decode(path)
            from .dj2106.scan16 import analyze
            updated = analyze(path, sig, sr, dur, grid)
            got, raw = updated["sections"], updated["sections_raw"]
            if not got:
                raise ValueError("特征不足，保留原段落")
            return got, raw or got
        self._start_job("正在重新分析段落…", work, self._resegmented)
        return True

    def _resegmented(self, result):
        self._force_bpm = bool((self._manual or {}).get("bpm_manual"))
        self._sections, self._sections_raw = result
        self._auto_resegment = True
        self._edited_sections = True
        self.wave.set_energy_sections(self._energy_rows())
        self._mark_dirty()
        self.lbl_pos.setText("已重算 %d 段 · 等待保存" % len(self._sections))

    def _edit_energy_sections(self, sec):
        """打开编辑框；确定后写回 `music_meta[path]["sections"]` 并落盘。

        ⚠ 保存时**替换成新 list**（不是原地 append）：引擎那边按 `raw is cached_raw`
          判缓存，引用一变就自动重算，不需要额外的"通知引擎"调用（少一个易漏点）。
        """
        try:
            raw = list(self._sections or [])
        except Exception:                                     # noqa: BLE001
            raw = []
        dlg = EnergySectionDialog(self, sections=raw, dur=self._dur_now(),
                                  grid=self._grid_for_snap(),
                                  cur_sec=float(sec or 0.0))
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return False
        got = dlg.sections()
        if got == raw:
            return False
        raw = ([dict(x) for x in got]
               if got else [])
        self._auto_resegment = False
        self._edited_sections = True
        self._sections = raw
        self._sections_raw = raw
        try:
            self.wave.set_energy_sections(got)
        except Exception:                                     # noqa: BLE001
            pass
        self._mark_dirty()
        return True

    # ---------------- Build Up ----------------
    def _toggle_build_up(self, checked):
        if not checked:
            self.wave.cancel_build_up()
            self._on_build_up_cancelled()
            return
        if self.wave._beat_len() <= 0:
            self.btn_build.setChecked(False)
            QMessageBox.information(self, "Build Up 演出",
                                    "这首歌还没有节拍网格，无法对齐八拍线。请先扫描分析。")
            return
        self.wave.begin_build_up(32)
        self.btn_build.setText("点击波形确定…")
        self.lbl_build.setText("Build Up 演出：移动鼠标选起点，单击波形确定；Esc 取消")
        self.lbl_build.setStyleSheet("color:#995007;")

    def _on_build_up_cancelled(self):
        self.btn_build.setChecked(False)
        self.btn_build.setText("标记 Build Up 演出")
        self._update_build_label()

    def _on_build_up_changed(self, bu):
        lst = self.wave._norm_build_ups(bu)
        self._edited_builds = True
        self._mark_dirty()
        self.wave.set_build_ups(lst)
        self.btn_build.setChecked(False)
        self.btn_build.setText("标记 Build Up 演出")
        self._update_build_label()

    def _update_build_label(self):
        lst = self.wave.build_ups()
        if not lst:
            self.lbl_build.setText("Build Up 演出：未标记")
            self.lbl_build.setStyleSheet("color:#932960;")
            return
        def _t(bu):
            s = max(0.0, float(bu.get("start") or 0.0))
            return "%d:%04.1f" % (int(s) // 60, s - (int(s) // 60) * 60)
        if len(lst) == 1:
            bu = lst[0]
            self.lbl_build.setText("Build Up 演出：%s · %d拍"
                                   % (_t(bu), int(bu.get("beats") or 32)))
        else:
            self.lbl_build.setText("Build Up 演出：%d 个标记（%s … %s）"
                                   % (len(lst), _t(lst[0]), _t(lst[-1])))
        self.lbl_build.setStyleSheet("color:#932960;")

    def eventFilter(self, obj, ev):
        try:
            if (ev.type() == QEvent.Type.MouseButtonPress
                    and self.wave.mode() == "buildup"
                    and obj is not self.wave and obj is not self.btn_build):
                self.wave.cancel_build_up()
                self.btn_build.setChecked(False)
                self.btn_build.setText("标记 Build Up 演出")
        except Exception:                                     # noqa: BLE001
            pass
        return super().eventFilter(obj, ev)

    def keyPressEvent(self, ev):
        if ev.key() == Qt.Key.Key_B and not ev.modifiers() and not self._job:
            if not ev.isAutoRepeat():
                self.btn_build.click()
            ev.accept()
            return
        if ev.key() == Qt.Key.Key_Escape and self.wave.mode() == "buildup":
            self.wave.cancel_build_up()
            self.btn_build.setChecked(False)
            self.btn_build.setText("标记 Build Up 演出")
            ev.accept()
            return
        super().keyPressEvent(ev)

    # ---------------- 保存 / 回退 ----------------
    def _save(self):
        if self._job:
            return False
        manual = self._effective_manual()
        try:
            with LibWriter(self.work, root=self.root, app_ver="1.6") as w:
                w.save_edits(self.sid, manual,
                             self._sections if self._edited_sections else None,
                             self._sections_raw, int(getattr(self, "_auto_resegment", False)),
                             self.wave.build_ups() if self._edited_builds else None, source=self._relocated)
        except Exception as exc:
            QMessageBox.warning(self, "保存失败", str(exc))
            return False
        self._relocated = None
        self.changed = True
        self._edited_sections = self._edited_builds = False
        self._manual = manual
        self._dirty = False
        self._update_title()
        return True

    def _revert(self):
        if QMessageBox.question(self, "回退自动",
                "清除手动 BPM、分段网格与锚点？Build Up 演出标记和能量段落保留，保存后生效。",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        self._manual = None
        self._force_bpm = False
        self.wave.set_manual({})
        self.wave.set_segments(self._original_grid.get("segments") or [])
        self.wave.set_anchors([])
        _spin_silent(self.spin_bpm, self._auto_bpm or 120.)
        self._refresh_grid_preview()
        self._mark_dirty()

    def reject(self):
        if self._job:
            self._closing = True
            self.lbl_pos.setText("等待当前操作结束后关闭…")
            return
        if self._dirty:
            result = QMessageBox.question(self, "歌曲详情", "保存本次修改？",
                QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Cancel)
            if result == QMessageBox.Cancel or (result == QMessageBox.Save and not self._save()):
                return
        self._shutdown_audio()
        super().reject()

    def closeEvent(self, ev):
        self.reject()
        ev.setAccepted(not self.isVisible())

    def done(self, result):
        self._shutdown_audio()
        super().done(result)
