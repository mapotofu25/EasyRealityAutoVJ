"""HUD「还有 N 拍切换」倒计时的精度回归（2026-12-01 修）。

背景：对已完成曲库扫描的歌，实际段落切换由 `_section_tick` 按**原曲秒**
（`_sec_info["sec"]` + 段落表 t0）判定，而旧 HUD 用实时听感 BPM 把秒差换成拍：
`_pos_now + dsec * snap["bpm"] / 60`。snap["bpm"] 是"当前播出速度下的听感 BPM"
（含播放倍率、会跳八度、无 kick 时为 0），于是倒计时系统性偏差 16~64 拍、
倒计时归零却不切、随后又跳回。修复后统一用**该曲自己的拍长**换算：
拍位 = pos + dsec / 曲库 beat_len，与播放倍率无关。

本文件只测 HUD 预测（不拉开播放器/音频设备），用 `AutoVJEngine.__new__`
造轻量宿主并绑定必要方法。
"""
import threading

import pytest

import engine
from engine import AutoVJEngine

SWITCH_MANUAL = getattr(engine, "SWITCH_MANUAL", "manual")


def _host(manual_holder=None):
    """轻量引擎宿主：只装 HUD 排期/倒计时需要的方法与状态。"""
    host = AutoVJEngine.__new__(AutoVJEngine)
    host.mode = "normal"
    host.cfg = {"mode": {"sensitivity": 1}, "auto": {}}
    host.switch_pos = 0.0
    host._next_due = None
    host._due_off = 0.0
    host._due_kind = None
    host._due_cap = False
    host._due_w = None
    host._grid_active_sid = None
    host._grid_last_out = None
    host._grid_coord_delta = 0.0
    host._grid_flip = 0.0
    host._bar_off_user = None
    host._sec_list = []
    host._sec_idx = -1
    host._sec_info = {"sec": 0.0}
    host._sec_energy = None
    host._sec_grid_bl = 0.0
    host._tick_lock = threading.Lock()
    host._bt_log_t = 0.0

    # 拍钟：本文件用 snap["_pos"] 指定当前拍位；网格拍长由 _grid_state 给出。
    host._beat_pos = lambda snap: float(snap.get("_pos", 0.0))
    host._grid_state = lambda snap: snap.get("_grid")
    host.manual_switch_mode = lambda: bool(manual_holder and manual_holder.get("manual"))
    host._mode_for_screen = (
        lambda screen: SWITCH_MANUAL if (manual_holder and manual_holder.get("manual")) else host.mode)
    host._section_log = lambda message: None
    return host


def _sections(*t0):
    return [{"t0": float(x), "t1": float(y), "energy": .5, "tier": "mid", "name": "x"}
            for x, y in zip(t0, list(t0[1:]) + [t0[-1] + 10.0])]


def _snap(pos=0.0, bpm=0.0, grid=None):
    snap = {"_pos": pos, "bpm": bpm, "beat_active": False, "beat_count": 0,
            "beat_phase": 0.0, "energy": .5, "energy_trend": 0.0, "downbeat_off": 0}
    if grid is not None:
        snap["_grid"] = grid
    return snap


# ───────────────────────── 1. 段落优先：用曲库拍长而不是实时 BPM ─────────────────────────

def test_section_due_uses_song_beat_len_even_without_live_bpm():
    """Dust 现场 87/117 行 `bpm=0`：旧实现整段段落路径被跳过（回退 16 拍栅格）。"""
    host = _host()
    host._sec_list = _sections(0.0, 30.0)
    host._sec_idx = 0
    host._sec_info = {"sec": 0.0}
    host._sec_grid_bl = 0.5          # 曲库拍长 = 60/120
    snap = _snap(pos=0.0, bpm=0.0)   # 实时 BPM 缺失
    assert host._next_switch_due(snap) == pytest.approx(60.0)   # 30 秒 / 0.5
    assert host._due_kind == "section"
    assert host.beats_to_next_switch(snap) == pytest.approx(60.0)
    assert host.switch_countdown(snap) == 59                     # ceil(60)-1


# ───────────────────────── 2. BPM 抖动/跳八度不改预测，且单调递减 ─────────────────────────

@pytest.mark.parametrize("live_bpm", [0.0, 142.0, 287.0, 71.0])
def test_section_due_ignores_live_bpm_jitter_and_octave_jumps(live_bpm):
    host = _host()
    host._sec_list = _sections(0.0, 30.0)
    host._sec_idx = 0
    host._sec_grid_bl = 0.5
    snap = _snap(pos=0.0, bpm=live_bpm)
    assert host._next_switch_due(snap) == pytest.approx(60.0)

    # 逐 0.1 拍推进，倒计时单调不增（不跳变）
    prev = None
    for step in range(600):
        snap["_pos"] = step * 0.1
        host._sec_info = {"sec": snap["_pos"] * 0.5}
        host._next_switch_due(snap)
        cd = host.switch_countdown(snap)
        assert cd is not None
        if prev is not None:
            assert cd <= prev, "倒计时在第 %d 帧从 %d 跳到 %d" % (step, prev, cd)
        prev = cd
    assert prev == 0


# ───────────────────────── 3. 播放变速不影响 HUD 拍数 ─────────────────────────

@pytest.mark.parametrize("rate", [0.5, 1.0, 1.5])
def test_section_due_is_independent_of_playback_rate(rate):
    host = _host()
    host._sec_list = _sections(0.0, 30.0)
    host._sec_idx = 0
    host._sec_grid_bl = 0.5
    # 锁定网格时以网格拍长为准；网格坐标 = (原曲秒-anchor)/bl，所以 due 仍是 60 拍
    grid = ({"bpm": 120.0, "beat_len": 0.5, "anchor": 0.0, "dur": 300.0},
            0.5, 0.0, 0.0, rate, 7)
    snap = _snap(pos=0.0, bpm=120.0 * rate, grid=grid)
    assert host._next_switch_due(snap) == pytest.approx(60.0)
    # 未锁定但有曲库拍长时同样不受倍率影响（旧实现 = 30*120*rate/60）
    host2 = _host()
    host2._sec_list = _sections(0.0, 30.0)
    host2._sec_idx = 0
    host2._sec_grid_bl = 0.5
    snap2 = _snap(pos=0.0, bpm=120.0 * rate)
    assert host2._next_switch_due(snap2) == pytest.approx(60.0)


# ───────────────────────── 4. 无段落表回退拍位栅格 ─────────────────────────

def test_beat_path_fallback_without_sections():
    host = _host()
    host.switch_pos = 3.0
    snap = _snap(pos=3.0, bpm=0.0)
    # 常规 16 拍、4 拍栅格：3+16=19 → 就近贴到 20（|20-19|≥ALIGN_MIN_OFFSET）
    assert host._next_switch_due(snap) == pytest.approx(20.0)
    assert host._due_kind == "beat"
    assert host.switch_countdown(snap) == 16                    # ceil(20-3)-1


# ───────────────────────── 5. manual 模式返回 None ─────────────────────────

def test_manual_mode_returns_none():
    holder = {"manual": True}
    host = _host(holder)
    host._sec_list = _sections(0.0, 30.0)
    host._sec_idx = 0
    host._sec_grid_bl = 0.5
    snap = _snap(pos=0.0, bpm=120.0)
    assert host._next_switch_due(snap) is None
    assert host.beats_to_next_switch(snap) is None
    assert host.switch_countdown(snap) is None


# ───────────────────────── 6. 长段落封顶：显示强制切目标，且到点真的切 ─────────────────────────

def test_long_section_caps_at_max_beats_and_restarts_after_the_cut():
    host = _host()
    host.AUTO_SWITCH_MAX_BEATS = 8.0     # 缩小阈值便于用例（真实 512 拍）
    host._sec_list = _sections(0.0, 100.0)   # 200 拍 > 2*8
    host._sec_idx = 0
    host._sec_grid_bl = 0.5
    snap = _snap(pos=0.0, bpm=0.0)
    assert host._next_switch_due(snap) == pytest.approx(8.0)
    assert host._due_cap is True
    # 封顶目标冻结：走到 7.9 拍还是同一个目标（不会每帧往前跑）
    snap["_pos"] = 7.9
    host._sec_info = {"sec": 7.9 * 0.5}
    assert host._next_switch_due(snap) == pytest.approx(8.0)
    assert host.switch_countdown(snap) == 0


def test_section_shorter_than_twice_max_is_not_capped():
    """段长在 (MAX, 2*MAX] 时旧实现到点又让路（显示 0 不切、随后跳回），修复后直接显示真实边界。"""
    host = _host()
    host.AUTO_SWITCH_MAX_BEATS = 8.0
    host._sec_list = _sections(0.0, 6.0)     # 12 拍 ≤ 2*8
    host._sec_idx = 0
    host._sec_grid_bl = 0.5
    snap = _snap(pos=0.0, bpm=0.0)
    assert host._next_switch_due(snap) == pytest.approx(12.0)
    assert host._due_cap is False


# ───────────────────────── 7. 掉票瞬间保留段落边界（不退回拍位栅格） ─────────────────────────

def test_section_due_survives_transient_missing_section_info():
    host = _host()
    host._sec_list = _sections(0.0, 30.0)
    host._sec_idx = 0
    host._sec_grid_bl = 0.5
    snap = _snap(pos=0.0, bpm=120.0)
    assert host._next_switch_due(snap) == pytest.approx(60.0)
    # 模拟掉票/无位置一帧：段落信息为空，但已排好的段落边界要保留
    host._sec_info = {}
    snap["_pos"] = 0.4
    assert host._next_switch_due(snap) == pytest.approx(60.0)
    assert host._due_kind == "section"
    # 位置跳变超过边界后（切过界）才允许回到拍位路径；
    # 真实流程里这时 `_auto_switch_tick` 的欠账钳位已把 switch_pos 推到当前拍位并清空 _next_due。
    snap["_pos"] = 61.0
    host.switch_pos = 61.0
    host._next_due = None
    assert host._next_switch_due(snap) == pytest.approx(76.0)   # 61+16=77 → 贴到 76
    assert host._due_kind == "beat"
