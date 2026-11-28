"""Isolate the test process before collection can import application modules."""
from datetime import datetime, timedelta, timezone
import hashlib
import logging
import os
from pathlib import Path
import re
import sys
import tempfile
import uuid

import pytest


REPO = Path(__file__).resolve().parent
stamp = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d-%H-%M")
WORKSPACE = REPO / ".agent" / "workspace" / f"{stamp}-pytest-{uuid.uuid4().hex[:8]}"
WORKSPACE.mkdir(parents=True)
# Override inherited production paths as well as defaults. Late interpreter cleanup
# also stays isolated, so these values deliberately last until the process exits.
for variable, directory in (("AUTO_VJ_DATA_DIR", "data"), ("LOCALAPPDATA", "local"),
                            ("TEMP", "temp"), ("TMP", "temp")):
    target = WORKSPACE / directory
    target.mkdir(exist_ok=True)
    os.environ[variable] = str(target)
os.environ["AUTO_VJ_TEST_WORKSPACE"] = str(WORKSPACE)
tempfile.tempdir = str(WORKSPACE / "temp")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# The offscreen plugin cannot discover Windows fonts through the native QPA.
# Reuse the OS fonts so failure screenshots contain readable labels.
if os.name == "nt" and os.environ.get("WINDIR"):
    fonts = Path(os.environ["WINDIR"]) / "Fonts"
    if fonts.is_dir():
        os.environ.setdefault("QT_QPA_FONTDIR", str(fonts))
for variable in ("AUTOVJ_AUTO_START", "AUTOVJ_APPLY_OUTPUT", "AUTOVJ_OPEN_OUT_WIN"):
    os.environ.pop(variable, None)


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    # pytest's temp factory deletes its base directory: reject paths outside our
    # scratch area before allowing it to run, including user-supplied overrides.
    for option, flag, default in (("basetemp", "--basetemp", "fixtures"),
                                  ("xmlpath", "--junitxml", "junit.xml")):
        supplied = getattr(config.option, option)
        target = Path(supplied).resolve() if supplied else WORKSPACE / default
        if not target.is_relative_to(WORKSPACE) or target == WORKSPACE:
            raise pytest.UsageError(f"{flag} must be inside this run's workspace: {WORKSPACE}")
        setattr(config.option, option, str(target))


def pytest_report_header(config):
    return f"Isolated data and artifacts: {WORKSPACE}"


def pytest_terminal_summary(terminalreporter):
    terminalreporter.write_sep("-", f"Test artifacts: {WORKSPACE}")


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    report = (yield).get_result()
    if not report.failed or report.when != "call":
        return
    widgets = sys.modules.get("PySide6.QtWidgets")
    application = widgets.QApplication.instance() if widgets else None
    if application is None:
        return
    folder = WORKSPACE / "screenshots"
    folder.mkdir(exist_ok=True)
    token = hashlib.sha256(item.nodeid.encode()).hexdigest()[:12]
    name = re.sub(r'[^\w.-]', '_', item.name)[:60]
    for index, window in enumerate(application.topLevelWidgets()):
        if window.isVisible():
            target = folder / f"{name}-{token}-{index}.png"
            try:
                if not window.grab().save(str(target)):
                    raise OSError("Qt could not save the screenshot")
                report.sections.append(("Qt failure screenshot", str(target)))
            except Exception:
                # Capturing evidence must not replace the original test failure.
                logging.getLogger(__name__).exception("Screenshot failed: %s", target)
