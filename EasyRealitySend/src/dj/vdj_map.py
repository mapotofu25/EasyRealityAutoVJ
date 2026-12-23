# -*- coding: utf-8 -*-
"""VirtualDJ 数据 → 统一字段。

VDJ 的 OSC 订阅地址是 VDJScript 把空格换成 `/`：
    deck 1 get_bpm        → /vdj/deck/1/get_bpm
    deck 1 get_level vocal → /vdj/deck/1/get_level/vocal

P0 实测后，用 `EQ_CENTER` / `TRIM_CENTER` 等常量修正范围。
"""

from .model import clamp01, norm_eq

# P0 标定：VDJ 的 EQ/trim 中性点与最大范围可能随版本/EQ 模式变化。
EQ_CENTER = 0.5
TRIM_CENTER = 0.5
FADER_MAX = 1.0

STEM_NAMES = {
    "vocal": "v", "vocals": "v",
    "instru": "m", "instrumental": "m", "melody": "m",
    "bass": "b",
    "kick": "d", "hihat": "d", "drums": "d",
}

STEM_MUTE_NAMES = {
    "vocal": "v", "instru": "m", "bass": "b",
    "kick": "k", "hihat": "h",
}

PLACEHOLDER_TITLES = {
    "歌曲拖至此处播放",
    "drag a song here to play",
    "drag a song here",
}

_DECK_FIELDS = [
    "get_bpm", "get_bpm absolute", "get_time", "get_beatpos", "get_pos",
    "get_title", "get_artist", "get_key", "get_album", "get_genre",
    "get_songlength", "get_filepath", "get_volume", "gain", "get_level",
    "eq_low", "eq_mid", "eq_high", "eq_mode", "filter", "filter_label name",
    "filter_activate", "filter_resonance", "has_stems", "is_audible",
    "is_sync", "get_active_loop", "get_loop", "get_loop_in_time",
    "get_loop_out_time", "loop_position", "get_slip_active",
    "get_effects_used", "get_effect_name",
]

_SUB_FIELDS = [
    "get_title", "get_songlength",
    "get_volume", "gain", "eq_low", "eq_mid", "eq_high", "filter",
]

SUBSCRIBE = []
for _n in range(1, 5):
    SUBSCRIBE.extend("deck %d %s" % (_n, f) for f in _SUB_FIELDS)
SUBSCRIBE += ["crossfader"]

HTTP_QUERIES = []
for _n in range(1, 5):
    HTTP_QUERIES.extend(("deck %d %s" % (_n, f), f) for f in
                        ("play", "get_loop", "get_slip_active"))


def build_address(script):
    return "/vdj/subscribe/" + script.replace(" ", "/")


def _is_true(v):
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes", "on")
    try:
        return bool(float(v))
    except (TypeError, ValueError):
        return bool(v)


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _text(v):
    if isinstance(v, bytes):
        return v.decode("utf-8", "replace")
    return None if v is None else str(v)


def _bool_value(v):
    """VDJ ??????????????????????? False?"""
    if v is None:
        return None
    if isinstance(v, str):
        if not v.strip():
            return None
        return _is_true(v)
    return _is_true(v)


def _seconds(v):
    """? VDJ ????????

    ?? 9644?get_time ???? "4:11.9"?get_songlength ?? "255"????
    ????????>10000 ?? ms??
    """
    if isinstance(v, str):
        t = v.strip()
        if not t:
            return None
        if ":" in t:
            try:
                total = 0.0
                for part in t.split(":"):
                    total = total * 60.0 + float(part)
                return total
            except ValueError:
                return None
        try:
            n = float(t)
        except ValueError:
            return None
    else:
        n = _num(v)
        if n is None:
            return None
    return n / 1000.0 if n > 10000 else n


def apply_message(hub, address, args, t):
    """把一条 VDJ OSC 消息写进 Hub；不认识的地址返回 False。"""
    if not args:
        return False
    raw = str(address).strip("/")
    if raw.startswith("vdj/"):
        raw = raw[4:]
    parts = raw.split("/")
    if parts == ["crossfader"]:
        v = _num(args[0])
        if v is None:
            return False
        hub.set_mixer(t=t, crossfader=clamp01(v))
        return True
    if len(parts) < 3 or parts[0] != "deck":
        return False
    try:
        deck = int(parts[1])
    except ValueError:
        return False
    return _apply_deck(hub, deck, parts[2], parts[3:], args[0], t)


def _apply_deck(hub, deck, verb, tail, value, t):
    if verb == "get_bpm":
        v = _num(value)
        if v is None:
            return False
        if tail and tail[0] == "absolute":
            hub.set_deck(deck, t=t, base_bpm=v)
        else:
            hub.set_deck(deck, t=t, bpm=v)
        return True
    if verb == "get_time":
        v = _seconds(value)
        if v is None:
            return False
        if tail and tail[0] in ("elapsed", "remaining"):
            n = _num(value)
            if n is None:
                return False
            hub.set_deck(deck, t=t, pos=max(0.0, n / 1000.0))
            return True
        snap = hub.snapshot(t)
        dur = snap["decks"][deck - 1]["track"].get("duration")
        if not dur:
            return False
        hub.set_deck(deck, t=t, pos=max(0.0, float(dur) - v))
        return True
    if verb == "get_pos":
        v = _num(value)
        if v is None:
            return False
        # 0..1 位置；有曲长时换算成秒，否则不覆盖 get_time 的结果
        snap = hub.snapshot(t)
        dur = snap["decks"][deck - 1]["track"].get("duration")
        if dur:
            hub.set_deck(deck, t=t, pos=clamp01(v) * float(dur))
        return True
    if verb == "get_beatpos":
        v = _num(value)
        if v is not None:
            hub.set_deck(deck, t=t, beatpos=v)
            return True
        return False
    if verb in ("get_title", "get_artist", "get_key", "get_album",
                "get_genre", "get_filepath"):
        key = {"get_title": "title", "get_artist": "artist", "get_key": "key",
               "get_album": "album", "get_genre": "genre",
               "get_filepath": "path"}[verb]
        val = _text(value)
        if val and val.strip().lower() in PLACEHOLDER_TITLES:
            return False
        if verb == "get_filepath" and not val:
            return False
        fields = {"track": {key: val}}
        if verb == "get_filepath":
            fields["loaded"] = True
        hub.set_deck(deck, t=t, **fields)
        return True
    if verb == "get_songlength":
        v = _seconds(value)
        if v is None or v <= 0:
            return False
        hub.set_deck(deck, t=t, track={"duration": v}, loaded=True)
        return True
    if verb == "get_volume":
        v = _num(value)
        if v is None:
            return False
        hub.set_deck(deck, t=t, fader=clamp01(v / FADER_MAX))
        return True
    if verb == "gain":
        v = _num(value)
        if v is None:
            return False
        hub.set_deck(deck, t=t, trim=clamp01(v))
        return True
    if verb in ("eq_low", "eq_mid", "eq_high"):
        v = _num(value)
        if v is None:
            return False
        name = verb.split("_")[1]
        hub.set_deck(deck, t=t, eq={name: norm_eq(v, EQ_CENTER)})
        return True
    if verb == "eq_mode":
        hub.set_deck(deck, t=t, eq_mode=_text(value))
        return True
    if verb == "filter":
        v = _num(value)
        if v is None:
            return False
        hub.set_deck(deck, t=t, filter=clamp01(v))
        return True
    if verb == "filter_label":
        hub.set_deck(deck, t=t, effects={"filter": {"name": _text(value)}})
        return True
    if verb == "filter_activate":
        b = _bool_value(value)
        if b is None:
            return False
        hub.set_deck(deck, t=t, effects={"filter": {"active": b}})
        return True
    if verb == "filter_resonance":
        v = _num(value)
        if v is None:
            return False
        hub.set_deck(deck, t=t, effects={"filter": {"resonance": v}})
        return True
    if verb == "get_level":
        v = _num(value)
        if v is None:
            return False
        if tail:
            key = STEM_NAMES.get(tail[0].lower())
            if key:
                hub.set_deck(deck, t=t, stems={key: clamp01(v)})
                return True
        hub.set_deck(deck, t=t, level=clamp01(v))
        return True
    if verb in ("mute_stem", "stem_pad"):
        if not tail:
            return False
        b = _bool_value(value)
        if b is None and isinstance(value, str) and not value.strip():
            b = False
        if b is None:
            return False
        key = STEM_MUTE_NAMES.get(tail[0].lower())
        if key is None:
            return False
        if verb == "mute_stem":
            hub.set_deck(deck, t=t, stems_on={key: not b})
        else:
            hub.set_deck(deck, t=t, stems_pad={key: b})
        return True
    if verb == "stem":
        if not tail:
            return False
        v = _num(value)
        if v is None:
            return False
        key = STEM_MUTE_NAMES.get(tail[0].lower())
        if key is None:
            return False
        hub.set_deck(deck, t=t, stems_vol={key: clamp01(v)})
        return True
    if verb == "has_stems":
        b = _bool_value(value)
        if b is None:
            return False
        hub.set_deck(deck, t=t, stems={} if b else None,
                     stems_on={} if b else None)
        return True
    if verb == "is_audible":
        b = _bool_value(value)
        if b is None:
            return False
        hub.set_deck(deck, t=t, audible=b)
        return True
    if verb == "is_sync":
        b = _bool_value(value)
        if b is None:
            return False
        hub.set_deck(deck, t=t, sync=b)
        return True
    if verb in ("get_active_loop", "get_loop"):
        v = _num(value)
        if v is None:
            return False
        if verb == "get_active_loop":
            hub.set_loop(deck, t=t, on=v > 0, beats=v if v > 0 else None)
        else:
            hub.set_loop(deck, t=t, beats=v)
        return True
    if verb in ("get_loop_in_time", "get_loop_out_time"):
        v = _num(value)
        if v is None:
            return False
        key = "in" if verb.endswith("in_time") else "out"
        hub.set_loop(deck, t=t, **{key: v / 1000.0})
        return True
    if verb == "loop_position":
        v = _num(value)
        if v is None:
            return False
        hub.set_loop(deck, t=t, pos=clamp01(v if v <= 1.5 else v / 100.0))
        return True
    if verb == "get_slip_active":
        b = _bool_value(value)
        if b is None:
            return False
        hub.set_loop(deck, t=t, slip=b)
        return True
    if verb == "get_effects_used":
        v = _num(value)
        if v is None:
            return False
        hub.set_deck(deck, t=t, effects={"fx": {"used": int(v)}})
        return True
    if verb == "get_effect_name":
        name = _text(value)
        hub.set_deck(deck, t=t, effects={"fx": {"slots": [
            {"slot": 1, "name": name, "active": False, "dry_wet": None}
        ]}})
        return True
    return False


def apply_http(hub, script, text, t):
    """把一条 Network Control 查询结果写进 Hub。"""
    parts = str(script).strip().split()
    if len(parts) == 1 and parts[0].lower() == "crossfader":
        v = _num(text)
        if v is None:
            return False
        hub.set_mixer(t=t, crossfader=clamp01(v))
        return True
    if len(parts) >= 4 and parts[0].lower() == "deck":
        try:
            deck = int(parts[1])
        except ValueError:
            return False
        try:
            loaded = hub.snapshot(t)["decks"][deck - 1]["loaded"]
        except Exception:                                        # noqa: BLE001
            loaded = True
        if not loaded and parts[2] in (
                "get_volume", "gain", "eq_low", "eq_mid", "eq_high",
                "filter", "get_bpm", "get_bpm absolute", "stem",
                "param_equal"):
            return False
        if parts[2] == "param_equal":
            inner = " ".join(parts[3:]).replace("`", "").strip()
            key = None
            if inner.startswith("stem_pad "):
                key = STEM_MUTE_NAMES.get(inner.split()[1].lower())
                if key:
                    b = str(text).strip().lower() in ("yes", "true", "1", "on")
                    hub.set_deck(deck, t=t, stems_pad={key: b})
                    return True
            elif inner.startswith("mute_stem "):
                key = STEM_MUTE_NAMES.get(inner.split()[1].lower())
                if key:
                    b = str(text).strip().lower() in ("yes", "true", "1", "on")
                    hub.set_deck(deck, t=t, stems_on={key: not b})
                    return True
    if len(parts) < 3 or parts[0].lower() != "deck":
        return False
    try:
        deck = int(parts[1])
    except ValueError:
        return False
    verb = parts[2]
    tail = parts[3:]
    try:
        loaded = hub.snapshot(t)["decks"][deck - 1]["loaded"]
    except Exception:                                            # noqa: BLE001
        loaded = True
    if not loaded and verb in (
            "get_volume", "gain", "eq_low", "eq_mid", "eq_high",
            "filter", "get_bpm", "get_bpm absolute", "stem"):
        return False
    if verb == "play":
        b = _bool_value(text)
        if b is None:
            return False
        hub.set_deck(deck, t=t, playing=b)
        return True
    if verb == "get_loop":
        v = _num(text)
        if v is None:
            return False
        hub.set_loop(deck, t=t, on=v > 0, beats=v if v > 0 else None)
        return True
    if verb == "get_slip_active":
        hub.set_loop(deck, t=t, slip=_is_true(text))
        return True
    return _apply_deck(hub, deck, verb, tail, text, t)
