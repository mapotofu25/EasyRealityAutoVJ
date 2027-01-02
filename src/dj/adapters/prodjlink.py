# -*- coding: utf-8 -*-
"""Read-only Pro DJ Link adapter for CDJ / XDJ players.

A small virtual player joins the link so the real decks send their normal
status packets.  Track metadata and artwork are fetched from the player's
dbserver.  The adapter only writes the shared DJ hub; it never sends load,
fader, cue or file-write commands.

The latency-sensitive details follow the tuned BeatLink setup used by VJVision:
correct 0x06 keep-alive template, HELLO then player-number claim, 120 ms claim
steps, a discovery window before claiming, and no unused media-query flood.
"""

from __future__ import annotations

import queue
import select
import socket
import struct
import threading
import time

from .base import Adapter
from prodjlink_net import broadcast_for, interface_for_peer
from prodjlink_protocol import (DBServerQuery, DBServerQueryPort, DBFieldFixed,
                                DBMessage, ManyDBMessages, artwork_request,
                                metadata_fields, metadata_or_info_request,
                                parse_metadata, render_request, setup_message)

MAGIC = b"Qspt1WmJOL"
PORTS = (50000, 50001, 50002)
PLAYER_NUMBERS = (1, 2, 3, 4)
STALE_PLAYER_S = 3.0
KEEPALIVE_S = 1.5
CLAIM_STEP_S = 0.09
DISCOVERY_S = 1.2
TRACK_ZERO_GRACE_S = 10.0
MAX_ART_BYTES = 2 * 1024 * 1024


def _name_bytes(data, offset=0x0B):
    raw = data[offset:offset + 20]
    return raw.split(b"\0", 1)[0].decode("ascii", "replace").strip()


def _ip(raw):
    return ".".join(str(x) for x in raw)


def _packet_head(ptype, subtype, device_type, name, content_len):
    out = bytearray(36 + content_len)
    out[:10] = MAGIC
    out[10] = ptype
    encoded = str(name or "EasyRealityAutoVJ").encode("ascii", "replace")[:19]
    out[12:12 + len(encoded)] = encoded
    out[32] = 1
    out[33] = device_type
    out[34] = 0
    out[35] = subtype
    return out


def build_hello(name="EasyRealityAutoVJ"):
    packet = _packet_head(0x0A, 0x26, 4, name, 2)
    packet[36] = 1
    packet[37] = 0x40
    return bytes(packet)


def build_keepalive(name, number, ip, mac):
    packet = _packet_head(0x06, 0x36, 2, name, 18)
    packet[36] = int(number) & 0xFF
    packet[37] = 1
    packet[38:44] = bytes(mac)[:6].ljust(6, b"\0")
    packet[44:48] = socket.inet_aton(ip)
    packet[48] = 2
    packet[49:52] = b"\0\0\0"
    packet[52] = 1
    packet[53] = 0x64
    return bytes(packet)


def build_claim_stage1(name, iteration, mac):
    packet = _packet_head(0x00, 0x2C, 3, name, 8)
    packet[36] = int(iteration) & 0xFF
    packet[37] = 1
    packet[38:44] = bytes(mac)[:6].ljust(6, b"\0")
    return bytes(packet)


def build_claim_stage2(name, number, iteration, ip, mac):
    packet = _packet_head(0x02, 0x32, 3, name, 14)
    packet[36:40] = socket.inet_aton(ip)
    packet[40:46] = bytes(mac)[:6].ljust(6, b"\0")
    packet[46] = int(number) & 0xFF
    packet[47] = int(iteration) & 0xFF
    packet[48] = 1
    packet[49] = 2
    return bytes(packet)


def build_claim_stage3(name, number, iteration):
    packet = _packet_head(0x04, 0x26, 3, name, 2)
    packet[36] = int(number) & 0xFF
    packet[37] = int(iteration) & 0xFF
    return bytes(packet)


def parse_keepalive(data, addr):
    """Decode the announcement forms that identify a player and its address."""
    if len(data) < 36 or not data.startswith(MAGIC):
        return None
    kind = data[10]
    item = {"type": kind, "model": _name_bytes(data, 0x0C), "device_type": data[33],
            "ip": str(addr[0]), "player": None, "mac": None}
    if kind == 0x06 and len(data) >= 54:
        item["player"] = data[36]
        item["mac"] = data[38:44]
        ip = _ip(data[44:48])
        if ip != "0.0.0.0":
            item["ip"] = ip
    elif kind == 0x02 and len(data) >= 50:
        ip = _ip(data[36:40])
        if ip != "0.0.0.0":
            item["ip"] = ip
        item["mac"] = data[40:46]
        item["player"] = data[46]
    else:
        return None
    return item


def parse_status(data, addr):
    """Decode the normal CDJ status packet (port 50002, type 0x0a)."""
    if len(data) < 0xCC or not data.startswith(MAGIC) or data[10] != 0x0A:
        return None
    flags = data[0x89] if len(data) > 0x89 else 0
    if len(data) >= 0xD4:
        playing = bool(flags & 0x40)
    else:
        play_state = data[0x7B] if len(data) > 0x7B else 0
        play_state2 = data[0x8B] if len(data) > 0x8B else 0
        playing = play_state in (3, 4) or (play_state == 9 and play_state2 in (0x6A, 0x7A, 0xFA))
    bpm_raw = struct.unpack_from(">H", data, 0x92)[0] if len(data) >= 0x94 else 0
    bpm = bpm_raw / 100.0 if 0 < bpm_raw < 0xFFFF else None
    # CDJ-3000X puts the physical tempo slider here.  The reference BeatLink
    # parser reads 0x8d, which on this firmware picks up a shifted garbage
    # value (ca. 254x); 0x8c was verified against two live CDJ-3000X decks.
    pitch_raw = struct.unpack_from(">I", data, 0x8C)[0] if len(data) >= 0x90 else 0
    if not pitch_raw and len(data) >= 0x9C:
        # Older/alternate status layouts may only populate actual_pitch.
        pitch_raw = struct.unpack_from(">I", data, 0x98)[0]
    pitch = pitch_raw / 1048576.0 if pitch_raw else 1.0
    beat_number_raw = struct.unpack_from(">I", data, 0xA0)[0] if len(data) >= 0xA4 else 0xFFFFFFFF
    track_type = data[0x2A]
    loop_on = False
    loop_start_ms = loop_end_ms = None
    loop_beats = None
    # CDJ-3000 extended status (>= 0x1ca): Beat Link's documented offsets.
    # The raw boundary unit is 65536/1000 ms; end == 0 means no active loop.
    if len(data) >= 0x1CA:
        loop_start_raw = struct.unpack_from(">I", data, 0x1B6)[0]
        loop_end_raw = struct.unpack_from(">I", data, 0x1BE)[0]
        loop_beats_raw = struct.unpack_from(">H", data, 0x1C8)[0]
        if loop_end_raw:
            loop_on = True
            loop_start_ms = loop_start_raw * 65.536
            loop_end_ms = loop_end_raw * 65.536
            loop_beats = loop_beats_raw or None
    return {
        "player": int(data[0x21]),
        "ip": str(addr[0]),
        "model": _name_bytes(data),
        "playing": playing,
        "loaded": track_type != 0,
        "trackId": struct.unpack_from(">I", data, 0x2C)[0],
        "sourcePlayer": int(data[0x28]),
        "slot": int(data[0x29]),
        "trackType": int(track_type),
        "beatWithinBar": int(data[0xA6]) if len(data) > 0xA6 else 0,
        "beatNumber": None if beat_number_raw == 0xFFFFFFFF else int(beat_number_raw),
        "bpm": bpm,
        "pitch": pitch,
        "effectiveBpm": bpm * pitch if bpm else None,
        "onAir": bool(flags & 0x08),
        "synced": bool(flags & 0x10),
        "master": bool(flags & 0x20),
        "loopOn": loop_on,
        "loopStartMs": loop_start_ms,
        "loopEndMs": loop_end_ms,
        "loopBeats": loop_beats,
    }


def parse_position(data, addr):
    """Decode the CDJ-3000 absolute-position packet (port 50001, type 0x0b)."""
    if len(data) < 60 or not data.startswith(MAGIC) or data[10] != 0x0B:
        return None
    return {
        "player": int(data[33]),
        "ip": str(addr[0]),
        "trackLengthMs": struct.unpack_from(">I", data, 36)[0],
        "playheadMs": struct.unpack_from(">I", data, 40)[0],
        "pitch": struct.unpack_from(">I", data, 44)[0] / 100.0,
        "bpm": struct.unpack_from(">I", data, 56)[0] / 10.0,
    }


def select_player_number(used):
    """Prefer 1-4 (status/metadata friendly); leave room for a soft fallback."""
    used = {int(n) for n in used}
    for number in PLAYER_NUMBERS:
        if number not in used:
            return number
    for number in (5, 6, 7, 8):
        if number not in used:
            return number
    return 9


class ProDjLinkError(RuntimeError):
    pass


class ProDjLinkAdapter(Adapter):
    name = "prodjlink"

    def __init__(self, hub, *, name="EasyRealityAutoVJ", ports=PORTS,
                 clock=time.monotonic, discovery_s=DISCOVERY_S,
                 claim_step_s=CLAIM_STEP_S, metadata=True, artwork=True):
        self.hub = hub
        self.name = str(name or "EasyRealityAutoVJ")
        self.ports = tuple(int(p) for p in ports)
        self._clock = clock
        self._discovery_s = float(discovery_s)
        self._claim_step_s = float(claim_step_s)
        self._metadata_enabled = bool(metadata)
        self._artwork_enabled = bool(artwork)

        self._stop = threading.Event()
        self._thread = None
        self._meta_thread = None
        self._sockets = []
        self._keepalive_sock = None
        self._status_sock = None
        self._beat_sock = None
        self._local = None
        self._broadcast = "255.255.255.255"
        self._number = 0
        self._claimed = False
        self._started_at = 0.0
        self._next_keepalive = 0.0
        self._devices = {}
        self._players = {}
        self._published = set()
        self._last_key = {}
        self._zero_since = {}
        self._meta = {}
        self._meta_seen = {}
        self._meta_attempts = {}
        self._meta_pending = {}
        self._art = {}
        self._meta_queue = queue.Queue(maxsize=48)
        self._lock = threading.Lock()
        self._connected = False
        self.stats = {"packets": 0, "status": 0, "claims": 0, "errors": 0,
                      "meta_ok": 0, "meta_fail": 0, "art_ok": 0}

    # ---------------- Adapter lifecycle ----------------
    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return True
        sockets = []
        try:
            for index, port in enumerate(self.ports):
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                if index == 0:
                    # On Windows binding the unicast address misses broadcast
                    # status packets; 0.0.0.0 is the compatible listen address.
                    pass
                sock.bind(("0.0.0.0", int(port)))
                sock.setblocking(False)
                sockets.append(sock)
            self._keepalive_sock, self._status_sock, self._beat_sock = sockets[:3]
            self._sockets = sockets[:3]
            # Preserve the actual ports when a host/test passes 0 for an
            # ephemeral listener; production keeps 50000/50001/50002.
            self.ports = tuple(sock.getsockname()[1] for sock in self._sockets)
        except OSError:
            for sock in sockets:
                try:
                    sock.close()
                except OSError:
                    pass
            raise
        self._stop.clear()
        self._started_at = self._clock()
        self._claimed = False
        self._number = 0
        self._next_keepalive = 0.0
        self._devices.clear()
        self._players.clear()
        self._published.clear()
        self._last_key.clear()
        self._zero_since.clear()
        self._meta.clear()
        self._meta_seen.clear()
        self._meta_attempts.clear()
        self._meta_pending.clear()
        self._art.clear()
        self._connected = False
        self.stats = dict.fromkeys(self.stats, 0)
        self.hub.set_source(mode="prodjlink", connected=False,
                            detail="listening on UDP 50000/50001/50002",
                            osc=False, http=False)
        self._thread = threading.Thread(target=self._run, name="dj-prodjlink", daemon=True)
        self._thread.start()
        if self._metadata_enabled:
            self._meta_thread = threading.Thread(target=self._metadata_worker,
                                                 name="dj-prodjlink-meta", daemon=True)
            self._meta_thread.start()
        return True

    def stop(self, timeout=2.0):
        self._stop.set()
        if self._meta_thread is not None:
            try:
                self._meta_queue.put_nowait(None)
            except queue.Full:
                pass
        if self._thread is not None:
            self._thread.join(timeout)
        if self._meta_thread is not None:
            self._meta_thread.join(timeout)
        self._thread = None
        self._meta_thread = None
        for sock in self._sockets:
            try:
                sock.close()
            except OSError:
                pass
        self._sockets = []
        self._keepalive_sock = self._status_sock = self._beat_sock = None
        self._connected = False
        self.hub.set_source(mode="", connected=False, osc=False, http=False)

    def status(self):
        connected = bool(self._connected) and self._thread is not None and self._thread.is_alive()
        now = self._clock()
        devices = self._device_count(now)
        return {
            "name": self.name,
            "running": self._thread is not None and self._thread.is_alive(),
            "connected": connected,
            "detail": ("%d ProDJ Link player(s)" % devices) if connected else "waiting for ProDJ Link",
            "players": devices,
            "number": self._number,
            **self.stats,
        }

    def _has_players(self, now):
        """True when a real player (not only rekordbox) is announcing."""
        return self._device_count(now) > 0

    def _claim_ready(self, now):
        """Claim once two players are known, or after the fallback window."""
        return (self._has_players(now)
                and (now - self._started_at >= self._discovery_s
                     or self._device_count(now) >= 2))

    def _device_count(self, now):
        return sum(1 for number, item in list(self._devices.items())
                   if 1 <= number <= 8 and
                   str(item.get("name") or "").lower() not in ("rekordbox", "rekordbox.exe") and
                   now - item.get("clock", -1e9) <= 5.0)

    # ---------------- testable packet ingestion ----------------
    def handle_packet(self, data, addr, now=None):
        """Feed one received datagram (also used by loopback tests)."""
        now = self._clock() if now is None else float(now)
        self.stats["packets"] += 1
        if not data or not data.startswith(MAGIC):
            return False
        kind = data[10]
        if kind in (0x06, 0x02):
            item = parse_keepalive(data, addr)
            if item and 1 <= int(item.get("player") or 0) <= 63:
                number = int(item["player"])
                if self._claimed and number == self._number and item["ip"] != (self._local or {}).get("ip"):
                    # A real player owns the number we tried to claim: drop it
                    # and let the next loop choose another free slot.
                    self._claimed = False
                    self._number = 0
                if number != self._number or item["ip"] != (self._local or {}).get("ip"):
                    self._devices[number] = {"ip": item["ip"], "name": item["model"],
                                             "device_type": item["device_type"],
                                             "clock": now}
                    self._devices[number]["mac"] = item["mac"]
            return bool(item)
        if kind == 0x0A:
            item = parse_status(data, addr)
            if not item:
                return False
            if item["player"] == self._number:
                if self._claimed and str(addr[0]) != (self._local or {}).get("ip"):
                    self._claimed = False
                    self._number = 0
                return False
            number = item["player"]
            if not 1 <= number <= 4:
                return True
            item["clock"] = now
            previous = self._players.get(number)
            if previous:
                item["pos_ms"] = previous.get("pos_ms")
                item["pos_at"] = previous.get("pos_at")
                item["pos_rate"] = previous.get("pos_rate")
                item["track_len_ms"] = previous.get("track_len_ms")
                if previous.get("trackId") != item.get("trackId"):
                    item["pos_ms"] = item.get("pos_ms") if item.get("trackId") == 0 else None
                else:
                    item["pos_ms"] = previous.get("pos_ms")
            if item["trackId"] == 0:
                self._zero_since.setdefault(number, now)
            else:
                self._zero_since.pop(number, None)
            self._players[number] = item
            self.stats["status"] += 1
            if self._metadata_enabled:
                self._queue_metadata(number, item, now)
            return True
        if kind == 0x0B:
            item = parse_position(data, addr)
            if not item or item["player"] not in self._players:
                return False
            number = item["player"]
            if number == self._number or not 1 <= number <= 4:
                return False
            player = self._players[number]
            player["pos_ms"] = item["playheadMs"]
            player["pos_at"] = now
            player["pos_rate"] = item["pitch"] if item["pitch"] > 0 else 1.0
            player["track_len_ms"] = item["trackLengthMs"]
            return True
        return False

    def _queue_metadata(self, number, item, now):
        if (not self._claimed or not 1 <= self._number <= 15
                or not item.get("trackId") or item.get("trackType") not in (1, 2, 5)):
            return
        key = (item["sourcePlayer"], item["slot"], item["trackId"], item["trackType"])
        # Dedupe per deck, not globally: two decks sharing one USB source must
        # each receive the metadata for their own snapshot.
        seen_key = (number,) + key
        with self._lock:
            current = self._meta.get(number)
            if (current and current[0] == key) or self._meta_pending.get(number) == key:
                return
        last = self._meta_seen.get(seen_key)
        attempts = self._meta_attempts.get(seen_key, 0)
        delay = min(10.0, 0.5 * (2 ** max(0, attempts - 1)))
        if last is not None and now - last < delay:
            return
        source = item["sourcePlayer"] if item["sourcePlayer"] in self._devices else number
        device = self._devices.get(source) or self._devices.get(number)
        if not device:
            device = {"ip": item.get("ip")}
        if not device.get("ip"):
            return
        self._meta_seen[seen_key] = now
        self._meta_attempts[seen_key] = attempts + 1
        with self._lock:
            self._meta_pending[number] = key
        try:
            self._meta_queue.put_nowait((number, key, device["ip"], item["slot"],
                                         item["trackId"], item["trackType"]))
        except queue.Full:
            self._meta_seen.pop(seen_key, None)
            self._meta_attempts.pop(seen_key, None)
            with self._lock:
                if self._meta_pending.get(number) == key:
                    self._meta_pending.pop(number, None)

    # ---------------- main worker ----------------
    def _run(self):
        next_publish = 0.0
        try:
            while not self._stop.is_set():
                now = self._clock()
                try:
                    ready, _, _ = select.select(self._sockets, [], [], 0.025)
                except (OSError, ValueError):
                    if self._stop.is_set():
                        break
                    time.sleep(0.025)
                    continue
                for sock in ready:
                    for _ in range(64):
                        try:
                            data, addr = sock.recvfrom(2048)
                        except BlockingIOError:
                            break
                        except OSError:
                            break
                        try:
                            self.handle_packet(data, addr, now)
                        except Exception:
                            self.stats["errors"] += 1
                if self._local is None and self._devices:
                    peer = next(iter(self._devices.values()))["ip"]
                    self._local = interface_for_peer(peer)
                    self._broadcast = broadcast_for(self._local)
                if not self._claimed and self._claim_ready(now):
                    self._claim(now)
                if self._claimed and now >= self._next_keepalive and self._local:
                    self._send_keepalive(now)
                if now >= next_publish:
                    try:
                        self._publish(now)
                    except Exception:
                        self.stats["errors"] += 1
                    next_publish = now + 0.04
        finally:
            try:
                if self._keepalive_sock is not None:
                    self._keepalive_sock.close()
                if self._status_sock is not None:
                    self._status_sock.close()
                if self._beat_sock is not None:
                    self._beat_sock.close()
            except OSError:
                pass

    def _claim(self, now):
        if not self._local:
            return
        used = {n for n, d in self._devices.items()
                if n != 0 and d["clock"] >= now - 5.0}
        self._number = select_player_number(used)
        target = (self._broadcast, self.ports[0])
        for i in range(3):
            if i and self._stop.wait(self._claim_step_s):
                return
            self._send_raw(build_hello(self.name), target)
        self.stats["claims"] += 1
        for packet in [*[build_claim_stage1(self.name, i, self._local["mac"]) for i in range(1, 4)],
                       *[build_claim_stage2(self.name, self._number, i, self._local["ip"],
                                            self._local["mac"]) for i in range(1, 4)],
                       *[build_claim_stage3(self.name, self._number, i) for i in range(1, 4)]]:
            if self._stop.wait(self._claim_step_s):
                return
            self._send_raw(packet, target)
        self._claimed = True
        self._next_keepalive = self._clock()
        self._send_keepalive(self._clock())

    def _send_raw(self, packet, target):
        sock = self._keepalive_sock
        if sock is None:
            return False
        try:
            sock.sendto(packet, target)
            return True
        except OSError:
            self.stats["errors"] += 1
            return False

    def _send_keepalive(self, now):
        if not self._local:
            return
        packet = build_keepalive(self.name, self._number, self._local["ip"], self._local["mac"])
        self._send_raw(packet, (self._broadcast, self.ports[0]))
        # Some Windows/VM adapters drop subnet broadcasts; direct copies keep
        # the virtual player visible without changing the normal broadcast.
        for device in list(self._devices.values()):
            if device.get("ip"):
                self._send_raw(packet, (device["ip"], self.ports[0]))
        self._next_keepalive = now + KEEPALIVE_S

    # ---------------- dbserver fetch worker ----------------
    def _metadata_worker(self):
        while not self._stop.is_set():
            try:
                job = self._meta_queue.get(timeout=0.2)
            except queue.Empty:
                continue
            if job is None:
                return
            number, key, ip, slot, track_id, track_type = job
            try:
                entry = self._fetch_metadata(ip, slot, track_id, track_type)
                if entry is None:
                    self.stats["meta_fail"] += 1
                    continue
                fields = metadata_fields(entry)
                if not (fields.get("title") or fields.get("artist")):
                    self.stats["meta_fail"] += 1
                    continue
                with self._lock:
                    self._meta[number] = (key, fields)
                self.stats["meta_ok"] += 1
                if self._artwork_enabled and fields.get("_artwork_id"):
                    raw = self._fetch_artwork(ip, slot, fields["_artwork_id"], track_type)
                    if raw:
                        with self._lock:
                            self._art[number] = (key, raw)
                        self.stats["art_ok"] += 1
            except Exception:
                # Never let one malformed dbserver reply kill the metadata thread.
                self.stats["meta_fail"] += 1
            finally:
                with self._lock:
                    if self._meta_pending.get(number) == key:
                        self._meta_pending.pop(number, None)

    def _open_db(self, ip, poser, timeout=0.8):
        sock = socket.create_connection((str(ip), DBServerQueryPort), timeout=timeout)
        try:
            sock.sendall(DBServerQuery.build({}))
            reply = self._recv_exact(sock, 2, timeout)
            if len(reply) != 2:
                raise RuntimeError("dbserver port lookup returned no port")
            port = struct.unpack(">H", reply)[0]
            if port == 0:
                raise RuntimeError("dbserver port lookup returned port 0")
        finally:
            sock.close()
        sock = socket.create_connection((str(ip), port), timeout=timeout)
        sock.settimeout(timeout)
        try:
            # Connection initialization field used by all known CDJ dbservers.
            sock.sendall(DBFieldFixed("int32").build(1))
            try:
                sock.recv(16)
            except socket.timeout:
                # Some firmware sends no echo here; the setup reply still
                # proves that the session is usable.
                pass
            sock.sendall(setup_message(0xFFFFFFFE, poser))
            reply = self._read_message(sock, timeout)
            if reply.get("type") != "success":
                raise RuntimeError("dbserver setup was rejected")
        except Exception:
            sock.close()
            raise
        return sock

    @staticmethod
    def _recv_exact(sock, size, timeout):
        end = time.monotonic() + timeout
        data = b""
        while len(data) < size and time.monotonic() < end:
            try:
                part = sock.recv(size - len(data))
            except socket.timeout:
                break
            if not part:
                break
            data += part
        return data

    def _read_message(self, sock, timeout):
        end = time.monotonic() + timeout
        data = b""
        while time.monotonic() < end:
            sock.settimeout(max(0.05, end - time.monotonic()))
            try:
                part = sock.recv(4096)
            except socket.timeout:
                break
            if not part:
                break
            data += part
            try:
                return DBMessage.parse(data)
            except Exception:
                if len(data) > 1024 * 1024:
                    break
        raise RuntimeError("no complete dbserver reply")

    def _read_many(self, sock, timeout, require_footer=True):
        end = time.monotonic() + timeout
        data = b""
        while time.monotonic() < end:
            sock.settimeout(max(0.05, end - time.monotonic()))
            try:
                part = sock.recv(8192)
            except socket.timeout:
                break
            if not part:
                break
            data += part
            try:
                parsed = ManyDBMessages.parse(data)
            except Exception:
                continue
            if parsed and (not require_footer or parsed[-1].get("type") == "menu_footer"):
                return parsed
            if len(data) > 4 * 1024 * 1024:
                break
        raise RuntimeError("no complete dbserver render reply")

    def _fetch_metadata(self, ip, slot, track_id, track_type):
        poser = self._number if 1 <= self._number <= 15 else 1
        for attempt in range(2):
            sock = None
            try:
                sock = self._open_db(ip, poser)
                sock.sendall(metadata_or_info_request(2, poser, slot, track_id, track_type))
                reply = self._read_message(sock, 0.8)
                if reply.get("type") != "success" or len(reply.get("args") or []) < 2:
                    raise RuntimeError("metadata request did not succeed")
                count = int(reply["args"][1].get("value") or 0)
                if count <= 0 or count == 0xFFFFFFFF:
                    return None
                sock.sendall(render_request(3, poser, slot, count, track_type))
                messages = self._read_many(sock, 1.2)
                return parse_metadata(messages)
            except (OSError, ValueError, TypeError, RuntimeError, KeyError, IndexError):
                if attempt:
                    return None
                time.sleep(0.4)
            finally:
                if sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass
        return None

    def _fetch_artwork(self, ip, slot, artwork_id, track_type=1):
        poser = self._number if 1 <= self._number <= 15 else 1
        sock = None
        try:
            sock = self._open_db(ip, poser, timeout=0.7)
            sock.sendall(artwork_request(2, poser, slot, artwork_id, track_type))
            reply = self._read_message(sock, 1.0)
            args = reply.get("args") or []
            if len(args) < 4 or int(args[2].get("value") or 0) <= 0:
                return None
            blob = args[3].get("value")
            if not isinstance(blob, (bytes, bytearray)) or not 0 < len(blob) <= MAX_ART_BYTES:
                return None
            if not (blob.startswith(b"\xff\xd8") or blob.startswith(b"\x89PNG\r\n\x1a\n")):
                return None
            return bytes(blob)
        except (OSError, ValueError, TypeError, RuntimeError, KeyError, IndexError):
            return None
        finally:
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass

    # ---------------- Hub publication ----------------
    @staticmethod
    def _key(item):
        return (int(item["sourcePlayer"]), int(item["slot"]), int(item["trackId"]),
                int(item["trackType"]))

    def _publish(self, now):
        with self._lock:
            metadata = dict(self._meta)
        fresh = {n: p for n, p in self._players.items()
                 if n in PLAYER_NUMBERS and now - p["clock"] <= STALE_PLAYER_S}
        self._connected = bool(fresh)
        self.hub.set_source(mode="prodjlink", connected=self._connected,
                            detail="%d ProDJ Link player(s)" % len(fresh),
                            osc=False, http=False)
        any_on_air = any(p.get("onAir") for p in fresh.values())
        for number in PLAYER_NUMBERS:
            p = fresh.get(number)
            if p is None:
                if number in self._published:
                    self.hub.reset_deck(number, t=now)
                    self._published.discard(number)
                    self._last_key.pop(number, None)
                    self._zero_since.pop(number, None)
                continue
            loaded = bool(p.get("loaded"))
            current_key = self._key(p)
            previous_key = self._last_key.get(number)
            effective_key = current_key
            zero_grace = (loaded and p.get("trackId") == 0 and previous_key is not None
                          and previous_key in {k for k, _ in metadata.values()} and
                          now - self._zero_since.get(number, now) <= TRACK_ZERO_GRACE_S)
            if zero_grace:
                effective_key = previous_key
            elif previous_key is not None and effective_key != previous_key:
                self.hub.reset_deck(number, t=now)
            self._last_key[number] = effective_key
            self._published.add(number)

            fields = {}
            entry = metadata.get(number)
            if entry and entry[0] == effective_key:
                fields = dict(entry[1])
            track = {name: fields.get(name) for name in
                     ("title", "artist", "album", "genre", "key")}
            track["duration"] = fields.get("duration")
            playing = bool(loaded and p.get("playing"))
            audible = bool(p.get("onAir")) if any_on_air else bool(playing)
            bpm_raw = p.get("bpm") or fields.get("bpm")
            effective_bpm = p.get("effectiveBpm") if p.get("bpm") else bpm_raw
            rate = (effective_bpm / bpm_raw) if effective_bpm and bpm_raw else None
            pos = None
            if p.get("pos_ms") is not None:
                pos = max(0.0, float(p["pos_ms"]) / 1000.0)
                if playing and p.get("pos_at") is not None:
                    pos += max(0.0, now - float(p["pos_at"])) * (rate or 1.0)
                if track["duration"] and track["duration"] > 0:
                    pos = min(pos, float(track["duration"]))
            self.hub.set_deck(
                number, t=now, loaded=loaded, playing=playing, audible=audible,
                bpm=effective_bpm, base_bpm=bpm_raw, rate=rate, pos=pos,
                beatpos=p.get("beatNumber"), track=track,
            )
            loop_start = p.get("loopStartMs")
            loop_end = p.get("loopEndMs")
            self.hub.set_loop(
                number, t=now, on=bool(p.get("loopOn")), beats=p.get("loopBeats"),
                **{"in": loop_start / 1000.0 if loop_start is not None else None,
                   "out": loop_end / 1000.0 if loop_end is not None else None},
            )

    def decorate(self, raw):
        """Attach artwork and the connection flag after ``Hub.snapshot()``."""
        raw["source"]["connected"] = bool(self._connected)
        with self._lock:
            art = dict(self._art)
        for deck in raw.get("decks", []):
            entry = art.get(deck.get("id"))
            if entry and deck.get("loaded") and entry[0] == self._last_key.get(deck.get("id")):
                deck["art"] = entry[1]
        return raw
