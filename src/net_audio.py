# -*- coding: utf-8 -*-
"""网络 WAV 音频源（HTTP 拉流）。

用途：从 Denon / Engine OS 碟机的 **Live Stream**（EngineX-OS 固件）或任何
HTTP WAV / 裸 PCM 流里取音频，喂给 AutoVJ 的采集循环
（`audio_engine._capture_loop`）。省掉一条音频线，只用局域网。

支持的流：
  1. `http://<碟机IP>:8080/live.wav`
     碟机默认输出：带 44 字节 RIFF 头的 PCM 16 位 48 kHz 立体声。
  2. `http://<碟机IP>:8080/live.wav?format=pcm`
     裸 `audio/L16;rate=48000;channels=2`（无文件头，按 48k/16bit/2ch 解析）。
  3. 任何能持续返回 PCM s16le 立体声的 HTTP 地址（自己搭的测试流也算）。

设计约定（与 `lan_audio_recv.LanDevice` 保持一致）：
  · 形态兼容 soundcard 的 mic：`samplerate` 属性、`start()/stop()`、
    `recorder(samplerate=, channels=)` 返回带 `record(numframes)` 的对象；
  · `record()` **绝不填零**：攒不够就返回 None，让上层退避重试
    （填零/重复帧正是 NDI 音频「随机咔哒」的成因，不能重蹈）；
  · 缓冲深度只在 `record()` 里控制：超过目标 1.6 倍就丢旧帧，避免延迟一直涨；
  · 后台线程拉流，断线自动重连（EngineX 固件断网 >10 秒会踢掉收听者）。

⚠ 延迟语义：EngineX 的 `?buffer=<ms>`（默认 120）是**服务端**先攒的缓冲，
所以声音天然比碟机晚 100~300ms。对 BPM/段落识别无影响（都是统计量），
但若以后要做「画面跟打击点对齐」，需把这段延迟显式补偿。
"""

from __future__ import annotations

import threading
import time
import urllib.error
import urllib.request

import numpy as np

DEFAULT_HOST_PATH = "/live.wav"
DEFAULT_PORT = 8080
# 客户端缓冲目标：碟机端默认 120ms + 网络抖动 ⇒ 200ms 稳一点；
# 深了音画延迟更大，浅了容易 underrun（record 返回 None 只是等一下，不会爆音）。
DEFAULT_TARGET_SEC = 0.20
MAX_SEC = 6.0                 # 兜底上限（上层卡死时防止内存无限涨）
CONNECT_TIMEOUT = 5.0         # 连接超时（秒）
READ_TIMEOUT = 4.0            # 单次读超时（秒）；流断了要尽快回到重连
READ_CHUNK = 16384            # 每次 read 取多少字节（≈85ms @48k/16bit/2ch）
RAW_SR = 48000                # 无文件头时的默认采样率
RAW_CH = 2

USER_AGENT = "EasyRealityAutoVJ-netwav/1.0"


def normalize_url(text):
    """把用户随手填的东西补成可请求的 URL。

    接受：`192.168.1.20`、`192.168.1.20:8080`、`http://192.168.1.20:8080`、
    `http://192.168.1.20:8080/live.wav?buffer=120`。
    只给了主机（没写路径）时补 `/live.wav`（EngineX 默认路径）。
    空串返回 ""；协议不是 http(s) 时抛 ValueError（由调用方转成界面提示）。
    """
    txt = (text or "").strip()
    if not txt:
        return ""
    low = txt.lower()
    if low.startswith("http://") or low.startswith("https://"):
        base = txt
    else:
        if "://" in txt:
            raise ValueError("只支持 http/https 地址")
        base = "http://" + txt
    rest = base.split("://", 1)[1]
    if "/" not in rest:                       # 只有 host[:port]
        # 只有主机名时补 EngineX 默认端口与路径：碟机 Live Stream 监听 8080。
        # 想连 80/其它端口就写 `host:端口` 或完整 URL，这里不做猜测覆盖。
        if ":" not in rest:
            rest = rest + ":%d" % DEFAULT_PORT
            base = base.rstrip("/") + ":%d" % DEFAULT_PORT
        base = base.rstrip("/") + DEFAULT_HOST_PATH
    return base


class NetWavStats:
    """给人看的计数（界面/日志用），不参与流程控制。"""

    def __init__(self):
        self.bytes = 0
        self.frames = 0
        self.connects = 0
        self.reconnects = 0
        self.trimmed = 0
        self.underruns = 0
        self.last_rx = 0.0
        self.depth_ms = 0.0
        self.sr = 0
        self.ch = 0
        self.bits = 0


class _NetWavRecorder:
    """`record(numframes)` 接口的抖动缓冲读取器（形状同 soundcard recorder）。"""

    def __init__(self, owner, samplerate=0, channels=2):
        self._o = owner
        self.channels = int(channels or 2)
        self.samplerate = int(samplerate or owner.samplerate or RAW_SR)
        self.last_qpc = 0
        self._buf = np.zeros((0, 2), dtype=np.float32)
        self._lock = threading.Lock()

    # -- 供 owner 的接收线程调用 --
    def feed(self, arr):
        if arr is None or len(arr) == 0:
            return
        with self._lock:
            self._buf = arr if self._buf.shape[0] == 0 else np.concatenate(
                [self._buf, arr], axis=0)
            # ★ 接收侧也做一次"削峰"：上层万一卡住（GUI 卡顿/断点），
            #   缓冲不能无限涨（否则延迟越积越大，画面跟歌就对不上了）。
            sr = self.samplerate or RAW_SR
            tgt = int(self._o.target_sec * sr)
            hi = int(tgt * 1.6)
            have = self._buf.shape[0]
            if hi > 0 and have > hi:
                drop = have - tgt
                if drop > 0:
                    self._buf = self._buf[drop:]
                    self._o.stats.trimmed += 1

    def clear(self):
        with self._lock:
            self._buf = np.zeros((0, 2), dtype=np.float32)

    def depth(self):
        with self._lock:
            return self._buf.shape[0]

    def record(self, numframes=1024):
        """取 numframes 帧；没攒够返回 None（绝不填零，见模块文档）。"""
        n = int(numframes or 0)
        if n <= 0:
            n = 480
        sr = self.samplerate or RAW_SR
        tgt = int(self._o.target_sec * sr)
        hi = int(tgt * 1.6)
        with self._lock:
            have = self._buf.shape[0]
            if have < n:
                self._o.stats.underruns += 1
                return None
            if have > hi and have > n:
                drop = min(have - tgt, have - n)
                if drop > 0:
                    self._buf = self._buf[drop:]
                    self._o.stats.trimmed += 1
            out = self._buf[:n]
            self._buf = self._buf[n:]
        return out

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _PcmParser:
    """增量解析：WAV 头（只解析一次）或裸 PCM，输出 float32 (n, 2)。"""

    def __init__(self, owner):
        self._o = owner
        self.sr_override = 0         # 由 Content-Type（audio/L16;rate=44100）给出
        self.header_done = False
        self.mode = "unknown"        # "wav" / "raw"
        self.sr = 0
        self.ch = 0
        self.bits = 0
        self._pending = b""
        self._scan_cap = 1024 * 1024   # 头部最多扫 1MB（含 LIST/INFO 等元数据块）

    # ---- 头部 ----
    def _try_parse_header(self):
        """返回 True = 头部已解析（或判定为裸 PCM）。"""
        buf = self._pending
        if len(buf) < 12:
            if len(buf) >= 4 and buf[:4] != b"RIFF":
                self._finish_raw()
                return True
            return False
        if buf[:4] != b"RIFF" or buf[8:12] != b"WAVE":
            self._finish_raw()
            return True
        # 扫 chunk：找 fmt / data
        i = 12
        fmt = None
        while i + 8 <= len(buf):
            cid = buf[i:i + 4]
            sz = int.from_bytes(buf[i + 4:i + 8], "little", signed=False)
            body = buf[i + 8:i + 8 + sz]
            if cid == b"fmt " and len(body) >= 16:
                fmt = body
            if cid == b"data":
                if fmt is None:
                    # data 在 fmt 前：极少见，继续等
                    return False
                if len(body) < min(sz, 16) and sz not in (0, 0xFFFFFFFF):
                    return False      # 数据还没读全？此处 sz 是数据长度，不管
                self._apply_fmt(fmt)
                self._pending = buf[i + 8:]   # 从 data 负载开始
                self.header_done = True
                self.mode = "wav"
                return True
            i += 8 + sz + (sz & 1)
            if i > self._scan_cap:
                raise ValueError("WAV 头过长（超过 1MB），可能不是标准流")
        return False

    def _apply_fmt(self, body):
        tags = int.from_bytes(body[0:2], "little", signed=False)
        ch = int.from_bytes(body[2:4], "little", signed=False)
        sr = int.from_bytes(body[4:8], "little", signed=False)
        bits = int.from_bytes(body[14:16], "little", signed=False) if len(body) >= 16 else 16
        if tags == 0xFFFE:                # WAVE_FORMAT_EXTENSIBLE：真实格式在 cbSize 后
            if len(body) >= 26:
                bits = int.from_bytes(body[18:20], "little", signed=False) or bits
        if ch not in (1, 2):
            raise ValueError("只支持单声道/立体声，当前 %d 声道" % ch)
        if bits not in (16, 32):
            raise ValueError("只支持 16/32 位 PCM，当前 %d 位" % bits)
        self.sr = int(sr or RAW_SR)
        self.ch = ch
        self.bits = bits

    def _finish_raw(self):
        self.header_done = True
        self.mode = "raw"
        self.sr = int(self.sr_override or RAW_SR)
        self.ch = RAW_CH
        self.bits = 16

    # ---- 数据 ----
    def feed(self, data):
        """喂入字节，返回 float32 (n, 2) 数组（可能为空）。"""
        if not data:
            return None
        self._pending += data
        if not self.header_done:
            if not self._try_parse_header():
                if len(self._pending) > self._scan_cap:
                    raise ValueError("WAV 头解析失败（超过 1MB 还没找到 data 块）")
                return None
            self._o._apply_format(self.sr, self.ch, self.bits)   # noqa: SLF001
        payload, self._pending = self._pending, b""
        return self._to_float(payload)

    def _to_float(self, payload):
        sw = self.bits // 8
        frame_bytes = sw * self.ch
        if frame_bytes <= 0:
            return None
        usable = len(payload) - (len(payload) % frame_bytes)
        if usable <= 0:
            # 余字节留到下一次（放在 _pending 尾部）
            self._pending = payload
            return None
        raw = payload[:usable]
        self._pending = payload[usable:]
        if self.bits == 16:
            arr = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
        else:
            arr = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
        arr = arr.reshape(-1, self.ch)
        if self.ch == 1:
            arr = np.repeat(arr, 2, axis=1)
        return np.ascontiguousarray(arr, dtype=np.float32)


class NetWavDevice:
    """网络音频"设备"对象（形状兼容 soundcard 的 mic）。

    生命周期：`start()` → 后台线程拉流 → `recorder()` 取数 → `stop()`。
    `device_name`（配置里的文本）在这里是 **URL 或 host[:port]**。
    """

    def __init__(self, url, target_sec=DEFAULT_TARGET_SEC):
        self.raw_input = (url or "").strip()
        self.url = normalize_url(self.raw_input)
        self.target_sec = float(target_sec or DEFAULT_TARGET_SEC)
        self.name = "网络音频 ← %s" % (self.url or "?")
        self.samplerate = 0
        self.channels = 2
        self.bits = 0
        self.error = ""
        self.stats = NetWavStats()
        self._target_sec = self.target_sec
        self._stopping = False
        self._thread = None
        self._resp = None
        self._rec = None
        self._lock = threading.Lock()

    # ---- 供解析器回调 ----
    def _apply_format(self, sr, ch, bits):
        with self._lock:
            self.samplerate = int(sr or RAW_SR)
            self.channels = int(ch or 2)
            self.bits = int(bits or 16)
            self.stats.sr = self.samplerate
            self.stats.ch = self.channels
            self.stats.bits = self.bits
            if self._rec is not None:
                self._rec.samplerate = self.samplerate

    def _ensure_rec(self):
        if self._rec is None:
            self._rec = _NetWavRecorder(self, self.samplerate or RAW_SR, 2)
        return self._rec

    # ---- 生命周期 ----
    def start(self):
        if not self.url:
            self.error = "没有填写网络音频地址"
            return False
        self._stopping = False
        self._thread = threading.Thread(target=self._rx_loop,
                                        name="autovj-netwav", daemon=True)
        self._thread.start()
        return True

    def stop(self, timeout=2.0):
        self._stopping = True
        resp = self._resp
        if resp is not None:
            try:
                resp.close()
            except Exception:                                   # noqa: BLE001
                pass
        t = self._thread
        if t is not None and t.is_alive():
            try:
                t.join(timeout=timeout)
            except Exception:                                   # noqa: BLE001
                pass
        self._thread = None
        if self._rec is not None:
            self._rec.clear()

    # ---- 拉流 ----
    def _rx_loop(self):
        backoff = 0.5
        while not self._stopping:
            t0 = time.perf_counter()
            try:
                self._stream_once()
                self.error = ""
            except Exception as e:                              # noqa: BLE001
                self.error = "%s: %s" % (type(e).__name__, e)
            if self._stopping:
                break
            # 连上过、且这次跑了一段时间 ⇒ 视为正常断开，重连要快
            if "Connection refused" not in self.error and \
               (time.perf_counter() - t0) > 2.0:
                backoff = 0.5
            self.stats.reconnects += 1
            if self._rec is not None:
                self._rec.clear()
            time.sleep(min(backoff, 5.0))
            backoff = min(backoff * 1.6, 5.0)

    def _stream_once(self):
        req = urllib.request.Request(self.url, headers={
            "User-Agent": USER_AGENT,
            "Icy-MetaData": "0",
            "Accept": "*/*",
        })
        parser = _PcmParser(self)
        with urllib.request.urlopen(req, timeout=CONNECT_TIMEOUT) as resp:
            self._resp = resp
            self.stats.connects += 1
            # 有些服务器把采样率放在 Content-Type 里（如 audio/L16;rate=44100）
            try:
                ctype = (resp.headers.get("Content-Type") or "").lower()
            except Exception:                                   # noqa: BLE001
                ctype = ""
            if "rate=" in ctype and "audio/l16" in ctype:
                try:
                    sr = int(ctype.split("rate=")[1].split(";")[0].split(",")[0])
                    parser.sr_override = sr
                except Exception:                               # noqa: BLE001
                    pass
            while not self._stopping:
                chunk = resp.read(READ_CHUNK)
                if not chunk:
                    raise EOFError("流已结束")
                self.stats.bytes += len(chunk)
                arr = parser.feed(chunk)
                if arr is None or len(arr) == 0:
                    continue
                self.stats.frames += int(arr.shape[0])
                self.stats.last_rx = time.perf_counter()
                if self.error:
                    # 已经重新收到音频 ⇒ 之前那次断开/重连的错误文案要立刻清掉，
                    # 否则界面会一直挂着「网络音频流已断开，正在重连…」
                    self.error = ""
                rec = self._ensure_rec()
                rec.feed(arr)
                depth = rec.depth()
                self.stats.depth_ms = depth / float(self.samplerate or RAW_SR) * 1000.0
                # 兜底：上层万一卡死，缓冲别无限涨
                if depth > MAX_SEC * (self.samplerate or RAW_SR):
                    rec.clear()

    # ---- soundcard 兼容接口 ----
    def recorder(self, samplerate=None, channels=None, blocksize=None):
        return self._ensure_rec()

    # ---- 状态 ----
    def snapshot(self):
        st = self.stats
        rec = self._rec
        depth_frames = rec.depth() if rec is not None else 0
        sr = self.samplerate or RAW_SR
        return {
            "connected": bool(st.last_rx and (time.perf_counter() - st.last_rx) < 1.0),
            "url": self.url,
            "raw_input": self.raw_input,
            "sr": self.samplerate,
            "channels": self.channels,
            "bits": self.bits,
            "bytes": st.bytes,
            "frames": st.frames,
            "connects": st.connects,
            "reconnects": st.reconnects,
            "trimmed": st.trimmed,
            "underruns": st.underruns,
            "depth_ms": depth_frames / float(sr) * 1000.0,
            "error": self.error,
        }
