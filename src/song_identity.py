"""Keep persisted recognition IDs when media paths change; preserve legacy new-song IDs."""
import hashlib


def local_song_id(path, metadata=None):
    if isinstance(metadata, dict) and type(metadata.get("song_id")) is int:
        value = metadata["song_id"]
        if 0 <= value <= 0xffffffff:
            return value
    if not isinstance(path, str) or not path:
        return None
    return int(hashlib.md5(path.encode("utf-8")).hexdigest()[:8], 16)


def referenced_song_ids(state):
    """IDs still needed by local music or a cue, including path-derived legacy IDs."""
    metadata = state.get("music_meta") or {}
    paths = set(state.get("music_library") or ())
    cue = state.get("cue") or {}
    paths.update((cue.get("fp_same") or {}).values())
    result = {local_song_id(path, metadata.get(path)) for path in paths}
    for record in (cue.get("fp_songs") or {}).values():
        sid = record.get("song_id")
        if type(sid) is int:
            result.add(sid)
    result.discard(None)
    return result
