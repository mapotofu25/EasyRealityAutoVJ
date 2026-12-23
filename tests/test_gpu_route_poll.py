"""Preserve full frames for real consumers and avoid duplicate shared reads."""
from types import SimpleNamespace

from engine import AutoVJEngine
from media_manager import MediaItem
from tags_def import DYNAMIC_FLICKER, DYNAMIC_HIGH, DYNAMIC_LOW
from test_split_screen_routes import _render_tick_host, image, plan, route_host, fake_spout


def test_one_snapshot_for_preview_and_split_output():
    reads = []

    def client(sid):
        def poll(pooled=False):
            reads.append(sid)
            return {sid: image()}
        return SimpleNamespace(poll_route_frames=poll, poll_thumbs=lambda: {})

    logo = fake_spout()
    host = route_host(
        _out_cfg=plan(), running=True, _render_active=True, _render_client=None,
        _render_clients={sid: client(sid) for sid in ("main", "dj")},
        _render_route_frames={}, _out_snap_token=object(), _direct_route_ids={"dj"},
        _route_state={}, _route_senders={"logo": {"spout": logo}},
        _rate_spout=0, _stage_spout_sids={"main", "dj"}, _display_route_ids=set(),
        _route_thumb_consumers=False)
    AutoVJEngine._publish_render_preview(host)
    AutoVJEngine._send_multi_routes(host)
    assert reads == ["main"]
    assert len(logo.frames) == 1
    host._out_snap_token = object()
    host._display_route_ids = {"dj"}
    AutoVJEngine._publish_render_preview(host)
    AutoVJEngine._send_multi_routes(host)
    assert reads == ["main", "main", "dj"]
    assert "dj" in host._display_frames


def test_direct_sender_becomes_a_split_source(monkeypatch):
    cfg = plan()
    host = _render_tick_host(monkeypatch, cfg, [], _stage_spout_sids={"main", "dj"})
    assert AutoVJEngine._render_proc_tick(host, {})
    assert host._direct_route_ids == {"dj"}
    cfg["screens"][2]["source_id"] = "dj"
    assert AutoVJEngine._render_proc_tick(host, {})
    assert not host._direct_route_ids


def test_effective_tag_cache_sees_mutations_and_never_shares_a_list():
    item = MediaItem.__new__(MediaItem)
    item.tags, item.manual_tags, item.disabled_tags = [DYNAMIC_LOW], [], []
    item.all_tags().clear()
    assert item.all_tags() == [DYNAMIC_LOW]
    item.manual_tags.append(DYNAMIC_FLICKER)
    effective = set(item.all_tags())
    assert effective == {DYNAMIC_LOW, DYNAMIC_FLICKER}
    assert DYNAMIC_HIGH not in effective
    item.disabled_tags.append(DYNAMIC_FLICKER)
    assert item.all_tags() == [DYNAMIC_LOW]


def test_preview_reuses_readback_without_flipping_or_touching_alpha():
    from gpu_render_proc import _preview_image
    from PySide6.QtGui import QImage
    src = QImage(16, 8, QImage.Format_ARGB32_Premultiplied)
    src.fill(0xff0000ff)
    for x in range(16):
        for y in range(4):
            src.setPixel(x, y, 0x80700000)
    raw = bytes(src.constBits())
    for frame in (src, (raw, 16, 8)):
        thumb = _preview_image(None, frame, 8, 4)
        assert thumb.pixel(3, 0) == 0x80700000
        assert thumb.pixel(3, 3) == 0xff0000ff
    assert bytes(src.constBits()) == raw
    stage = SimpleNamespace(read_image=lambda w, h: (w, h))
    assert _preview_image(stage, None, 40, 20) == (40, 20)


def test_prewarm_snapshot_invalidates_on_edit_presence_and_forced_refresh():
    from engine import _match_candidates
    from threading import Event
    engine = SimpleNamespace(library={"a": object()}, _auto_pool_revision=0,
                             _auto_pool_refresh=Event(),
                             _media_availability=SimpleNamespace(revision=0))
    cache = _match_candidates(engine)
    cache["bg"] = [1]
    assert _match_candidates(engine) is cache
    engine._auto_pool_refresh.set()
    assert _match_candidates(engine) == {}
    engine._auto_pool_refresh.clear()
    engine._auto_pool_revision += 1
    assert _match_candidates(engine) == {}
    _match_candidates(engine)["fg"] = [2]
    engine._media_availability.revision += 1
    assert _match_candidates(engine) == {}
    _match_candidates(engine)["fg"] = [3]
    assert _match_candidates(engine, force=True) == {}


def test_slow_tick_defers_only_one_card_refresh(monkeypatch):
    from time import perf_counter
    submitted = []
    host = _render_tick_host(monkeypatch, plan(), submitted,
                             _last_tick_start=perf_counter() - 1,
                             _route_thumb_consumers=True, _thumbs_due=lambda: True,
                             _thumb_target_size=lambda w, h: (160, 90))
    assert AutoVJEngine._render_proc_tick(host, {})
    assert submitted and not any(sc["thumbnail"] for sc in submitted)
    assert any(sc["spout"] for sc in submitted)
    submitted.clear()
    assert AutoVJEngine._render_proc_tick(host, {})
    assert submitted and all(sc["thumbnail"] for sc in submitted)


def test_gpu_mapping_reuse_drops_pixels_before_ack_and_expires():
    from gpu_frame_transport import InputBuffers
    from gpu_render_proc import _ShmImages
    producer, reader = InputBuffers(), _ShmImages()
    meta = dict(tex_w=2, tex_h=2, bgra=True, premul=False)
    try:
        first = producer.write("L", 1, bytes([10]) * 16, meta, 1)
        assert bytes(reader.get(first).constBits()) == bytes([10]) * 16
        mapping = reader._shms[first["buf"]]
        reader.finish_job()
        assert not reader._imgs and not reader._order
        producer.release(1)
        second = producer.write("L", 2, bytes([20]) * 16, meta, 2)
        assert second["buf"] == first["buf"] and first["version"] != second["version"]
        assert bytes(reader.get(second).constBits()) == bytes([20]) * 16
        assert reader._shms[second["buf"]] is mapping
        reader.finish_job()
        producer.release(2)
        for _ in range(3):
            reader.finish_job()
        assert not reader._shms and not reader._last_use
    finally:
        reader.close()
        producer.close()


def test_mapping_budget_and_close():
    from gpu_render_proc import _ShmImages
    reader = _ShmImages()
    closed = []
    for i in range(60):
        reader._shms[i] = SimpleNamespace(size=3 * 1024 * 1024, close=lambda i=i: closed.append(i))
        reader._last_use[i] = 0
    reader.finish_job()
    assert len(reader._shms) == 32
    reader.close()
    assert sorted(closed) == list(range(60))


def test_ack_releases_only_completed_jobs_even_with_skips():
    from gpu_render_client import GpuRenderClient
    client = GpuRenderClient()
    client._acks = client._ctx.Value("q", 5)
    released = []
    client._inputs = SimpleNamespace(release=released.append)
    client._pending = {2, 5, 7}
    client._drain_acks()
    client._drain_acks()
    assert sorted(released) == [2, 5]
    assert client._pending == {7}
    client._acks.value = 7
    client._drain_acks()
    assert released[-1] == 7 and not client._pending


def test_imported_cue_ids_share_snapshot_and_invalidate_on_wal(tmp_path, monkeypatch):
    import imported_lib
    db = tmp_path / "library.db"
    db.write_bytes(b"db")
    monkeypatch.setattr(imported_lib, "meta_db_path", lambda _: db)
    calls = []
    rows = [dict(sid=1, title="Orbit", artist="A", dur=100),
            dict(sid=2, title="Orbit (VIP)", artist="A", dur=150),
            dict(sid=3, title="Orbit", artist="B")]
    monkeypatch.setattr(imported_lib, "display_rows", lambda base: calls.append(base) or rows)
    host = AutoVJEngine.__new__(AutoVJEngine)
    song = SimpleNamespace(identity=SimpleNamespace(title="orbit", artist="a"))
    assert host._cue_imported_song_ids(song) == {1, 2}
    assert host._cue_imported_meta(2)["duration_sec"] == 150
    assert host._cue_imported_song_ids(song) == {1, 2}
    assert len(calls) == 1
    rows.pop(0)
    (tmp_path / "library.db-wal").write_bytes(b"changed")
    assert host._cue_imported_song_ids(song) == {2}
    assert host._cue_imported_meta(1) is None
    assert len(calls) == 2


def test_local_peer_path_resolution_only_for_matches():
    host = AutoVJEngine.__new__(AutoVJEngine)
    host.cfg = {"cue": {}, "music_meta": {
        "other": {"fp_id": "a"}, "same": {"fp_id": "b"}, "invalid": {"fp_id": "b"}}}
    calls = []
    host._cue_song_id_of = lambda p: calls.append(p) or (7 if p == "same" else -1)
    song = SimpleNamespace(identity=SimpleNamespace(fp_id="b"))
    assert host._cue_peer_song_ids(song) == {7}
    assert calls == ["same", "invalid"]
