"""Receive ERSD/1 independently of the GUI. Never combine unrelated deck revisions."""
import base64
import errno
import json
import math
import socket
import struct
import time

_HEADER = struct.Struct("<4sBBIdH")
_KIND = {0: "state", 4: "text", 8: "fx", 16: "mix", 32: "art"}


def numeric(n):
    return type(n) in (float, int) and abs(n) < 1e12 and math.isfinite(n)


def _numbers(obj, fields, low, high):
    return all(value is None or numeric(value) and low <= value <= high
               for value in (obj.get(k) for k in fields))


def _track(track):
    return (isinstance(track, dict)
            and _numbers(track, ("duration",), 0, 1e9)
            and all(track.get(k) is None or isinstance(track[k], str)
                    for k in ("title", "artist", "album", "genre", "path", "key",
                              "file_md5", "fp_id")))


def _state(deck):
    if not isinstance(deck, dict):
        return False
    valid = deck.get("valid", {})
    eq = deck.get("eq", {})
    return (isinstance(valid, dict) and all(type(v) is bool for v in valid.values())
            and all(type(deck[k]) is bool for k in ("playing", "audible", "loaded", "sync")
                    if k in deck)
            and _numbers(deck, ("fader", "filter", "trim", "level"), 0, 1)
            and _numbers(deck, ("pos", "bpm", "base_bpm", "rate"), 0, 1e9)
            and isinstance(eq, dict) and _numbers(eq, ("low", "mid", "high"), -1, 1)
            and isinstance(deck.get("loop", {}), dict)
            and _track(deck.get("track", {}))
            and "art" not in deck)


def _mix(msg):
    # 'mix' is the sender's estimate; 'mixer' contains the physical control.
    mix, mixer, source = msg.get("mix"), msg.get("mixer", {}), msg.get("source", {})
    if not all(isinstance(v, dict) for v in (mix, mixer, source)):
        return False
    weights, audible = mix.get("weights", {}), mix.get("audible", [])
    dominant = mix.get("dominant")
    return (type(source.get("connected", True)) is bool
            and _numbers(mixer, ("crossfader",), 0, 1)
            and _numbers(mixer, ("crossfader_signed",), -1, 1)
            and isinstance(weights, dict)
            and all(k in ("1", "2", "3", "4") and numeric(v) and 0 <= v <= 1
                    for k, v in weights.items())
            and isinstance(audible, list)
            and all(type(n) is int and 1 <= n <= 4 for n in audible)
            and (dominant is None or type(dominant) is int and 1 <= dominant <= 4))


class Receiver:
    def __init__(self, port=47812, address=""):
        self.address = address.strip()
        self.port = int(port)
        self.sock = None
        self.owner = None
        self.last = -math.inf
        self.reset()

    def reset(self):
        self.decks = {}
        self.mix = {}
        self.times = {}
        self.seen = {}
        self.art = {}
        self.extra = {}

    def start(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("", self.port))
        self.sock.setblocking(False)

    def stop(self):
        if self.sock is not None:
            self.sock.close()
            self.sock = None

    def ingest(self, packet, ip, now):
        if (not isinstance(packet, (bytes, bytearray))
                or not _HEADER.size <= len(packet) <= 2048
                or self.address and ip != self.address):
            return False
        magic, ver, flags, seq, stamp, size = _HEADER.unpack_from(packet)
        kind = _KIND.get(flags)
        if (magic != b"ERSD" or ver != 1 or kind is None or not math.isfinite(stamp)
                or size != len(packet) - _HEADER.size):
            return False
        try:
            msg = json.loads(packet[_HEADER.size:].decode("utf8"))
            # Reject surrogate escapes that would later fail while hashing or drawing text.
            if b"\\u" in packet:
                json.dumps(msg, ensure_ascii=False).encode("utf8")
        except (ValueError, RecursionError):
            return False
        if not isinstance(msg, dict) or msg.get("schema") != "ersnd.dj/1":
            return False
        session = msg.get("session")
        if not isinstance(session, str) or not session:
            return False
        deck = msg.get("deck")
        if kind == "mix":
            if not _mix(msg):
                return False
            num, revision = 0, 0
        else:
            if kind == "state" and not _state(deck):
                return False
            num = deck.get("id") if kind == "state" else deck
            revision = (deck if kind == "state" else msg).get("revision", 0)
            if type(num) is not int or not 1 <= num <= 4 or type(revision) is not int or revision < 0:
                return False
        if kind == "text" and not _track(msg.get("track")):
            return False
        if kind == "fx" and not isinstance(msg.get("effects"), dict):
            return False
        # Validate before electing a new owner. A malformed packet must not flush good data.
        owner = (ip, session)
        if owner != self.owner:
            if now - self.last < 1.6 or kind not in ("mix", "state", "text"):
                return False
            self.reset()
            self.owner = owner
        key = (kind, num)
        if kind != "art" and stamp <= self.seen.get(key, -math.inf):
            return False
        if kind == "mix":
            self.mix = msg
        elif kind == "state":
            old = self.decks.get(num, {})
            if revision < old.get("revision", 0):
                return False
            if old.get("revision") != revision or not deck.get("loaded"):
                self.art.pop(num, None)
            self.decks[num] = dict(deck, revision=revision)
        elif kind in ("text", "fx"):
            field = "track" if kind == "text" else "effects"
            if revision < self.decks.get(num, {}).get("revision", 0):
                return False
            self.extra[key] = (revision, msg[field])
        else:
            count, index, data = msg.get("count"), msg.get("index"), msg.get("data")
            if (type(count) is not int or type(index) is not int or not 0 <= index < count <= 16
                    or not isinstance(data, str) or not 0 < len(data) <= 960 or not revision
                    or not self.decks.get(num, {}).get("loaded")
                    or revision != self.decks.get(num, {}).get("revision")):
                return False
            try:
                base64.b64decode(data, validate=True)
            except ValueError:
                return False
            known_count, pieces = self.art.setdefault(num, (count, {}))
            if count != known_count:
                return False
            pieces[index] = data
            if all(i in pieces for i in range(count)):
                self.art.pop(num, None)
                try:
                    raw = base64.b64decode("".join(pieces[i] for i in range(count)), validate=True)
                except ValueError:
                    return False
                if not raw.startswith(b"\xff\xd8"):
                    return False
                self.extra[key] = (revision, raw)
            return True
        self.seen[key] = stamp
        self.times[key] = now
        if kind in ("state", "mix"):
            self.last = now
        return True

    def snapshot(self, now=None):
        now = time.monotonic() if now is None else now
        if self.sock:
            for _ in range(128):
                try:
                    packet, addr = self.sock.recvfrom(2049)
                except BlockingIOError:
                    break
                except OSError as exc:
                    # Winsock discards the oversized datagram and reports WSAEMSGSIZE.
                    # POSIX returns a truncated packet, rejected by the 2048-byte bound.
                    if exc.errno in (errno.EMSGSIZE, 10040) or getattr(exc, "winerror", None) == 10040:
                        continue
                    raise
                self.ingest(packet, addr[0], now)
        rows = []
        for num, raw in self.decks.items():
            if now - self.times["state", num] > 1.6:
                continue
            deck = dict(raw)
            # Sender monotonic clocks are not comparable to the receiver's.
            deck.pop("pos_stamp", None)
            for kind, field in (("text", "track"), ("fx", "effects"), ("art", "art")):
                rev, value = self.extra.get((kind, num), (None, None))
                if rev == deck["revision"] and deck.get("loaded"):
                    deck[field] = value
            rows.append(deck)
        fresh = now - self.times.get(("mix", 0), -math.inf) < 1.6
        # ERSND/1 VirtualDJ HTTP sends elapsed wall seconds. djay sends file seconds.
        if fresh and self.mix.get("source", {}).get("mode") == "http":
            for deck in rows:
                rate = deck.get("rate")
                if numeric(rate) and .25 <= rate <= 4 and numeric(deck.get("pos")):
                    deck["pos"] *= rate
        ok = self.mix.get("source", {}).get("connected", True)
        return dict(session=self.owner, decks=rows, source={"connected": bool(rows) and ok},
                    mix=self.mix.get("mix", {}) if fresh else {},
                    mixer=self.mix.get("mixer", {}) if fresh else {})

