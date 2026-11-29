"""Update live automatic pools without restarting the picture already on air."""


AUTO_POOL_SIZE = 4


def is_auto_candidate(clip, role, is_available=None):
    return (getattr(clip, "kind", None) == "video"
            and not getattr(clip, "excluded", False)
            and getattr(clip, "roles", {}).get(role, False)
            and (is_available is None or is_available(clip)))


def request_pool_refresh(window):
    engine = getattr(window, "engine", None)
    request = getattr(engine, "request_auto_pool_refresh", None)
    if request is not None:
        request()


def least_recent_clips(layer, clips):
    """Read-only selection: previews and warming must not consume a turn."""
    if not clips or not getattr(layer, "auto_mode", False):
        return clips
    played = getattr(layer, "_auto_played", {})
    oldest = min(played.get(clip.path, 0) for clip in clips)
    return [clip for clip in clips if played.get(clip.path, 0) == oldest]


def record_auto_play(layer, clip):
    if not getattr(layer, "auto_mode", False):
        return
    layer._auto_play_serial = getattr(layer, "_auto_play_serial", 0) + 1
    played = getattr(layer, "_auto_played", None)
    if played is None:
        played = layer._auto_played = {}
    played[clip.path] = layer._auto_play_serial


def update_live_pool(layer, picked, is_available):
    old = list(layer.clips)
    def eligible(clip):
        return is_auto_candidate(clip, layer.role, is_available)

    # Keep index-based playback controls attached to their original media.
    anchors = [layer.cur, layer.fixed]
    if layer.trans_active:
        anchors.append(layer.prev_idx)
    anchors.extend(layer.pair or ())
    selected = []
    for index in anchors:
        if (0 <= index < len(old) and eligible(old[index])
                and old[index].path not in selected and len(selected) < AUTO_POOL_SIZE):
            selected.append(old[index].path)
    for clip in picked:
        if eligible(clip) and clip.path not in selected and len(selected) < AUTO_POOL_SIZE:
            selected.append(clip.path)
    keep = set(selected)
    clips, seen = [], set()
    for clip in old:
        if clip.path in keep and eligible(clip):
            if clip.path not in seen:
                clips.append(clip)
                seen.add(clip.path)
    for clip in picked:
        if clip.path in keep and clip.path not in seen:
            clips.append(clip)
            seen.add(clip.path)
    if [c.path for c in old] == [c.path for c in clips]:
        return False

    xforms = {c.path: dict(x) for c, x in zip(old, layer.clip_xforms)}
    indices = {c.path: i for i, c in enumerate(clips)}
    def remap(index):
        return indices.get(old[index].path, -1) if 0 <= index < len(old) else -1

    layer.cur, layer.fixed = remap(layer.cur), remap(layer.fixed)
    layer.prev_idx, layer.pre_idx = remap(layer.prev_idx), remap(layer.pre_idx)
    if layer.pre_idx < 0:
        layer.warm_pend = False
    if layer.pair is not None:
        pair = tuple(remap(i) for i in layer.pair)
        layer.pair = pair if all(i >= 0 for i in pair) else None
        if layer.pair is None:
            layer.beat_sec = None
    layer.clips = clips
    layer.auto_clips = list(clips)
    layer.clip_xforms = [xforms.get(c.path) or layer._default_clip_xform(c) for c in clips]
    layer.rand_pool = None
    layer.order_i, layer.order_dir = 0, 1
    layer.next_est = None
    history = list(layer._pool_history)
    history.extend(c.path for c in clips if c.path not in history)
    layer._pool_history = history[-64:]
    return True
