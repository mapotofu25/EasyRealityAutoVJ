# -*- coding: utf-8 -*-
r"""erlib **扫描核心** —— 复用 ERAVJ 主程序的模块，产出**只有演出要用的四样**。

| 产出 | 复用谁 | 耗时 |
|---|---|---|
| 音频指纹 | `fp.fingerprint_audio` | ~2.4 s/首（大头） |
| 节拍网格 | `beatgrid.grid_from_signal` | 复用同一次解码，很便宜 |
| 波形包络 | `waveform.waveform_from_signal` | 复用同一次解码，极便宜 |
| 封面 | `erlib.cover.cover_bytes`（**自带的轻量版**，只用 mutagen + PIL） | ~5~15 ms |

另读 ID3 的**艺人/曲名**（`erlib.tags.read_tags`，只给界面看的，不影响识别）。

## ⚠ 曲风已经整块砍掉（2026-10-30「大砍刀」）
`music_meta` / `audio_genre` / `genre_lookup` / `genre_visual_default` 四个模块
**已被删除**。本文件原来在 `scan_one` 里 `from music_meta import resolve_music_genre`
⇒ 点「开始扫描」直接 ImportError（2026-10-31 用户「erlib 只管扫描导出啊」才发现）。
现在扫描链路**完全不碰曲风**：需要艺人/曲名就自己读标签，不再依赖那两个模块。
导出包里的 `genres/styles/source/level/ai_zh` 列仍保留（老库/老包兼容），新扫的一律空。

## 为什么每首只解码一次
主程序 `MusicScanThread._one` 就是这么做的：指纹要整曲解码（2.4s 是大头），
网格复用同一份 `sig`，不再读第二遍盘。erlib 沿用同一条路径，
**保证两边的指纹/网格算法逐字节一致**（否则导出的包在演出机上认不出来）。

## 并发
主程序实测：1/4/8 线程 = 2.94/2.53/2.45 秒·首，**加速只有 1.16~1.20×**
（瓶颈是磁盘 IO + 内存带宽）。erlib 默认 `min(4, 核数//4)` —— 够用且不抢机器资源。
"""

import io
import os
import sqlite3
import threading
import time

import numpy as np

# Music algorithm only. Keep aligned with AVJ scan_versions.MUSIC_SCAN_VERSION.
MUSIC_SCAN_VERSION = "1.6"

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


def find_audio(root, follow=False, stopped=lambda: False, on_error=None):
    if os.path.isfile(root):
        return [root] if root.lower().endswith(AUDIO_EXT) else []
    out, seen = [], set()
    for folder, dirs, files in os.walk(root, followlinks=follow, onerror=on_error):
        if stopped():
            break
        key = os.path.normcase(os.path.realpath(folder))
        if key in seen:
            dirs.clear()
            continue
        seen.add(key)
        dirs[:] = sorted((d for d in dirs if follow or not getattr(os.path, "isjunction", lambda _: False)(
            os.path.join(folder, d))), key=win_sort_key)
        out.extend(os.path.join(folder, f) for f in sorted(files, key=win_sort_key)
                   if f.lower().endswith(AUDIO_EXT) and not f.startswith("."))
    return out


def decode(path):
    import soundfile as sf
    try:
        with sf.SoundFile(path) as audio:
            sr = audio.samplerate
            sig = np.empty(len(audio), dtype=np.float32)
            offset = 0
            energy = mixed = 0.
            for data in audio.blocks(blocksize=65536, dtype="float32", always_2d=True):
                if not np.isfinite(data).all():
                    raise ValueError("音频包含无效采样")
                mono = data.mean(axis=1)
                sig[offset:offset+len(data)] = mono
                offset += len(data)
                energy += float(np.sum(data*data, dtype=np.float64)) / data.shape[1]
                mixed += float(np.sum(mono*mono, dtype=np.float64))
    except sf.LibsndfileError as exc:
        raise ValueError("格式不支持或文件损坏，请转为 WAV / FLAC") from exc
    if not offset or energy < offset*1e-12:
        raise ValueError("音频为空或静音")
    if mixed < energy*1e-5:
        raise ValueError("声道混合后抵消，请检查相位")
    return sig[:offset], sr, offset / sr


def same_source(song, path):
    from fp import file_md5
    if not path or not os.path.isfile(path):
        return False
    size = song.get("file_size")
    if size and os.path.getsize(path) != size:
        return False
    digest = song.get("file_md5")
    if digest:
        return file_md5(path) == digest
    return os.path.normcase(path) == os.path.normcase(song.get("src_path") or "")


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
        if self._stop:
            raise InterruptedError()
        self._ensure()
        from erlib.format import song_id_of
        t0 = time.perf_counter()
        before = os.stat(path)
        sig, sr, dur = decode(path)
        if self._stop:
            raise InterruptedError()
        t1 = time.perf_counter()

        import fp as _fp
        fps = _fp.fingerprint_audio(sig, sr)
        if not fps:
            raise ValueError("无法提取指纹，音频过短或缺少有效特征")
        if self._stop:
            raise InterruptedError()
        try:
            _fp_id = _fp.signature_from_hashes(fps)
        except Exception:                                        # noqa: BLE001
            _fp_id = ""
        try:
            _file_md5 = _fp.file_md5(path)
        except Exception:                                        # noqa: BLE001
            _file_md5 = ""
        if not _file_md5:
            raise ValueError("读取文件摘要失败，请检查源文件")
        t2 = time.perf_counter()

        artist, title = read_tags(path)
        t3 = time.perf_counter()

        import scan_core
        from .dj2106.scan16 import analyze
        analysis = analyze(path, sig, sr, dur)
        grid = analysis.get("grid", {})
        if grid:
            from beatgrid import GRID_VER
            grid["grid_ver"] = GRID_VER
        secs = analysis.get("sections")
        secs_raw = analysis.get("sections_raw")
        if self._stop:
            raise InterruptedError()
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
            "grid": grid,
            # ★ 2026-10-31：能量段落（与主程序扫描产出完全一致）
            "sections": secs or [],
            "sections_raw": secs_raw or [],
            "sections_auto": 1,
            "fp_id": _fp_id,
            "file_md5": _file_md5,
        }
        marks = analysis["marks"]
        meta["build_up"] = marks[0] if len(marks) == 1 else marks
        grid["build_origin"] = "auto"
        after = os.stat(path)
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError("扫描期间音频文件已变更")
        return song_id_of(path), meta, fps, cover_bytes, wf

    # ---------------- 整目录 / 显式文件列表（串行） ----------------
    def scan_tree(self, root, writer, progress_every=1):
        return self.scan_paths([root], writer, progress_every)

    def scan_paths(self, paths, writer, progress_every=1, force=False):
        from collections import deque
        from concurrent.futures import ThreadPoolExecutor
        from erlib.format import song_id_of
        from fp import file_md5
        start = time.perf_counter()
        stats = self.stats
        def fail(p, exc):
            stats["fail"] += 1
            stats.setdefault("errors", []).append((p, str(exc)))
        def report(n, total, path):
            if self.on_progress:
                self.on_progress(n, total, path)
        report(0, 0, "正在查找音频")
        files = {}
        for item in paths:
            if self._stop:
                break
            group = find_audio(item, stopped=lambda: self._stop,
                               on_error=lambda e: fail(e.filename or item, e)) if os.path.isdir(item) else [item]
            for path in group:
                files.setdefault(os.path.normcase(os.path.abspath(path)), path)
        todo, seen = [], {}
        # Hash only if a same-sized file exists in the library or this batch.
        from collections import Counter
        sizes = Counter()
        sources = {}
        for size, digest, path in writer.conn.execute(
                "SELECT file_size,file_md5,src_path FROM songs WHERE file_md5<>'' AND fp_count>0"):
            sources.setdefault((size, digest), []).append(path)
            sizes[size] += 1
        for candidate in files.values():
            if self._stop:
                break
            try:
                sizes[os.path.getsize(candidate)] += 1
            except OSError:
                pass
        batch = {}
        verified = {}
        stats["duplicates"] = []
        stats["written"] = set()
        for index, path in enumerate(files.values()):
            if not index % 25:
                report(0, 0, "正在核对源文件 %d / %d" % (index+1, len(files)))
            if self._stop:
                break
            try:
                known = writer.conn.execute("SELECT song_id FROM songs WHERE src_path=? COLLATE NOCASE", (os.path.abspath(path),)).fetchone()
                sid = known[0] if known else song_id_of(path)
                if sid in seen:
                    raise ValueError("歌曲 ID 冲突：" + seen[sid])
                seen[sid] = path
                if not os.path.isfile(path):
                    raise ValueError("源文件不存在")
                row = writer.conn.execute("SELECT src_path,file_md5,file_size,fp_count FROM songs WHERE song_id=?", (sid,)).fetchone()
                if row:
                    source, digest, size, count = row
                    if not source or os.path.normcase(source) != os.path.normcase(os.path.abspath(path)):
                        raise ValueError("歌曲 ID 冲突，已保护原记录")
                    if (size and os.path.getsize(path) != size) or (digest and file_md5(path) != digest):
                        raise ValueError("同路径音频内容已改变，请核实并改名导入")
                    if not force and digest and count and writer.conn.execute(
                            "SELECT COUNT(*) FROM fingerprints WHERE song_id=?", (sid,)).fetchone()[0] == count:
                        stats["skip"] += 1
                        continue
                    if not force:
                        raise ValueError("摘要或指纹不完整，请勾选后重新分析")
                elif force:
                    raise ValueError("歌曲路径或 ID 已变更，请重新定位")
                expected = row[1] if row else None
                if not row and sizes[os.path.getsize(path)] > 1:
                    expected = file_md5(path)
                    if not expected:
                        raise ValueError("无法读取文件摘要")
                    key = (os.path.getsize(path),expected)
                    existing = batch.get(key)
                    if not existing:
                        for other in sources.get(key, []):
                            if other and os.path.isfile(other):
                                if other not in verified:
                                    verified[other] = file_md5(other)
                                if verified[other] == expected:
                                    existing = other
                                    break
                    if existing:
                        stats["duplicates"].append((path, existing))
                        stats["skip"] += 1
                        continue
                    batch[key] = path
                todo.append((path, expected, sid))
            except Exception as exc:
                fail(path, exc)
        todo.reverse()
        total = len(todo)
        try:
            requested = int(os.getenv("ERLIB_SCAN_WORKERS", "0"))
        except ValueError:
            requested = 0
        workers = min(max(total, 1), 8, requested if requested > 0 else min(3, max(1, (os.cpu_count() or 4)//4)))
        queue = deque()
        pos = pending = 0
        try:
            with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="erlib") as pool:
                while not self._stop and (queue or pos < total):
                    while not self._stop and pos < total and len(queue) < 2*workers:
                        path, expected, target = todo[pos]
                        queue.append((path, expected, target, pool.submit(self.scan_one, path)))
                        pos += 1
                    if not queue:
                        break
                    path, expected, target, job = queue.popleft()
                    done = pos-len(queue)
                    report(done-1, total, path)
                    try:
                        _, meta, fps, cover, wf = job.result()
                        if self._stop:
                            break
                        if expected and meta["file_md5"] != expected:
                            raise ValueError("文件内容已改变，取消重分析")
                        if force and (not meta["grid"] or not meta["sections"] or not wf):
                            raise ValueError("分析结果不完整，保留旧记录")
                        _write_retry(lambda: writer.add_song(target, meta, fps, cover, commit=False, waveform=wf))
                        if not meta["grid"] or not meta["sections"] or not wf:
                            stats["partial"] = stats.get("partial", 0) + 1
                        stats["written"].add(target)
                        pending += 1
                    except Exception as exc:
                        if self._stop:
                            break
                        if pending and not writer.conn.in_transaction:
                            raise
                        fail(path, exc)
                    if pending >= 6 or done == total or not queue:
                        writer.commit()
                        stats["ok"] += pending
                        pending = 0
                    report(done, total, path)
                for _, _, _, fut in queue:
                    fut.cancel()
            writer.commit()
            stats["ok"] += pending
        except BaseException:
            writer.conn.rollback()
            raise
        stats.update(stopped=self._stop, total=total, elapsed=time.perf_counter()-start,
                     remaining=max(0, len(files)-stats["skip"]-stats["fail"]-stats["ok"]))
        return stats
