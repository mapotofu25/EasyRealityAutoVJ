# -*- coding: utf-8 -*-
"""VirtualDJ 适配器：Network Control HTTP 主路径，OSC 被动兜底。

VDJ 侧：扩展插件安装 Network Control，默认 HTTP 80；无需改端口。
HTTP 查询用于全部 DJ 数据；OSC 只接收 VDJ 主动推送。
"""

import queue
import socket
import threading
import time
import urllib.parse
import urllib.request

from .. import osc, vdj_map
from .base import Adapter


class VirtualDjAdapter(Adapter):
    name = "virtualdj"

    def __init__(self, hub, osc_port=40100, http_port=8080, token="",
                 listen_port=40101, start_http=True, http_primary=None):
        self.hub = hub
        self.osc_port = int(osc_port)
        self.http_port = int(http_port)
        self.token = str(token or "")
        self.listen_port = int(listen_port)
        self.start_http = bool(start_http)
        self.http_primary = (bool(start_http) if http_primary is None
                             else bool(http_primary and start_http))
        self.stats = {"osc": 0, "http": 0, "errors": 0,
                      "last_osc": 0.0, "last_http": 0.0}
        self._sock = None
        self._thread = None
        self._http_thread = None
        self._worker = None
        self._stop = threading.Event()
        self._pos_hist = {}
        self._loop_hist = {}
        self._last_loop_poll = 0.0
        self._last_loop_meta = 0.0
        self._last_poll = 0.0
        self._last_xf = 0.0
        self._last_refresh_fast = 0.0
        self._last_refresh_state = 0.0
        self._last_refresh_stem = 0.0
        self._last_refresh_fx = 0.0
        self._last_refresh_slow = 0.0
        self._q = queue.Queue(maxsize=1000)
        self._pending = set()
        self._worker = None
        self._sub_thread = None
        self._last_subscribe = 0.0

    # ---------------- 生命周期 ----------------
    def start(self):
        if self._thread is not None:
            return True
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("0.0.0.0", self.listen_port))
        self.listen_port = self._sock.getsockname()[1]
        self._sock.setblocking(False)
        self._stop.clear()
        self._worker = threading.Thread(target=self._worker_loop, name="vdj-query", daemon=True)
        self._worker.start()
        if not self.http_primary:
            self._sub_thread = threading.Thread(target=self._subscribe_loop,
                                                name="vdj-sub", daemon=True)
            self._sub_thread.start()
        self._thread = threading.Thread(target=self._loop, name="vdj-osc", daemon=True)
        self._thread.start()
        if self.start_http:
            self._http_thread = threading.Thread(target=self._http_loop,
                                                 name="vdj-http", daemon=True)
            self._http_thread.start()
        if not self.http_primary:
            self._seed_queries()
        return True

    def stop(self, timeout=2.0):
        self._stop.set()
        for t in (self._thread, self._http_thread, self._worker, self._sub_thread):
            if t is not None:
                t.join(timeout)
        self._thread = None
        self._http_thread = None
        self._worker = None
        self._sub_thread = None
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        self.hub.set_source(mode="", connected=False)

    def status(self):
        now = time.monotonic()
        last = self.stats["last_osc"]
        age = (now - last) if last else None
        return {
            "name": self.name,
            "running": self._thread is not None and self._thread.is_alive(),
            "osc": {"ok": bool(age is not None and age < 5.0),
                    "age_ms": None if age is None else int(age * 1000),
                    "port": self.osc_port, "listen": self.listen_port,
                    "packets": self.stats["osc"]},
            "http": {"ok": bool(self.stats["last_http"] and
                                now - self.stats["last_http"] < 3.0),
                     "port": self.http_port, "packets": self.stats["http"]},
            "errors": self.stats["errors"],
        }

    # ---------------- OSC ----------------
    def _send_subscriptions(self):
        if self._sock is None:
            return
        target = ("127.0.0.1", self.osc_port)
        for script in vdj_map.SUBSCRIBE:
            if self._stop.is_set():
                return
            try:
                pkt = osc.encode(vdj_map.build_address(script), [])
                self._sock.sendto(pkt, target)
            except OSError:
                self.stats["errors"] += 1
            self._stop.wait(0.05)

    def _subscribe_loop(self):
        """限速订阅；VDJ 未就绪/重启时补订阅，避免一次性打爆 OSC。"""
        while not self._stop.is_set():
            now = time.monotonic()
            last = self.stats["last_osc"]
            stale = (not last) or (now - last > 2.0)
            if (self._last_subscribe == 0.0
                    or (stale and now - self._last_subscribe > 10.0)
                    or now - self._last_subscribe > 30.0):
                self._send_subscriptions()
                self._last_subscribe = time.monotonic()
            self._stop.wait(0.5)

    def _loop(self):
        while not self._stop.is_set():
            data = None
            try:
                data, _addr = self._sock.recvfrom(65535)
            except BlockingIOError:
                time.sleep(0.005)
            except ConnectionResetError:
                # Windows: 目标端口未开时 UDP 会回 ICMP，recvfrom 抛 WSAECONNRESET
                # 忽略并继续，不能让它终止接收线程
                time.sleep(0.02)
            except OSError:
                if self._stop.is_set():
                    return
                time.sleep(0.05)
            if data is not None:
                self.handle_datagram(data)
            if self.http_primary:
                now = time.monotonic()
                if getattr(self, "_legacy_poll", False):
                    self._infer_playing(now)
                    self._infer_loop_state(now)
                continue
            now = time.monotonic()
            if now - self._last_xf >= 0.1:
                self._last_xf = now
                self._send_query(None, "crossfader")
            if now - self._last_poll >= 0.2:
                self._last_poll = now
                self._poll_queries()
            if now - self._last_refresh_state >= 1.0:
                self._last_refresh_state = now
                self._refresh_state()
            if now - self._last_refresh_stem >= 2.0:
                self._last_refresh_stem = now
                self._refresh_stem()
            if now - self._last_refresh_fast >= 3.0:
                self._last_refresh_fast = now
                self._refresh_fast()
            if now - self._last_refresh_fx >= 4.0:
                self._last_refresh_fx = now
                self._refresh_fx()
            if now - self._last_refresh_slow >= 10.0:
                self._last_refresh_slow = now
                self._refresh_slow()
            if now - self._last_loop_poll >= 0.2:
                self._last_loop_poll = now
                self._poll_loops(now)
            self._infer_playing(now)
            self._infer_loop_state(now)

    _STATE = ("get_title", "get_bpm", "get_songlength")
    _CORE = ("get_active_loop", "get_loop_in_time", "get_loop_out_time",
             "get_slip_active")
    _STEM = ("stem_pad Vocal ? 1 : 0", "stem_pad Instru ? 1 : 0",
             "stem_pad Bass ? 1 : 0",
             "stem_pad Kick ? 1 : 0", "stem_pad HiHat ? 1 : 0",
             "stem Vocal", "stem Instru", "stem Bass",
             "stem Kick", "stem HiHat")
    _MIX = ("get_volume", "gain", "eq_low", "eq_mid", "eq_high", "filter")
    _FX = ("filter_label name", "get_effects_used", "get_effect_name")
    _SLOW = ("get_artist", "get_key", "get_songlength", "get_filepath",
             "get_bpm absolute", "get_level vocal", "get_level instru",
             "get_level bass", "get_level kick", "get_level hihat",
             "has_stems", "eq_mode")

    def _send_query(self, deck, script):
        if self._sock is None:
            return
        path = script.replace(" ", "/")
        addr = ("/vdj/query/deck/%d/%s" % (deck, path)) if deck else ("/vdj/query/" + path)
        try:
            self._sock.sendto(osc.encode(addr, []), ("127.0.0.1", self.osc_port))
        except OSError:
            self.stats["errors"] += 1

    def _enqueue(self, deck, script):
        key = (deck, script)
        if key in self._pending:
            return
        self._pending.add(key)
        try:
            self._q.put_nowait(key)
        except queue.Full:
            self._pending.discard(key)

    def _worker_loop(self):
        while not self._stop.is_set():
            try:
                deck, script = self._q.get(timeout=0.1)
            except queue.Empty:
                continue
            self._pending.discard((deck, script))
            self._send_query(deck, script)
            time.sleep(0.02)

    def _seed_queries(self):
        for deck in range(1, 5):
            for script in self._STATE + self._CORE + self._MIX + self._FX + self._SLOW:
                self._enqueue(deck, script)
        self._enqueue(None, "crossfader")

    def _refresh_fast(self):
        for deck in range(1, 5):
            for script in self._CORE:
                self._enqueue(deck, script)
            for script in self._MIX:
                self._enqueue(deck, script)
        self._enqueue(None, "crossfader")

    def _refresh_state(self):
        for deck in range(1, 5):
            for script in self._STATE:
                self._send_query(deck, script)

    def _refresh_stem(self):
        try:
            snap = self.hub.snapshot()
        except Exception:                                        # noqa: BLE001
            return
        for d in snap.get("decks", []):
            if not d.get("loaded"):
                continue
            for script in self._STEM:
                self._enqueue(d["id"], script)

    def _refresh_slow(self):
        for deck in range(1, 5):
            for script in self._SLOW:
                self._enqueue(deck, script)

    def _refresh_fx(self):
        for deck in range(1, 5):
            for script in self._FX:
                self._enqueue(deck, script)

    def _poll_loops(self, now):
        try:
            snap = self.hub.snapshot(now)
        except Exception:                                        # noqa: BLE001
            return
        meta = now - self._last_loop_meta >= 1.0
        if meta:
            self._last_loop_meta = now
        for d in snap.get("decks", []):
            if not (d.get("loop") or {}).get("on"):
                continue
            self._send_query(d["id"], "loop_position")
            if meta:
                for script in ("get_active_loop", "get_loop_in_time",
                               "get_loop_out_time"):
                    self._send_query(d["id"], script)

    def _poll_queries(self):
        """OSC 快查：只给正在播放的 deck 查已播放位置，5Hz。"""
        try:
            snap = self.hub.snapshot()
        except Exception:                                        # noqa: BLE001
            return
        for d in snap.get("decks", []):
            if d.get("playing"):
                self._send_query(d["id"], "get_time elapsed")

    def _infer_playing(self, now=None):
        """VDJ ? play ???????????????????????"""
        now = time.monotonic() if now is None else float(now)
        try:
            snap = self.hub.snapshot(now)
        except Exception:                                        # noqa: BLE001
            return
        for d in snap.get("decks", []):
            pos = d.get("pos")
            track = d.get("track") or {}
            title = track.get("title")
            path = track.get("path")
            duration = track.get("duration")
            placeholder = title in ("歌曲拖至此处播放", "Drag a song here to play")
            has_track = (bool(path) or bool(duration)) and not placeholder
            if has_track:
                self.hub.set_deck(d["id"], t=now, loaded=True)
            else:
                if (d.get("loaded") or title or d.get("fader") is not None
                        or d.get("base_bpm") is not None):
                    self.hub.set_deck(
                        d["id"], t=now, loaded=False, playing=False,
                        audible=False, pos=None, bpm=None, base_bpm=None,
                        rate=None, fader=None, trim=None, filter=None,
                        level=None, sync=False, eq_mode=None, stems=None,
                        stems_on=None, stems_pad=None, stems_vol=None,
                        eq={"low": None, "mid": None, "high": None},
                        effects={"filter": {"name": None, "active": False,
                                            "resonance": None},
                                 "fx": {"used": 0, "slots": []}},
                        track={"title": None, "artist": None, "album": None,
                               "genre": None, "key": None, "duration": None,
                               "path": None})
                    self.hub.set_loop(d["id"], t=now, on=False, beats=None,
                                      pos=0.0, iter=0, step=0, slip=False,
                                      **{"in": None, "out": None})
            if pos is None:
                continue
            did = d["id"]
            prev = self._pos_hist.get(did)
            if prev is None:
                self._pos_hist[did] = (float(pos), now, now)
                continue
            last_pos, _last_t, last_change = prev
            if abs(float(pos) - last_pos) > 0.005:
                self.hub.set_deck(did, t=now, playing=True)
                self._pos_hist[did] = (float(pos), now, now)
            else:
                self._pos_hist[did] = (float(pos), now, last_change)
                if now - last_change > 1.0:
                    self.hub.set_deck(did, t=now, playing=False)

    def _infer_loop_state(self, now=None):
        """由 loop 拍数变化推断 step（减半层级），由回绕推断 iter。"""
        now = time.monotonic() if now is None else float(now)
        try:
            snap = self.hub.snapshot(now)
        except Exception:                                        # noqa: BLE001
            return
        for d in snap.get("decks", []):
            lp = d.get("loop") or {}
            did = d["id"]
            on = bool(lp.get("on"))
            beats = lp.get("beats")
            if not on:
                self._loop_hist.pop(did, None)
                if lp.get("step") or lp.get("iter") or lp.get("pos"):
                    self.hub.set_loop(did, t=now, step=0, iter=0, pos=0.0)
                continue
            st = self._loop_hist.get(did)
            if st is None:
                self._loop_hist[did] = {
                    "beats": beats,
                    "step": int(lp.get("step") or 0),
                    "iter": int(lp.get("iter") or 0),
                    "last_pos": lp.get("pos"),
                }
                continue
            old = st.get("beats")
            if beats is not None and old is not None:
                try:
                    ratio = float(old) / float(beats)
                except (TypeError, ValueError, ZeroDivisionError):
                    ratio = 0.0
                if 1.8 <= ratio <= 2.2:
                    st["step"] += 1
                    self.hub.set_loop(did, t=now, step=st["step"])
                elif 0.45 <= ratio <= 0.55:
                    st["step"] = max(0, st["step"] - 1)
                    self.hub.set_loop(did, t=now, step=st["step"])
                elif float(old) != float(beats):
                    st["step"] = 0
                    st["iter"] = 0
                    self.hub.set_loop(did, t=now, step=0, iter=0)
                st["beats"] = beats
            deck_pos = d.get("pos")
            loop_pos = lp.get("pos")
            if loop_pos is not None:
                if st.get("last_pos") is not None:
                    try:
                        if float(loop_pos) < float(st["last_pos"]) - 0.5:
                            st["iter"] += 1
                            self.hub.set_loop(did, t=now, iter=st["iter"])
                    except (TypeError, ValueError):
                        pass
                st["last_pos"] = loop_pos

    def handle_datagram(self, data, t=None):
        """处理一个 UDP 包；供测试直接调用。"""
        t = time.monotonic() if t is None else float(t)
        msgs = osc.decode(data)
        handled = 0
        for address, args in msgs:
            try:
                raw = str(address).strip("/")
                if raw.startswith("vdj/"):
                    raw = raw[4:]
                parts = raw.split("/")
                deck_id = None
                verb = ""
                if len(parts) >= 3 and parts[0] == "deck":
                    try:
                        deck_id = int(parts[1])
                        verb = parts[2]
                    except ValueError:
                        deck_id = None
                if deck_id and verb not in ("get_songlength", "get_filepath"):
                    snap = self.hub.snapshot(t)
                    if not snap["decks"][deck_id - 1]["loaded"]:
                        continue
                if vdj_map.apply_message(self.hub, address, args, t):
                    handled += 1
            except Exception:                                    # noqa: BLE001
                self.stats["errors"] += 1
        if msgs:
            self.stats["osc"] += handled
            self.stats["last_osc"] = t
            self.hub.set_source(mode="osc", connected=True,
                                detail="127.0.0.1:%d" % self.osc_port,
                                osc=True)
        return handled

    # ---------------- HTTP 兜底 ----------------
    _LIVE_FIELDS = ("loaded", "play", "is_audible", "get_volume", "filter", "get_bpm",
                    "get_bpm absolute", "get_active_loop", "get_beatpos", "gain",
                    "eq_low", "eq_mid", "eq_high", "is_sync", "get_pitch", "get_songlength", "get_filepath")

    def _http_loop(self):
        """Batch mixer readings per deck. Keep millisecond elapsed time separate."""
        tick = 0
        previous = {}
        template = 'get_text "' + '|'.join('`' + k + '`' for k in self._LIVE_FIELDS) + '"'
        extras = ("get_key", "get_effects_used", "get_effect_name", "eq_mode", "has_stems",
                  "loop_position", "get_loop_in_time", "get_loop_out_time", "get_slip_active",
                  "filter_label name") + tuple(
                      cmd for stem in ("Vocal", "Instru", "Bass", "Kick", "HiHat")
                      for cmd in ("param_equal `stem_pad %s` 1" % stem, "stem %s" % stem))
        while not self._stop.is_set():
            before = time.monotonic()
            if self._query("crossfader") is None:
                self._stop.wait(.25)
                continue
            for deck in range(1, 5):
                if self._stop.is_set():
                    return
                prefix = "deck %d " % deck
                text = self._query(prefix + template, apply=False)
                if text is None:
                    break
                fields = text.split("|", len(self._LIVE_FIELDS) - 1)
                if len(fields) != len(self._LIVE_FIELDS) or fields[0] not in ("on", "off", "yes", "no", "1", "0"):
                    # Older Network Control versions may not expand get_text.
                    return self._legacy_http_loop()
                if fields[0] in ("off", "no", "0"):
                    if previous.pop(deck, None) is not None:
                        self.hub.reset_deck(deck)
                    continue
                identity = (fields[-1], fields[-2])
                changed = previous.get(deck) != identity
                if changed:
                    self.hub.reset_deck(deck)
                    previous[deck] = identity
                now = time.monotonic()
                # Establish the new identity before publishing position and mixer values.
                for idx in (-1, -2, *range(1, len(fields) - 2)):
                    value = fields[idx]
                    if self._LIVE_FIELDS[idx] == "get_pitch":
                        try:
                            rate = 1.0 + float(value.rstrip("%")) / 100.0
                        except ValueError:
                            rate = 0.0
                        self.hub.set_deck(deck, t=now, pitch_rate=rate if .25 <= rate <= 4 else None)
                        continue
                    if value and not value.startswith("error:"):
                        vdj_map.apply_http(self.hub, prefix + self._LIVE_FIELDS[idx], value, now)
                if changed or tick % 25 == 0:
                    for k in ("get_title", "get_artist"):
                        self._query(prefix + k)
                self._query(prefix + "get_time elapsed")
                if tick % 2 == 0:
                    self._query(prefix + extras[(tick // 2) % len(extras)])
            self.hub.set_source(mode="http", connected=True,
                                detail="127.0.0.1:%d" % self.http_port, http=True)
            self._infer_loop_state()
            tick += 1
            self._stop.wait(max(.005, .10 - (time.monotonic() - before)))

    def _legacy_http_loop(self):
        """HTTP 主路径：所有 DJ 字段都从 Network Control 查询。"""
        self._legacy_poll = True
        tick = 0
        stems = ("Vocal", "Instru", "Bass", "Kick", "HiHat")
        slow = ("get_title", "get_artist", "get_key", "get_songlength",
                "get_filepath", "get_effects_used", "get_effect_name",
                "eq_mode", "has_stems", "is_audible", "is_sync")
        while not self._stop.is_set():
            try:
                snap = self.hub.snapshot()
            except Exception:                                    # noqa: BLE001
                snap = {"decks": []}
            loaded = [d for d in snap.get("decks", []) if d.get("loaded")]
            loaded_ids = {d["id"] for d in loaded}
            if not loaded:
                loaded_ids = set()
            # 横推每 0.25s 必查
            self._query("crossfader")
            if tick % 2 == 0:
                # 位置/推子/BPM：所有 deck，0.5s
                for deck in range(1, 5):
                    for script in ("get_volume", "get_bpm", "get_bpm absolute",
                                   "get_time elapsed"):
                        self._query("deck %d %s" % (deck, script))
                    if not loaded:
                        # 空库时也查标题，尽快发现加载
                        self._query("deck %d get_title" % deck)
                        self._query("deck %d get_songlength" % deck)
            # Loop：位置/开关/起终点都 0.25s，避免切 loop 延迟
            for did in sorted(loaded_ids):
                for script in ("loop_position", "get_active_loop",
                               "get_loop_in_time", "get_loop_out_time",
                               "get_slip_active"):
                    self._query("deck %d %s" % (did, script))
            if tick % 4 == 0:
                # EQ/增益/滤波：已加载 deck，1s
                for deck in sorted(loaded_ids):
                    for script in ("gain", "eq_low", "eq_mid", "eq_high",
                                   "filter", "filter_label name"):
                        self._query("deck %d %s" % (deck, script))
                # stem pad / 音量：已加载 deck，1s
                for did in sorted(loaded_ids):
                    for stem in stems:
                        self._query(
                            "deck %d param_equal `stem_pad %s` 1" % (did, stem))
                        self._query("deck %d stem %s" % (did, stem))
            if tick % 8 == 0:
                # 文本/loop/FX：已加载 deck，2s
                for deck in sorted(loaded_ids):
                    for script in slow:
                        self._query("deck %d %s" % (deck, script))
                # 每 2s 对所有 deck 再看一次标题，换歌能发现
                for deck in range(1, 5):
                    self._query("deck %d get_title" % deck)
                    self._query("deck %d get_songlength" % deck)
            if self.stats["last_http"]:
                self.hub.set_source(
                    mode="http", connected=True,
                    detail="127.0.0.1:%d" % self.http_port, http=True)
            tick += 1
            time.sleep(0.25)
    def _query(self, script, apply=True):
        if self._stop.is_set():
            return None
        url = "http://127.0.0.1:%d/query?script=%s" % (
            self.http_port, urllib.parse.quote(script))
        req = urllib.request.Request(url)
        if self.token:
            req.add_header("Authorization", "Bearer " + self.token)
        try:
            with urllib.request.urlopen(req, timeout=0.8) as r:
                text = r.read().decode("utf-8", "replace").strip()
        except Exception:                                        # noqa: BLE001
            self.stats["errors"] += 1
            return None
        self.stats["http"] += 1
        self.stats["last_http"] = time.monotonic()
        if not apply or text.startswith("error:"):
            return text
        try:
            vdj_map.apply_http(self.hub, script, text, time.monotonic())
        except Exception:                                        # noqa: BLE001
            self.stats["errors"] += 1
        return text


