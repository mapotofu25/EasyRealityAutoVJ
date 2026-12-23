"""Edit live Build Up cues using original song seconds, without re-running analysis."""
import math
import time

from build_up_timing import markers


def candidates(rows, beat):
    """Group adjacent Build fragments. A separate pause never extends a full build."""
    if not math.isfinite(beat) or not .15 <= beat <= 1.5:
        return []
    parts = []
    build_starts = set()
    for row in rows:
        t, u = float(row["t0"]), float(row["t1"])
        if not (0 <= t < u and math.isfinite(u)) or (parts and t < parts[-1][2] - .003):
            return []
        kind = row.get("type")
        if kind == "build":
            build_starts.add(t)
        if (kind == "build" and parts and parts[-1][0] == kind
                and abs(t - parts[-1][2]) <= .003):
            parts[-1] = (kind, parts[-1][1], u)
        else:
            parts.append((kind, t, u))

    result = []
    for i, (kind, start, end) in enumerate(parts[:-1]):
        if kind != "build":
            continue
        j = i + 1
        next_kind, a, b = parts[j]
        if abs(a - end) > .003:
            continue
        if next_kind == "break":
            gap = round((b - a) / beat)
            if (gap not in (2, 4, 8, 16) or abs(b - a - gap * beat) > .003
                    or j + 1 >= len(parts) or abs(parts[j + 1][1] - b) > .003):
                continue
            # Scanner's 30+2 / 28+4 count the short tail inside 32 beats.
            if gap in (2, 4):
                tail = next((t for t in build_starts if start <= t < end
                             and abs(b - t - 32 * beat) <= .003), None)
                if tail is not None:
                    start, end = tail, b
            j += 1
        if parts[j][0] not in ("drop", "jump"):
            continue
        beats = round((end - start) / beat)
        if beats <= 0 or abs(end - start - beats * beat) > .003:
            continue
        # For long builds the scanner performs the final 32 beats.
        if beats > 32:
            start, beats = round(end - 32 * beat, 6), 32
        result.append({"start": start, "beats": beats})
    return result


def change(grid, rows, sec, remove):
    """Return (new list or None, target). Repeated presses cannot stack cues."""
    beat = float(grid["beat_len"])
    if not (.15 <= beat <= 1.5 and math.isfinite(sec) and sec >= 0):
        return None, None
    existing = sorted(markers(grid), key=lambda item: item["start"])

    def end(item):
        return item["start"] + item["beats"] * beat

    choices = existing if remove else candidates(rows, beat)
    target = next((m for m in choices if sec < end(m) - 1e-9), None)
    if target is None:
        return None, None
    if remove:
        existing.remove(target)
    else:
        for other in existing:
            if other["start"] < end(target) - .003 and target["start"] < end(other) - .003:
                return None, other
        existing.append(target)
        existing.sort(key=lambda m: m["start"])
    return existing, target


def edited_record(record, items):
    updated = dict(record, grid=dict(record.get("grid") or {}, build_origin="manual"))
    updated.pop("build_up", None)
    updated.pop("build_ups", None)
    if items:
        updated["build_ups"] = [dict(item) for item in items]
        if len(items) == 1:
            updated["build_up"] = dict(items[0])
    return updated


def edit_current(win, remove=False):
    """GUI thread. Reuse the same accepted DJ or fingerprint position as the show."""
    from i18n import T, Tf

    engine = win.engine
    info = getattr(engine, "_sec_info", None) or {}
    if (not engine.running or info.get("state") != "ok"
            or time.perf_counter() - info.get("observed_at", 0.) > .5):
        return T("未锁定歌曲位置，未修改演出标记")
    sid = info["sid"]
    rows = engine._sec_list
    lookup = engine._song_grid_lookup
    grid = lookup.get(sid)
    pos = engine._sec_last_sec
    if (not grid or sid != engine._sec_last_song_id or engine._sec_info is not info
            or not rows or not rows[0]["t0"] <= pos < rows[-1]["t1"]):
        return T("未锁定歌曲位置，未修改演出标记")
    items, target = change(grid, rows, pos, remove)
    if target is None:
        return T("本曲没有待取消的演出标记") if remove else T("本曲没有后续的 Build Up → Drop")
    if items is None:
        return T("这一段已有演出标记")
    path = win._grid_path_by_sid.get(sid)
    if path is not None:
        meta = win.cfg["music_meta"]
        record = meta.get(path)
        if not record or record.get("song_id") != sid or path not in win.cfg["music_library"]:
            return T("曲库已变更，请稍后重试")
        meta[path] = edited_record(record, items)
        try:
            win.cfg.save()
        except Exception:
            meta[path] = record
            raise
    else:
        from config import app_base_dir
        from imported_lib import save_live_markers
        save_live_markers(app_base_dir(), sid, items)
    # Replace just this entry. Reinjecting every grid would reset the live beat clock.
    lookup[sid] = dict(grid, build_up=items, build_ups=items)
    win._build_badges_dirty = True
    label = T("已取消演出标记") if remove else T("已标记 Build Up 演出")
    return Tf("{} · {:.2f} 秒 · {} 拍", label, target["start"], target["beats"])
