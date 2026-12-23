"""Read-only startup audit. Release labels are independent of file/schema versions."""
from collections import Counter
from contextlib import closing
from functools import lru_cache
import logging
from pathlib import Path
import re
import sqlite3

log = logging.getLogger(__name__)


@lru_cache(maxsize=128)
def _parse(value):
    match = re.fullmatch(r"([0-9]{1,6})\.([0-9]{1,6})(?:\.([0-9]{1,6}))?", value)
    return tuple(int(x or 0) for x in match.groups()) if match else None


def version_tuple(value):
    if isinstance(value, (str, float)) and len(str(value)) <= 32:
        return _parse(str(value).strip())
    return None


# Algorithm versions are independent of the executable and database formats.
# Keep MUSIC_SCAN_VERSION aligned with standalone LIB's erlib/scanner.py.
MUSIC_SCAN_VERSION = "1.6"
VIDEO_SCAN_VERSION = "1.6"


def _imported(path):
    if not path.is_file():
        return
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=.3)) as db:
        cols = {row[1] for row in db.execute("PRAGMA table_info(songs)")}
        if "scan_version" in cols:
            yield from db.execute("SELECT scan_version,count(*) FROM songs GROUP BY scan_version")
        elif cols:
            yield None, db.execute("SELECT count(*) FROM songs").fetchone()[0]


def audit(state, videos, database):
    """Count only scanned items in the active library. No media/feature reads."""
    counts = {kind: Counter() for kind in ("music", "imported", "video")}
    music = version_tuple(MUSIC_SCAN_VERSION)
    video = version_tuple(VIDEO_SCAN_VERSION)

    def add(kind, value, count=1):
        target = video if kind == "video" else music
        # LIB stage identifier, same song scan release. Never alias video labels.
        if kind != "video" and value == "1.6-DJ2106":
            value = "1.6"
        version = version_tuple(value)
        if count and target and version != target:
            status = "unknown" if not version else "older" if version < target else "newer"
            counts[kind][status] += count

    metadata = state.get("music_meta") or {}
    for path in set(state.get("music_library") or ()):
        row = metadata.get(path)
        if isinstance(row, dict) and row:
            add("music", row.get("scan_version"))
    versions = state.get("clip_scan_version")
    versions = versions if isinstance(versions, dict) else {}
    scanned = state.get("clip_scanned") or {}
    scores = state.get("clip_score") or {}
    tags = state.get("clip_tags") or {}
    for path in videos:
        if scanned.get(path) or tags.get(path) or scores.get(path) is not None:
            add("video", versions.get(path))
    try:
        for value, count in _imported(Path(database)):
            add("imported", value, count)
    except (sqlite3.Error, OSError, ValueError):
        log.warning("Cannot check imported scan versions", exc_info=True)
    return counts


def _targets():
    return {"music": MUSIC_SCAN_VERSION, "video": VIDEO_SCAN_VERSION}


def _pending(counts, settings):
    """Track music (including imported songs) and video independently."""
    kinds = {"music": "music", "imported": "music", "video": "video"}
    pending = {}
    for group, label in _targets().items():
        target = version_tuple(label)
        previous = version_tuple(settings.value(group))
        unknown_seen = version_tuple(settings.value(group + "_unknown"))
        if not target or (previous and previous > target):
            continue
        for kind, owner in kinds.items():
            if owner != group:
                continue
            row = counts.get(kind, {})
            older = row.get("older", 0) if previous != target else 0
            unknown = row.get("unknown", 0) if not unknown_seen or unknown_seen < target else 0
            if older or unknown:
                pending[kind] = {"older": older, "unknown": unknown}
    return pending


def _remember(settings, pending):
    # Rebase only the preview build's notice markers. Do not rewrite scan results
    # or let a 1.9 reminder suppress subsequent 1.7 and 1.8 release notices.
    if VIDEO_SCAN_VERSION == "1.6":
        for key in ("video", "video_unknown"):
            if version_tuple(settings.value(key)) == (1, 9, 0):
                settings.setValue(key, VIDEO_SCAN_VERSION)
    for group, label in _targets().items():
        previous = version_tuple(settings.value(group))
        target = version_tuple(label)
        if target and (not previous or previous < target):
            settings.setValue(group, label)
    for kind, row in pending.items():
        if row["unknown"]:
            group = "video" if kind == "video" else "music"
            settings.setValue(group + "_unknown", _targets()[group])
    settings.sync()


def notice(counts):
    from i18n import T, Tf
    names = {"music": T("本地歌曲"), "imported": T("LIB 导入歌曲"), "video": T("视频素材")}
    lines = []
    for kind, row in counts.items():
        older = row.get("older", 0)
        if older:
            target = VIDEO_SCAN_VERSION if kind == "video" else MUSIC_SCAN_VERSION
            lines.append(Tf("{}扫描算法已更新至 {}，有 {} 项使用旧版算法。", names[kind], target, older))
        unknown = row.get("unknown", 0)
        if unknown:
            lines.append(Tf("{}有 {} 项旧扫描结果未记录算法版本，建议空闲时重新扫描。", names[kind], unknown))
    if not lines:
        return ""
    lines.append(T("已有分析结果仍可使用，本次不会自动重扫。"))
    if any(counts.get("imported", {}).get(k) for k in ("older", "unknown")):
        lines.append(T("从 LIB 导入的歌曲请在 LIB 中重新分析，再导入更新后的曲库。"))
    return "\n".join(lines)


def schedule(window):
    """Run once after first paint. GUI objects never cross the thread boundary."""
    import threading
    from queue import SimpleQueue
    from PySide6.QtCore import QTimer, Qt
    from PySide6.QtWidgets import QMessageBox
    from i18n import T
    results = SimpleQueue()
    timer = QTimer(window)
    timer.setInterval(150)

    def worker(state, videos):
        try:
            from app_paths import runtime_root
            from imported_lib import meta_db_path
            results.put(audit(state, videos, meta_db_path(runtime_root())))
        except Exception:
            log.warning("Scan version check skipped", exc_info=True)
            results.put(None)

    def finish():
        if results.empty():
            return
        timer.stop()
        timer.deleteLater()
        counts = results.get()
        if not counts:
            return
        from app_paths import data_root
        from PySide6.QtCore import QSettings
        settings = QSettings(str(data_root() / "scan-notices.ini"), QSettings.Format.IniFormat)
        pending = _pending(counts, settings)
        text = notice(pending)
        if text:
            box = QMessageBox(QMessageBox.Information, T("扫描版本提醒"), text,
                              QMessageBox.Ok, window)
            box.setObjectName("scanVersionNotice")
            box.setAttribute(Qt.WA_DeleteOnClose)
            box.setWindowModality(Qt.NonModal)
            box.show()
        # Record even a silent start. Importing an old file later is not a new release.
        _remember(settings, pending)

    def start():
        try:
            videos = tuple(p for p, item in window.library.items() if item.kind == "video")
            state = window.cfg.data.copy()
            state["music_library"] = tuple(state.get("music_library") or ())
            threading.Thread(target=worker, args=(state, videos), daemon=True,
                             name="scan-version-check").start()
            timer.start()
        except Exception:
            log.warning("Cannot start scan version check", exc_info=True)

    timer.timeout.connect(finish)
    QTimer.singleShot(0, window, start)
