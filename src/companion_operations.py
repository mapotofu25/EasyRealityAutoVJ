"""Batch companion actions with detailed failures, shared by the UI and tools."""
from collections import Counter
from pathlib import Path

from analysis_library import AnalysisLibrary
from analysis_transfer import export_video_companions, import_video_companions
from audio_companions import publish_audio, import_audio
from recognition_bundle import db_path


def _run(state, root, *, importing, progress=None, cancelled=None):
    library = AnalysisLibrary(root)
    videos = list(state.get("library", []))
    operation = import_video_companions if importing else export_video_companions
    report = operation(state, videos, library, progress=progress, cancelled=cancelled)
    counts = Counter(report["counts"])
    songs = state.get("music_library", [])
    for index, path in enumerate(songs):
        if cancelled and cancelled():
            counts["cancelled"] += len(songs) - index
            break
        if progress:
            progress(index, len(songs), path)
        try:
            if importing:
                import_audio(state, path, library, db_path(root, "fingerprints.db"), cancelled)
                counts["reused"] += 1
            else:
                counts[publish_audio(state, path, library, db_path(root, "fingerprints.db"), cancelled)] += 1
        except InterruptedError:
            counts["cancelled"] += len(songs) - index
            break
        except Exception as exc:
            counts["failed"] += 1
            report["failures"].append({"path": path, "error": str(exc)})
    return {"total": len(videos) + len(songs), "counts": dict(counts), "failures": report["failures"]}


def synchronize(state, root, **kwargs):
    return _run(state, root, importing=False, **kwargs)


def reuse(state, root, **kwargs):
    return _run(state, root, importing=True, **kwargs)
