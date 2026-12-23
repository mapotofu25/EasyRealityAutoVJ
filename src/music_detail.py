# -*- coding: utf-8 -*-
"""演出端 · 歌曲详情页对话框（读写 `cfg["music_meta"][path]`）。"""
from __future__ import annotations

import os
import sys

from PySide6.QtWidgets import QMessageBox

_SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

import sections as S                                        # noqa: E402
from song_detail_base import (                              # noqa: E402
    SongDetailDialogBase,
    _ResegmentWorker,
    _lazy_waveform,
    _spin_silent,
)

__all__ = [
    "MusicDetailDialog",
    "_ResegmentWorker",
    "_lazy_waveform",
    "_spin_silent",
    "info_text",
]


def info_text(cfg, path):
    """生成只读曲目信息文本（供详情页与「曲目信息」弹窗共用）。"""
    try:
        mm = cfg["music_meta"] or {}
    except Exception:                                            # noqa: BLE001
        mm = {}
    m = mm.get(path) or {}
    dur = "未知"
    sr_txt = ""
    try:
        import soundfile as sf
        info = sf.info(path)
        dur = "%.0f 秒" % info.duration
        sr_txt = "%d Hz · %d 声道" % (info.samplerate, info.channels)
    except Exception:                                            # noqa: BLE001
        pass
    return (
        "文件：%s\n"
        "歌名：%s\n"
        "艺人：%s\n"
        "时长：%s\n"
        "采样率：%s\n"
        "指纹ID：%s\n"
        "\n完整路径：\n%s"
        % (
            os.path.basename(path),
            m.get("title") or "未知",
            m.get("artist") or "未知",
            dur,
            sr_txt or "未知",
            m.get("song_id") or "-",
            path,
        )
    )


class MusicDetailDialog(SongDetailDialogBase):
    """演出端单曲详情编辑对话框（读写 `music_meta[path]`）。"""

    ENABLE_BUILD_UP = True
    SHOW_AUTO_SRC = True

    def __init__(self, cfg, path, parent=None, info_text=""):
        super().__init__(parent=parent, info_text=info_text)
        self.cfg = cfg
        self._target_path = str(path)
        self.path = self._target_path
        self._build()
        self._load()

    def _load_track_data(self):
        try:
            m = (self.cfg["music_meta"] or {}).get(self._target_path) or {}
        except Exception as e:                                   # noqa: BLE001
            QMessageBox.warning(self, "歌曲详情", "读取曲目数据失败：%s" % e)
            return None
        if not isinstance(m, dict):
            m = {}
        g = m.get("grid") if isinstance(m.get("grid"), dict) else {}
        manual = m.get("grid_manual") if isinstance(m.get("grid_manual"), dict) else None
        title = m.get("title") or os.path.basename(self._target_path)
        artist = m.get("artist") or ""
        return {
            "title_text": ("%s · %s" % (title, artist)) if artist else title,
            "grid_auto": dict(g),
            "manual": manual,
            "meta": dict(m),
            "audio_path": self._target_path,
            "waveform": _lazy_waveform(self._target_path),
            "build_ups": m.get("build_ups") or m.get("build_up"),
        }

    def _write_manual(self, manual):
        try:
            meta = self.cfg["music_meta"]
            m = meta.get(self.path)
            if not isinstance(m, dict):
                m = {}
                meta[self.path] = m
            if manual:
                m["grid_manual"] = manual
            else:
                m.pop("grid_manual", None)
            self.cfg.save()
            return True
        except Exception as e:                                   # noqa: BLE001
            QMessageBox.warning(self, "歌曲详情", "保存失败：%s" % e)
            return False

    def _save_sections_now(self, out, raw=None):
        try:
            mm = self.cfg["music_meta"]
            rec = mm.get(self.path)
            if not isinstance(rec, dict):
                rec = {}
                mm[self.path] = rec
            if out:
                rec["sections"] = [dict(x) for x in out]
                rec["sections_raw"] = [dict(x) for x in (raw if raw is not None else out)]
                rec["sections_auto"] = False
            else:
                rec.pop("sections", None)
                rec.pop("sections_raw", None)
                rec.pop("sections_auto", None)
            self.cfg.save()
        except Exception as e:                                   # noqa: BLE001
            QMessageBox.warning(self, "能量段落", "保存失败：%s" % e)
            return False
        self._meta = rec
        try:
            self.wave.set_energy_sections([dict(x) for x in out])
        except Exception:                                        # noqa: BLE001
            pass
        self._dirty = False
        self._update_title()
        return True

    def _apply_reseg_storage(self, bpm, got, raw):
        try:
            mm = self.cfg["music_meta"]
            rec = mm.get(self.path)
            if not isinstance(rec, dict):
                rec = {}
                mm[self.path] = rec
            gm = rec.get("grid_manual")
            gm = dict(gm) if isinstance(gm, dict) else {}
            auto_bpm = float((rec.get("grid") or {}).get("bpm") or 0.0)
            if auto_bpm > 0 and abs(float(bpm) - auto_bpm) < 0.05:
                gm.pop("bpm_manual", None)
            else:
                gm["bpm_manual"] = float(bpm)
            rec["grid_manual"] = gm
            rec["sections"] = [dict(x) for x in got]
            rec["sections_raw"] = [dict(x) for x in raw]
            rec["sections_auto"] = True
            self.cfg.save()
            return rec, gm
        except Exception as e:                                   # noqa: BLE001
            QMessageBox.warning(self, "重新分段", "写盘失败：%s" % e)
            return None, None

    def _refresh_engine_grids(self):
        try:
            w = self.parent()
            while w is not None:
                fn = getattr(w, "_inject_song_grids", None)
                if callable(fn):
                    fn()
                    return
                w = w.parent()
        except Exception:                                        # noqa: BLE001
            pass

    def _save_build_ups(self, lst):
        try:
            meta = self.cfg["music_meta"]
            rec = meta.get(self.path)
            if not isinstance(rec, dict):
                rec = {}
                meta[self.path] = rec
            # An explicit clear is a manual decision too. Copy the grid so
            # existing engine readers see one coherent replacement.
            grid = rec.get("grid")
            rec["grid"] = dict(grid if isinstance(grid, dict) else {}, build_origin="manual")
            if lst:
                rec["build_ups"] = [dict(x) for x in lst]
                if len(lst) == 1:
                    rec["build_up"] = dict(lst[0])
                else:
                    rec.pop("build_up", None)
            else:
                rec.pop("build_ups", None)
                rec.pop("build_up", None)
            self.cfg.save()
            self._meta = rec
            return True
        except Exception as e:                                   # noqa: BLE001
            from i18n import T
            QMessageBox.warning(self, T("Build Up 演出"), "保存失败：%s" % e)
            return False

    def _after_build_up_saved(self):
        self._refresh_engine_grids()
