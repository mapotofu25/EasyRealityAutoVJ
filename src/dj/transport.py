# -*- coding: utf-8 -*-
"""ERSD/1 UDP 包与发送线程。

包格式（小端）：
    0  "ERSD" (4)
    4  VER u8
    5  FLAGS u8 (1=stale, 2=hello, 4=text, 8=fx, 16=mix, 32=art)
    6  SEQ u32
   10  QPC f64
   18  LEN u16
   20  JSON utf-8
"""

import json
import socket
import struct
import threading
import time

from .model import DEFAULT_PORT, FX_MAX, STATE_MAX, TEXT_MAX

MAGIC = b"ERSD"
VER = 1
FLAG_STALE = 1
FLAG_HELLO = 2
FLAG_TEXT = 4
FLAG_FX = 8
FLAG_MIX = 16
FLAG_ART = 32

HEADER = struct.Struct("<4sBBIdH")
HEADER_SIZE = HEADER.size  # 20

_LIMITS = {"art": 1300, "state": STATE_MAX, "mix": 700, "text": TEXT_MAX, "fx": FX_MAX, "hello": 64}


def pack(kind, seq, qpc, payload):
    limits = _LIMITS.get(kind)
    if limits is None:
        raise ValueError("unknown kind: %r" % (kind,))
    flags = {"text": FLAG_TEXT, "fx": FLAG_FX, "hello": FLAG_HELLO,
             "mix": FLAG_MIX, "art": FLAG_ART}.get(kind, 0)
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(raw) > limits:
        raise ValueError("%s payload too large: %d > %d" % (kind, len(raw), limits))
    return HEADER.pack(MAGIC, VER, flags, int(seq) & 0xFFFFFFFF, float(qpc), len(raw)) + raw


def unpack(data):
    if not data or len(data) < HEADER_SIZE:
        return None
    magic, ver, flags, seq, qpc, n = HEADER.unpack_from(data, 0)
    if magic != MAGIC or ver != VER or len(data) < HEADER_SIZE + n:
        return None
    try:
        payload = json.loads(data[HEADER_SIZE:HEADER_SIZE + n].decode("utf-8"))
    except Exception:                                            # noqa: BLE001
        return None
    if flags & FLAG_HELLO:
        kind = "hello"
    elif flags & FLAG_TEXT:
        kind = "text"
    elif flags & FLAG_FX:
        kind = "fx"
    elif flags & FLAG_ART:
        kind = "art"
    elif flags & FLAG_MIX:
        kind = "mix"
    else:
        kind = "state"
    return {"kind": kind, "seq": seq, "qpc": qpc, "flags": flags,
            "payload": payload}


def _broadcast_targets(port):
    """子网定向广播；不返回 255.255.255.255。"""
    out = []
    try:
        import lan_audio as LA
        for ip, prefix in LA._local_ipv4_with_prefix():          # noqa: SLF001
            b = LA._subnet_broadcast(ip, prefix)                 # noqa: SLF001
            if b:
                t = (b, int(port))
                if t not in out:
                    out.append(t)
    except Exception:                                            # noqa: BLE001
        pass
    return out


class DjTx:
    """按 30Hz 从 Hub 取快照，发 STATE/TEXT/FX 到 peer + 低速率广播。"""

    def __init__(self, port=DEFAULT_PORT, rate_hz=30, dest=None):
        self.port = int(port)
        self.rate_hz = int(rate_hz)
        self.dest = tuple(dest) if dest else None
        self.peers = {}
        self.stats = {"packets": 0, "errors": 0, "tx_bytes": 0}
        self._sock = None
        self._stop = threading.Event()
        self._thread = None
        self._hub = None
        self._peer_timeout = 5.0
        self._last_bcast = 0.0
        self._last_idle = 0.0
        self._last_sig = None
        self._last_text = {}
        self._last_fx = {}
        self._art = None

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self, hub):
        if self._thread is not None:
            return True
        self._hub = hub
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            self._sock.bind(("0.0.0.0", self.port))
        except OSError:
            self._sock.close()
            self._sock = None
            return False
        self._sock.setblocking(False)
        self._stop.clear()
        if hub.snapshot()["caps"].get("art"):
            from .artwork import CoverSender
            self._art = CoverSender()
        self._thread = threading.Thread(target=self._loop, name="dj-tx", daemon=True)
        self._thread.start()
        return True

    def stop(self, timeout=2.0):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None
        if self._art is not None:
            self._art.stop()
            self._art = None
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def add_peer(self, addr):
        if addr and addr[0] not in ("0.0.0.0", "127.0.0.1", "::1"):
            self.peers[(addr[0], int(addr[1]))] = time.monotonic()

    # ---------------- 线程 ----------------
    def _loop(self):
        period = 1.0 / max(1, self.rate_hz)
        while not self._stop.is_set():
            now = time.monotonic()
            self._poll_hello()
            self._expire_peers(now)
            try:
                state = self._hub.snapshot()
            except Exception:                                    # noqa: BLE001
                self.stats["errors"] += 1
                time.sleep(period)
                continue
            sig = self._signature(state)
            due_idle = now - self._last_idle >= 0.5
            if sig != self._last_sig or due_idle:
                self._last_sig = sig
                if due_idle:
                    self._last_idle = now
                self._send_state(state, now)
            self._send_text(state, now)
            self._send_fx(state, now)
            if self._art is not None:
                self._art.tick(state, now, self._send)
            time.sleep(period)

    def _signature(self, state):
        s = dict(state)
        s["t"] = 0
        # 仅从签名中排除独立发送的字段，后续 TEXT 和 FX 仍需读取原快照。
        s["decks"] = [dict(d) for d in state.get("decks", [])]
        for d in s["decks"]:
            d.pop("track", None)
            d.pop("effects", None)
        try:
            return hash(json.dumps(s, sort_keys=True, ensure_ascii=False))
        except Exception:                                        # noqa: BLE001
            return None

    def _send_state(self, state, now):
        # ???? STATE ?????? MIX ???? 4 ??? JSON ?? MTU?
        for d in state.get("decks", []):
            deck = dict(d)
            deck.pop("track", None)
            deck.pop("effects", None)
            self._send("state", {
                "schema": state.get("schema"),
                "session": state.get("session"),
                "t": now, "deck": deck,
            }, now)
        self._send("mix", {
            "schema": state.get("schema"),
            "session": state.get("session"),
            "t": now,
            "mix": state.get("mix"),
            "mixer": state.get("mixer"),
            "caps": state.get("caps"),
            "source": state.get("source"),
        }, now)

    def _send_text(self, state, now):
        for d in state.get("decks", []):
            track = dict(d.get("track") or {})
            digest = self._art.content_id(d) if self._art is not None else None
            if digest:
                track["file_md5"] = digest
            sig = (d["revision"],) + tuple(track.get(k) for k in
                        ("title", "artist", "album", "genre", "key", "file_md5",
                         "duration", "path"))
            if not (track.get("title") or track.get("path")):
                continue
            last = self._last_text.get(d["id"])
            due = last is None or now - last[0] >= 1.0
            if sig != (last[1] if last else None) or due:
                self._last_text[d["id"]] = (now, sig)
                payload = {"schema": state.get("schema"), "session": state.get("session"),
                           "t": now, "deck": d["id"], "revision": d["revision"],
                           "track": track}
                # Drop optional fields instead of truncating titles into a false match.
                for field in ("path", "album", "genre", "key", "artist", "title"):
                    if len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) <= TEXT_MAX:
                        break
                    track.pop(field, None)
                self._send("text", payload, now)

    def _send_fx(self, state, now):
        for d in state.get("decks", []):
            eff = d.get("effects") or {}
            sig = (d["revision"], json.dumps(eff, sort_keys=True, ensure_ascii=False))
            last = self._last_fx.get(d["id"])
            if sig != last:
                self._last_fx[d["id"]] = sig
                self._send("fx", {"schema": state.get("schema"),
                                  "session": state.get("session"),
                                  "t": now, "deck": d["id"],
                                  "revision": d["revision"], "effects": eff}, now)

    def _send(self, kind, payload, now):
        if self._sock is None:
            return
        try:
            pkt = pack(kind, int(now * 1000), time.perf_counter(), payload)
        except ValueError:
            self.stats["errors"] += 1
            return
        # A manually selected destination must not also broadcast song metadata or art.
        if self.dest:
            targets = [self.dest]
        else:
            targets = list(self.peers) or _broadcast_targets(self.port)
            if self.peers and now - self._last_bcast >= 0.5:
                self._last_bcast = now
                targets.extend(_broadcast_targets(self.port))
        for addr in dict.fromkeys(targets):
            try:
                self._sock.sendto(pkt, addr)
                self.stats["packets"] += 1
                self.stats["tx_bytes"] += len(pkt)
            except OSError:
                self.stats["errors"] += 1

    def _poll_hello(self):
        if self._sock is None:
            return
        for _ in range(8):
            try:
                data, addr = self._sock.recvfrom(2048)
            except BlockingIOError:
                return
            except OSError:
                return
            m = unpack(data)
            if m and m["kind"] == "hello":
                self.add_peer(addr)

    def _expire_peers(self, now):
        stale = [a for a, t in self.peers.items() if now - t > self._peer_timeout]
        for a in stale:
            self.peers.pop(a, None)
