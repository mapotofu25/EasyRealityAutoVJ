# -*- coding: utf-8 -*-
"""JSONL 回放适配器：测试、演示、无 VDJ 时验证链路。

每行格式：
    {"deck": 1, "fields": {"playing": true, "bpm": 128.0}}
    {"deck": 1, "loop": {"on": true, "beats": 8, "pos": 0.2}}
    {"mix": {"crossfader": 0.5}}
"""

import json
import threading
import time

from .base import Adapter


class ReplayAdapter(Adapter):
    name = "replay"

    def __init__(self, path, hub, speed=1.0):
        self.path = str(path)
        self.hub = hub
        self.speed = max(0.01, float(speed))
        self._stop = threading.Event()
        self._thread = None
        self.lines = 0

    def start(self):
        if self._thread is not None:
            return True
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="dj-replay", daemon=True)
        self._thread.start()
        return True

    def join(self, timeout=None):
        if self._thread is not None:
            self._thread.join(timeout)

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(1.0)
            self._thread = None

    def status(self):
        return {"name": self.name, "running": self._thread is not None,
                "detail": "%s (%d lines)" % (self.path, self.lines)}

    def _run(self):
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                for line in f:
                    if self._stop.is_set():
                        break
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except ValueError:
                        continue
                    t = time.monotonic()
                    deck = obj.get("deck")
                    if deck is not None and "fields" in obj:
                        self.hub.set_deck(deck, t=t, **obj["fields"])
                    if deck is not None and "loop" in obj:
                        self.hub.set_loop(deck, t=t, **obj["loop"])
                    if "mix" in obj:
                        self.hub.set_mixer(t=t, **obj["mix"])
                    self.lines += 1
                    time.sleep(1.0 / self.speed)
        finally:
            self._thread = None
