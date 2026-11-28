"""Run copy and confirmation checks in an independent main-window lifetime."""
import pytest

from test_mainwindow import test_mainwindow_smoke as run_mainwindow_smoke

pytestmark = [pytest.mark.gui, pytest.mark.slow]


def test_workspace_copy_and_delete_confirmation(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOVJ_UI_COPY_ONLY", "1")
    run_mainwindow_smoke(tmp_path)
