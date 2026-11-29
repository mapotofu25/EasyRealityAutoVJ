import threading
import time

import pytest

from midi_tap import MidiPress, MidiTapInput, WinMidiInput


def message(status, number, value):
    return status | (number << 8) | (value << 16)


@pytest.mark.parametrize("press,release,key", [
    (message(0x92, 36, 100), message(0x82, 36, 40), ("note", 2, 36)),
    (message(0x90, 40, 127), message(0x90, 40, 0), ("note", 0, 40)),
    (message(0xB5, 7, 1), message(0xB5, 7, 0), ("cc", 5, 7)),
    (message(0xB5, 7, 127), message(0xB5, 7, 0), ("cc", 5, 7))])
def test_midi_one_tap_per_press(press, release, key):
    decoder = MidiPress()
    assert decoder.feed(press) == key
    assert decoder.feed(press) is None
    assert decoder.feed(release) is None
    assert decoder.feed(press) == key
    assert decoder.feed(0xF8) is None


def wait_for(service, kind):
    deadline = time.monotonic()+2
    result = []
    while time.monotonic() < deadline:
        result.extend(service.drain())
        if any(event[0] == kind for event in result):
            return result
        time.sleep(.01)
    raise AssertionError(f"Missing MIDI event {kind}: {result}")


class Backend:
    def __init__(self):
        self.calls = []
        self.receiver = None

    def devices(self):
        self.calls.append(("devices", threading.get_ident()))
        return [(1, "Test controller")]

    def open(self, index, receiver):
        self.calls.append(("open", threading.get_ident()))
        self.receiver = receiver

    def close(self):
        self.calls.append(("close", threading.get_ident()))


def test_device_calls_background_learning_binding_and_bounded_messages():
    backend = Backend()
    service = MidiTapInput(lambda: backend)
    service.command("scan")
    assert ("devices", [(1, "Test controller")]) in wait_for(service, "devices")
    service.command("select", (0, "Test controller"))  # Unique name survives index changes.
    wait_for(service, "connected")
    service.command("learn", True)
    deadline = time.monotonic()+2
    while not service.learning and time.monotonic() < deadline:
        time.sleep(.01)
    backend.receiver(message(0x90, 36, 127), 100.)
    assert wait_for(service, "learned") == [("learned", ("note", 0, 36))]
    backend.receiver(message(0x80, 36, 0), 100.1)
    backend.receiver(message(0x90, 37, 127), 100.2)
    backend.receiver(message(0x90, 36, 127), 100.5)
    assert service.drain() == [("tap", 100.5)]
    for index in range(200):
        backend.receiver(message(0x80, 36, 0), 101.+index)
        backend.receiver(message(0x90, 36, 127), 101.+index)
    assert len(service.drain()) == 64
    assert service.stop()
    assert all(ident != threading.get_ident() for _, ident in backend.calls)


def test_missing_device_reports_context_and_stops_cleanly():
    service = MidiTapInput(Backend)
    service.command("select", (0, "Missing controller"))
    assert "Missing controller" in wait_for(service, "error")[-1][1]
    assert service.stop()


def test_actual_windows_enumeration_accepts_no_hardware():
    backend = WinMidiInput()
    assert all(isinstance(name, str) for _, name in backend.devices())
    backend.close()


def test_winmm_callback_and_native_handle_lifecycle(monkeypatch):
    import ctypes
    from types import SimpleNamespace
    calls = []
    callbacks = []

    def open_input(pointer, index, callback, instance, flags):
        ctypes.cast(pointer, ctypes.POINTER(ctypes.c_void_p)).contents.value = 456
        calls.append(("open", index, flags))
        callbacks.append(callback)
        return 0

    def operation(name):
        def call(handle):
            assert handle.value == 456
            calls.append((name,))
            return 0
        return call

    dll = SimpleNamespace(midiInGetNumDevs=lambda: 0, midiInGetDevCapsW=lambda *args: 0,
                          midiInOpen=open_input, **{"midiIn"+name: operation(name)
                          for name in ("Start", "Stop", "Reset", "Close")})
    monkeypatch.setattr(ctypes, "WinDLL", lambda name: dll)
    backend = WinMidiInput()
    received = []
    backend.open(2, lambda data, at: received.append((data, at)))
    packed = message(0x90, 36, 127)
    callbacks[0](456, 0x3C3, 0, packed, 300)
    assert len(received) == 1 and received[0][0] == packed
    assert received[0][1] > 0
    callbacks[0](456, 0x3C5, 0, packed, 300)
    assert "Invalid MIDI" in backend.error
    backend.close()
    assert calls == [("open", 2, 0x30000), ("Start",), ("Stop",), ("Reset",), ("Close",)]
    assert backend.handle.value is None and backend._callback is None


def test_driver_exit_wait_has_an_upper_bound():
    entered, release = threading.Event(), threading.Event()
    backend = Backend()
    def close():
        entered.set()
        release.wait(2)
    backend.close = close
    service = MidiTapInput(lambda: backend)
    service.command("scan")
    wait_for(service, "devices")
    try:
        assert not service.stop(.02)
        assert entered.wait(.2)
    finally:
        release.set()
        assert service.stop(1)
