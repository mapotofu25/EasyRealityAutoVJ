"""Mac launcher. All business logic stays in the Windows application's src tree."""
import os
import sys
import tempfile
from pathlib import Path

def configure():
    local = Path.home() / "Library" / "Application Support"
    os.environ.setdefault("LOCALAPPDATA", str(local))
    os.environ.setdefault("APPDATA", os.environ["LOCALAPPDATA"])
    for key in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS",
                "NUMEXPR_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
        os.environ.setdefault(key, "4")
    if not getattr(sys, "frozen", False):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

def main():
    configure()
    if sys.argv[1:] == ["--erlib-self-test"]:
        with tempfile.TemporaryDirectory() as tmp:
            for key in ("LOCALAPPDATA", "APPDATA", "AUTO_VJ_DATA_DIR"):
                os.environ[key] = tmp
            os.environ["ERLIB_BOOT_LOG"] = str(Path(tmp) / "boot.log")
            from parity import check
            check(Path(tmp))
        return 0
    from erlib.app import main as start
    return start()

if __name__ == "__main__":
    sys.exit(main())
