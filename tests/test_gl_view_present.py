from types import SimpleNamespace

from PySide6.QtGui import QImage

from gl_view import GLTextureView


def test_set_frame_presents_immediately_when_visible():
    calls = []
    host = SimpleNamespace(_img=None, _lut=None, _flash=0.0, _scene=None,
                           isVisible=lambda: True, update=lambda: calls.append(1))
    image = QImage(8, 8, QImage.Format_ARGB32_Premultiplied)
    GLTextureView.set_frame(host, image)
    assert host._img is image
    assert calls == [1]
    GLTextureView.set_scene(host, {"layers": []})
    assert calls == [1, 1]


def test_set_frame_before_showing_does_not_update():
    calls = []
    host = SimpleNamespace(_img=None, _lut=None, _flash=0.0, _scene=None,
                           isVisible=lambda: False, update=lambda: calls.append(1))
    GLTextureView.set_frame(host, QImage(8, 8, QImage.Format_ARGB32_Premultiplied))
    assert calls == []
