from datetime import datetime, timedelta, timezone
from pathlib import Path
import os
import tempfile


def scratch():
    # Keep test artifacts in the repository's ignored task workspace.
    stamp = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d-%H-%M")
    base = Path(os.environ.get("AUTO_VJ_TEST_WORKSPACE") or
                Path(__file__).resolve().parents[1] / ".agent" / "workspace" / (stamp + "-tests"))
    base.mkdir(parents=True, exist_ok=True)
    return tempfile.TemporaryDirectory(dir=base)
