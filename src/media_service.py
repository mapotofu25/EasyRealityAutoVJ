"""Media edits shared by the library, import workflow and scan review.

No dialogs, filesystem deletion or disk commits here. The controller persists the
updated library and layers together using the application's existing save path.
"""
from copy import deepcopy
from dataclasses import dataclass

from proxy_policy import remember_import

KEY = "video_scan_issues"
LOCAL = ("clip_adj", "clip_tags_manual", "clip_tags_disabled", "clip_roles", "clip_excluded")
SHARED = ("clip_tags", "clip_score", "clip_scanned", "clip_scan_version", "clip_unverified")


@dataclass(frozen=True)
class MediaChange:
    old: str
    new: str | None
    layer_indices: tuple[int, ...]
    favorites_changed: bool


def update_favorites(data, old, new=None):
    changed = False
    for group in data.get("ui", {}).get("favorites", []):
        clips = group.get("clips") or []
        if old in clips:
            group["clips"] = list(dict.fromkeys(
                new if p == old else p for p in clips if p != old or new))
            changed = True
    return changed


def detach_proxy(data, path):
    for key in ("proxy_paths", "proxy_meta"):
        data.get(key, {}).pop(path, None)


def record_proxy(data, library, src, dst, meta):
    """Ignore late worker completions for media already removed or relinked."""
    item = library.get(src)
    if item is None:
        return
    if meta.get("overwrite"):
        data.get("proxy_paths", {}).pop(src, None)
        item.proxy_path = None
    else:
        data.setdefault("proxy_paths", {})[src] = dst
        item.proxy_path = dst
    data.setdefault("proxy_meta", {})[src] = {
        "codec": meta.get("codec"),
        "is_dxv": bool(meta.get("is_dxv")),
        "has_alpha": bool(meta.get("has_alpha")),
    }
    remember_import(data, item)


def _history(layer, old, new):
    played = getattr(layer, "_auto_played", {})
    if old in played:
        sequence = played.pop(old)
        if new:
            played[new] = sequence
    for key in ("recent", "_pool_history"):
        history = getattr(layer, key, [])
        history[:] = [new if p == old else p for p in history if p != old or new]
    if getattr(layer, "_presec_path", None) == old:
        layer._presec_path = None
    player = getattr(layer, "cache", {}).pop(old, None)
    if player is not None and player is not getattr(layer, "player", None) and player is not getattr(layer, "prev_player", None):
        player.close()


def _remove_clips(layer, old):
    # Walk backwards so per-clip transforms and all selected indices stay aligned.
    for idx in reversed(range(len(layer.clips))):
        if layer.clips[idx].path != old:
            continue
        layer.remove_clip_at(idx)
        for key in ("fixed", "cur", "prev_idx"):
            value = getattr(layer, key, -1)
            if value >= idx:
                setattr(layer, key, -1 if value == idx else value - 1)
    if getattr(layer, "auto_clips", None):
        layer.auto_clips = [c for c in layer.auto_clips if c.path != old]


def change_media(data, library, layers, item, *, replacement=None, reimport=False):
    """Rebind a missing item in place, or remove all references to it.

    Reimport keeps project edits and favorites at the original path. Shared
    analyses at that path may still be used by other projects.
    """
    old = item.path
    new = replacement.path if replacement else None
    if library.get(old) is not item or (new and new in library):
        raise ValueError("Media library changed")
    affected = tuple(i for i, layer in enumerate(layers)
                     if any(c.path == old for c in layer.clips)
                     or any(c.path == old for c in getattr(layer, "auto_clips", ())))
    if new:
        for key in ("path", "name", "kind", "tag", "mtime", "duration", "thumb", "_icons",
                    "_pix", "_has_alpha", "_codec", "_is_dxv", "proxy_path"):
            setattr(item, key, getattr(replacement, key))
        remapped = {(new if p == old else p): m for p, m in library.items()}
        library.clear()
        library.update(remapped)
        for key in SHARED:
            bucket = data.get(key, {})
            if old in bucket and new not in bucket:
                bucket[new] = deepcopy(bucket[old])
    else:
        for i in affected:
            _remove_clips(layers[i], old)
        library.pop(old)
        item.proxy_path = None
    data["library"] = list(library)
    detach_proxy(data, old)
    if new:
        item._proxy_meta = None
        remember_import(data, item)
    data.get(KEY, {}).pop(old, None)
    if not reimport:
        for key in LOCAL:
            bucket = data.get(key, {})
            if old in bucket:
                value = bucket.pop(old)
                if new:
                    bucket[new] = value
    favorites_changed = not reimport and update_favorites(data, old, new)
    for layer in layers:
        _history(layer, old, new)
    return MediaChange(old, new, affected, favorites_changed)
