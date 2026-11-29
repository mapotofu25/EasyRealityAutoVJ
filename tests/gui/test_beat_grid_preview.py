from types import SimpleNamespace

import pytest
from PySide6.QtGui import QImage

from i18n import lang, set_lang
from panels import PreviewPanel
from ui_main import MainWindow


pytestmark = pytest.mark.gui


@pytest.mark.parametrize("language", ["zh", "en"])
def test_preview_consumes_each_beat_without_waiting_for_status_tick(language, qtbot, tmp_path):
    previous = lang()
    set_lang(language)
    snapshot = {"grid_view": (0, 4)}
    host = SimpleNamespace(cfg={"ui": {"preview": {"on": True}}},
                           engine=SimpleNamespace(ui_snapshot=lambda: snapshot, running=True))
    panel = PreviewPanel(host)
    import i18n
    i18n.retranslate(panel)
    qtbot.addWidget(panel)
    host.preview_panel = panel
    panel.resize(600, 400)
    panel.show()
    frame = QImage(320, 180, QImage.Format_RGB32)
    frame.fill(0xff101010)
    try:
        observed = []
        # At 300 BPM a beat lasts .2s; the engine publishes its cheap snapshot at 10Hz.
        for tick in range(80):
            snapshot["grid_view"] = ((tick // 2) % 4, 4)
            MainWindow._update_preview(host, frame)
            qtbot.wait(1)
            idx = panel.beatbar._idx
            if not observed or observed[-1] != idx:
                observed.append(idx)
        assert observed == [0, 1, 2, 3] * 10
        assert panel.beatbar.isVisible()
        panel.grab().save(str(tmp_path / f"beat-grid-{language}.png"))
        snapshot["grid_view"] = None
        MainWindow._update_preview(host, frame)
        assert not panel.beatbar.isVisible()
    finally:
        set_lang(previous)
