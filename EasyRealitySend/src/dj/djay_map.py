# -*- coding: utf-8 -*-
"""djay Pro 6 OSC -> ERSND 统一 schema（只属于 djay 的输入层）。

不导入 VirtualDJ 的映射或适配器。djay 的地址和值域按官方 OSC 规范处理：
- EQ/filter: -1..1
- 音量/推子: 0..1
- 播放位置/loop: 秒
- 静态字段只在变化时发送，由适配器续期 TTL
"""

import re

from .model import clamp, clamp01

_STEM = {"drums": "d", "bass": "b", "harmonic": "m", "vocals": "v"}
_FX_ALIASES = {
    "parameterIsStepped": "parameterIsBeats",
    "parameterSteppedValue": "parameterBeats",
    "parameterContinuousValue": "parameterContinuous",
}
_ESCAPE = re.compile(r"\\([0-9]{1,3})")

# djay 官方编号：0=C Major, 1=A minor, 2=Db Major, 3=Bb minor ...
_KEYS = (
    "C", "Am", "Db", "Bbm", "D", "Bm", "Eb", "Cm",
    "E", "C#m", "F", "Dm", "Gb", "Ebm", "G", "Em",
    "Ab", "Fm", "A", "F#m", "Bb", "Gm", "B", "G#m",
)


def unescape_text(value):
    """djay OSC 文本使用 \\123 十进制转义。"""
    try:
        text = str(value)
    except Exception:                                            # noqa: BLE001
        return ""
    return _ESCAPE.sub(lambda m: chr(int(m.group(1))), text)


def key_name(value):
    """把 djay 的数字 key 转成统一显示的调性文本。"""
    if value is None:
        return None
    if isinstance(value, str) and not re.fullmatch(r"[-+]?\d+(\.0+)?", value.strip()):
        return unescape_text(value) or None
    try:
        idx = int(round(float(value)))
    except (TypeError, ValueError):
        return unescape_text(value) or None
    if 0 <= idx < len(_KEYS):
        return _KEYS[idx]
    return None


def meter_level(value):
    """djay 的 dB 表（-300..约24）→ ERSND 0..1。"""
    try:
        db = float(value)
    except (TypeError, ValueError):
        return None
    if db <= -60.0:
        return 0.0
    if db >= 0.0:
        return 1.0
    return clamp01((db + 60.0) / 60.0)


def filter_unit(value):
    """djay 的 -1..1 中心滤波器 → ERSND 的 0..1 条。"""
    try:
        return clamp01((float(value) + 1.0) / 2.0)
    except (TypeError, ValueError):
        return None


def _num(args):
    if not args:
        return None
    value = args[0]
    if isinstance(value, bool):
        return int(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _first(args):
    return args[0] if args else None


def _bool(args):
    if not args:
        return None
    value = args[0]
    if isinstance(value, str):
        v = value.strip().lower()
        if v in ("yes", "true", "on", "1"):
            return True
        if v in ("no", "false", "off", "0", ""):
            return False
        return None
    try:
        return bool(float(value))
    except (TypeError, ValueError):
        return None


def _deck_of(path):
    parts = path.split("/")
    if not parts or not parts[0].startswith("turntable"):
        return None, parts
    try:
        deck = int(parts[0][len("turntable"):])
    except ValueError:
        return None, parts
    if deck < 1 or deck > 4:
        return None, parts
    return deck, parts[1:]


class DjayMapper:
    """有状态的 djay OSC 映射器（loop/FX/stem 缓存）。"""

    def __init__(self):
        self._seen = set()
        self._loaded = {}
        self._pos = {}
        self._loop = {}
        self._fx = {}

    def touch(self, hub, t):
        for deck in sorted(self._seen):
            hub.touch_deck(deck, t=t)

    def apply(self, hub, address, args, t):
        if not isinstance(address, str) or not address.startswith("/djay/"):
            return False
        path = address[len("/djay/"):]
        try:
            return self._apply(hub, path, args or [], float(t))
        except (TypeError, ValueError, IndexError):
            return False

    # ------------------------------------------------------------------
    def _apply(self, hub, path, args, t):
        if path.startswith("mixer/"):
            return self._mixer(hub, path[len("mixer/"):], args, t)
        deck, rest = _deck_of(path)
        if deck is None:
            return False
        if not rest:
            return False
        self._seen.add(deck)
        if rest[0] == "song":
            return self._song(hub, deck, rest[1:], args, t)
        if rest[0] == "playback":
            return self._playback(hub, deck, rest[1:], args, t)
        if rest[0] == "loop":
            return self._loop_msg(hub, deck, rest[1:], args, t)
        if rest[0] == "fx":
            return self._fx_msg(hub, deck, rest[1:], args, t)
        if rest[0] == "neuralmix":
            return self._stem(hub, deck, rest[1:], args, t)
        return False

    # ---------------- mixer ----------------
    def _mixer(self, hub, path, args, t):
        if path == "crossfader":
            v = _num(args)
            if v is None:
                return False
            hub.set_mixer(t=t, crossfader=clamp01(v))
            return True
        parts = path.split("/")
        if len(parts) < 2 or not parts[0].startswith("turntable"):
            return False
        try:
            deck = int(parts[0][len("turntable"):])
        except ValueError:
            return False
        if deck < 1 or deck > 4:
            return False
        field = "/".join(parts[1:])
        if field == "filter/type":
            name = unescape_text(_first(args))
            hub.set_deck(deck, t=t, effects={"filter": {"name": name}})
            return True
        v = _num(args)
        if v is None:
            return False
        if field == "lineFader":
            hub.set_deck(deck, t=t, fader=clamp01(v))
            return True
        if field == "externalLineFader":
            hub.set_deck(deck, t=t, fader=clamp01(v))
            return True
        if field in ("eq/low", "eq/mid", "eq/high"):
            hub.set_deck(deck, t=t, eq={field.split("/")[1]: clamp(v, -1.0, 1.0)})
            return True
        if field == "filter/position":
            unit = filter_unit(v)
            hub.set_deck(deck, t=t, filter=unit,
                         effects={"filter": {"active": abs(v) > 0.005}})
            return True
        if field == "meter":
            hub.set_deck(deck, t=t, level=meter_level(v))
            return True
        return False

    # ---------------- song ----------------
    def _song(self, hub, deck, rest, args, t):
        if not rest:
            return False
        field = rest[0]
        if field == "loaded":
            b = _bool(args)
            if b is None:
                return False
            if b:
                self._loaded[deck] = True
                hub.set_deck(deck, t=t, loaded=True)
            else:
                self._loaded[deck] = False
                self._loop.pop(deck, None)
                self._fx.pop(deck, None)
                self._pos.pop(deck, None)
                hub.reset_deck(deck, t=t)
            return True
        if field in ("duration", "bpm"):
            v = _num(args)
            if v is None or v <= 0:
                return False
            if field == "duration":
                hub.set_deck(deck, t=t, track={"duration": float(v)})
            else:
                hub.set_deck(deck, t=t, base_bpm=float(v))
            return True
        if field in ("title", "artist", "album", "genre"):
            hub.set_deck(deck, t=t, track={field: unescape_text(_first(args))})
            return True
        if field == "key":
            if not self._loaded.get(deck):
                return False
            name = key_name(_first(args))
            if name is None:
                return False
            hub.set_deck(deck, t=t, track={"key": name})
            return True
        if field == "artworkAvailable":
            return False
        return False

    # ---------------- playback ----------------
    def _playback(self, hub, deck, rest, args, t):
        if not rest:
            return False
        field = rest[0]
        if field == "playing":
            b = _bool(args)
            if b is None:
                return False
            hub.set_deck(deck, t=t, playing=b)
            return True
        if not self._loaded.get(deck):
            return False
        if field == "bpm":
            v = _num(args)
            if v is None or v <= 0:
                return False
            hub.set_deck(deck, t=t, bpm=float(v))
            return True
        if field == "key":
            name = key_name(_first(args))
            if name is None:
                return False
            hub.set_deck(deck, t=t, track={"key": name})
            return True
        if field == "time":
            v = _num(args)
            if v is None:
                return False
            self._pos[deck] = max(0.0, float(v))
            hub.set_deck(deck, t=t, pos=max(0.0, float(v)))
            self._update_loop_pos(hub, deck, t)
            return True
        if field == "bar":
            bar = _num(args)
            if bar is None:
                return False
            self._beat_part(deck, "bar", bar)
            self._set_beatpos(hub, deck, t)
            return True
        if field == "beat":
            beat = _num(args)
            if beat is None:
                return False
            self._beat_part(deck, "beat", beat)
            self._set_beatpos(hub, deck, t)
            return True
        if field == "phase":
            phase = _num(args)
            if phase is None:
                return False
            self._beat_part(deck, "phase", phase)
            self._set_beatpos(hub, deck, t)
            return True
        return False

    def _beat_part(self, deck, key, value):
        state = self._loop.setdefault(deck, {})
        state[key] = float(value)

    def _set_beatpos(self, hub, deck, t):
        state = self._loop.get(deck, {})
        bar = state.get("bar")
        beat = state.get("beat")
        phase = state.get("phase") or 0.0
        if bar is None or beat is None:
            return
        hub.set_deck(deck, t=t,
                     beatpos=max(0.0, (float(bar) - 1.0) * 4.0
                                 + (float(beat) - 1.0) + float(phase)))

    # ---------------- loop ----------------
    def _loop_msg(self, hub, deck, rest, args, t):
        if not rest:
            return False
        field = rest[0]
        state = self._loop.setdefault(deck, {})
        if field == "active":
            b = _bool(args)
            if b is None:
                return False
            if b:
                state.update({"on": True, "iter": 0, "step": 0,
                              "last_pos": None})
                hub.set_loop(deck, t=t, on=True, iter=0, step=0, slip=False)
                self._update_loop_pos(hub, deck, t, reset_iter=True)
            else:
                state.update({"on": False, "iter": 0, "step": 0,
                              "last_pos": None})
                hub.set_loop(deck, t=t, on=False, pos=0.0, iter=0, step=0)
            return True
        if field == "beats":
            v = _num(args)
            if v is None or v <= 0:
                return False
            prev = state.get("beats")
            step = 0
            if prev and prev > 0:
                if abs(float(v) / float(prev) - 2.0) < 0.05:
                    step = -1
                elif abs(float(prev) / float(v) - 2.0) < 0.05:
                    step = 1
            state["beats"] = float(v)
            state["step"] = step
            hub.set_loop(deck, t=t, beats=float(v), step=step)
            return True
        if field in ("inTime", "outTime"):
            v = _num(args)
            if v is None:
                return False
            state["in" if field == "inTime" else "out"] = float(v)
            hub.set_loop(deck, t=t,
                         **{"in" if field == "inTime" else "out": float(v)})
            self._update_loop_pos(hub, deck, t)
            return True
        return False

    def _update_loop_pos(self, hub, deck, t, reset_iter=False):
        state = self._loop.get(deck, {})
        if not state.get("on"):
            return
        pos = self._pos.get(deck)
        start = state.get("in")
        end = state.get("out")
        if pos is None or start is None or end is None or end <= start:
            return
        unit = clamp01((pos - start) / (end - start))
        last = state.get("last_pos")
        if reset_iter:
            last = None
        if last is not None and unit < last - 0.25:
            state["iter"] = int(state.get("iter") or 0) + 1
            hub.set_loop(deck, t=t, iter=state["iter"])
        state["last_pos"] = unit
        hub.set_loop(deck, t=t, pos=unit)

    # ---------------- FX ----------------
    def _fx_msg(self, hub, deck, rest, args, t):
        if len(rest) < 2:
            return False
        try:
            slot_no = int(rest[0])
        except ValueError:
            return False
        if slot_no < 1 or slot_no > 3:
            return False
        field = rest[1]
        field = _FX_ALIASES.get(field, field)
        slots = self._fx.setdefault(deck, {})
        slot = slots.setdefault(slot_no, {
            "slot": slot_no, "name": None, "active": False, "dry_wet": None,
        })
        if field == "type":
            slot["name"] = unescape_text(_first(args))
        elif field == "active":
            b = _bool(args)
            if b is None:
                return False
            slot["active"] = b
        elif field == "dryWet":
            v = _num(args)
            if v is None:
                return False
            slot["dry_wet"] = clamp01(v)
        elif field in ("parameterBeats", "parameterContinuous",
                       "parameterIsBeats"):
            v = _num(args)
            if v is None:
                return False
            slot[field] = v
        else:
            return False
        ordered = [slots[i] for i in sorted(slots)]
        used = sum(1 for s in ordered if s.get("name") or s.get("active"))
        hub.set_deck(deck, t=t, effects={"fx": {
            "used": used, "slots": ordered,
        }})
        return True

    # ---------------- Neural Mix ----------------
    def _stem(self, hub, deck, rest, args, t):
        if len(rest) < 2:
            return False
        key = _STEM.get(rest[0].lower())
        if key is None:
            return False
        field = rest[1]
        if field == "audibleVolume":
            v = _num(args)
            if v is None:
                return False
            hub.set_deck(deck, t=t, stems={key: clamp01(v / 2.0)})
            return True
        if field == "level":
            v = _num(args)
            if v is None:
                return False
            hub.set_deck(deck, t=t, stems_vol={key: clamp01(v)})
            return True
        if field == "mute":
            b = _bool(args)
            if b is None:
                return False
            hub.set_deck(deck, t=t, stems_on={key: not b})
            return True
        if field == "solo":
            # 统一 schema 没有 solo 位；audibleVolume 已反映 solo 的响度结果。
            return False
        return False
