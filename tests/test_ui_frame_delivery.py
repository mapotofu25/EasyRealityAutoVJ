"""GUI frame delivery without a live event loop, decoder or output window."""
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ui_main import MainWindow, QThread


def window():
    engine = Mock(_frame_seq=4, running=False)
    out = Mock()
    out.isVisible.return_value = False
    ui = SimpleNamespace(
        engine=engine, out_win=out, out_wins={}, thread=QThread.currentThread,
        _drawn_seq=0, _pending_seq=0, _last_draw_t=0,
        _covered_by_output=lambda: False, _preview_covered=lambda: False,
        _update_preview=Mock(),
    )
    ui._draw_latest_frame = MainWindow._draw_latest_frame.__get__(ui)
    ui._visible_output_windows = MainWindow._visible_output_windows.__get__(ui)
    return ui


def test_queued_notifications_draw_latest_once():
    ui = window()
    for seq in (1, 2, 3, 4, 4, 2):
        MainWindow._on_engine_frame(ui, seq)
    ui._update_preview.assert_called_once_with(ui.engine.latest_frame.return_value, allow=True)
    ui.out_win.set_frame.assert_called_once_with(ui.engine.latest_output_frame.return_value)
    assert ui._drawn_seq == 4


def test_publication_during_read_still_draws_next_frame():
    ui = window()

    def read():
        ui.engine._frame_seq = 5
        return 'four'

    ui.engine.latest_frame.side_effect = read
    MainWindow._on_engine_frame(ui, 1)
    assert ui._drawn_seq == 4
    ui.engine.latest_frame.side_effect = None
    ui.engine.latest_frame.return_value = 'five'
    MainWindow._on_engine_frame(ui, 5)
    ui._update_preview.assert_called_with('five', allow=True)
    assert ui._drawn_seq == 5


def test_multiscreen_has_its_own_delivery():
    ui = window()
    ui.out_wins = {'other': Mock()}
    MainWindow._on_engine_frame(ui, 4)
    ui._update_preview.assert_called_once()
    ui.out_win.set_frame.assert_not_called()
    ui.out_wins['other'].set_frame.assert_not_called()


def test_occlusion_only_checks_visible_outputs():
    ui = window()
    ui.isVisible = lambda: True
    ui.isMinimized = lambda: False
    ui.mapToGlobal, ui.rect = Mock(), Mock()
    view = Mock()
    view.width.return_value = view.height.return_value = 120
    ui.preview_panel = SimpleNamespace(view=view)
    other = Mock()
    other.isMinimized.return_value = True
    ui.out_wins = {'other': other}
    with patch('ui_main.QApplication') as app:
        assert not MainWindow._covered_by_output(ui)
        assert not MainWindow._preview_covered(ui)
        ui.mapToGlobal.assert_not_called()
        view.mapToGlobal.assert_not_called()
        app.widgetAt.assert_not_called()
        other.isMinimized.return_value = False
        app.widgetAt.return_value.window.return_value = other
        ui._preview_cover_t = 0
        assert MainWindow._preview_covered(ui)


def test_missing_frame_does_not_consume_latest_notification():
    ui = window()
    ui.engine.latest_frame.side_effect = [None, 'ready']
    MainWindow._on_engine_frame(ui, 1)
    MainWindow._on_engine_frame(ui, 4)
    ui._update_preview.assert_called_once_with('ready', allow=True)
