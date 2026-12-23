"""Spout readback buffers must never overwrite a frame the consumer still holds."""
from PySide6.QtGui import QImage
from gpu_stage_mgl import SceneStage


def test_pipeline_reuses_four_buffers_and_preserves_old_frames():
    stage = SceneStage.__new__(SceneStage)
    held = []
    handles = []
    for n in range(13):
        img = stage._readback_image(8, 6, QImage.Format_RGB32, "screen")
        handles.append(id(img))
        img.bits()[:] = bytes([n, 0, 0, 255]) * 48
        held.append(QImage(img))
    assert len(set(handles)) == 4
    assert [im.pixel(7, 5) for im in held] == [0xff000000 + n for n in range(13)]
    stage._readback_image(8, 6, QImage.Format_ARGB32_Premultiplied, "screen")
    assert len(stage._readback_pool) == 1
    stage._readback_image(12, 2, QImage.Format_ARGB32_Premultiplied, "screen")
    assert len(stage._readback_pool) == 1


def test_no_pool_on_large_or_non_pipeline_output():
    stage = SceneStage.__new__(SceneStage)
    for width, height, key in ((1920, 1080, None), (2048, 1025, "screen")):
        stage._readback_image(12, 12, QImage.Format_RGB32, "screen")
        stage._readback_image(width, height, QImage.Format_RGB32, key)
        assert not stage._readback_pool
