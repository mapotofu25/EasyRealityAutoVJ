# -*- coding: utf-8 -*-
"""回放适配器：把录好的 JSONL 写进 Hub，用于测试/演示。"""

import json

from dj.hub import DjHub
from dj.adapters.replay import ReplayAdapter


def test_replay_writes_into_hub(tmp_path):
    p = tmp_path / "t.jsonl"
    p.write_text(
        json.dumps({"deck": 1, "fields": {"playing": True, "bpm": 128.0}}) + "\n",
        encoding="utf-8",
    )
    h = DjHub("s", "virtualdj")
    a = ReplayAdapter(str(p), h, speed=100.0)
    a.start()
    a.join(timeout=2)
    assert h.snapshot()["decks"][0]["bpm"] == 128.0
