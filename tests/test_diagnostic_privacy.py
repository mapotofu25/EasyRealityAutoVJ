"""Log safety tests use synthetic data only."""
import io
import logging
import os
import re
import time
from types import SimpleNamespace
import zipfile

from diagnostic_export import export_archive, fault_pipe
from diagnostic_privacy import DiagnosticFormatter, DiagnosticStream, open_log, redact

SECRET = r"C:\Users\舞台测试\音乐\PrivateMix.mp3 \\SERVER\秘密\片.mov token=secret0099 " \
         "192.168.0.211 DJ-Booth-USB https://example.org/feedback?q=hello"


def assert_private(text):
    for secret in ("舞台测试", "PrivateMix", "SERVER", "秘密", "secret0099", "192.168",
                   "DJ-Booth", "example.org", "hello"):
        assert secret not in text


def test_stream_and_error():
    output = io.StringIO()
    stream = DiagnosticStream(output)
    stream.write("[RENDER] GPU start fps=60 " + SECRET + "\n")
    assert "[RENDER]" in output.getvalue() and "fps=60" in output.getvalue()
    assert "ERROR" not in output.getvalue()
    stream.writelines(["[RENDER] GPU CustomError " + SECRET, " \n"])
    assert "ERROR" in output.getvalue()
    assert_private(output.getvalue())
    assert "ui_main.py:125" in redact("ui_main.py:125 in " + SECRET)
    try:
        raise ValueError(SECRET)
    except ValueError:
        import sys
        record = logging.LogRecord("app", logging.ERROR, "app.py", 9,
                                   "track=%s", (SECRET,), sys.exc_info())
    text = DiagnosticFormatter().format(record)
    assert "ValueError" in text and record.exc_text is None
    assert_private(text)


def test_export_sanitizes_legacy_and_rotated(tmp_path):
    from energy_log import HEADER, EnergyCsvLogger
    path = tmp_path / "logs"
    path.mkdir()
    (path / "capture.log.1").write_text(SECRET, encoding="utf-8")
    (path / "PrivateMix.log").write_text(SECRET, encoding="utf-8")
    (path / "config.json").write_text(SECRET, encoding="utf-8")
    with open_log(path / "error.log", encoding="utf-8") as stream:
        stream.write("ERROR stage=1 " + SECRET)
    assert_private((path / "error.log").read_text(encoding="utf-8"))
    state = SimpleNamespace(snapshot=lambda: {"recognized_song_id": 444555666, "bpm": 123})
    row = EnergyCsvLogger(state, base_dir=str(path), tier_fn=lambda: SECRET).sample()
    assert_private(row)
    assert "444555666" not in row
    (path / "energy_20261214.csv").write_text(HEADER + row + SECRET, encoding="utf-8")
    archive = tmp_path / "logs.zip"
    assert export_archive(archive, (path, path), "1.5 fix2") == 3
    with zipfile.ZipFile(archive) as z:
        names = " ".join(z.namelist())
        text = "\n".join(z.read(n).decode() for n in z.namelist())
        assert_private(names + text)
        assert "config.json" not in names and "123.0" in text and "1.5 fix2" in text
        assert str(tmp_path) not in text and "DATA_DIR" not in text


def test_faulthandler_fd_cannot_write_raw_path(tmp_path):
    path = tmp_path / "crash.log"
    with fault_pipe(path) as fp:
        os.write(fp.fileno(), ('File "' + SECRET + '/engine.py", line 17\n').encode())
    for _ in range(100):
        text = path.read_text(encoding="utf-8")
        if "line 17" in text or "WARNING" in text:
            break
        time.sleep(0.01)
    assert "line 17" in text or "WARNING" in text
    assert_private(text)


def test_volatile_aliases_and_same_identifier():
    lines = redact("sid=487234123 device=TestAlpha\nsid=487234123 device=TestBeta")
    assert "487234123" not in lines and "TestAlpha" not in lines
    ids = re.findall(r"sid=(<sid-[a-f0-9]+>)", lines)
    assert len(ids) == 2 and ids[0] == ids[1]


def test_static_smoke_markers_only():
    assert redact("STORAGE_STARTUP_OK") == "STORAGE_STARTUP_OK"
    assert redact("SMOKE_OK\n") == "SMOKE_OK\n"
    assert "PrivateMix" not in redact("PrivateMix_OK")
    assert_private(redact("SMOKE_OK " + SECRET))


def test_export_preserves_existing_zip_on_error(tmp_path, monkeypatch):
    import pytest
    import diagnostic_export
    target = tmp_path / "existing.zip"
    target.write_bytes(b"original")

    def fail(*args):
        raise OSError("target full")

    monkeypatch.setattr(diagnostic_export, "_build_archive", fail)
    with pytest.raises(OSError):
        export_archive(target, (tmp_path,), "1.6")
    assert target.read_bytes() == b"original"
    assert list(tmp_path.iterdir()) == [target]
