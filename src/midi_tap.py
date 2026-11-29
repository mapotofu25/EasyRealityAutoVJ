"""Optional Windows MIDI input. Native device calls stay off the GUI thread."""
from collections import deque
import ctypes
import logging
import sys
import threading
import time


log = logging.getLogger(__name__)


class MidiPress:
    """One event per Note/CC press; releases and repeated held values do not tap."""
    def __init__(self):
        self.down = set()

    def feed(self, packed):
        status, number, value = packed & 255, (packed >> 8) & 127, (packed >> 16) & 127
        kind, channel = status & 240, status & 15
        if kind not in (0x80, 0x90, 0xB0):
            return None
        key = ("cc" if kind == 0xB0 else "note", channel, number)
        pressed = value > 0 and kind != 0x80
        if not pressed:
            self.down.discard(key)
        elif key not in self.down:
            self.down.add(key)
            return key
        return None


class WinMidiInput:
    def __init__(self):
        if sys.platform != "win32":
            raise OSError("Windows MIDI input is unavailable on this platform")
        self.dll = ctypes.WinDLL("winmm")
        self.handle = ctypes.c_void_p()
        self.callback_type = ctypes.WINFUNCTYPE(None, ctypes.c_void_p, ctypes.c_uint,
                                                ctypes.c_size_t, ctypes.c_size_t, ctypes.c_size_t)
        class Caps(ctypes.Structure):
            _fields_ = [("mid", ctypes.c_ushort), ("pid", ctypes.c_ushort),
                        ("version", ctypes.c_uint32), ("name", ctypes.c_wchar * 32),
                        ("support", ctypes.c_uint32)]
        self.Caps = Caps
        self.dll.midiInGetNumDevs.restype = ctypes.c_uint
        self.dll.midiInGetDevCapsW.argtypes = [ctypes.c_size_t, ctypes.POINTER(Caps), ctypes.c_uint]
        self.dll.midiInOpen.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_uint,
                                        self.callback_type, ctypes.c_size_t, ctypes.c_uint]
        for name in ("midiInStart", "midiInStop", "midiInReset", "midiInClose"):
            getattr(self.dll, name).argtypes = [ctypes.c_void_p]
        self._callback = None
        self.error = None

    @staticmethod
    def check(result, operation):
        if result:
            raise OSError(f"{operation}: WinMM error {result}")

    def devices(self):
        result = []
        for index in range(self.dll.midiInGetNumDevs()):
            caps = self.Caps()
            self.check(self.dll.midiInGetDevCapsW(index, ctypes.byref(caps), ctypes.sizeof(caps)), "midiInGetDevCapsW")
            result.append((index, caps.name))
        return result

    def open(self, index, receiver):
        def callback(handle, message, instance, data, stamp):
            # WinMM prohibits multimedia API calls from this callback.
            if message == 0x3C3:  # MIM_DATA: short MIDI message
                receiver(int(data), time.perf_counter())
            elif message == 0x3C5:  # MIM_ERROR
                self.error = f"Invalid MIDI short message: {data:#x}"
        self._callback = self.callback_type(callback)
        self.check(self.dll.midiInOpen(ctypes.byref(self.handle), index, self._callback, 0, 0x30000), "midiInOpen")
        self.check(self.dll.midiInStart(self.handle), "midiInStart")

    def close(self):
        if self.handle.value:
            self.check(self.dll.midiInStop(self.handle), "midiInStop")
            self.check(self.dll.midiInReset(self.handle), "midiInReset")
            self.check(self.dll.midiInClose(self.handle), "midiInClose")
            self.handle = ctypes.c_void_p()
            self._callback = None


# A driver which refuses to close must not outlive its Python callback.
_unclosed_inputs = []


class MidiTapInput:
    def __init__(self, factory=WinMidiInput):
        self.factory = factory
        self.events = deque(maxlen=64)
        self.commands = deque(maxlen=8)
        self.stop_event = threading.Event()
        self.thread = None
        self.binding = None
        self.learning = False
        self.presses = MidiPress()
        self.accepting = False

    def command(self, kind, value=None):
        if self.stop_event.is_set():
            return
        self.commands.append((kind, value))
        if self.thread is None:
            self.thread = threading.Thread(target=self._run, name="MIDI tap input", daemon=True)
            self.thread.start()

    def _receive(self, packed, at):
        if not self.accepting:
            return
        key = self.presses.feed(packed)
        if key is not None and self.learning:
            self.learning = False
            self.binding = key
            self.events.append(("learned", key))
        elif key is not None and key == self.binding:
            self.events.append(("tap", at))

    def _run(self):
        backend = None
        try:
            backend = self.factory()
            error_at = -float("inf")
            while not self.stop_event.wait(.01):
                error = getattr(backend, "error", None)
                if error and time.perf_counter()-error_at >= 5:
                    error_at = time.perf_counter()
                    backend.error = None
                    log.warning("MIDI input: %s", error)
                    self.events.append(("error", error))
                if not self.commands:
                    continue
                kind, value = self.commands.popleft()
                try:
                    if kind == "scan":
                        self.events.append(("devices", backend.devices()))
                    elif kind == "select":
                        self.accepting = False
                        backend.close()
                        self.learning = False
                        self.presses = MidiPress()
                        if value is not None:
                            index, name = value
                            if not isinstance(index, int) or not isinstance(name, str):
                                raise ValueError("Invalid MIDI device selection")
                            devices = backend.devices()
                            if (index, name) not in devices:
                                matches = [item for item in devices if item[1] == name]
                                if len(matches) != 1:
                                    raise OSError(f"MIDI device unavailable: {name}")
                                index, name = matches[0]
                            backend.open(index, self._receive)
                            self.accepting = True
                            self.events.append(("connected", name))
                    elif kind == "bind":
                        binding = tuple(value) if value else None
                        if binding is not None and (len(binding) != 3 or binding[0] not in ("note", "cc")
                                or not isinstance(binding[1], int) or not 0 <= binding[1] < 16
                                or not isinstance(binding[2], int) or not 0 <= binding[2] < 128):
                            raise ValueError("Invalid MIDI tap binding")
                        self.binding = binding
                    elif kind == "learn":
                        self.presses = MidiPress()
                        self.learning = bool(value)
                except (OSError, TypeError, ValueError) as exc:
                    log.warning("MIDI tap %s %r failed: %s", kind, value, exc)
                    self.events.append(("error", str(exc)))
        except OSError as exc:
            log.warning("MIDI tap input unavailable: %s", exc)
            self.events.append(("error", str(exc)))
        finally:
            if backend is not None:
                try:
                    backend.close()
                except OSError as exc:
                    _unclosed_inputs.append(backend)
                    log.error("MIDI driver did not close; retaining callback until process exit: %s", exc)

    def drain(self):
        result = []
        while self.events:
            result.append(self.events.popleft())
        return result

    def stop(self, timeout=.5):
        self.accepting = False
        self.stop_event.set()
        if self.thread is not None:
            self.thread.join(timeout)
            if self.thread.is_alive():
                log.warning("MIDI driver is still exiting after %.1fs", timeout)
                return False
        return True
