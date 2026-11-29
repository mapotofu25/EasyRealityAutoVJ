"""Create a validated generation from an explicitly chosen legacy data directory."""
import argparse
import json
from pathlib import Path
import sys
import os
import hashlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from data_migration import migrate_data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--source", type=Path)
    action.add_argument("--restore-backup", type=Path)
    action.add_argument("--restore-previous", action="store_true")
    args = parser.parse_args()
    os.environ["AUTO_VJ_DATA_DIR"] = str(args.data_root.resolve())
    from tool_data import require_offline
    require_offline()
    if args.restore_previous:
        from data_operations import restore_previous
        print(json.dumps(restore_previous(args.data_root), ensure_ascii=False))
        return
    if args.restore_backup:
        backup = args.restore_backup.resolve()
        report = json.loads((backup / "report.json").read_text(encoding="utf-8"))
        if report.get("status") != "verified" or not report.get("sha256"):
            raise ValueError("Backup is not a verified migration snapshot")
        for name, expected in report["sha256"].items():
            path = (backup / name).resolve()
            if not path.is_relative_to(backup):
                raise ValueError("Invalid backup member")
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                    raise ValueError(f"Backup checksum mismatch: {name}")
    result = migrate_data(args.data_root, source=args.restore_backup or args.source,
                          replace_layout=bool(args.restore_backup),
                          progress=lambda done, total, name: print(f"{done}/{total} {name}", flush=True))
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
