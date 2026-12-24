import numpy as np
import pytest
from dj_filter import filter_pool
from engine import AutoVJEngine
import postprocess
from test_dj_postfx import host, snapshot


@pytest.mark.parametrize("mode,enabled", [("manual", True), ("auto", True), ("auto", False)])
def test_overlay_independent_of_postfx_and_old_filter(mode, enabled):
    h = host()
    cfg = h.cfg["postfx"]
    cfg.update(mode=mode, enabled=enabled, dj_filter_right="spectrum")
    cfg["effects"]["spectrum"].update(on=True, level=65)
    spectrum = [.8]*24
    plan = AutoVJEngine._prepare_postfx(h, dict(snapshot(), dj_has_audio=True, spectrum=spectrum))
    assert plan["filter_override"] is None
    frame = np.zeros((120, 200, 3), dtype=np.uint8)
    out, changed = postprocess.postfx_effects_bgr(None, frame.copy(), **plan)
    assert changed and out.any()
    np.testing.assert_array_equal(out, postprocess.fx_spectrum(frame, .65, spectrum))


def test_legacy_full_pool_only():
    supported = postprocess._FX
    old = [k for k in supported if k != "mirror"]
    assert set(filter_pool(old, supported)) == set(supported) - {"spectrum"}
    assert filter_pool(["spectrum", "bloom"], supported) == ("bloom",)


@pytest.mark.parametrize("width", [1, 10, 11])
def test_full_mirror_preserves_center(width):
    frame = np.arange(3*width, dtype=np.uint8).reshape(1, width, 3)
    out = postprocess.fx_mirror(frame, 1)
    np.testing.assert_array_equal(out, out[:, ::-1])
    np.testing.assert_array_equal(out[:, :(width+1)//2], frame[:, :(width+1)//2])

