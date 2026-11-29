from types import SimpleNamespace

import pytest

from audio_engine import AudioEngine, AudioState


@pytest.mark.parametrize("source", ["mic", "linein", "system"])
def test_linein_and_mic_share_capture_endpoints_without_loopback(source):
    loopback = SimpleNamespace(name="Speakers USB", isloopback=True)
    microphone = SimpleNamespace(name="Microphone USB", isloopback=False)
    line = SimpleNamespace(name="Line In USB", isloopback=False)
    device = loopback if source == "system" else line
    captured = []
    engine = SimpleNamespace(state=AudioState(), _gen=1,
        _capture_loop=lambda *args: captured.append(args))
    soundcard = SimpleNamespace(all_microphones=lambda **kwargs: [loopback, microphone, line])
    AudioEngine._run(engine, soundcard, source, device.name, False, 48000, 1)
    assert captured == [(device, False, 48000, 1)]
    assert engine.state.device_desc == device.name
    assert not engine.state.error
