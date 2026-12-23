# -*- coding: utf-8 -*-
"""ERLIB scanner using AVJ shared audio decode, DJ2106 analysis and fingerprints."""

from scan_core import decode_audio as decode
import os
import sqlite3
import threading
import time


# ★ 2026-11-06：自然排序键统一由 `format.win_sort_key` 提供（三处必须同一口径）
from erlib.format import win_sort_key  # noqa: E402

AUDIO_EXT = (".flac", ".wav", ".mp3", ".m4a", ".aac", ".aiff", ".aif",
             ".ogg", ".opus", ".wv", ".ape")

def _write_retry(fn, tries=6, delay=0.8):
    """写库遇到 `database is locked` 时退避重试（另一个实例/连接在写）。"""
    for k in range(tries):
        try:
            return fn()
        except sqlite3.OperationalError as e:
            if "locked" not in str(e).lower() or k == tries - 1:
                raise
            time.sleep(delay * (k + 1))


def find_audio(root, follow=True):
    """递归收集音频文件（排序保证每次扫描顺序一致，便于续扫对账）。

    ★ 2026-11-06：排序键换成 `win_sort_key`（贴近资源管理器），
      **这是"导入顺序 = 文件夹里看到的顺序"的一半**；另一半在 `scan_paths`
      （倒序扫描，因为列表按 `import_seq DESC` 显示）。
    """
    out = []
    try:
        if os.path.isfile(root):
            low = root.lower()
            if low.endswith(AUDIO_EXT):
                return [root]
            return []
        for dirpath, dirnames, filenames in os.walk(root, followlinks=follow):
            dirnames.sort(key=win_sort_key)
            for fn in sorted(filenames, key=win_sort_key):
                if fn.lower().endswith(AUDIO_EXT) and not fn.startswith("."):
                    out.append(os.path.join(dirpath, fn))
    except Exception:                                            # noqa: BLE001
        pass
    return out




def read_tags(path):
    """读 ID3/Vorbis 的**艺人 / 曲名**（只给界面显示，读不到就空字符串）。

    ★ 2026-10-31：原来这两列来自 `music_meta.resolve_music_genre`，那个模块已随
      「大砍刀」删除 ⇒ 现在只做一件事：从标签里取两个字段。
      ⚠ 复用 `erlib.cover._embedded_bytes` 同款思路：**任何异常都吞掉**，
        标签缺失/编码怪/文件损坏都不该让一首歌扫不出来。
    """
    artist = title = ""
    low = str(path).lower()
    try:
        if low.endswith(".flac"):
            from mutagen.flac import FLAC
            a = FLAC(path)
            artist = (a.get("artist") or [""])[0]
            title = (a.get("title") or [""])[0]
        elif low.endswith(".mp3"):
            from mutagen.id3 import ID3
            a = ID3(path)
            artist = str(a.get("TPE1") or "")
            title = str(a.get("TIT2") or "")
        elif low.endswith((".m4a", ".mp4", ".aac", ".aiff", ".aif")):
            from mutagen.mp4 import MP4
            t = MP4(path).tags or {}
            artist = (t.get("\xa9ART") or [""])[0]
            title = (t.get("\xa9nam") or [""])[0]
        elif low.endswith((".ogg", ".opus")):
            import mutagen
            m = mutagen.File(path)
            t = getattr(m, "tags", None) or {}
            artist = (t.get("artist") or [""])[0]
            title = (t.get("title") or [""])[0]
        else:
            import mutagen
            m = mutagen.File(path)
            t = getattr(m, "tags", None) or {}
            for k in ("artist", "ARTIST", "\xa9ART", "TPE1"):
                v = t.get(k)
                if v:
                    artist = str(v[0] if isinstance(v, (list, tuple)) else v)
                    break
            for k in ("title", "TITLE", "\xa9nam", "TIT2"):
                v = t.get(k)
                if v:
                    title = str(v[0] if isinstance(v, (list, tuple)) else v)
                    break
    except Exception:                                            # noqa: BLE001
        pass
    return str(artist or "").strip(), str(title or "").strip()


class Scanner:
    """一次扫描会话。

    · `root`：曲库根目录（用于算 `rel_path`，让包内路径可读）
    · `on_progress(done, total, path)`：进度回调（在 worker 线程里调，UI 请自行切回主线程）

    ⚠ `use_online` 参数已废弃（曲风整块砍掉，留着只为兼容老调用方，传什么都无效）。
    """

    def __init__(self, root="", on_progress=None, use_online=False,
                 app_ver=""):
        self.root = root
        self.on_progress = on_progress
        self.use_online = False        # 废弃参数，恒 False（见 docstring）
        self.app_ver = app_ver
        self._stop = False
        # ★ 2026-11-14：并行扫描时 worker 会累加 t_* 计时，加锁避免丢更新
        self._stats_lock = threading.Lock()
        self.stats = {"ok": 0, "fail": 0, "skip": 0, "t_decode": 0.0,
                      "t_fp": 0.0, "t_meta": 0.0, "t_grid": 0.0,
                      "t_wave": 0.0, "t_cover": 0.0}

    # ---------------- 资源准备（进程级只做一次） ----------------
    def _ensure(self):
        """目前没有需要"进程级只做一次"的重资源。

        ★ 2026-10-31：**去掉了 VDJ 索引加载** —— 主程序扫描已改成
          `use_vdj=False`（完全本地），erlib 若还读 VDJ 只会两边结果不同。
        """

    def stop(self):
        self._stop = True

    # ---------------- 单首 ----------------
    def scan_one(self, path):
        """返回 `(sid, meta_dict, fps, cover_bytes, waveform)`；失败抛异常（调用方吞）。"""
        from pathlib import Path
        from app_paths import runtime_root
        from asset_metadata import companion_path
        from analysis_library import AnalysisLibrary
        from audio_companions import read_result, publish_result
        library = AnalysisLibrary(runtime_root())
        from analysis_records import audio_record
        from beatgrid import GRID_VER
        from scan_core import MODEL_ID, merge_scan
        edits = {}
        if companion_path(Path(path)).is_file():
            try:
                metadata, automatic, manual, hashes = read_result(path, library, lambda: self._stop)
                restored = dict(automatic, **manual)
                grid = restored.get("grid") or {}
                # A force scan skips the prediction, never the user's edits.
                # Do not merge stale IDs, signatures or model outputs into a rescan.
                _, edits = audio_record({"music_meta": {path: restored}}, path)
                if grid.get("build_origin") == "manual":
                    edits["grid"] = {"build_origin": "manual"}
                if restored.get("sections_auto") is False:
                    edits["sections_auto"] = False
                if (hashes and not getattr(self, "_force_companion", False)
                        and grid.get("section_model") == MODEL_ID
                        and grid.get("grid_ver") == GRID_VER and grid.get("beat_len")
                        and restored.get("sections")):
                    if "grid_manual" in restored:
                        restored["manual"] = restored["grid_manual"]
                    restored.update(src_path=os.path.abspath(path), file_name=os.path.basename(path),
                                    rel_path=os.path.relpath(path, self.root) if self.root else os.path.basename(path))
                    with self._stats_lock:
                        self.stats["reused"] = self.stats.get("reused", 0) + 1
                    return (automatic["song_id"], restored, hashes, metadata.components.get("cover.jpg"),
                            metadata.json_component("waveform.json") if "waveform.json" in metadata.components else None)
            except InterruptedError:
                raise
            except Exception as exc:
                with self._stats_lock:
                    self.stats.setdefault("companion_errors", []).append((os.path.basename(path), str(exc)))
        self._ensure()
        from erlib.format import song_id_of
        t0 = time.perf_counter()
        sig, sr, dur = decode(path)
        t1 = time.perf_counter()

        import fp as _fp
        fps = _fp.fingerprint_audio(sig, sr)
        t2 = time.perf_counter()

        artist, title = read_tags(path)
        t3 = time.perf_counter()

        from scan_core import analyze_signal
        analysis = analyze_signal(sig, sr, dur, path=path)
        if edits:
            analysis = merge_scan(edits, analysis)
            if "grid_manual" in edits:
                analysis["manual"] = edits["grid_manual"]
        t4 = time.perf_counter()

        # ★ 波形峰值包络：复用同一次已解码的 `sig`（每首只解码一次），现算现存。
        #   失败不阻断扫描（详情页没波形就显示「无波形」）。
        wf = None
        try:
            import waveform as _wf
            wf = _wf.waveform_from_signal(sig, sr)
        except Exception:                                        # noqa: BLE001
            wf = None
        t5 = time.perf_counter()

        cover_bytes = None
        try:
            # ★ 用 erlib 自带的轻量封面提取（mutagen + PIL）而**不是**主程序的
            #   `music_cover` —— 后者会拖进 cv2(97MB) + av/FFmpeg(63MB)，
            #   而这里只需要"抠出内嵌图 + 缩成 200px"。见 erlib/cover.py 的说明。
            from erlib.cover import cover_bytes as _cb
            cover_bytes = _cb(path)
        except Exception:                                        # noqa: BLE001
            cover_bytes = None
        t6 = time.perf_counter()

        with self._stats_lock:
            for k, dt in (("t_decode", t1 - t0), ("t_fp", t2 - t1),
                          ("t_meta", t3 - t2), ("t_grid", t4 - t3),
                          ("t_wave", t5 - t4), ("t_cover", t6 - t5)):
                self.stats[k] += dt

        try:
            rel = os.path.relpath(path, self.root) if self.root else path
        except Exception:                                        # noqa: BLE001
            rel = path
        try:
            fsize = os.path.getsize(path)
        except Exception:                                        # noqa: BLE001
            fsize = 0

        from scan_versions import MUSIC_SCAN_VERSION
        meta = {
            "scan_version": MUSIC_SCAN_VERSION,
            "rel_path": rel,
            "file_name": os.path.basename(path),
            # ★ 2026-10-31（用户「详情页还得能播放，只是导出的文件不要带位置」）：
            #   本机绝对路径单独存一列，**只给工作库试听用**；导出时整列丢弃
            #   （见 `transfer.export_subset`）⇒ 包里不带位置。
            "src_path": os.path.abspath(path),
            "file_size": fsize,
            "duration": dur,
            "artist": artist,
            "title": title,
            # 曲风四列保留为空（表结构没变，老库/老包还能读；新扫的一律空）
            **analysis,
        }
        sid = song_id_of(path)
        try:
            portable = dict(meta)
            portable.pop("src_path", None)
            portable.pop("rel_path", None)
            portable["song_id"] = sid
            portable.pop("manual", None)  # scanner-only alias of grid_manual
            portable, manual = audio_record({"music_meta": {path: portable}}, path)
            status = publish_result(path, library, portable, manual=manual,
                                    fingerprints=fps, cover=cover_bytes,
                                    waveform=wf, cancelled=lambda: self._stop)
            if status != "synced":
                self.stats.setdefault("companion_errors", []).append((os.path.basename(path), status))
        except InterruptedError:
            raise
        except Exception as exc:
            self.stats.setdefault("companion_errors", []).append((os.path.basename(path), str(exc)))
        return sid, meta, fps, cover_bytes, wf

    # ---------------- 整目录 / 显式文件列表（串行） ----------------
    def scan_tree(self, root, writer, progress_every=1):
        """扫整个目录（递归）→ 写 writer。返回统计 dict。"""
        return self.scan_paths(find_audio(root), writer,
                               progress_every=progress_every)

    def scan_paths(self, paths, writer, progress_every=1, force=False):
        """扫**明确给出的文件列表**（「导入文件」/ 拖拽/「重新分析」用）。

        :param force: ★ 2026-11-05：「重新分析勾选」用。
              False（默认）＝已扫过的跳过（中断续扫的关键，别改）；
              True ＝**不查 `existing_ids`**，逐个重算并覆盖写。
              安全前提：`LibWriter.add_song` 是幂等的（先删指纹/封面/波形再
              `INSERT OR REPLACE`），所以重扫不会留下重复行或孤儿记录。
              调用方要自己保证 `paths` 就是用户勾选的那几首 —— 这里不做筛选。

        ★ 2026-10-31（用户「扫描改成导入文件夹和导入文件 / 支持拖入」）：
          `scan_tree` 只能整目录，而拖进来的可能是一堆散落在不同目录的文件 ⇒
          把循环抽到这里，两种入口共用同一套扫描/落库逻辑（保证结果一致）。
        """
        done_ids = set() if force else (writer.existing_ids() if writer is not None else set())
        self._force_companion = bool(force)
        from erlib.format import song_id_of
        todo = []
        for p in paths:
            if not p or not os.path.isfile(p):
                continue
            if song_id_of(p) in done_ids:
                self.stats["skip"] += 1
            else:
                todo.append(p)
        total = len(todo)
        t0 = time.perf_counter()
        # ★★★ 2026-11-06（用户：「新导入的堆在最上面；导入文件夹按 Windows 里的显示顺序」）：
        #   列表是 `ORDER BY import_seq DESC`（新在上），而 `import_seq` 按**扫描顺序递增**
        #   ⇒ 这里必须**倒着扫**，最终列表才等于资源管理器里的 A/B/C 顺序（否则是 C/B/A）。
        #   扫描顺序不影响分析结果（每首独立、写入按 song_id 幂等），只影响发号先后。
        todo.reverse()

        # ★★★ 2026-11-14（用户「扫描速度太慢了」）：并行扫描。
        #   单首 6~10 s 里 grid（BT 推理）占 75~85%，纯 CPU、每首独立；
        #   `phrase_bt` 已改成每线程一条 ORT 会话，所以这里可以真并行。
        #   worker 数：ERLIB_SCAN_WORKERS 优先；否则 min(4, 核数//8)（本机 32 核 ⇒ 4）。
        #   1 = 完全退回原来的串行路径（排查用）。
        workers = 1
        try:
            workers = int(os.environ.get("ERLIB_SCAN_WORKERS") or 0)
        except (TypeError, ValueError):
            workers = 0
        if workers <= 0:
            workers = min(4, max(1, (os.cpu_count() or 4) // 8))
        workers = max(1, min(workers, max(1, total)))
        if workers > 1 and total > 1:
            return self._scan_parallel(todo, total, writer, workers)

        for i, p in enumerate(todo, 1):
            if self._stop:
                break
            # ★ 2026-11-13（用户「重新分析卡 0%」）：单首要 8~25 s，而进度只在**扫完**
            #   才 +1，前 20 秒界面一直是 0% —— 看着就像卡死。这里先报一次
            #   “正在扫哪首”（done 仍是 i-1，不虚报进度），界面立刻有反应。
            if self.on_progress:
                try:
                    self.on_progress(i - 1, total, p)
                except Exception:                                # noqa: BLE001
                    pass
            try:
                sid, meta, fps, cov, wf = self.scan_one(p)
                _write_retry(lambda: writer.add_song(
                    sid, meta, fps, cov, commit=False, waveform=wf))
                if i % 6 == 0:
                    _write_retry(writer.commit)
                self.stats["ok"] += 1
            except Exception as e:                               # noqa: BLE001
                self.stats["fail"] += 1
                # ⚠⚠ **失败必须留下原因**（2026-10-08 现场教训）：
                #   原来只 `fail += 1`，界面只能显示"失败 N 首"，
                #   用户不知道发生了什么、我也无从下手 —— 白跑一小时才发现全废。
                #   现在前 20 条带文件名与异常原文，界面直接列给用户看。
                msg = "%s: %s" % (type(e).__name__, e)
                errs = self.stats.setdefault("errors", [])
                if len(errs) < 20:
                    errs.append((os.path.basename(p), msg))
                if len(errs) == 1:
                    print("[erlib] 首条扫描失败：%s\n         → %s" % (p, msg))
            if self.on_progress and (i % progress_every == 0 or i == total):
                try:
                    self.on_progress(i, total, p)
                except Exception:                                # noqa: BLE001
                    pass
        if writer is not None:
            writer.commit()
        self.stats["elapsed"] = time.perf_counter() - t0
        self.stats["total"] = total
        return self.stats

    # ---------------- 并行扫描（2026-11-14 提速） ----------------
    def _scan_parallel(self, todo, total, writer, workers):
        """并行跑 `todo`：worker 只算，写库/进度/统计都在本线程。

        完成顺序不可控，但 `import_seq` 决定列表顺序 ⇒ 用「重排缓冲」：
        结果按原始下标存着，从 0 开始连续就绪才落库，保证顺序与串行一致。
        """
        from concurrent.futures import ThreadPoolExecutor, as_completed
        t0 = time.perf_counter()
        self.stats["workers"] = workers
        if self.on_progress:
            try:
                self.on_progress(0, total, todo[0])
            except Exception:                                    # noqa: BLE001
                pass

        def _fail(p, e):
            self.stats["fail"] += 1
            msg = "%s: %s" % (type(e).__name__, e)
            errs = self.stats.setdefault("errors", [])
            if len(errs) < 20:
                errs.append((os.path.basename(p), msg))
            if len(errs) == 1:
                print("[erlib] 首条扫描失败：%s\n         → %s" % (p, msg))

        buf = {}
        nxt = 0
        with ThreadPoolExecutor(max_workers=workers,
                                thread_name_prefix="erlib-scan") as ex:
            futs = {ex.submit(self.scan_one, p): (i, p)
                    for i, p in enumerate(todo)}
            for fut in as_completed(futs):
                i, p = futs[fut]
                if self._stop:
                    for f in futs:
                        f.cancel()
                    break
                try:
                    buf[i] = (p, fut.result())
                except Exception as e:                            # noqa: BLE001
                    buf[i] = (p, e)
                while nxt in buf:
                    pp, res = buf.pop(nxt)
                    nxt += 1
                    if isinstance(res, Exception):
                        _fail(pp, res)
                    else:
                        sid, meta, fps, cov, wf = res
                        try:
                            _write_retry(lambda: writer.add_song(
                                sid, meta, fps, cov, commit=False, waveform=wf))
                        except Exception as e:                    # noqa: BLE001
                            _fail(pp, e)
                        else:
                            self.stats["ok"] += 1
                            if self.stats["ok"] % 6 == 0:
                                _write_retry(writer.commit)
                    if self.on_progress:
                        try:
                            self.on_progress(nxt, total, pp)
                        except Exception:                        # noqa: BLE001
                            pass
        if writer is not None:
            writer.commit()
        self.stats["elapsed"] = time.perf_counter() - t0
        self.stats["total"] = total
        return self.stats
