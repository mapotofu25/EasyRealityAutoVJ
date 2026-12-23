"""Build Up performance marker lookup and live sampling. No renderer, Qt or storage dependencies."""
import math
import time

from build_up_fx import BuildUp


def markers(g):
    """兼容单个旧 build_up / 新 build_ups 列表，返回 [{start,beats}]。"""
    if not isinstance(g, dict):
        return []
    v = g.get("build_ups")
    if not v:
        v = g.get("build_up")
    if isinstance(v, dict):
        v = [v]
    if not isinstance(v, (list, tuple)):
        return []
    out = []
    for bu in v:
        if not isinstance(bu, dict) or isinstance(bu.get("start"), bool):
            continue
        try:
            start = float(bu.get("start"))
            beats = int(bu.get("beats", 32))
        except (TypeError, ValueError, OverflowError):
            continue
        if math.isfinite(start) and start >= 0 and beats > 0:
            out.append({"start": start, "beats": beats})
    return out


def active_marker(g, sec):
    """Half-open interval, first matching marker wins, including legacy lengths."""
    if not isinstance(g, dict) or sec is None:
        return None
    bl = float(g.get("beat_len") or 0.)
    if bl <= 0:
        return None
    return _active_and_next(markers(g), float(sec), bl)[0]


def _active_and_next(items, sec, bl):
    """Keep first-active priority and find the nearest future start even in unsorted imports."""
    upcoming = None
    for marker in items:
        start, beats = marker["start"], marker["beats"]
        end = start + beats * bl
        if start <= sec < end:
            return {"start": start, "end": end, "beats": beats}, None
        if sec < start and math.isfinite(start) and (upcoming is None or start < upcoming):
            upcoming = start
    return None, upcoming


def flash_interval(elapsed_beats):
    """按 Build Up 已过拍数返回闪白间隔（拍）；0 = 不闪。

    1~8: 不闪 / 9~16: 每 4 拍 / 17~24: 每 2 拍 /
    25~28: 每 1 拍 / 29~30: 每 1/2 拍 / 31~32: 每 1/4 拍。
    """
    try:
        b = float(elapsed_beats)
    except (TypeError, ValueError):
        return 0.0
    if b < 8.0:
        return 0.0
    if b < 16.0:
        return 4.0
    if b < 24.0:
        return 2.0
    if b < 28.0:
        return 1.0
    if b < 30.0:
        return 0.5
    if b < 32.0:
        return 0.25
    return 0.0


def sample_marker(self, snap, choice, has_sound):
    """Sample the active performance marker once. Only classic flash returns alpha."""
    self._bu_effect = None
    # HUD: None hides the line, 0 means performing, positive values count down.
    self._bu_countdown = None
    if choice == "off" or getattr(self, "blackout", False):
        self._bu_flash_until = 0.
        self._bu_last_step = -1
        return 0
    try:
        # 2026-11-26：库内试听/标记 Build Up 后回到演出台，音频可能已经停了，
        # 但 recognized_offset 还停在 Build Up 区间，旧逻辑会继续闪白。
        # 没有声音/没有在演出时一律不闪，并清掉残留闪白状态。
        if not bool(getattr(self, "running", False)):
            self._bu_flash_until = 0.0
            self._bu_last_step = -1
            return 0
        try:
            _sil = float(snap.get("silent_sec", 0.0) or 0.0)
        except (TypeError, ValueError):
            _sil = 0.0
        if _sil >= 1.5 or not has_sound(snap, -54.0, 0.002):
            self._bu_flash_until = 0.0
            self._bu_last_step = -1
            return 0
        sid = snap.get("recognized_song_id", -1)
        g = self._song_grid_lookup.get(sid)
        if not isinstance(g, dict):
            self._bu_flash_until = 0.0
            self._bu_last_step = -1
            return 0
        bl = float(g.get("beat_len") or 0.0)
        off = float(snap.get("recognized_offset", -1.0))
        rt = float(snap.get("recognized_t", 0.0) or 0.0)
        rate = float(snap.get("recognized_rate", 1.0) or 1.0)
        if bl <= 0:
            self._bu_flash_until = 0.0
            self._bu_last_step = -1
            return 0
        now = time.perf_counter()
        if rt > 0 and off >= 0:
            pos = off + max(0.0, now - rt) * max(0.1, rate)
        else:
            # 导入包识别路径偶尔没有 recognized_t（=0）；段落判定
            # `_section_tick` 仍然有当前原曲秒，直接用它兜底。
            pos = float(getattr(self, "_sec_last_sec", -1.0))
            if pos < 0 or getattr(self, "_sec_last_song_id", sid) != sid:
                pos = off
            if pos < 0:
                self._bu_flash_until = 0.0
                self._bu_last_step = -1
                return 0
        bu, upcoming = _active_and_next(markers(g), pos, bl)
        if bu is not None:
            self._bu_countdown = 0
        elif upcoming is not None and math.isfinite(pos) and math.isfinite(bl):
            self._bu_countdown = max(1, math.ceil((upcoming - pos) / bl - 1e-9))
        if bu is None:
            self._bu_flash_until = 0.0
            self._bu_last_step = -1
            self._bu_flash_key = None
            if getattr(self, "_build_driver", None) is not None:
                self._build_driver.reset()
            return 0
        start = float(bu["start"])
        beats = int(bu["beats"])
        _key = (sid, round(start, 3), beats)
        if getattr(self, "_build_driver", None) is None:
            self._build_driver = BuildUp()
        cfg = getattr(self, "cfg", {})
        pool = getattr(cfg, "data", cfg).get("build_up_random") if choice == "random" else None
        if self._build_driver.choose(_key, choice, pool) != "flash":
            # Normalize legacy variable-length markers to the 32-beat envelope.
            self._bu_flash_until = 0.
            self._bu_last_step = -1
            self._bu_effect = self._build_driver.sample(
                _key, choice, (pos-start)*32./(bl*beats), snap, pool)
            return 0
        if getattr(self, "_bu_flash_key", None) != _key:
            self._bu_flash_key = _key
            self._bu_flash_until = 0.
            self._bu_last_step = -1
        # 1~8 拍不闪；9~16 每 4 拍；17~24 每 2 拍；
        # 25~28 每 1 拍；29~30 每 1/2 拍；31~32 抽空不闪。
        elapsed_beats = (pos - start) / bl
        interval = self._build_up_flash_interval(elapsed_beats)
        if interval <= 0.0:
            self._bu_flash_until = 0.0
            self._bu_last_step = -1
            return 0
        # ★ 用「第几个分频格」触发，而不是时间取模：
        #   这样每 2 拍一定触发一次，不会因为识别位置每几秒才刷新一次
        #   而跳过一半的脉冲（用户实测“该两拍一次却像四拍一次”）。
        step = int(elapsed_beats / interval + 1e-9)
        if step != getattr(self, "_bu_last_step", -1):
            self._bu_last_step = step
            period = interval * bl
            # 1/2 拍档也保持 ~50% 占空比，30fps 下能看清；更慢的档位仍封顶
            # 0.12s（不要整拍常亮）。
            pulse = min(0.12, max(0.05, period * 0.5), period * 0.55)
            self._bu_flash_until = now + pulse
        if now < float(getattr(self, "_bu_flash_until", 0.0) or 0.0):
            return 225
    except Exception:                                      # noqa: BLE001
        pass
    return 0
