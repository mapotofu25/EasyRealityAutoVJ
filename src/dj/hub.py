# -*- coding: utf-8 -*-
"""线程安全 DJ 状态仓：字段 TTL、混音视图、快照。"""

import copy
import threading
import time

from .model import empty_deck, empty_state

TTL_CONT = 15.0
TTL_LOW = 15.0
TTL_TEXT = 30.0
TTL_FX = 20.0

_EPS = 0.01


def _trim_lin(trim):
    """trim 旋钮 0..1（0.5 中性）→ 线性增益。"""
    if trim is None:
        return 1.0
    try:
        return max(0.0, min(2.0, float(trim) / 0.5))
    except (TypeError, ValueError):
        return 1.0


class DjHub:
    def __init__(self, session, app, app_version="", clock=None):
        self._state = empty_state(session, app, app_version)
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._ts = {
            d["id"]: {"cont": None, "low": None, "text": None, "fx": None}
            for d in self._state["decks"]
        }

    def is_loaded(self, deck_id, now):
        """Same TTL as snapshot(), without copying four decks per mixer field."""
        with self._lock:
            ts = self._ts[deck_id]["low"]
            return ts is not None and now - ts <= TTL_LOW and self._deck(deck_id)["loaded"]

    # ---------------- 写入 ----------------
    def set_deck(self, deck_id, t=None, placeholder=False, **fields):
        t = self._clock() if t is None else float(t)
        with self._lock:
            d = self._deck(deck_id)
            if "pitch_rate" in fields:
                d["pitch_rate"] = fields.pop("pitch_rate")
            elapsed = fields.pop("vdj_elapsed", None)
            if elapsed is not None:
                # VDJ reports elapsed playback time, while cues use source-file seconds.
                rate = d.get("pitch_rate") or d.get("rate") or 1.0
                if not .25 <= rate <= 4:
                    rate = 1.0
                fields["pos"] = elapsed * rate
                d["pos_stamp"] = t
                d["pos_rate"] = rate
            elif "pos" in fields:
                d.pop("pos_stamp", None)
                d.pop("pos_rate", None)
            track = fields.pop("track", None)
            # 换曲和卸载共用代次；分批到达的版本信息也必须使已发的文本失效。
            changed = "loaded" in fields and fields["loaded"] != d["loaded"]
            if track:
                for key in ("path", "title", "artist", "duration"):
                    if key not in track or track[key] == d["track"].get(key):
                        continue
                    changed = True
                    if key in ("path", "title") and d["track"].get(key):
                        # 不得用上一首歌的位置、封面或时长驱动新曲。
                        d["track"] = empty_deck(deck_id)["track"]
                        d["pos"] = d["beatpos"] = d["base_bpm"] = d["rate"] = None
                        d.pop("pos_stamp", None)
                        d.pop("pos_rate", None)
                        d["valid"]["pos"] = False
                        break
            if changed:
                d["revision"] += 1
            if placeholder:
                # 仅允许仪表盘显示默认值；已收到的实际观测不能被它覆盖。
                if any(d["valid"].values()):
                    return
            else:
                for key in d["valid"]:
                    if key in fields:
                        d["valid"][key] = fields[key] is not None
            if track is not None:
                d["track"].update(track)
                self._ts[deck_id]["text"] = t
            if "eq" in fields:
                d["eq"].update(fields.pop("eq") or {})
                self._ts[deck_id]["cont"] = t
            if "stems" in fields:
                new_stems = fields.pop("stems")
                if new_stems is None:
                    d["stems"] = None
                else:
                    if d["stems"] is None:
                        d["stems"] = {}
                    d["stems"].update(new_stems)
                self._ts[deck_id]["cont"] = t
            if "stems_on" in fields:
                new_on = fields.pop("stems_on")
                if new_on is None:
                    d["stems_on"] = None
                else:
                    if d["stems_on"] is None:
                        d["stems_on"] = {}
                    d["stems_on"].update(new_on)
                self._ts[deck_id]["cont"] = t
            if "stems_pad" in fields:
                new_pad = fields.pop("stems_pad")
                if new_pad is None:
                    d["stems_pad"] = None
                else:
                    if d["stems_pad"] is None:
                        d["stems_pad"] = {}
                    d["stems_pad"].update(new_pad)
                self._ts[deck_id]["cont"] = t
            if "stems_vol" in fields:
                new_vol = fields.pop("stems_vol")
                if new_vol is None:
                    d["stems_vol"] = None
                else:
                    if d["stems_vol"] is None:
                        d["stems_vol"] = {}
                    d["stems_vol"].update(new_vol)
                self._ts[deck_id]["cont"] = t
            if "effects" in fields:
                fx = fields.pop("effects") or {}
                if "filter" in fx:
                    d["effects"]["filter"].update(fx["filter"])
                if "fx" in fx:
                    d["effects"]["fx"].update(fx["fx"])
                self._ts[deck_id]["fx"] = t
            for k, v in fields.items():
                if k in d:
                    d[k] = v
            if any(k in fields for k in ("pos", "beatpos", "bpm", "base_bpm",
                                         "rate", "fader", "trim", "filter",
                                         "level", "eq_mode")):
                self._ts[deck_id]["cont"] = t
            if any(k in fields for k in ("loaded", "playing", "audible",
                                         "sync")):
                self._ts[deck_id]["low"] = t
            try:
                if d["bpm"] and d["base_bpm"]:
                    d["rate"] = float(d["bpm"]) / float(d["base_bpm"])
            except (TypeError, ValueError, ZeroDivisionError):
                pass

    def set_loop(self, deck_id, t=None, **fields):
        t = self._clock() if t is None else float(t)
        with self._lock:
            self._deck(deck_id)["loop"].update(fields)
            if any(k in fields for k in ("pos", "iter", "step")):
                self._ts[deck_id]["cont"] = t
            if any(k in fields for k in ("on", "beats", "in", "out", "slip")):
                self._ts[deck_id]["low"] = t

    def reset_deck(self, deck_id, t=None):
        """把一路 deck 清成空状态；用于源软件报告已卸载曲目。"""
        t = self._clock() if t is None else float(t)
        with self._lock:
            d = self._deck(deck_id)
            revision = d["revision"] + 1
            d.clear()
            d.update(empty_deck(deck_id))
            d["revision"] = revision
            self._ts[deck_id] = {"cont": t, "low": t, "text": t, "fx": t}

    def touch_deck(self, deck_id, t=None):
        """只续期已有字段的 TTL，不改值；事件型源软件用。"""
        t = self._clock() if t is None else float(t)
        with self._lock:
            ts = self._ts[deck_id]
            for key in ("cont", "low", "text", "fx"):
                if ts[key] is not None:
                    ts[key] = t

    def set_mixer(self, t=None, **fields):
        with self._lock:
            self._state["mixer"].update(fields)
            xf = self._state["mixer"].get("crossfader")
            if xf is not None:
                self._state["mixer"]["crossfader_signed"] = max(
                    -1.0, min(1.0, float(xf) * 2.0 - 1.0))

    def set_caps(self, **caps):
        with self._lock:
            for k, v in caps.items():
                if k in self._state["caps"]:
                    self._state["caps"][k] = bool(v)

    def set_source(self, mode=None, connected=None, detail=None, t=None, **channels):
        with self._lock:
            src = self._state["source"]
            if mode is not None:
                src["mode"] = str(mode)
            if connected is not None:
                src["connected"] = bool(connected)
            if detail is not None:
                src["detail"] = str(detail)
            for name in ("osc", "http"):
                if name in channels:
                    ok = bool(channels[name])
                    src["channels"][name] = {
                        "ok": ok,
                        "age_ms": 0 if ok else src["channels"][name].get("age_ms"),
                    }

    # ---------------- 快照 ----------------
    def snapshot(self, now=None):
        now = self._clock() if now is None else float(now)
        with self._lock:
            state = copy.deepcopy(self._state)
            for d in state["decks"]:
                if "pos_rate" in d:
                    d["rate"] = d.pop("pos_rate")
                d.pop("pitch_rate", None)
                ts = self._ts[d["id"]]
                if ts["cont"] is None or now - ts["cont"] > TTL_CONT:
                    self._expire_cont(d)
                if ts["low"] is None or now - ts["low"] > TTL_LOW:
                    self._expire_low(d)
                if ts["text"] is not None and now - ts["text"] > TTL_TEXT:
                    for k in d["track"]:
                        d["track"][k] = None
                if ts["fx"] is not None and now - ts["fx"] > TTL_FX:
                    d["effects"] = {
                        "filter": {"name": None, "active": False,
                                   "resonance": None},
                        "fx": {"used": 0, "slots": []},
                    }
            state["mix"] = self._mix(state)
            state["t"] = now
            return state

    # ---------------- 内部 ----------------
    def _deck(self, deck_id):
        idx = int(deck_id) - 1
        if idx < 0 or idx >= len(self._state["decks"]):
            raise ValueError("deck id out of range: %r" % (deck_id,))
        return self._state["decks"][idx]

    @staticmethod
    def _expire_cont(d):
        for key in ("pos", "fader", "filter"):
            d["valid"][key] = False
        for k in ("pos", "beatpos", "bpm", "base_bpm", "rate", "fader",
                  "trim", "filter", "level", "eq_mode", "stems", "stems_on",
                  "stems_pad", "stems_vol"):
            d[k] = None
        for k in ("low", "mid", "high"):
            d["eq"][k] = None
        d["loop"]["pos"] = None
        d["loop"]["iter"] = None
        d["loop"]["step"] = None

    @staticmethod
    def _expire_low(d):
        d["valid"]["playing"] = d["valid"]["audible"] = False
        d["loaded"] = False
        d["playing"] = False
        d["audible"] = False
        d["sync"] = False
        d["loop"].update({"on": False, "beats": None, "in": None, "out": None,
                          "slip": False})

    @staticmethod
    def _mix(state):
        audible = []
        weights = {}
        for d in state["decks"]:
            try:
                fader = float(d["fader"])
            except (TypeError, ValueError):
                fader = 0.0
            if (d["playing"] and d["valid"]["fader"] and fader > _EPS
                    and not (d["valid"]["audible"] and not d["audible"])):
                audible.append(d["id"])
                weights[d["id"]] = fader * _trim_lin(d["trim"])
        total = sum(weights.values())
        if total > 0:
            weights = {str(k): v / total for k, v in weights.items()}
            dominant = max(weights, key=weights.get)
            dominant = int(dominant)
        else:
            weights = {}
            dominant = None
        by_id = {d["id"]: d for d in state["decks"]}
        bpms = [by_id[i]["bpm"] for i in audible if by_id[i]["bpm"] is not None]
        synced = False
        tempo_decks = []
        if len(bpms) >= 2 and max(bpms) - min(bpms) <= 0.1:
            synced = True
            tempo_decks = [i for i in audible if by_id[i]["bpm"] is not None]
        tempo_deck = dominant if dominant is not None else (audible[0] if audible else None)
        tempo_bpm = by_id[tempo_deck]["bpm"] if tempo_deck else None
        return {
            "audible": audible,
            "weights": weights,
            "dominant": dominant,
            "tempo": {"deck": tempo_deck, "bpm": tempo_bpm,
                      "synced": synced, "decks": tempo_decks},
        }
