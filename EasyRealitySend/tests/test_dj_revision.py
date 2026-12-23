import base64
import time

from dj.artwork import CoverSender, thumbnail
from dj.hub import DjHub
from dj.transport import DjTx, pack, unpack


def test_deck_revision_and_validity():
    h = DjHub("s", "djay")
    h.set_deck(1, placeholder=True, fader=1.0, filter=0.5)
    h.set_deck(1, loaded=True, playing=True, track={"title": "A"})
    d = h.snapshot()["decks"][0]
    assert not d["valid"]["fader"] and not d["valid"]["filter"]
    assert not h.snapshot()["mix"]["audible"]
    h.set_deck(1, track={"title": "A"}, filter=0.0, fader=1.0, pos=1.0)
    old = h.snapshot()["decks"][0]
    assert old["valid"]["filter"] and old["revision"] == d["revision"]
    h.set_deck(1, track={"title": "B"})
    state = h.snapshot()
    new = state["decks"][0]
    assert new["revision"] > old["revision"] and not new["valid"]["pos"]
    tx = DjTx()
    sent = []
    tx._send = lambda kind, data, now: sent.append((kind, data))
    tx._send_state(state, 1)
    tx._send_text(state, 1)
    tx._send_fx(state, 1)
    assert sent[0][1]["deck"]["revision"] == sent[5][1]["revision"] == sent[6][1]["revision"]
    h.reset_deck(1)
    assert h.snapshot()["decks"][0]["revision"] > new["revision"]


def test_art_roundtrip_expires_on_unload(tmp_path):
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QImage
    image = QImage(256, 128, QImage.Format_RGB32)
    image.fill(0xFF123456)
    out = QBuffer()
    out.open(QIODevice.WriteOnly)
    assert image.save(out, "PNG")
    raw = bytes(out.data())
    picture = bytes(28) + len(raw).to_bytes(4, "big") + raw
    path = tmp_path / "sample.flac"
    path.write_bytes(b"fLaC\x86" + len(picture).to_bytes(3, "big") + picture)
    data = thumbnail(path)
    assert QImage.fromData(base64.b64decode(data)).width() == 96
    h = DjHub("s", "virtualdj")
    h.set_deck(1, loaded=True, track={"path": str(path)})
    art = CoverSender()
    packets = []

    def send(kind, payload, now):
        packet = unpack(pack(kind, len(packets), now, payload))
        assert packet["kind"] == "art"
        packets.append(packet["payload"])

    try:
        for i in range(100):
            art.tick(h.snapshot(), i / 30, send)
            if packets and len(packets) == packets[0]["count"]:
                break
            time.sleep(0.005)
        assert "".join(p["data"] for p in packets) == data
        packets.clear()
        art.tick(h.snapshot(), 4.0, send)
        h.reset_deck(1)
        art.tick(h.snapshot(), 14.0, send)
        assert not packets
    finally:
        art.stop()


def test_md5_text_and_replacement(tmp_path):
    import hashlib
    from dj.artwork import _local_audio
    path = tmp_path / "demo.wav"
    path.write_bytes(b"test audio content")
    assert _local_audio(r"\\machine\share\music.mp3") is None
    assert _local_audio("https://example.com/music.wav") is None
    assert _local_audio(tmp_path / "nonexistent.txt") is None
    hub = DjHub("s", "virtualdj")
    hub.set_deck(1, loaded=True, track={"title": "test", "path": str(path), "album": "丙" * 700})
    art = CoverSender()
    tx = DjTx()
    tx._art = art
    packets = []
    tx._send = lambda kind, data, now: packets.append(unpack(pack(kind, 1, now, data)))
    try:
        state = hub.snapshot()
        art.tick(state, 1, tx._send)
        for _ in range(100):
            if art.content_id(state["decks"][0]):
                break
            time.sleep(0.005)
        tx._send_text(state, 2)
        track = packets[-1]["payload"]["track"]
        assert track["file_md5"] == hashlib.md5(path.read_bytes()).hexdigest()
        assert track["title"] == "test" and "album" not in track
        assert "file_md5" not in state["decks"][0]["track"]
        hub.set_deck(1, track={"title": "next"})
        assert art.content_id(hub.snapshot()["decks"][0]) is None
    finally:
        art.stop()
