"""Fail CI on new dependency cycles, GUI imports, direct state writes or schema drift."""
import ast
from collections import Counter
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "docs" / "architecture-baseline.json"
DOMAIN = {"proxy_policy", "scan_scheduler", "scan_prefetch", "tagger", "sections", "match_engine", "data_schema", "build_up_fx",
          "media_service", "media_scan_service", "show_tick", "show_output", "startup_upgrade"}


def audit(src):
    graph = {}
    violations = Counter()
    keys = {}
    for file in sorted(src.rglob("*.py")):
        name = ".".join(file.relative_to(src).with_suffix("").parts)
        node = ast.parse(file.read_text(encoding="utf-8-sig"))
        deps = graph[name] = set()
        for n in ast.walk(node):
            modules = []
            if isinstance(n, ast.Import):
                modules = [x.name for x in n.names]
            elif isinstance(n, ast.ImportFrom):
                modules = [n.module or ""]
            for m in modules:
                deps.add(m)
                if name in DOMAIN and m.startswith(("PySide", "PyQt", "ui_", "panels")):
                    violations[f"UI {name} -> {m}"] += 1
            target = None
            if isinstance(n, (ast.Subscript, ast.Attribute)) and isinstance(n.ctx, (ast.Store, ast.Del)):
                target = n
            elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in {
                    "update", "setdefault", "pop", "clear", "append", "remove", "extend"}:
                target = n.func.value
            if target and "cfg.data" in ast.unparse(target):
                violations[f"write {name}"] += 1
        for n in node.body:
            if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name):
                key = n.targets[0].id
                if name == "config" and key == "DEFAULTS":
                    keys[key] = sorted(k.value for k in n.value.keys if isinstance(k, ast.Constant))
                if name == "data_schema" and key.isupper():
                    keys[key] = sorted(ast.literal_eval(n.value.args[0]))
    for start, edges in graph.items():
        for dest in edges & graph.keys():
            seen, stack = set(), [dest]
            while stack:
                at = stack.pop()
                if at == start:
                    violations[f"cycle {start} -> {dest}"] = 1
                    break
                if at not in seen:
                    seen.add(at)
                    stack.extend(graph[at] & graph.keys())
    return {"fields": keys, "debt": dict(sorted(violations.items()))}


def check():
    old = json.loads(BASE.read_text(encoding="utf8"))
    new = audit(ROOT / "src")
    assert old["fields"] == new["fields"], "Review migration steps and legacy fixtures before changing fields"
    added = Counter(new["debt"]) - Counter(old["debt"])
    assert not added, dict(added)


if __name__ == "__main__":
    check()
