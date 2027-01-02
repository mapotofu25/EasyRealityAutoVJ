# -*- coding: utf-8 -*-
"""Offline regression tests for the read-only ProDJ Link adapter."""

import socket
import struct
import threading
import time

from dj.adapters import prodjlink as prodjlink_module
from dj.adapters.prodjlink import (MAGIC, ProDjLinkAdapter, build_claim_stage1,
                                   build_claim_stage2, build_claim_stage3,
                                   build_hello, build_keepalive, parse_keepalive,
                                   parse_position, parse_status,
                                   select_player_number)
from dj.hub import DjHub
from dj_live import normalize
from dj_follow import FollowSession
from prodjlink_protocol import (DBServerQuery, DBMessage, ManyDBMessages,
                                artwork_request, metadata_fields,
                                metadata_or_info_request, parse_metadata,
                                render_request, setup_message)


ADDR = ("192.168.31.110", 50002)


def status_packet(player=2, track_id=101, title=None, playing=True, on_air=True,
                  slot=3, source_player=2, track_type=1, bpm=12800, pitch=1048576,
                  beat_number=16, on_air_master=False, loop_start_raw=0,
                  loop_end_raw=0, loop_beats=0):
    data = bytearray(0x1CA)
    data[:10] = MAGIC
    data[10] = 0x0A
    name = b"CDJ-3000X"
    data[0x0B:0x0B + len(name)] = name
    data[0x21] = player
    data[0x28] = source_player
    data[0x29] = slot
    data[0x2A] = track_type
    struct.pack_into(">I", data, 0x2C, track_id)
    flags = (0x40 if playing else 0) | (0x08 if on_air else 0)
    flags |= 0x20 if on_air_master else 0
    data[0x89] = flags
    struct.pack_into(">I", data, 0x8C, pitch)
    struct.pack_into(">H", data, 0x92, bpm)
    struct.pack_into(">I", data, 0xA0, beat_number)
    data[0xA6] = 2
    struct.pack_into(">I", data, 0x1B6, loop_start_raw)
    struct.pack_into(">I", data, 0x1BE, loop_end_raw)
    struct.pack_into(">H", data, 0x1C8, loop_beats)
    return bytes(data)


def position_packet(player=2, playhead_ms=42000, pitch=100.0, track_ms=300000):
    data = bytearray(60)
    data[:10] = MAGIC
    data[10] = 0x0B
    data[33] = player
    struct.pack_into(">I", data, 36, track_ms)
    struct.pack_into(">I", data, 40, int(playhead_ms))
    struct.pack_into(">I", data, 44, int(pitch * 100))
    struct.pack_into(">I", data, 56, 1280)
    return bytes(data)


def test_announcement_and_claim_packets_have_expected_shapes():
    hello = build_hello("AutoVJTest")
    keep = build_keepalive("AutoVJTest", 1, "192.168.31.50",
                           b"\xaa\xbb\xcc\xdd\xee\xff")
    assert len(hello) == 38 and hello[10] == 0x0A and hello[12:22] == b"AutoVJTest"
    assert len(keep) == 54 and keep[10] == 0x06 and keep[36] == 1
    assert keep[38:44] == b"\xaa\xbb\xcc\xdd\xee\xff"
    assert keep[44:48] == socket.inet_aton("192.168.31.50")
    assert len(build_claim_stage1("AutoVJTest", 2, b"\xaa" * 6)) == 44
    assert build_claim_stage1("AutoVJTest", 2, b"\xaa" * 6)[36] == 2
    stage2 = build_claim_stage2("AutoVJTest", 1, 3, "192.168.31.50", b"\xaa" * 6)
    assert len(stage2) == 50 and stage2[36:40] == socket.inet_aton("192.168.31.50")
    assert stage2[46] == 1 and stage2[47] == 3 and stage2[49] == 2
    assert build_claim_stage3("AutoVJTest", 1, 2)[36:38] == b"\x01\x02"
    assert select_player_number({1, 2, 3}) == 4
    assert select_player_number({1, 2, 3, 4}) == 5
    assert select_player_number(set()) == 1


def test_keepalive_parser_handles_status_and_ip_forms():
    packet = build_keepalive("CDJ-3000X", 3, "192.168.31.131", b"\x02" * 6)
    parsed = parse_keepalive(packet, ("192.168.31.131", 50000))
    assert parsed["player"] == 3 and parsed["ip"] == "192.168.31.131"
    assert parsed["model"] == "CDJ-3000X" and parsed["device_type"] == 2
    # type_ip form carries the same identity without the 0x06 keepalive wrapper.
    raw = bytearray(50)
    raw[:10] = MAGIC
    raw[10] = 0x02
    raw[11:12] = b"X"
    raw[36:40] = socket.inet_aton("192.168.31.132")
    raw[40:46] = b"\x03" * 6
    raw[46] = 2
    parsed = parse_keepalive(bytes(raw), ("192.168.31.132", 50000))
    assert parsed["player"] == 2 and parsed["ip"] == "192.168.31.132"


def test_cdj_status_and_position_are_decoded():
    st = parse_status(status_packet(), ADDR)
    assert st["player"] == 2 and st["loaded"] and st["playing"] and st["onAir"]
    assert st["trackId"] == 101 and st["slot"] == 3 and st["trackType"] == 1
    assert st["bpm"] == 128.0 and st["effectiveBpm"] == 128.0
    assert st["beatWithinBar"] == 2 and st["beatNumber"] == 16
    looped = parse_status(status_packet(loop_start_raw=29, loop_end_raw=58, loop_beats=4), ADDR)
    assert looped["loopOn"] is True and looped["loopBeats"] == 4
    assert abs(looped["loopStartMs"] - 29 * 65.536) < 0.01
    assert abs(looped["loopEndMs"] - 58 * 65.536) < 0.01
    pos = parse_position(position_packet(), ("192.168.31.110", 50001))
    assert pos["player"] == 2 and pos["playheadMs"] == 42000
    assert pos["pitch"] == 100.0 and pos["trackLengthMs"] == 300000
    st = parse_status(status_packet(playing=False, on_air=False, pitch=1101005), ADDR)
    assert st["playing"] is False and st["onAir"] is False
    assert abs(st["effectiveBpm"] - 128.0 * 1.05) < 0.001
    assert parse_status(b"not a packet", ADDR) is None


def test_adapter_publication_drives_follow_and_keeps_metadata_stable():
    now = [100.0]
    hub = DjHub("s", "prodjlink", clock=lambda: now[0])
    adapter = ProDjLinkAdapter(hub, metadata=False, artwork=False,
                               clock=lambda: now[0])
    adapter.handle_packet(status_packet(), ADDR, now=now[0])
    adapter.handle_packet(position_packet(playhead_ms=42000), ("192.168.31.110", 50001), now=now[0])
    key = (2, 3, 101, 1)
    adapter._meta[2] = (key, {"title": "Song", "artist": "Artist", "album": "Album",
                              "duration": 300.0, "bpm": 128.0})
    adapter._publish(now[0])
    snapshot = hub.snapshot(now=now[0])
    deck = snapshot["decks"][1]
    assert snapshot["source"]["connected"] and deck["loaded"] and deck["playing"]
    assert deck["track"]["title"] == "Song" and deck["track"]["artist"] == "Artist"
    assert deck["bpm"] == 128.0 and deck["pos"] == 42.0
    frames = normalize(snapshot["decks"], snapshot["mixer"], 0)
    follow = FollowSession().update(frames, now[0])
    assert follow.selection.deck_id == 2 and follow.selection.action == "follow"
    assert follow.position_s == 42.0 and follow.bpm == 128.0
    # Position advances locally while the next absolute packet is in flight.
    now[0] += 0.25
    adapter._publish(now[0])
    assert abs(hub.snapshot(now=now[0])["decks"][1]["pos"] - 42.25) < 0.001
    # A different track resets the old title/position immediately (no stale match).
    adapter.handle_packet(status_packet(track_id=202, playing=False, on_air=False),
                          ADDR, now=now[0])
    adapter._publish(now[0])
    deck = hub.snapshot(now=now[0])["decks"][1]
    assert deck["track"]["title"] is None and deck["pos"] is None
    assert deck["playing"] is False and deck["loaded"] is True
    adapter.decorate(snapshot)
    assert snapshot["source"]["connected"] is True


def test_track_zero_grace_keeps_last_metadata_for_ten_seconds():
    now = [10.0]
    hub = DjHub("s", "prodjlink", clock=lambda: now[0])
    adapter = ProDjLinkAdapter(hub, metadata=False, artwork=False, clock=lambda: now[0])
    key = (2, 3, 101, 1)
    adapter._meta[2] = (key, {"title": "Still Playing", "artist": "A", "duration": 200.0})
    adapter.handle_packet(status_packet(), ADDR, now=now[0])
    adapter._publish(now[0])
    assert hub.snapshot(now=now[0])["decks"][1]["track"]["title"] == "Still Playing"
    # CDJ-3000X briefly reports trackId=0 after the virtual player joins.
    adapter.handle_packet(status_packet(track_id=0), ADDR, now=now[0] + 1)
    adapter._publish(now[0] + 1)
    deck = hub.snapshot(now=now[0] + 1)["decks"][1]
    assert deck["loaded"] and deck["track"]["title"] == "Still Playing"
    adapter.handle_packet(status_packet(track_id=0), ADDR, now=now[0] + 11.5)
    adapter._publish(now[0] + 11.5)
    assert hub.snapshot(now=now[0] + 11.5)["decks"][1]["track"]["title"] is None


def test_active_loop_is_published_and_cleared_from_cdj_status():
    now = [20.0]
    hub = DjHub("s", "prodjlink", clock=lambda: now[0])
    adapter = ProDjLinkAdapter(hub, metadata=False, artwork=False, clock=lambda: now[0])
    adapter.handle_packet(status_packet(loop_start_raw=29, loop_end_raw=58, loop_beats=4),
                          ADDR, now=now[0])
    adapter._publish(now[0])
    loop = hub.snapshot(now=now[0])["decks"][1]["loop"]
    assert loop["on"] is True and loop["beats"] == 4
    assert abs(loop["in"] - 29 * 65.536 / 1000.0) < 0.001
    assert abs(loop["out"] - 58 * 65.536 / 1000.0) < 0.001
    adapter.handle_packet(status_packet(), ADDR, now=now[0] + 0.5)
    adapter._publish(now[0] + 0.5)
    loop = hub.snapshot(now=now[0] + 0.5)["decks"][1]["loop"]
    assert loop["on"] is False and loop["beats"] is None
    assert loop["in"] is None and loop["out"] is None


def test_claim_conflict_yields_the_number_for_retry():
    hub = DjHub("s", "prodjlink", clock=lambda: 5.0)
    adapter = ProDjLinkAdapter(hub, metadata=False, artwork=False, clock=lambda: 5.0)
    adapter._claimed = True
    adapter._number = 1
    adapter._local = {"ip": "192.168.31.50", "prefix": 24, "mac": b"\x01" * 6}
    packet = build_keepalive("CDJ-3000X", 1, "192.168.31.131", b"\x02" * 6)
    adapter.handle_packet(packet, ("192.168.31.131", 50000), now=5.0)
    assert adapter._claimed is False and adapter._number == 0
    assert adapter._devices[1]["ip"] == "192.168.31.131"


def test_metadata_waits_for_claim_and_retries_after_failure():
    hub = DjHub("s", "prodjlink", clock=lambda: 1.0)
    adapter = ProDjLinkAdapter(hub, metadata=True, artwork=False, clock=lambda: 1.0)
    adapter.handle_packet(status_packet(), ADDR, now=1.0)
    assert adapter._meta_queue.empty()
    adapter._claimed = True
    adapter._number = 1
    adapter.handle_packet(status_packet(), ADDR, now=2.0)
    assert adapter._meta_queue.get_nowait()[0] == 2
    adapter._meta_pending.clear()
    adapter.handle_packet(status_packet(), ADDR, now=2.2)
    assert adapter._meta_queue.empty()
    adapter.handle_packet(status_packet(), ADDR, now=2.6)
    assert adapter._meta_queue.get_nowait()[0] == 2
    adapter.handle_packet(status_packet(), ADDR, now=2.8)
    assert adapter._meta_queue.empty()


def test_claim_becomes_ready_early_when_two_players_are_announcing():
    hub = DjHub("s", "prodjlink", clock=lambda: 0.0)
    adapter = ProDjLinkAdapter(hub, metadata=False, artwork=False, clock=lambda: 0.0)
    adapter._started_at = 0.0
    first = build_keepalive("CDJ-3000X", 2, "192.168.31.131", b"\x02" * 6)
    second = build_keepalive("CDJ-3000X", 3, "192.168.31.110", b"\x03" * 6)
    adapter.handle_packet(first, ("192.168.31.131", 50000), now=0.0)
    assert not adapter._claim_ready(0.3)
    assert adapter._claim_ready(1.2)
    adapter.handle_packet(second, ("192.168.31.110", 50000), now=0.0)
    assert adapter._claim_ready(0.3)


def test_inflight_metadata_request_is_not_enqueued_again():
    hub = DjHub("s", "prodjlink", clock=lambda: 1.0)
    adapter = ProDjLinkAdapter(hub, metadata=True, artwork=False, clock=lambda: 1.0)
    adapter._claimed = True
    adapter._number = 1
    adapter._devices[2] = {"ip": "192.168.31.110"}
    adapter.handle_packet(status_packet(), ADDR, now=1.0)
    adapter.handle_packet(status_packet(), ADDR, now=1.6)
    adapter.handle_packet(status_packet(), ADDR, now=2.6)
    assert adapter._meta_queue.qsize() == 1
    assert adapter._meta_pending[2] == (2, 3, 101, 1)


def test_metadata_worker_survives_unexpected_error_and_keeps_running():
    hub = DjHub("s", "prodjlink", clock=lambda: 1.0)
    adapter = ProDjLinkAdapter(hub, metadata=True, artwork=False, clock=lambda: 1.0)
    calls = []

    def fake_fetch(ip, slot, track_id, track_type):
        calls.append(track_id)
        if len(calls) == 1:
            raise TypeError("bad dbserver reply")
        return {"title": "Next Song", "artist": "Artist", "duration": 200.0}

    adapter._fetch_metadata = fake_fetch
    first_key = (2, 3, 101, 1)
    second_key = (2, 3, 202, 2)
    adapter._meta_pending[2] = first_key
    adapter._meta_queue.put((2, first_key, "127.0.0.1", 3, 101, 1))
    adapter._meta_queue.put((2, second_key, "127.0.0.1", 3, 202, 2))
    worker = threading.Thread(target=adapter._metadata_worker, daemon=True)
    worker.start()
    try:
        deadline = time.monotonic() + 2.0
        while adapter._meta.get(2) is None and time.monotonic() < deadline:
            time.sleep(0.01)
        assert worker.is_alive()
        assert adapter._meta[2][0] == second_key
        assert adapter._meta[2][1]["title"] == "Next Song"
        assert adapter.stats["meta_fail"] == 1
        assert not adapter._meta_pending
    finally:
        adapter._stop.set()
        worker.join(1.0)


class FakeDbServer:
    """Loopback dbserver exercising discovery, metadata and artwork wire formats."""

    def __init__(self, title="Test Song", artist="Test Artist", track_id=0x7B, art=b"\xff\xd8\xff\xe0test"):
        self.title = title
        self.artist = artist
        self.track_id = track_id
        self.art = art
        self.stop = threading.Event()
        self.query = socket.socket()
        self.query.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.query.bind(("127.0.0.1", 0))
        self.query.listen(5)
        self.query.settimeout(0.1)
        self.data = socket.socket()
        self.data.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.data.bind(("127.0.0.1", 0))
        self.data.listen(8)
        self.data.settimeout(0.1)
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    @property
    def query_port(self):
        return self.query.getsockname()[1]

    def close(self):
        self.stop.set()
        self.thread.join(1.0)
        self.query.close()
        self.data.close()

    def _serve(self):
        while not self.stop.is_set():
            try:
                conn, _ = self.query.accept()
            except socket.timeout:
                conn = None
            if conn:
                try:
                    conn.settimeout(1.0)
                    conn.recv(64)
                    conn.sendall(struct.pack(">H", self.data.getsockname()[1]))
                finally:
                    conn.close()
            try:
                conn, _ = self.data.accept()
            except socket.timeout:
                continue
            threading.Thread(target=self._session, args=(conn,), daemon=True).start()

    @staticmethod
    def _recv_message(conn):
        buf = b""
        while True:
            part = conn.recv(4096)
            if not part:
                raise EOFError
            buf += part
            try:
                return DBMessage.parse(buf)
            except Exception:
                if len(buf) > 1024 * 1024:
                    raise

    def _session(self, conn):
        try:
            conn.settimeout(1.5)
            conn.recv(5)
            conn.sendall(b"\0" * 16)
            setup = self._recv_message(conn)
            assert setup["type"] == "setup"
            conn.sendall(DBMessage.build({"transaction_id": 0xFFFFFFFE, "type": "success",
                                          "args": [I(0), I(1)]}))
            request = self._recv_message(conn)
            if request["type"] in ("metadata_request", "track_info_request"):
                conn.sendall(DBMessage.build({"transaction_id": request["transaction_id"],
                                              "type": "success", "args": [I(0), I(5)]}))
                self._recv_message(conn)
                messages = [M("menu_header", []), M("menu_item", title_args(self.title)),
                            M("menu_item", named_args("artist", 7, self.artist, 1)),
                            M("menu_item", named_args("album", 2, "Test Album", 2)),
                            M("menu_item", named_args("duration", 0x0B, None, 210)),
                            M("menu_item", named_args("bpm", 0x0D, None, 12800)),
                            M("menu_item", named_args("key", 0x0F, "Am", 0)),
                            M("menu_footer", [])]
                conn.sendall(ManyDBMessages.build(messages))
            elif request["type"] == "artwork_request":
                conn.sendall(DBMessage.build({"transaction_id": request["transaction_id"],
                                              "type": "artwork",
                                              "args": [I(0), I(1), I(len(self.art)),
                                                       {"type": "binary", "value": self.art}]}))
        finally:
            conn.close()


def I(value):
    return {"type": "int32", "value": int(value)}


def named_args(_name, field_type, text, value):
    args = [I(0), I(value), I(0), {"type": "string", "value": text or ""}, I(0),
            {"type": "string", "value": ""}, I(field_type), I(0), I(0)]
    return args


def title_args(title):
    return [I(0), I(0x7B), I(0), {"type": "string", "value": title}, I(0),
            {"type": "string", "value": ""}, I(4), I(0), I(55)]


def M(kind, args):
    return {"transaction_id": 1, "type": kind, "args": args}


def test_dbserver_metadata_and_artwork_roundtrip(monkeypatch):
    fake = FakeDbServer()
    monkeypatch.setattr(prodjlink_module, "DBServerQueryPort", fake.query_port)
    try:
        hub = DjHub("s", "prodjlink", clock=lambda: 1.0)
        adapter = ProDjLinkAdapter(hub, metadata=False, artwork=False, clock=lambda: 1.0)
        adapter._number = 1
        entry = adapter._fetch_metadata("127.0.0.1", 3, 0x7B, 1)
        assert entry and entry["title"] == "Test Song" and entry["artist"] == "Test Artist"
        assert entry["album"] == "Test Album" and entry["duration"] == 210.0
        assert entry["bpm"] == 128.0 and entry["key"] == "Am"
        fields = metadata_fields(entry)
        assert fields["title"] == "Test Song" and fields["_artwork_id"] == 55
        assert adapter._fetch_artwork("127.0.0.1", 3, 55) == b"\xff\xd8\xff\xe0test"
    finally:
        fake.close()


def test_adapter_thread_end_to_end_with_loopback_db(monkeypatch):
    fake = FakeDbServer(title="Loopback Song", artist="Loopback Artist")
    monkeypatch.setattr(prodjlink_module, "DBServerQueryPort", fake.query_port)
    hub = DjHub("loop", "prodjlink", clock=time.monotonic)
    adapter = ProDjLinkAdapter(hub, ports=(0, 0, 0), discovery_s=0.05,
                               claim_step_s=0.005, clock=time.monotonic)
    sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        adapter.start()
        keep = build_keepalive("CDJ-3000X", 2, "127.0.0.1", b"\x02" * 6)
        sender.sendto(keep, ("127.0.0.1", adapter.ports[0]))
        deadline = time.monotonic() + 2.0
        while not adapter._claimed and time.monotonic() < deadline:
            time.sleep(0.005)
        assert adapter._claimed and adapter._number == 1
        sender.sendto(status_packet(player=2, track_id=101), ("127.0.0.1", adapter.ports[2]))
        found = None
        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline:
            raw = adapter.decorate(hub.snapshot())
            deck = raw["decks"][1]
            if raw["source"]["connected"] and deck["track"]["title"] == "Loopback Song":
                found = (deck, raw)
                break
            time.sleep(0.02)
        assert found is not None, adapter.status()
        deck, raw = found
        assert deck["track"]["artist"] == "Loopback Artist"
        assert deck["loaded"] and deck["playing"]
        assert deck["art"].startswith(b"\xff\xd8")
        frames = normalize(raw["decks"], raw["mixer"], 0)
        follow = FollowSession().update(frames, time.monotonic())
        assert follow.selection.deck_id == 2 and follow.selection.action == "follow"
    finally:
        adapter.stop()
        sender.close()
        fake.close()
