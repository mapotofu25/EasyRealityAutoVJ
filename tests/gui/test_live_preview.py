from types import SimpleNamespace
from pathlib import Path
import threading
import time

import av
import numpy as np
import pytest
from PySide6.QtCore import QPoint
from PySide6.QtGui import QIcon

from live_preview import LivePreview
from preview_hover import PreviewHoverCard

pytestmark = pytest.mark.gui


@pytest.fixture
def make_video(tmp_path):
    def make(name="video.mkv", green=False):
        path = tmp_path / name
        with av.open(str(path), "w") as container:
            stream = container.add_stream("ffv1", rate=12)
            stream.width, stream.height, stream.pix_fmt = 64, 40, "bgra"
            for index in range(12):
                pixels = np.zeros((40, 64, 4), dtype=np.uint8)
                pixels[:, :, 1 if green else 0] = 30 + index * 15
                pixels[:, :, 3] = 100
                frame = av.VideoFrame.from_ndarray(pixels, format="rgba")
                for packet in stream.encode(frame):
                    container.mux(packet)
            for packet in stream.encode():
                container.mux(packet)
        return path
    return make


def next_frame(decoder, qtbot):
    received = []

    def poll():
        result = decoder.take_frame()
        if result:
            received.append(result)
        return bool(received)

    qtbot.waitUntil(poll, timeout=4000)
    return received[0]


def test_real_frames_advance_loop_keep_alpha_and_release(make_video, qtbot):
    decoder = LivePreview()
    try:
        token = decoder.request(make_video())
        first = next_frame(decoder, qtbot)
        assert first[0] == token
        assert first[1].pixelColor(0, 0).alpha() == 100
        colors = [first[1].pixelColor(0, 0).red()]
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            colors.append(next_frame(decoder, qtbot)[1].pixelColor(0, 0).red())
            if any(b < a for a, b in zip(colors, colors[1:])):
                break
        assert max(colors) > min(colors)
        assert any(b < a for a, b in zip(colors, colors[1:])), colors
        decoder.request()
        qtbot.waitUntil(lambda: decoder.idle, timeout=2000)
        assert decoder.take_frame() is None
    finally:
        assert decoder.close()


def test_latest_request_wins_and_invalid_input_recovers(make_video, tmp_path, qtbot):
    decoder = LivePreview()
    try:
        decoder.request(tmp_path / "missing.mov")
        qtbot.waitUntil(lambda: decoder.idle)
        first, second = make_video("red.mkv"), make_video("green.mkv", green=True)
        decoder.request(first)
        next_frame(decoder, qtbot)
        decoder.request(first)
        token = decoder.request(second)
        received, image = next_frame(decoder, qtbot)
        assert received == token
        assert image.pixelColor(0, 0).green() >= 30
        assert image.pixelColor(0, 0).red() == 0
        # A slow consumer retains just one frame, never a signal queue.
        qtbot.wait(250)
        assert decoder.take_frame() is not None
        assert decoder.take_frame() is None
    finally:
        assert decoder.close()


def test_hover_widget_uses_proxy_and_cancels_on_hide(make_video, qtbot, tmp_path):
    path = make_video()
    item = SimpleNamespace(path=str(tmp_path / "original-not-opened.mov"), kind="video",
                           playback_path=lambda: str(path), icon_cached=lambda *args: QIcon())
    card = PreviewHoverCard()
    qtbot.addWidget(card)
    try:
        card.show_for(item, "clip", QPoint(20, 20))
        qtbot.waitUntil(lambda: not card.pic.pixmap().isNull(), timeout=4000)
        first = card.pic.pixmap().toImage().pixelColor(0, 0).red()
        qtbot.waitUntil(lambda: card.pic.pixmap().toImage().pixelColor(0, 0).red() != first)
        card.hide()
        qtbot.waitUntil(lambda: card._decoder.idle)
        assert not card.timer.isActive()
        item.kind = "image"
        card.show_for(item, "static", QPoint(20, 20))
        assert card._decoder.idle and not card.timer.isActive()
    finally:
        assert card.shutdown()


def test_hover_card_recovers_after_decoder_thread_dies(make_video, qtbot, tmp_path):
    """扫描等重负载把解码线程弄死后，悬停下一帧/下一个素材必须能重新起播。

    2026-12-01 用户反馈「扫完之后悬停预览卡在一张缩略图上，要重启软件才恢复」：
    旧 LivePreview 的 `_thread` 从不重置，线程一死本进程内所有悬停都拿不到帧。
    """
    path = make_video()
    item = SimpleNamespace(path=str(tmp_path / "original-not-opened.mov"), kind="video",
                           playback_path=lambda: str(path), icon_cached=lambda *args: QIcon())
    card = PreviewHoverCard()
    qtbot.addWidget(card)
    try:
        card.show_for(item, "clip", QPoint(20, 20))
        qtbot.waitUntil(lambda: not card.pic.pixmap().isNull(), timeout=4000)
        # 造出「线程已退出但对象引用还在」的旧状态
        dead = threading.Thread(target=lambda: None, name="hover-preview-dead")
        dead.start()
        dead.join()
        card._decoder._thread = dead
        card.hide_card()
        card.show_for(item, "clip", QPoint(20, 20))
        first = card.pic.pixmap().toImage().pixelColor(0, 0).red()
        qtbot.waitUntil(
            lambda: card.pic.pixmap().toImage().pixelColor(0, 0).red() != first,
            timeout=4000)
        assert card._decoder.stats()["thread_alive"] is True
    finally:
        assert card.shutdown()


@pytest.mark.parametrize("corrupt_cache", [False, True])
def test_project_thumbnail_backfill_restores_without_decode(tmp_path, monkeypatch, qtbot, corrupt_cache):
    from concurrent.futures import ThreadPoolExecutor
    from PIL import Image
    import media_manager as mm
    from asset_metadata import write_metadata
    from thumbnail_cache import cache_path, collect

    source = tmp_path / "collected.mov"
    source.write_bytes(b"video fixture; decoding this must fail")
    old_root, new_root = tmp_path / "a", tmp_path / "b"
    old_cache = cache_path(str(source), source.stat().st_mtime, old_root / "thumbs")
    old_cache.parent.mkdir(parents=True)
    Image.new("RGB", (80, 50), (10, 30, 90)).save(old_cache)
    write_metadata(source, {"clip_scanned": True, "dyn_tag_ver": 9},
                   kind="video", algorithm_version="dynamic-9", attachments=collect(source, old_root))
    monkeypatch.setattr(mm, "THUMB_DIR", str(new_root / "thumbs"))
    monkeypatch.setattr(mm, "app_base_dir", lambda: str(new_root))

    def reject_decode(*args):
        pytest.fail("Existing companion thumbnail should prevent media decode")

    monkeypatch.setattr(mm, "_av_probe_alpha", reject_decode)
    item = mm.MediaItem(str(source))
    if corrupt_cache:
        Path(item.thumb).parent.mkdir(parents=True)
        Path(item.thumb).write_bytes(b"broken cache; reuse companion before decoding")
        item._thumbnail_companion_checked = True
    else:
        assert item.ensure_thumbnail() == ""  # GUI never hashes/extracts/decodes.
    with ThreadPoolExecutor(max_workers=1) as executor:
        restored = executor.submit(item.ensure_thumbnail).result(timeout=5)
    assert restored == item.thumb
    assert (new_root / "thumbs").is_dir()
