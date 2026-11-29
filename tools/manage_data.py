"""Explicit offline data operations; never load a running application's Config."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from analysis_library import AnalysisLibrary
from analysis_transfer import export_video_companions, import_video_companions
from atomic_io import atomic_write_json
from data_schema import join_state, split_state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("inspect", "export-video-metadata", "import-video-metadata"))
    parser.add_argument("--config", type=Path, required=True, help="Explicit JSON snapshot, not a live config")
    parser.add_argument("--media-root", type=Path, required=True)
    parser.add_argument("--data-root", type=Path, required=True, help="Isolated result library")
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--output-config", type=Path, help="Required for import; source is never overwritten")
    args = parser.parse_args()
    state = json.loads(args.config.read_text(encoding="utf-8-sig"))
    root = args.media_root.resolve()
    paths = [path for path in state.get("library", []) if Path(path).resolve().is_relative_to(root)]
    if args.operation == "inspect":
        result = {"configured": len(paths), "existing": sum(Path(path).is_file() for path in paths),
                  "analysed": sum(bool((state.get("clip_scanned") or {}).get(path)) for path in paths),
                  "partition_roundtrip_equal": join_state(split_state(state)) == state}
    else:
        if args.operation == "import-video-metadata" and (not args.output_config or
                args.output_config.resolve() == args.config.resolve()):
            parser.error("Import requires --output-config different from --config")
        library = AnalysisLibrary(args.data_root)
        def progress(done, total, path):
            print(json.dumps({"done": done, "total": total, "file": Path(path).name},
                             ensure_ascii=False), flush=True)
        operation = (export_video_companions if args.operation == "export-video-metadata"
                     else import_video_companions)
        try:
            result = operation(state, paths, library, progress=progress)
        except KeyboardInterrupt:
            print("Cancelled; committed companions and local results were preserved", file=sys.stderr)
            return 130
        if args.operation == "import-video-metadata":
            atomic_write_json(args.output_config, state)
    atomic_write_json(args.report, result)
    print(json.dumps(result, ensure_ascii=False), flush=True)
    return 1 if any(result.get("counts", {}).get(key) for key in ("failed", "conflict", "pending", "cancelled")) else 0


if __name__ == "__main__":
    raise SystemExit(main())
