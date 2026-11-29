"""Background-friendly reuse of video analyses. No decode, engine or Qt imports."""
from __future__ import annotations

from collections import Counter
from pathlib import Path
import zipfile

from analysis_library import AnalysisLibrary
from analysis_records import apply_video, video_record


def export_video_companions(state: dict, paths, library: AnalysisLibrary, *,
                            progress=None, cancelled=None) -> dict:
    paths = list(dict.fromkeys(map(str, paths)))
    counts = Counter()
    failures = []
    for index, path in enumerate(paths):
        if cancelled is not None and cancelled():
            counts["cancelled"] = len(paths) - index
            break
        if progress:
            progress(index, len(paths), path)
        record = video_record(state, path)
        if record is None:
            counts["unanalysed"] += 1
            continue
        try:
            if state.get("clip_unverified", {}).get(path):
                # Never publish an emergency guess under a freshly computed
                # identity. Verify its original companion before promoting it.
                metadata = library.load_companion(Path(path), cancelled)
                apply_video(state, path, metadata.json_component("analysis.json"))
                record = video_record(state, path)
            status = library.publish(Path(path), record, kind="video",
                                     algorithm_version=f"dynamic-{record['dyn_tag_ver']}",
                                     cancelled=cancelled)
            counts[status] += 1
        except InterruptedError:
            counts["cancelled"] = len(paths) - index
            break
        except (OSError, ValueError, zipfile.BadZipFile) as exc:
            counts["failed"] += 1
            failures.append({"path": path, "error": str(exc)})
    if progress:
        progress(len(paths) - counts["cancelled"], len(paths), "")
    return {"total": len(paths), "counts": dict(counts), "failures": failures}


def import_video_companions(state: dict, paths, library: AnalysisLibrary, *,
                            progress=None, cancelled=None) -> dict:
    paths = list(dict.fromkeys(map(str, paths)))
    counts = Counter()
    failures = []
    for index, path in enumerate(paths):
        if cancelled is not None and cancelled():
            counts["cancelled"] = len(paths) - index
            break
        if progress:
            progress(index, len(paths), path)
        try:
            metadata = library.load_companion(Path(path), cancelled)
            if metadata.manifest["asset"]["kind"] != "video":
                raise ValueError("Expected video metadata")
            apply_video(state, path, metadata.json_component("analysis.json"))
            counts["reused"] += 1
        except InterruptedError:
            counts["cancelled"] = len(paths) - index
            break
        except FileNotFoundError:
            counts["missing"] += 1
        except (OSError, ValueError, zipfile.BadZipFile) as exc:
            counts["failed"] += 1
            failures.append({"path": path, "error": str(exc)})
    if progress:
        progress(len(paths) - counts["cancelled"], len(paths), "")
    return {"total": len(paths), "counts": dict(counts), "failures": failures}
