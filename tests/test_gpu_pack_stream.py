"""Pixel pack reads must deliver each ready image exactly once."""
import numpy as np
from test_gpu_pipeline import stage, image, scene, pixels


def test_readback_pipeline_uses_previous_pixels_and_resets_on_blackout(stage):
    def make(v):
        frame = image(np.full((48,64,4),(v,0,0,255),np.uint8))
        return scene(frame, sid="test", pipeline="Spout")
    assert stage.compose(make(11)) is None
    assert stage.available
    assert np.all(pixels(stage.compose(make(22)))[:,:,0]==11)
    assert np.all(pixels(stage.compose(make(33)))[:,:,0]==22)
    black = make(44)
    black["blackout"] = True
    assert np.all(pixels(stage.compose(black))[:,:,:3]==0)
    assert stage.compose(make(55)) is None
    assert np.all(pixels(stage.compose(make(66)))[:,:,0]==55)
    assert np.all(pixels(stage.compose(dict(make(77),pipeline=None)))[:,:,0]==77)
    assert stage.compose(make(88)) is None
    assert stage.compose(dict(make(99),out_w=128)) is None
    assert np.all(pixels(stage.compose(dict(make(100),out_w=128)))[:,:,0]==99)


def test_readback_driver_fallback_is_synchronous(stage):
    class Fbo:
        def read_into(self, dest, **kw):
            if not isinstance(dest,bytearray):
                raise RuntimeError("unsupported")
            dest[:] = b"abcd"
    target = bytearray(4)
    assert stage._read_pixels(Fbo(),target,"example")
    assert target==b"abcd" and stage._pack_disabled
    assert not stage._pack_buffers
