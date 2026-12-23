"""LAN1 receive tests. All datagrams stay in memory."""
from pathlib import Path
import runpy

import numpy as np
import pytest

import lan_audio as la
from lan_audio_recv import LanDevice, STREAM_GAP_SEC, decode_data

A, B = ("192.168.5.10", 47811), ("192.168.5.11", 47811)


def data(seq=1, value=.25, sr=48000, ch=2, n=1, kind=la.TYPE_DATA, qpc=0):
    payload = np.full((n, ch), value, dtype="<f4").tobytes()
    return la.pack(kind, seq, ch, sr, n, qpc, payload)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(la, "local_ipv4_all", lambda: ["192.168.5.99"])
    monkeypatch.delenv("AUTOVJ_LAN_ALLOW_SELF", raising=False)


@pytest.mark.parametrize("packet", [
    b"", data()[:23], data()[:-1], data()+b"x", b"LAN2"+data()[4:],
    data(kind=la.TYPE_HELLO), data(kind=la.TYPE_BYE), data(kind=4),
    data(sr=0), data(sr=4294967295), data(ch=0), data(n=0),
    data(n=la.MAX_PAYLOAD+1), data(value=np.nan), data(value=np.inf),
])
def test_invalid_data_cannot_connect_or_change_stream(packet):
    assert decode_data(packet) is None
    rx = LanDevice()
    rx._receive_data(packet, B, 1.)
    assert not rx.peer and not rx.samplerate and not rx.stats.packets
    rx._receive_data(data(), A, 2.)
    rx._receive_data(packet, B, 3.)
    assert rx.peer == "192.168.5.10:47811" and rx.samplerate == 48000
    assert (rx.stats.packets, rx.stats.last_rx, rx.stats.resets) == (1, 2., 0)
    assert rx._rec.depth() == 1


@pytest.mark.parametrize("source", [B, (A[0], 61000)])
def test_first_source_keeps_buffer_until_gap(source):
    rx = LanDevice()
    rx._receive_data(data(qpc=10), A, 1.)
    rx._receive_data(data(2, .5), source, 1.1)
    assert rx._rec.depth() == 1 and rx.stats.packets == 1
    rx._receive_data(data(100, .75), source, 1. + STREAM_GAP_SEC + .01)
    assert rx.stats.lost == 0 and rx.stats.resets == 1
    assert rx.peer == "%s:%d" % source and rx.drain_qpc() == 0
    np.testing.assert_array_equal(rx._rec.record(1), [[.75, .75]])


def test_explicit_ip_self_and_unreachable_filters():
    rx = LanDevice(peer_hint=A[0]+":47811")
    rx._receive_data(data(), ("192.168.5.99", 1), 1.)
    rx._receive_data(data(), B, 1.1)
    rx._receive_data(data(), (A[0], 50000), 1.2)
    rx._receive_data(data(), B, 4.)
    assert rx.stats.packets == 1 and rx._hint_rejects == 2
    assert rx.peer == A[0]+":50000"
    other = LanDevice()
    other._receive_data(data(), ("198.18.0.1", 1234), 1.)
    assert not other.peer and other._unreach_rejects == 1


def test_rate_change_resets_buffer_and_reuses_recorder():
    rx = LanDevice()
    recorder = rx.recorder()
    rx._receive_data(data(), A, 1.)
    rx._receive_data(data(value=.5, sr=44100), A, 1.1)
    assert rx.recorder() is recorder and recorder.samplerate == 44100
    assert recorder.depth() == 1 and rx.stats.resets == 1
    np.testing.assert_array_equal(recorder.record(1), [[.5, .5]])


def test_duplicates_wrap_and_gap():
    rx = LanDevice()
    for i, seq in enumerate([65535, 0, 0, 2]):
        rx._receive_data(data(seq), A, 1. + i * .01)
    assert (rx.stats.packets, rx.stats.lost, rx._rec.depth()) == (3, 1, 3)
    rx._receive_data(data(2), A, 3.)
    assert rx.stats.resets == 1 and rx._rec.depth() == 1


@pytest.mark.parametrize("ch", [1, 2, 6])
def test_legacy_pcm_channels(ch):
    payload = np.arange(3 * ch, dtype="<f4").reshape(3, ch)
    _, samples = decode_data(la.pack(la.TYPE_DATA, 23, ch, 48000, 3, 0, payload.tobytes()))
    np.testing.assert_array_equal(samples, payload[:, [0, min(1, ch-1)]])


def test_external_sender_loop_in_memory():
    suite = Path(__file__).resolve().parents[3]
    sources = list((suite / "ersnd").glob("*/src/lan_audio.py"))
    if not sources:
        pytest.skip("SND source unavailable")
    snd = runpy.run_path(str(sources[0]))
    rx = LanDevice()
    valid = snd["pack"](snd["TYPE_DATA"], 17, 2, 48000, 1, 0,
                        np.array([.5, -.25], dtype="<f4").tobytes())
    packets = [(valid[:-1], B), (valid, A), (data(18), B)]

    class MemorySocket:
        def recvfrom(self, size):
            if len(packets) == 1:
                rx._stop.set()
            return packets.pop(0)

    rx._sock = MemorySocket()
    rx._rx_loop()
    assert rx.stats.packets == 1 and rx.stats.last_seq == 17
    np.testing.assert_array_equal(rx._rec.record(1), [[.5, -.25]])
