"""AutoVJ log export and native fault isolation for the application process."""
import os
from pathlib import Path
import re
import sys
import threading
import time
import zipfile

from diagnostic_privacy import open_log, redact

_LOG = re.compile(
    r"(?:capture|clip_calls|crash|cue_health|engine_error|erlib_boot|error|"
    r"gpu_compose|gpu_render|layer_health|lock_events|loop_timing|output_health|"
    r"scan_time|startup_error|startup_time|ui_stall)\.log(?:\.\d{1,2})?", re.I)
_ENERGY = re.compile(r"energy_\d{8}\.csv(?:\.\d{1,2})?")
_ROW = re.compile(r"\d{4}-\d{2}-\d{2} \d\d:\d\d:\d\d\.\d{3}")


def _energy(line):
    from energy_log import HEADER
    if line.strip() == HEADER.strip():
        return HEADER
    parts = line.strip().split(",")
    if len(parts) != 15 or not _ROW.fullmatch(parts[0]):
        return ""
    for i, part in enumerate(parts[1:], 1):
        if i in (2, 7):
            continue
        if not re.fullmatch(r"-?\d{1,12}(?:\.\d{1,6})?", part):
            return ""
    parts[7] = "-1"
    if parts[2] not in {"-", "low", "mid", "high", "低", "中", "高"}:
        parts[2] = "-"
    return ",".join(parts) + "\n"


def export_archive(target, folders, version):
    """Publish only a complete zip. A failed write must leave an existing selection intact."""
    import tempfile
    target = Path(target)
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".diagnostics-",
                                     suffix=".tmp", delete=False) as tmp:
        staging = Path(tmp.name)
    try:
        total = _build_archive(staging, folders, version)
        os.replace(staging, target)
        return total
    finally:
        staging.unlink(missing_ok=True)


def _build_archive(target, folders, version):
    """Never include raw historical files, config, original paths or OS account names."""
    total = 0
    skipped = 0
    seen = set()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for folder in folders:
            folder = Path(folder).resolve()
            if folder in seen or not folder.is_dir():
                continue
            seen.add(folder)
            for file in sorted(folder.iterdir()):
                energy = _ENERGY.fullmatch(file.name)
                if not (energy or _LOG.fullmatch(file.name)):
                    continue
                if file.is_symlink() or not file.is_file():
                    continue
                try:
                    stream = file.open(encoding="utf-8", errors="replace")
                except OSError:
                    skipped += 1
                    continue
                # A target write error must stop and preserve the previous archive.
                with stream as src:
                    name = "logs%d/%s" % (len(seen), file.name)
                    with archive.open(name, "w") as dst:
                        for line in iter(lambda: src.readline(32768), ""):
                            safe = _energy(line) if energy else redact(line)
                            dst.write(safe.encode("utf-8"))
                total += 1
        if not re.fullmatch(r"[0-9. ]+(?:fix\d+)?", version):
            version = "dev"
        archive.writestr("environment.txt",
                         "BUILD_VER: %s\nPYTHON: %s\nFROZEN: %s\nLOGS: %d\nSKIPPED: %d\n"
                         % (version, sys.version.split()[0], bool(getattr(sys, "frozen", False)),
                            total, skipped))
    return total


def fault_pipe(path):
    """faulthandler bypasses write(). Nonblocking pipe prevents raw crash bytes on disk."""
    reader, writer = os.pipe()
    try:
        os.set_blocking(writer, False)
    except (OSError, AttributeError):
        os.close(reader)
        os.close(writer)
        # Older Windows runtimes may not support nonblocking pipes. Fail closed.
        with open_log(path, encoding="utf-8") as fp:
            fp.write("native trace disabled WARNING\n")
        return open(os.devnull, "wb", buffering=0)

    def drain():
        with os.fdopen(reader, "rb") as stream:
            while raw := stream.readline(32768):
                try:
                    with open_log(path, encoding="utf-8") as fp:
                        fp.write(raw.decode("utf-8", "replace"))
                except OSError:
                    # Continue draining without writing raw crash data elsewhere.
                    continue

    threading.Thread(target=drain, name="crash-log", daemon=True).start()
    with open_log(path, encoding="utf-8") as fp:
        fp.write("[%s] 启动 pid=%d\n" % (time.strftime("%H:%M:%S"), os.getpid()))
    return os.fdopen(writer, "wb", buffering=0)
