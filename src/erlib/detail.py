# -*- coding: utf-8 -*-
"""ERLIB 歌曲详情页适配器（复用共享 SongDetailDialogBase，读写工作库 `.eravjlib`）。"""
from __future__ import annotations

import os
import sys

from PySide6.QtWidgets import QMessageBox

_SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from erlib.format import LibReader, LibWriter                # noqa: E402
from song_detail_base import (                              # noqa: E402
    SongDetailDialogBase,
    _lazy_waveform,
    _spin_silent,
)

__all__ = ["ErlibDetailDialog", "_find_audio", "_lazy_waveform", "_spin_silent"]


def _find_audio(song, root, max_walk=20000):
    """按本机路径 -> 曲库根+相对路径 -> 曲库根+文件名查找音频；找不到返回空串。"""
    song = song or {}
    rel = str(song.get("rel_path") or "")
    fn = str(song.get("file_name") or "")
    cands = []
    sp = str(song.get("src_path") or "")
    if sp:
        cands.append(sp)
    for r in (rel, fn):
        if r and root and not os.path.isabs(r):
            cands.append(os.path.join(root, r))
    for c in cands:
        try:
            if c and os.path.isfile(c):
                return c
        except OSError:
            continue
    if root and fn and os.path.isdir(root):
        n = 0
        try:
            for dp, _dns, fns in os.walk(root):
                for f in fns:
                    if f == fn:
                        return os.path.join(dp, f)
                    n += 1
                    if n >= max_walk:
                        raise StopIteration
        except StopIteration:
            pass
        except OSError:
            pass
    return ""


class ErlibDetailDialog(SongDetailDialogBase):
    """ERLIB 工作库单曲详情编辑对话框（读写 `.eravjlib` 的 `songs` 表）。"""

    ENABLE_BUILD_UP = False
    SHOW_AUTO_SRC = False

    def __init__(self, work, sid, root="", parent=None):
        super().__init__(parent=parent, info_text="")
        self.work = str(work)
        self.sid = int(sid)
        self.root = str(root or "")
        self._song = {}
        self._audio_path = ""
        self._build()
        self._load()

    def _read_song(self):
        with LibReader(self.work) as r:
            for s in r.songs():
                if int(s.get("song_id") or 0) == self.sid:
                    return s, r.manual_of(self.sid), r.waveform(self.sid)
        return {}, None, None

    @staticmethod
    def _erlib_decode(path):
        from erlib.scanner import decode
        return decode(path)

    def _reseg_decode_fn(self):
        return self._erlib_decode

    def _missing_audio_message(self):
        return "无法播放：本机找不到这个音频文件（导出包只带文件名、不带位置）"

    def _load_track_data(self):
        try:
            song, manual, wf = self._read_song()
        except Exception as e:                                   # noqa: BLE001
            QMessageBox.warning(self, "歌曲详情", "读取工作库失败：%s" % e)
            return None
        if not song:
            QMessageBox.warning(self, "歌曲详情", "工作库里找不到这首歌（可能被删除）。")
            return None
        self._song = song
        audio_path = _find_audio(song, self.root)
        self._audio_path = audio_path

        meta = dict(song)
        secs = meta.get("sections") or []
        raw_secs = meta.get("sections_raw") or []
        meta["sections"] = [] if isinstance(secs, str) else list(secs)
        meta["sections_raw"] = [] if isinstance(raw_secs, str) else list(raw_secs)
        g = meta.get("grid") if isinstance(meta.get("grid"), dict) else {}

        wf_loaded = wf or _lazy_waveform(audio_path, decode_fn=self._erlib_decode)
        dur = 0.0
        for src_val in (meta.get("duration"), g.get("dur"), (wf_loaded or {}).get("dur")):
            try:
                if src_val:
                    dur = float(src_val)
                    break
            except (TypeError, ValueError):
                continue
        try:
            dtext = "%d:%02d" % (int(dur) // 60, int(dur) % 60)
        except (TypeError, ValueError):
            dtext = "—"

        try:
            import soundfile as sf
            sr = int(sf.info(audio_path).samplerate) if audio_path else 0
        except Exception:                                        # noqa: BLE001
            sr = 0

        info = (
            "文件：%s\n"
            "时长：%s    采样率：%s Hz\n"
            "指纹：%s 条    ID：%s"
            % (song.get("file_name") or "—", dtext, sr or "—",
               song.get("fp_count") or 0, self.sid)
        )
        return {
            "title_text": str(song.get("file_name") or ("song %d" % self.sid)),
            "grid_auto": dict(g),
            "manual": manual if isinstance(manual, dict) else None,
            "meta": meta,
            "audio_path": audio_path,
            "waveform": wf_loaded,
            "info_text": info,
            "dur": dur,
        }

    def _write_manual(self, manual):
        try:
            w = LibWriter(self.work, root=self.root, resume=True, app_ver="erlib")
            try:
                n = w.update_manual(self.sid, manual)
            finally:
                w.close()
            if not n:
                QMessageBox.warning(self, "歌曲详情", "保存失败（工作库里找不到这首歌）。")
            return bool(n)
        except Exception as e:                                   # noqa: BLE001
            QMessageBox.warning(self, "歌曲详情", "保存失败：%s" % e)
            return False

    def _save_sections_now(self, out, raw=None):
        sec_list = [dict(x) for x in (out or [])]
        raw_list = [dict(x) for x in (raw if raw is not None else sec_list)]
        try:
            w = LibWriter(self.work, root=self.root, resume=True, app_ver="erlib")
            try:
                n = w.update_sections(self.sid, sec_list, raw_list)
            finally:
                w.close()
            if not n:
                QMessageBox.warning(self, "能量段落", "保存失败（工作库里找不到这首歌）。")
                return False
        except Exception as e:                                   # noqa: BLE001
            QMessageBox.warning(self, "能量段落", "保存失败：%s" % e)
            return False
        self._meta["sections"] = sec_list
        self._meta["sections_raw"] = raw_list
        self._meta["sections_auto"] = False if sec_list else True
        self._song["sections"] = sec_list
        self._song["sections_raw"] = raw_list
        try:
            self.wave.set_energy_sections(sec_list)
        except Exception:                                        # noqa: BLE001
            pass
        self._dirty = False
        self._update_title()
        return True

    def _apply_reseg_storage(self, bpm, got, raw):
        gm = dict(self._manual) if isinstance(self._manual, dict) else {}
        auto_bpm = float((self._grid_auto or {}).get("bpm") or 0.0)
        if auto_bpm > 0 and abs(float(bpm) - auto_bpm) < 0.05:
            gm.pop("bpm_manual", None)
        else:
            gm["bpm_manual"] = float(bpm)
        gm.pop("segments", None)
        sec_list = [dict(x) for x in got]
        raw_list = [dict(x) for x in raw]
        try:
            w = LibWriter(self.work, root=self.root, resume=True, app_ver="erlib")
            try:
                n1 = w.update_manual(self.sid, gm)
                n2 = w.update_sections(self.sid, sec_list, raw_list)
            finally:
                w.close()
            if not (n1 or n2):
                QMessageBox.warning(self, "重新分段", "写盘失败（工作库里找不到这首歌）。")
                return None, None
        except Exception as e:                                   # noqa: BLE001
            QMessageBox.warning(self, "重新分段", "写盘失败：%s" % e)
            return None, None
        self._song["sections"] = sec_list
        self._song["sections_raw"] = raw_list
        rec = dict(self._meta)
        rec["grid_manual"] = gm
        rec["sections"] = sec_list
        rec["sections_raw"] = raw_list
        rec["sections_auto"] = True
        return rec, gm
