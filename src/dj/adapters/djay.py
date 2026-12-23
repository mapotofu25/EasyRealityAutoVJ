# -*- coding: utf-8 -*-
"""djay Pro 6 OSC 适配器（独立输入通道，不引用 VirtualDJ 适配器）。"""

import socket
import threading
import time

from .. import osc
from ..djay_map import DjayMapper
from .base import Adapter

TOUCH_INTERVAL = 3.0
TOUCH_STALE = 10.0


class DjayAdapter(Adapter):
    name = "djay"

    def __init__(self, hub, listen_port=10000, bind_host="127.0.0.1"):
        self.hub = hub
        self.listen_port = int(listen_port)
        self.bind_host = str(bind_host or "127.0.0.1")
        self.mapper = DjayMapper()
        self.stats = {"packets": 0, "errors": 0, "last_packet": 0.0}
        self._sock = None
        self._dump_sock = None
        self._source_addr = None
        self._last_dump = 0.0
        self._thread = None
        self._stop = threading.Event()
        self._last_touch = 0.0
        self._last_defaults = 0.0

    def start(self):
        if self._thread is not None:
            return True
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self.bind_host, self.listen_port))
        self.listen_port = sock.getsockname()[1]
        sock.settimeout(0.25)
        self._sock = sock
        self._dump_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._source_addr = None
        self._stop.clear()
        self.hub.set_source(mode="osc", connected=False,
                            detail="%s:%d" % (self.bind_host, self.listen_port),
                            osc=False)
        self._thread = threading.Thread(target=self._loop, name="djay-osc",
                                        daemon=True)
        self._thread.start()
        self._request_dump(time.monotonic())
        self._apply_defaults(time.monotonic())
        return True

    def stop(self, timeout=2.0):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
        self._thread = None
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self._dump_sock is not None:
            try:
                self._dump_sock.close()
            except OSError:
                pass
            self._dump_sock = None
        self.hub.set_source(mode="", connected=False, osc=False)

    def status(self):
        now = time.monotonic()
        last = self.stats["last_packet"]
        age = (now - last) if last else None
        return {
            "name": self.name,
            "running": self._thread is not None and self._thread.is_alive(),
            "osc": {
                "ok": bool(age is not None and age < 5.0),
                "age_ms": None if age is None else int(age * 1000),
                "port": self.listen_port,
                "listen": self.listen_port,
                "packets": self.stats["packets"],
            },
            "errors": self.stats["errors"],
        }

    def handle_datagram(self, data, t=None, addr=None):
        t = time.monotonic() if t is None else float(t)
        if addr:
            self._source_addr = (str(addr[0]), int(addr[1]))
        messages = osc.decode(data)
        if not messages:
            return 0
        applied = 0
        for address, args in messages:
            if self.mapper.apply(self.hub, address, args, t):
                applied += 1
        self.stats["packets"] += 1
        self.stats["last_packet"] = t
        if applied:
            self.hub.set_source(mode="osc", connected=True,
                                detail="%s:%d" % (self.bind_host,
                                                  self.listen_port),
                                osc=True)
        return applied

    def _apply_defaults(self, now):
        """在 djay 还没有任何 OSC 信号时，让 EQ/Stem 等控件先显示默认存在。"""
        stems = {"v": 0.5, "m": 0.5, "b": 0.5, "d": 0.5}
        for deck in range(1, 5):
            self.hub.set_deck(
                deck, t=now, placeholder=True,
                fader=1.0,
                eq={"low": 0.0, "mid": 0.0, "high": 0.0},
                filter=0.5,
                stems=dict(stems),
                stems_on={k: True for k in stems},
                stems_vol=dict(stems),
            )

    def _request_dump(self, now):
        """请求 djay 重发完整状态，解决只发变化值导致的 EQ/Stem 初始空白。"""
        if self._dump_sock is None:
            return
        if now - self._last_dump < 5.0:
            return
        self._last_dump = now
        targets = {("127.0.0.1", min(65535, self.listen_port + 1))}
        if self._source_addr:
            targets.add(self._source_addr)
        for target in targets:
            try:
                self._dump_sock.sendto(
                    osc.encode("/djay/request/dumpAll", []), target)
            except OSError:
                self.stats["errors"] += 1

    def _loop(self):
        while not self._stop.is_set():
            try:
                data, _addr = self._sock.recvfrom(65535)
            except socket.timeout:
                data = None
                _addr = None
            except ConnectionResetError:
                data = None
                _addr = None
            except OSError:
                if self._stop.is_set():
                    return
                time.sleep(0.05)
                continue
            now = time.monotonic()
            if data:
                try:
                    if self.stats["packets"] == 0:
                        # 首个包到达后立即向 djay 的真实源地址请求一次完整状态
                        self._last_dump = 0.0
                    self.handle_datagram(data, now, _addr)
                except Exception:                                # noqa: BLE001
                    self.stats["errors"] += 1
            if (self.stats["packets"] == 0
                    and now - self._last_defaults >= 3.0):
                self._apply_defaults(now)
                self._last_defaults = now
            self._request_dump(now)
            if (self.stats["last_packet"]
                    and now - self.stats["last_packet"] < TOUCH_STALE
                    and now - self._last_touch >= TOUCH_INTERVAL):
                self._last_touch = now
                try:
                    self.mapper.touch(self.hub, now)
                except Exception:                                # noqa: BLE001
                    self.stats["errors"] += 1
