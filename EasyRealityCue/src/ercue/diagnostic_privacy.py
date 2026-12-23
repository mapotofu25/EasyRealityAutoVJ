"""Product diagnostic boundary. Never wrap configuration, media or database files."""
import hashlib
import logging
import os
import re
import sys

_KEY = os.urandom(16)
_STAMP = re.compile(r"^\s*\[?(?:\d{4}-\d\d-\d\d[ T])?\d\d:\d\d:\d\d(?:[.,]\d{1,6})?\]?")
# Explicit field names prevent free text, traceback lines and URLs entering the report.
_FIELD = re.compile(
    r"(?<![\w.])(?:fps|ms|avg|peak|frames|count|blocks|cpu|gpu|load|mb|rss|"
    r"status|error|errno|winerror|code|pid|duration|width|height|w|h|deck|bpm|"
    r"silent|votes|off|pb|sheet|rt|items|pos|sub|dmax|spd|fw|r|dark|E|tier|"
    r"dt|n|rate|energy|level|dropped|lost|pps|hz|sr|time|phase|total|t|p95|max)"
    r"[=: ]{1,3}(?:-?\d{1,9}(?:\.\d{1,6})?(?:[/~]\d{1,8})?(?:ms|fps|s|Hz|%)?"
    r"|True|False|ok|lost|manual|auto|skip|none)(?![\w.:])", re.I)
_EVENT = re.compile(
    r"\b(?:Traceback|ValueError|TypeError|KeyError|IndexError|AttributeError|"
    r"FileNotFoundError|PermissionError|TimeoutError|RuntimeError|OSError|"
    r"MemoryError|AssertionError|ImportError|ModuleNotFoundError|Exception|"
    r"CRITICAL|ERROR|WARNING|INFO|DEBUG|fatal|failed|start|stop|close|"
    r"CPU|GPU|OSC|NDI|Spout|ASIO|WASAPI|ERLIB|ERSND|Qt|OpenGL|"
    r"0x[\da-fA-F]{8}|line \d{1,6})\b|"
    r"\[(?:UI|OUT|DRAW|PV|R|S|E|W|FPS|GPU|NDI|RENDER|OPEN|WARM|LAYER|SEG|SCENE|OW|GLVIEW|PVM)\]|"
    r"启动|退出|异常|失败|超时|开始|结束|采集|渲染|解码|连接|断开|回退|完成|卡顿")
_LAYER = re.compile(r"/rt=([01])/it=(\d{1,6}/\d{1,6})/sub=(\d{1,6})/pos=([-\d.]{1,12}|None)/why=")
_ALIAS = re.compile(r"^<[a-z]+-[0-9a-f]{12}>$")


def alias(value, kind="ref"):
    digest = hashlib.blake2s(str(value).encode("utf-8", "replace"), key=_KEY,
                             digest_size=6).hexdigest()
    return "<%s-%s>" % (kind, digest)


_CHECKS = frozenset("""
    STORAGE_STARTUP_OK SMOKE_OK SELFCHECK_OK UI_OK SETTINGS_OK CUE_UI_OK
    CUE_PAGE_OK CUE_FP_PACK_OK CUE_FP_SYNTH_OK CUE_LAYER_ORDER_OK CUE_SEC_OK
    CUE_BEATLEN_OK CUE_SHOULD_SEEK_OK CUE_THUMBS_OK CUE_TRACK_PICK_OK
    GLVIEW_OK FACTORY_OK BENCH_OK MOUNT_OK FP_LINK_OK LEAD_CUEFP_OK
    BADGE_OK CROP_OK DRAW_OK EXTRACT_OK INDEX_OK PARITY_OK PIXEL_OK POS_OK
    RAN_OK RECORD_OK RESOURCE_OK S6_OK SEEK_OK TICK_OK __LOCKFREE_OK
""".split())


def _summary(line):
    if line.strip() in _CHECKS:
        return line.strip()
    if not line.strip():
        return ""
    line = line[:32768]
    head, sep, layers = line.partition(" | layers=")
    stamp = _STAMP.match(head)
    parts = [stamp.group().strip()] if stamp else []
    parts.extend(_EVENT.findall(head)[:24])
    parts.extend(re.findall(
        r"(?:配置|PyAV|启动画面|临时副本清理|主窗口|合计) \d{1,5}\.\d{2}s|版本=\d+(?:\.\d+){1,3}(?: fix\d+)?", head)[:8])
    if re.search("Traceback|Error|Exception|失败|异常|卡顿|STALL", line, re.I):
        parts.append("ERROR")
    # Watchdog frames contain module basenames, not arbitrary free text.
    if "MainThread" in head:
        parts.append("MainThread")
    if "线程" in head:
        parts.append("线程")
    parts.extend(re.findall(r"(?<![\w.])\d{1,5}(?:\.\d{1,3})? *(?:ms|秒|核|MB)", head)[:8])
    parts.extend(re.findall(
        r"\b(?:main|engine|ui_main|ui_widgets|app|audio_engine|gpu_render_proc|"
        r"threading|subprocess|panels|media_manager|media_workflows|stallwatch|"
        r"output_studio|settings_output_controller|_smoke_mainwindow|dj_live|"
        r"config|multiprocessing|diagnostic_privacy|diagnostic_export)\.py:\d{1,6}\b", head)[:16])
    frame = re.search(r'File ".*?([^/\\"]+\.py)", line (\d+)', head)
    if frame:
        module = frame.group(1)
        known = {"main.py", "engine.py", "ui_main.py", "audio_engine.py", "app.py",
                 "gpu_render_proc.py", "transport.py", "panels.py", "media_manager.py"}
        parts.append(module if module in known else alias(module, "module"))
    parts.extend(_FIELD.findall(head)[:48])
    for key in ("track", "why", "sid", "device", "clip", "path"):
        _, found, tail = head.partition(key + "=")
        if found:
            value = tail.partition(" ")[0]
            parts.append(key + "=" + (value if _ALIAS.fullmatch(value) else alias(value, key)))
    parts.append(alias(head))
    if sep:
        entries = []
        for layer in layers.split(" ; ")[:64]:
            match = _LAYER.search(layer)
            if match:
                name = layer[:match.start()]
                entries.append("%s/rt=%s/it=%s/sub=%s/pos=%s/why=%s" % (
                    name if _ALIAS.fullmatch(name) else alias(name, "layer"),
                    *match.groups(), alias(layer[match.end():], "why")))
        if entries:
            parts.append("| layers=" + " ; ".join(entries))
    return " ".join(parts)


def redact(message):
    try:
        text = str(message)
        return "\n".join(_summary(line) for line in text.split("\n"))
    except Exception:
        return "[redacted]\n"


class DiagnosticStream:
    def __init__(self, target):
        self._target = target

    def write(self, text):
        self._target.write(redact(text))
        return len(text)

    def writelines(self, lines):
        for line in lines:
            self.write(line)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._target.close()

    def __getattr__(self, name):
        return getattr(self._target, name)


def open_log(path, mode="a", **kwargs):
    return DiagnosticStream(open(path, mode, **kwargs))


class DiagnosticFormatter(logging.Formatter):
    def format(self, record):
        # Never cache raw exception text in a LogRecord visible to other handlers.
        import copy
        safe = copy.copy(record)
        safe.exc_text = None
        try:
            return redact(super().format(safe))
        except Exception:
            return "[redacted]"


def protect_console():
    """Call once in application entry points, never on library import."""
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream is not None and not isinstance(stream, DiagnosticStream):
            wrapped = DiagnosticStream(stream)
            setattr(sys, name, wrapped)
            for handler in logging.getLogger().handlers:
                if isinstance(handler, logging.StreamHandler) and handler.stream is stream:
                    handler.setStream(wrapped)
