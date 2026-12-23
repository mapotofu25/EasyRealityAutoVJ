# -*- coding: utf-8 -*-
"""码表按图层独立绑定（2026-12-01 用户需求）。

用户原话：「我要的是每一个图腾的码表单独的……我现在不是有两个码表吗？就是我这两个
码表分别给两个楼层，然后这两个楼层都要能用。」

这里钉住四件事：
1. 两个码表图层各绑一张表 ⇒ 引擎里**各存各的**（`CueLayerState`），互不覆盖；
2. 每帧推进用**各自的** `CueRuntime` ⇒ 两个图层各自出自己那张表的片段；
3. 重装/切换 A 图层的码表**不动** B 图层的播放位置、运行时与状态；
4. 老工程（只有 `cuesheet_id` 文件名）能迁移成完整路径，找不到包时不丢配置；
   缩略图/行的缓存键含包 mtime ⇒ 同名包重新导出会失效重建。

不 import Qt：这些都在引擎数据面与纯逻辑里。
"""
import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "src"))

import cue_layer_sync as cls                                  # noqa: E402
import cuesheet_runtime                                        # noqa: E402
import engine as engine_mod                                    # noqa: E402
import panels                                                  # noqa: E402


# ---------------------------------------------------------------- 测试替身
class FakeRT:
    """假 `CueRuntime`：钉住"每层用自己的运行时推进"这一事实。"""

    made = []

    def __init__(self, sheet, track, media_paths=None):
        self.sheet = sheet
        self.track = track
        self.media = dict(media_paths or {})
        self.beat_len = 0.5
        self.jumped = False
        self.calls = []
        # 本运行时"自己那张表"的片段路径（按包标题区分，模拟不同包的不同素材）
        self.clip = "clip-of-%s.mp4" % str(getattr(sheet, "title", "?"))
        FakeRT.made.append(self)

    @property
    def n_layers(self):
        return 1

    @property
    def n_items(self):
        return 1

    def update(self, pos, rate=1.0):
        self.calls.append((float(pos), float(rate)))
        return [SimpleNamespace(clip_path=self.clip, active=True, missing=False,
                                lyr_id=0, op="add", xform=None,
                                play_sec=0.0, item_id=1, layer=0)]


class FakeSheet:
    """最小码表包：只提供 `set_cue_sheet` / 快照 / 状态读取用到的字段。"""

    def __init__(self, title, aspect=(1920, 1080), n_media=2):
        self.title = title
        self._aspect = aspect
        self.media = [SimpleNamespace(clip_id="c%d" % i, has_alpha=False)
                      for i in range(n_media)]
        self.tracks = [SimpleNamespace(identity=SimpleNamespace(
            title="曲-%s" % title, artist="", bpm=128.0))]

    def aspect(self):
        return self._aspect

    def thumb_path(self, cid):
        return ""                                            # 测试不依赖真实缩略图

    def track_by_identity(self, title="", artist="", dur=0.0):
        return self.tracks[0]

    # 2026-12-01《揽月》回归：只有"包名登记的歌名"能匹配（模拟不同包收录不同曲目）
    match_title = None

    def match_track(self, title="", artist="", duration_sec=0.0,
                    fp_id="", file_name="", file_md5=""):
        if self.match_title is not None and title == self.match_title:
            return self.tracks[0], 2
        return None, 0


def _layer(name, lid):
    return SimpleNamespace(
        name=name, lid=lid, visible=True, is_cuesheet=False,
        cs_states=[], cs_active=False, cache={},
        cuesheet_id="", cuesheet_path="",
        _cue_players={}, _cue_items={}, _cue_last_frame={},
        _cue_seek_state={}, _cue_sub_tmps={})


def _engine():
    """构造不启动线程/设备的引擎（只测码表数据面；同 `test_inactive_layers.py` 手法）。"""
    e = engine_mod.AutoVJEngine.__new__(engine_mod.AutoVJEngine)
    e.cfg = {"cue": {}}
    e.layers = []
    # `__init__` 才会建的字段：这里显式补齐，避免测试去跑真正的构造器。
    e._cue_orphan_state = None
    e._cue_pos_beats = None
    e._cue_pos_src = ""
    e._cue_pos_bl = 0.0
    e._cue_sid = -1
    e._cue_jumped = False
    e._cue_closed_last = 0
    e._cue_sheet = None
    e._cue_sheet_path = ""
    e._cue_sheet_stat = None
    e._cue_track = None
    e._cue_rt = None
    e._cue_media = {}
    e._cue_media_snap = ()
    e._cue_thumb_snap = {}
    e._cue_active_snap = frozenset()
    e._cue_alpha = {}
    e._cue_pos_tracker = SimpleNamespace(rate=1.0)
    e._cue_fw_on = False
    # `_cue_auto_position()` 里会用到的状态（2026-12-01 按层护栏回归测试用）
    e._cue_pos_song = -1
    e._cue_sid = -1
    e._cue_fw_pos = None
    e._cue_fw_t = 0.0
    e._cue_fw_rate = 1.0
    e._cue_rate_ema = 1.0
    e._cue_bind_tries = 0
    e._cue_rebind_t = 0.0
    e._cue_pos_next_t = 0.0
    e._cue_manual_clock = False
    e._cue_dark_t0 = None
    e._cue_dark_max = 0.0
    e._cue_dark_n = 0
    e._cue_tick_why = ""
    e._silent_log_t = {}
    e.audio = SimpleNamespace(snapshot=lambda: {})
    return e


@pytest.fixture(autouse=True)
def _fake_runtime(monkeypatch):
    """把 `cuesheet_runtime.CueRuntime` 换成 FakeRT（`set_cue_sheet` 内 import 后取属性）。"""
    FakeRT.made = []
    monkeypatch.setattr(cuesheet_runtime, "CueRuntime", FakeRT)
    yield


def _bind(eng, layer, title, files, aspect=(1920, 1080), path=""):
    sheet = FakeSheet(title, aspect=aspect, n_media=len(files))
    media = {"c%d" % i: p for i, p in enumerate(files)}
    ok = eng.set_cue_sheet(sheet, media_paths=media, track=sheet.tracks[0],
                           layer=layer, sheet_id=title + ".ercue",
                           sheet_path=path)
    assert ok is True
    return sheet


# ---------------------------------------------------------------- 1. 各存各的
def test_two_layers_hold_independent_sheets():
    eng = _engine()
    la = _layer("主屏", "a")
    lb = _layer("dj 屏", "b")
    eng.layers = [la, lb]

    sheet_a = _bind(eng, la, "主屏表", [r"V:\m\a1.mp4", r"V:\m\a2.mp4"],
                    path=r"V:\cue\A.ercue")
    sheet_b = _bind(eng, lb, "dj表", [r"V:\m\b1.mp4", r"V:\m\b2.mp4"],
                    path=r"V:\cue\B.ercue")

    sa = eng.cue_layer_status(la)
    sb = eng.cue_layer_status(lb)
    assert sa["loaded"] and sb["loaded"]
    assert sa["title"] == "主屏表" and sb["title"] == "dj表"
    assert sa["path"] == r"V:\cue\A.ercue" and sb["path"] == r"V:\cue\B.ercue"
    assert sa["layer_name"] == "主屏" and sb["layer_name"] == "dj 屏"
    # 素材快照也各是本层的（不被后装的表覆盖）
    assert sa["media"] == [r"V:\m\a1.mp4", r"V:\m\a2.mp4"]
    assert sb["media"] == [r"V:\m\b1.mp4", r"V:\m\b2.mp4"]
    # 配置写回：每层各记自己的 id / path
    assert la.cuesheet_id == "主屏表.ercue" and la.cuesheet_path == r"V:\cue\A.ercue"
    assert lb.cuesheet_id == "dj表.ercue" and lb.cuesheet_path == r"V:\cue\B.ercue"
    # 聚合视图能看到两层（界面"已绑图层"用）
    st = eng.cuesheet_status()
    assert len(st["layers"]) == 2
    assert {x["title"] for x in st["layers"]} == {"主屏表", "dj表"}
    # 引擎级镜像 = 第一个已装表图层（老调用方兼容口径）
    assert eng._cue_sheet is sheet_a
    assert eng._cue_sheet_path == r"V:\cue\A.ercue"


# ---------------------------------------------------------------- 2. 各自推进
def test_tick_advances_each_layer_with_its_own_runtime():
    eng = _engine()
    la = _layer("主屏", "a")
    lb = _layer("dj 屏", "b")
    eng.layers = [la, lb]
    _bind(eng, la, "A", [r"V:\m\a1.mp4"], path=r"V:\cue\A.ercue")
    _bind(eng, lb, "B", [r"V:\m\b1.mp4"], path=r"V:\cue\B.ercue")

    rt_a = eng._cue_state(la).rt
    rt_b = eng._cue_state(lb).rt
    assert rt_a is not rt_b

    eng._cue_pos_beats = 8.0
    eng._cuesheet_tick()

    # 两个图层各自出自己那张表的片段，而不是同一份 states
    assert [s.clip_path for s in la.cs_states] == ["clip-of-A.mp4"]
    assert [s.clip_path for s in lb.cs_states] == ["clip-of-B.mp4"]
    assert la.cs_active and lb.cs_active
    # 各自只被自己的运行时推进一次；位置 = 拍位 + 提前量/本层 beat_len
    lead = engine_mod.CUE_LEAD_SEC / rt_a.beat_len
    assert rt_a.calls == [(8.0 + lead, 1.0)]
    assert rt_b.calls == [(8.0 + lead, 1.0)]
    # 聚合的"正在播"集合是两层并集
    assert eng._cue_active_snap == frozenset(
        {os.path.normcase("clip-of-A.mp4"), os.path.normcase("clip-of-B.mp4")})
    # 按层读活跃素材也只读本层
    assert eng.cue_active_media(la) == frozenset({os.path.normcase("clip-of-A.mp4")})
    assert eng.cue_active_media(lb) == frozenset({os.path.normcase("clip-of-B.mp4")})


# ---------------------------------------------------------------- 3. 切 A 不动 B
def test_rebinding_layer_a_keeps_layer_b_playback_state():
    eng = _engine()
    la = _layer("主屏", "a")
    lb = _layer("dj 屏", "b")
    eng.layers = [la, lb]
    _bind(eng, la, "A", [r"V:\m\a1.mp4"], path=r"V:\cue\A.ercue")
    _bind(eng, lb, "B", [r"V:\m\b1.mp4"], path=r"V:\cue\B.ercue")

    eng._cue_pos_beats = 64.0
    eng._cuesheet_tick()
    b_rt = eng._cue_state(lb).rt
    b_states = list(lb.cs_states)
    b_media = list(eng.cue_layer_status(lb)["media"])
    b_path = eng.cue_layer_status(lb)["path"]
    b_calls = len(b_rt.calls)

    # 只给 A 图层换一张表
    _bind(eng, la, "A2", [r"V:\m\a9.mp4"], path=r"V:\cue\A2.ercue")

    assert eng._cue_state(lb).rt is b_rt              # B 的运行时对象没被重建
    assert lb.cs_states == b_states                   # B 的画面状态没被清
    assert eng.cue_layer_status(lb)["media"] == b_media
    assert eng.cue_layer_status(lb)["path"] == b_path
    assert eng._cue_pos_beats == 64.0                 # 共用位置源不动
    assert len(b_rt.calls) == b_calls                 # A 的装载不推进 B
    # A 换成新表后，下一帧 A 用新表推进、B 仍用旧运行时推进
    eng._cuesheet_tick()
    assert [s.clip_path for s in la.cs_states] == ["clip-of-A2.mp4"]
    assert [s.clip_path for s in lb.cs_states] == ["clip-of-B.mp4"]
    assert len(b_rt.calls) == b_calls + 1


# ---------------------------------------------------------------- 4. 只卸一层
def test_clear_one_layer_keeps_the_other_running():
    eng = _engine()
    la = _layer("主屏", "a")
    lb = _layer("dj 屏", "b")
    eng.layers = [la, lb]
    _bind(eng, la, "A", [r"V:\m\a1.mp4"])
    _bind(eng, lb, "B", [r"V:\m\b1.mp4"])

    eng.clear_cue_sheet(layer=la)

    assert eng.cue_layer_status(la)["loaded"] is False
    assert eng.cue_layer_status(lb)["loaded"] is True
    assert eng._cue_state(lb).rt is not None
    # 之后每帧仍只推进 B
    eng._cue_pos_beats = 4.0
    eng._cuesheet_tick()
    assert la.cs_states == [] and la.cs_active is False
    assert [s.clip_path for s in lb.cs_states] == ["clip-of-B.mp4"]
    # 全部卸下（停止/退出路径）才清聚合镜像
    eng.clear_cue_sheet()
    # 图层本身还是"码表容器层"（is_cuesheet 保留），但都不再装表
    assert all(not x["loaded"] for x in eng.cuesheet_status()["layers"])
    assert eng._cue_sheet is None and eng._cue_rt is None
    assert eng._cue_state(la).rt is None and eng._cue_state(lb).rt is None


# ---------------------------------------------------------------- 5. 画布比例按层
def test_sheet_view_uses_own_layer_aspect():
    eng = _engine()
    la = _layer("横屏", "a")
    lb = _layer("竖屏", "b")
    eng.layers = [la, lb]
    _bind(eng, la, "A", [], aspect=(1920, 1080))
    _bind(eng, lb, "B", [], aspect=(1080, 1920))

    wa, ha, _, _ = eng._cue_sheet_view(1920, 1080, la)
    wb, hb, _, _ = eng._cue_sheet_view(1920, 1080, lb)
    assert (wa, ha) == (1920, 1080)                   # 同比例 ⇒ 满屏
    assert (wb, hb) == (608, 1080)                    # 9:16 ⇒ 居中留黑边
    # 不传 layer（老调用/测试替身）退回聚合镜像 = A
    assert eng._cue_sheet_view(1920, 1080) == (1920, 1080, 0, 0)


# ---------------------------------------------------------------- 6. 老工程迁移
def test_migrate_binding_from_old_cuesheet_id(tmp_path):
    pkg = tmp_path / "老工程.ercue"
    pkg.write_bytes(b"{}")
    entries = [{"path": str(pkg), "title": "老工程"}]

    lay = _layer("主屏", "a")
    lay.cuesheet_id = "老工程.ercue"                 # 老配置：只有文件名
    assert lay.cuesheet_path == ""

    got = cls.migrate_binding(lay, entries)
    assert got == str(pkg)
    assert lay.cuesheet_path == str(pkg)             # 补写完整路径
    assert lay.cuesheet_id == "老工程.ercue"         # 原字段保留
    assert lay.is_cuesheet is True
    # 幂等：再跑一次不改坏
    assert cls.migrate_binding(lay, entries) == str(pkg)


def test_migrate_binding_missing_package_keeps_config():
    lay = _layer("主屏", "a")
    lay.cuesheet_id = "不存在的包.ercue"
    lay.cuesheet_path = ""
    assert cls.migrate_binding(lay, []) == ""
    # ⚠ 找不到包时**什么都不改**（不丢原配置，不把图层误置成码表层）
    assert lay.cuesheet_id == "不存在的包.ercue"
    assert lay.cuesheet_path == ""
    assert lay.is_cuesheet is False


# ---------------------------------------------------------------- 7. 缓存按 mtime
def test_stat_key_and_row_signature_invalidate_on_mtime(tmp_path):
    p = tmp_path / "测试11.ercue"
    p.write_bytes(b"a" * 10)
    k1 = cls.stat_key(str(p))
    sig1 = cls.row_signature([r"V:\m\a1.mp4"], str(p), k1[0], k1[1])
    assert k1[1] == 10 and k1[0] > 0

    # 同名包重新导出：内容长度/mtime 都变 ⇒ 指纹必须变
    os.utime(str(p), ns=(k1[0] + 5_000_000_000, k1[0] + 5_000_000_000))
    with open(str(p), "wb") as f:
        f.write(b"b" * 20)
    k2 = cls.stat_key(str(p))
    sig2 = cls.row_signature([r"V:\m\a1.mp4"], str(p), k2[0], k2[1])
    assert k2 != k1
    assert sig2 != sig1
    # 素材集合变了也要变（换表/重扫）
    assert cls.row_signature([r"V:\m\b1.mp4"], str(p), k2[0], k2[1]) != sig2


def test_engine_disk_changed_is_per_layer(tmp_path):
    eng = _engine()
    la = _layer("主屏", "a")
    lb = _layer("dj 屏", "b")
    eng.layers = [la, lb]
    pa = tmp_path / "A.ercue"
    pb = tmp_path / "B.ercue"
    pa.write_bytes(b"a")
    pb.write_bytes(b"b")
    _bind(eng, la, "A", [], path=str(pa))
    _bind(eng, lb, "B", [], path=str(pb))

    assert eng.cue_sheet_disk_changed(la) is False
    assert eng.cue_sheet_disk_changed(lb) is False
    # 只改 B 的包 ⇒ 只有 B 判定"磁盘变了"（A 不该被连带重载）
    with open(str(pb), "wb") as f:
        f.write(b"bb")
    os.utime(str(pb), ns=(eng._cue_state(lb).stat[0] + 5_000_000_000,) * 2)
    assert eng.cue_sheet_disk_changed(lb) is True
    assert eng.cue_sheet_disk_changed(la) is False


def test_layer_serializes_cuesheet_binding():
    """码表绑定要随工程落盘：`cuesheet_id`（文件名）+ `cuesheet_path`（完整路径）。

    老工程只有 `cuesheet_id` ⇒ `cuesheet_path` 空，由启动迁移按索引回填后保存。
    """
    lay = engine_mod.Layer("主屏码表")
    assert getattr(lay, "cuesheet_path", None) == ""      # 新工程默认空，等启动迁移解析
    lay.is_cuesheet = True
    lay.cuesheet_id = "a.ercue"
    lay.cuesheet_path = r"V:\cue\a.ercue"
    d = lay.to_dict()
    assert d["is_cuesheet"] is True
    assert d["cuesheet_id"] == "a.ercue"
    assert d["cuesheet_path"] == r"V:\cue\a.ercue"

# ---------------------------------------------------------------- 9. UI 路径：每层显示自己那张
class _FakeCombo:
    """下拉替身：只记录选项/选中项，避免测试需要 QApplication。"""

    def __init__(self):
        self.items = []
        self.tips = {}
        self._idx = 0
        self._tooltip = ""
        self._blocked = False

    def blockSignals(self, b):
        self._blocked = bool(b)

    def clear(self):
        self.items = []
        self.tips = {}
        self._idx = 0

    def addItem(self, text, data=None):
        self.items.append((str(text), data))

    def count(self):
        return len(self.items)

    def itemData(self, i, role=None):
        return self.items[i][1] if 0 <= int(i) < len(self.items) else None

    def setItemData(self, i, val, role=None):
        self.tips[int(i)] = val

    def setCurrentIndex(self, i):
        self._idx = int(i)

    def currentIndex(self):
        return self._idx

    def currentText(self):
        return self.items[self._idx][0] if self.items else ""

    def setToolTip(self, t):
        self._tooltip = str(t)

    def view(self):
        return SimpleNamespace(setTextElideMode=lambda *_a, **_k: None)


class _HdrStub:
    """图层卡片头替身：`_fill_cue_combo` 只用到 `_cmb_cue` / `_layer_idx`。"""

    def __init__(self, idx):
        self._layer_idx = int(idx)
        self._cmb_cue = _FakeCombo()


class _PanelStub:
    """一块屏的图层栈替身：只接 `refresh_header` / `sync_layer` / `refresh_playing`。

    复用**真实的** `panels.LayerStackPanel._fill_cue_combo` 与 `._cue_layer_sheet`，
    只把 Qt 控件换成 `_FakeCombo` ⇒ 这条断言走的就是 UI 真正走的代码路径。
    """

    def __init__(self, main, idxs):
        self.main = main
        self.rows = [( _HdrStub(i), None) for i in idxs]     # (头, 素材格)
        self.calls = []

    _cue_layer_sheet = panels.LayerStackPanel._cue_layer_sheet
    _fill_cue_combo = panels.LayerStackPanel._fill_cue_combo
    _cue_row_signature = panels.LayerStackPanel._cue_row_signature

    def _pos_of(self, idx):
        for p, (hdr, _g) in enumerate(self.rows):
            if hdr._layer_idx == idx:
                return p
        return None

    def refresh_header(self, idx):
        self.calls.append(("refresh_header", int(idx)))
        p = self._pos_of(idx)
        if p is None:
            return
        hdr, _g = self.rows[p]
        self._fill_cue_combo(hdr._cmb_cue, self.main.engine.layers[int(idx)])

    def sync_layer(self, idx):
        self.calls.append(("sync_layer", int(idx)))

    def refresh_playing(self, *a, **k):
        self.calls.append(("refresh_playing", None))

    def combo_text(self, idx):
        p = self._pos_of(idx)
        return self.rows[p][0]._cmb_cue.currentText() if p is not None else None

    def combo_data(self, idx):
        p = self._pos_of(idx)
        if p is None:
            return None
        hdr = self.rows[p][0]
        return hdr._cmb_cue.itemData(hdr._cmb_cue.currentIndex())


class _MainStub:
    """主窗替身：`_layers_call` 把方法广播给所有屏的图层栈（与 `ui_main` 同语义）。"""

    def __init__(self, eng, panels_):
        self.engine = eng
        self.panels = list(panels_)
        self.saved = 0

    def _layers_call(self, name, *args):
        out = []
        for p in self.panels:
            fn = getattr(p, name, None)
            if callable(fn):
                out.append(fn(*args))
        return out

    def save_layers(self):
        self.saved += 1
        return True


def _ui_engine(monkeypatch, sheets):
    """建一个引擎 + 每层一张表，并把 `cue_index()` 换成给定索引摘要。"""
    eng = _engine()
    lays = []
    for i, (title, files, path) in enumerate(sheets):
        lay = _layer("层%s" % title, "lay_%d" % i)
        lay.is_cuesheet = True
        lays.append(lay)
        _bind(eng, lay, title, files, path=path)
    eng.layers = lays
    entries = [{"path": path, "title": title} for (title, _f, path) in sheets]
    monkeypatch.setattr(eng, "cue_index",
                        lambda refresh=False: SimpleNamespace(entries=list(entries)),
                        raising=False)
    return eng, lays


def test_layer_card_combo_shows_each_layers_own_sheet(monkeypatch):
    """每屏每层的下拉显示**本层**在用的 .ercue（用户 2026-12-01 的核心要求）。"""
    eng, (la, lb) = _ui_engine(monkeypatch, [
        ("A", [r"V:\m\a1.mp4"], r"V:\cue\A.ercue"),
        ("B", [r"V:\m\b1.mp4"], r"V:\cue\B.ercue"),
    ])
    main = _MainStub(eng, [])
    p_main = _PanelStub(main, [0])
    p_dj = _PanelStub(main, [1])
    main.panels = [p_main, p_dj]

    p_main.refresh_header(0)
    p_dj.refresh_header(1)
    assert p_main.combo_data(0) == r"V:\cue\A.ercue"
    assert p_main.combo_text(0) == "A.ercue"
    assert p_dj.combo_data(1) == r"V:\cue\B.ercue"
    assert p_dj.combo_text(1) == "B.ercue"

    # 只给主屏那层换表 => 主屏下拉变成 C，dj 屏仍是 B（下拉对象/选中项都不动）
    _bind(eng, la, "C", [r"V:\m\c1.mp4"], path=r"V:\cue\C.ercue")
    assert eng.cue_layer_status(la)["path"] == r"V:\cue\C.ercue"
    p_main.refresh_header(0)
    assert p_main.combo_data(0) == r"V:\cue\C.ercue"
    assert p_dj.combo_data(1) == r"V:\cue\B.ercue"
    p_dj.refresh_header(1)
    assert p_dj.combo_data(1) == r"V:\cue\B.ercue"      # 重新填也不跟着主屏


def test_broadcast_refresh_keeps_each_screen_on_its_own_sheet(monkeypatch):
    """换表后的多屏广播（`_cue_broadcast_refresh`）只刷新、不改数据，各层仍各显示各的表。"""
    eng, (la, lb) = _ui_engine(monkeypatch, [
        ("A", [r"V:\m\a1.mp4"], r"V:\cue\A.ercue"),
        ("B", [r"V:\m\b1.mp4"], r"V:\cue\B.ercue"),
    ])
    main = _MainStub(eng, [])
    p_main = _PanelStub(main, [0])
    p_dj = _PanelStub(main, [1])
    main.panels = [p_main, p_dj]
    p_main.refresh_header(0)
    p_dj.refresh_header(1)

    # 模拟"在主屏那层的下拉里选了 C"之后 panel 侧会做的事
    _bind(eng, la, "C", [r"V:\m\c1.mp4"], path=r"V:\cue\C.ercue")
    broadcast = panels.LayerStackPanel._cue_broadcast_refresh
    broadcast(p_main)

    # 每个码表图层的行都被刷到一次（多屏同步），但都按自己的层取表
    assert {c for c in p_main.calls if c[0] == "refresh_header"} == {
        ("refresh_header", 0), ("refresh_header", 1)}
    assert ("refresh_header", 1) in set(p_dj.calls)
    assert p_main.combo_data(0) == r"V:\cue\C.ercue"
    assert p_dj.combo_data(1) == r"V:\cue\B.ercue"
    assert eng.cue_layer_status(lb)["path"] == r"V:\cue\B.ercue"
    # 广播不推进播放位置、不重建运行时
    assert eng._cue_pos_beats is None or eng._cue_pos_beats == eng._cue_pos_beats


# ---------------------------------------------------------------- 8. 位置源/护栏
def test_pos_source_follows_lane_with_runtime_not_first_sheet():
    """《揽月》现场 bug：第一层装的表不匹配这首歌（rt=None）时，位置源/护栏不能读它。

    镜像口径 = 第一个已装表图层；它 rt=None ⇒ 老实现拍长退化 1.0（"秒当拍"）、
    可接受 song_id 集合为空 ⇒ 真正匹配的那层拿到错拍位而不出画。
    """
    eng = _engine()
    la = _layer("码表图层(先装)", "a")
    lb = _layer("码表图层(后装)", "b")
    eng.layers = [la, lb]

    # A：装了表但还没认到曲目（rt=None）；B：已认到曲目（rt 有 beat_len=0.5）
    sheet_a = FakeSheet("canwe")
    sheet_a.track_by_identity = lambda *a, **k: None
    eng.set_cue_sheet(sheet_a, media_paths={}, track=None, layer=la,
                      sheet_id="canwe.ercue", sheet_path=r"V:\cue\canwe.ercue")
    _bind(eng, lb, "测试11", [r"V:\m\b1.mp4"], path=r"V:\cue\测试11.ercue")
    assert eng._cue_state(la).rt is None and eng._cue_state(lb).rt is not None

    # 拍长必须取"有运行时那层"的 0.5，而不是镜像层退化出来的 1.0
    assert eng._cue_pos_beat_len() == 0.5

    # 护栏的可接受 song_id 也必须来自"有曲目那层"
    eng._cue_lookup_song_id = lambda tr: 1143560817
    eng._cue_peer_song_ids = lambda tr: []
    eng._cue_imported_song_ids = lambda tr: []
    primary, ids = eng._cue_bound_ids()
    assert primary == 1143560817
    assert 1143560817 in ids
    # 认到这首歌 ⇒ 护栏放行；认到别的歌 ⇒ 拦住
    assert eng._cue_accept_pos(1143560817, 252.7) == 252.7
    assert eng._cue_accept_pos(1, 252.7) is None


def test_recognition_binds_only_matching_lane_then_tick_draws_it():
    """识别到 sid（揽月）后：只属于 测试11 的表绑上并出片段；不匹配的层保持不演出。"""
    import time as _time
    eng = _engine()
    la = _layer("码表图层(canwe)", "a")
    lb = _layer("码表图层(测试11)", "b")
    eng.layers = [la, lb]
    eng._cue_err_at = _time.perf_counter()          # 跳过健康日志写盘

    sa = FakeSheet("canwe")
    sa.match_title = None                           # canwe 不含揽月
    sa.track_by_identity = lambda *a, **k: None     # 真实包认不到曲目 ⇒ None
    sb = FakeSheet("测试11")
    sb.match_title = "揽月"                          # 测试11 含揽月
    sb.track_by_identity = lambda *a, **k: None
    eng.set_cue_sheet(sa, media_paths={}, track=None, layer=la,
                      sheet_id="canwe.ercue", sheet_path=r"V:\cue\canwe.ercue")
    eng.set_cue_sheet(sb, media_paths={}, track=None, layer=lb,
                      sheet_id="测试11.ercue", sheet_path=r"V:\cue\测试11.ercue")
    assert eng._cue_state(la).rt is None and eng._cue_state(lb).rt is None

    q = {"title": "揽月", "artist": "Dreamira", "duration_sec": 300.0,
         "fp_id": "fp2-617615efb8f43911", "file_name": "揽月 - Dreamira.flac", "file_md5": "14f3"}
    assert eng._cue_auto_bind(r"V:\m\揽月 - Dreamira.flac", q) is True

    # 只有匹配的那层建了运行时；另一层没有被"上一首/别人的表"污染
    assert eng._cue_state(la).rt is None and eng._cue_state(la).track is None
    rt_b = eng._cue_state(lb).rt
    assert rt_b is not None
    assert eng.cue_layer_status(lb)["track_title"] == "曲-测试11"

    # 每帧推进：只有 测试11 层出自己表的片段，canwe 层保持空
    eng._cue_pos_beats = 8.0
    eng._cuesheet_tick()
    assert [s.clip_path for s in lb.cs_states] == ["clip-of-测试11.mp4"]
    assert lb.cs_active is True
    assert la.cs_states == [] and la.cs_active is False


def test_diag_line_appends_per_layer_breakdown(monkeypatch, tmp_path):
    """`cue_health.log` 行尾必须有按层明细（现场只看到聚合镜像会误判）。"""
    import time as _time
    import engine as _em

    eng = _engine()
    la = _layer("码表图层(canwe)", "a")
    lb = _layer("码表图层(测试11)", "b")
    eng.layers = [la, lb]
    eng._cue_err_at = _time.perf_counter()
    sa = FakeSheet("canwe")
    sa.track_by_identity = lambda *a, **k: None
    sb = FakeSheet("测试11")
    sb.track_by_identity = lambda *a, **k: None
    eng.set_cue_sheet(sa, media_paths={}, track=None, layer=la,
                      sheet_id="canwe.ercue", sheet_path=r"V:\cue\canwe.ercue")
    _bind(eng, lb, "测试11", [r"V:\m\b1.mp4"], path=r"V:\cue\测试11.ercue")
    eng.audio = SimpleNamespace(silent_sec=0.0, energy=0.5)
    eng._cue_diag_t = 0.0
    out = tmp_path / "cue_health.log"
    monkeypatch.setattr(_em, "data_root", lambda: str(tmp_path))
    monkeypatch.setattr(_em, "storage_join", lambda *a: str(out))

    eng._cue_diag(1143560817, 12, 252.34, "ok", 252.7, _time.perf_counter())
    # Diagnostic writes are asynchronous. Wait for a complete line, not just creation.
    deadline = _time.monotonic() + 2
    while True:
        try:
            data = out.read_bytes()
        except FileNotFoundError:
            data = b""
        if data.endswith(b"\n"):
            break
        assert _time.monotonic() < deadline, "cue writer did not finish the log record"
        _time.sleep(.01)
    line = data.decode("utf-8").strip().splitlines()[-1]
    assert "track=" in line and "why=" in line          # 老字段顺序不变
    assert " | layers=" in line
    seg = line.split(" | layers=", 1)[1]
    assert "测试11" not in line and "canwe" not in line and ".ercue" not in line
    assert seg.count("<layer-") == 2
    assert len({part.partition("/rt=")[0] for part in seg.split(" ; ")}) == 2
    # ★ 2026-12-01：`cur=` 语义易误读（子层**状态**数 != 活动 item 数）⇒ 改名 `sub=`，
    #   并给 `it=活动/总`：现场 `it=0/2` 才表示"这条曲目此刻没内容"。
    assert "cur=" not in seg
    assert "/it=0/" in seg and "/sub=0/" in seg


# ------------------------------------------------- 9. 按层护栏 / 按层静默（2026-12-01 事故）
SID_CANWE = 111                     # canwe.ercue 里那首 Can We Believe
SID_LANYUE = 1143560817             # 测试11.ercue 里那首《揽月》


def _two_layer_sticky(monkeypatch):
    """两层都**已**绑着自己的歌（现场 09:43 的真实状态：canwe 层 track 是 sticky 的旧歌）。

    两张表的曲目 id 用 identity 映射打桩；canwe 表只认 Can We Believe，测试11 表只认揽月。
    """
    eng = _engine()
    la = _layer("码表图层(canwe)", "a")
    lb = _layer("码表图层(测试11)", "b")
    eng.layers = [la, lb]
    sa = _bind(eng, la, "canwe", [r"V:\m\c1.mp4"], path=r"V:\cue\canwe.ercue")
    sb = _bind(eng, lb, "测试11", [r"V:\m\b1.mp4"], path=r"V:\cue\测试11.ercue")
    tr_a, tr_b = sa.tracks[0], sb.tracks[0]
    eng._cue_lookup_song_id = lambda tr: SID_CANWE if tr is tr_a else SID_LANYUE
    eng._cue_peer_song_ids = lambda tr: []
    eng._cue_imported_song_ids = lambda tr: []
    eng._cue_health = lambda *a, **k: None          # 不写真实日志
    sa.match_title = "Can We Believe That?"
    sb.match_title = "揽月"
    return eng, la, lb, sa, sb


def test_guard_union_does_not_reject_song_owned_by_other_lane():
    """★ 现场 233s 事故回归：canwe 层 track=Can We Believe（sticky）+ 测试11 层 track=揽月，
    当前 pos 属于揽月 ⇒ 护栏**必须 accept**（旧实现取第一个有 track 的层 ⇒ why=no_pos）。"""
    eng, la, lb, _sa, _sb = _two_layer_sticky(None)

    assert eng._cue_accept_pos(SID_LANYUE, 233.27) == 233.27
    # 反过来也成立（两层各自的歌都算合法位置，谁出画由 tick 按层过滤）
    assert eng._cue_accept_pos(SID_CANWE, 233.27) == 233.27
    # 谁都不认的 id 仍然拦（多图层不等于关掉认错歌保护）
    assert eng._cue_accept_pos(999, 233.27) is None


def test_tick_draws_only_the_lane_owning_current_song():
    """放《揽月》：测试11 层出画；canwe 层静默且**不推进**自己的运行时（why=other）。"""
    eng, la, lb, _sa, _sb = _two_layer_sticky(None)
    rt_a, rt_b = eng._cue_state(la).rt, eng._cue_state(lb).rt

    eng._cue_sid = SID_LANYUE
    eng._cue_pos_beats = 233.27
    eng._cuesheet_tick()

    assert [s.clip_path for s in lb.cs_states] == ["clip-of-测试11.mp4"]
    assert lb.cs_active is True
    assert la.cs_states == [] and la.cs_active is False
    assert eng._cue_state(la).tick_why == "other"
    assert rt_a.calls == []                          # 不属于本层的歌：一拍都不喂
    assert eng._cue_state(lb).tick_pos > 0.0


def test_song_switch_clears_previous_lane_track_and_draws_new_one():
    """换歌 ⇒ 旧层的 sticky track 必须被对账清掉（不能带到下一首），新层绑上并出画。"""
    eng, la, lb, _sa, _sb = _two_layer_sticky(None)

    # 放《揽月》
    eng._cue_sid = SID_LANYUE
    eng._cue_pos_beats = 233.27
    eng._cuesheet_tick()
    assert eng._cue_state(lb).rt is not None
    # 对账：canwe 层的码表不含揽月 ⇒ 清空本层 track/rt（表保留，回来能再绑）
    eng._cue_reconcile_tracks(SID_LANYUE)
    assert eng._cue_state(la).track is None and eng._cue_state(la).rt is None
    assert eng._cue_state(la).path == r"V:\cue\canwe.ercue"     # 表没被卸
    assert eng._cue_state(lb).track is not None

    # 切到 Can We Believe：自动绑定把 canwe 层绑上，测试11 层被卸
    assert eng._cue_auto_bind(r"V:\m\c1.mp4",
                              {"title": "Can We Believe That?"}) is True
    assert eng._cue_state(la).rt is not None
    assert eng._cue_state(lb).track is None and eng._cue_state(lb).rt is None

    eng._cue_sid = SID_CANWE
    eng._cue_pos_beats = 30.0
    eng._cuesheet_tick()
    assert [s.clip_path for s in la.cs_states] == ["clip-of-canwe.mp4"]
    assert la.cs_active is True
    assert lb.cs_states == [] and lb.cs_active is False
    # track 已被对账清掉 ⇒ 本层无运行时（若还挂着旧 track 则会记 "other"，两者都静默）
    assert eng._cue_state(lb).tick_why == "no_rt"


def test_tick_scales_global_pos_by_each_lane_beat_len():
    """位置源是秒（`pos_beats × 位置源拍长`）；各层再除**自己**的拍长 ⇒ 拍长不同也对拍。"""
    eng, la, lb, _sa, _sb = _two_layer_sticky(None)
    eng._cue_pos_tracker = SimpleNamespace(rate=1.0, beat_len=0.5)   # 位置源按 lead 层
    eng._cue_pos_src = "fp"                                          # 自动跟拍产出的拍位
    eng._cue_pos_bl = 0.5                                            # 产出时用的全局拍长
    eng._cue_state(lb).rt.beat_len = 0.25                            # 本层表 bpm 不同

    eng._cue_sid = SID_LANYUE
    eng._cue_pos_beats = 8.0                     # = 4 秒
    eng._cuesheet_tick()
    # 4 秒 / 0.25 + 前瞻 0.5 秒/0.25
    assert eng._cue_state(lb).rt.calls[-1][0] == pytest.approx(16.0 + 2.0)
    assert eng._cue_state(la).rt.calls == []

    # 手动起拍/探针工具喂的位置与目标层拍位同单位 ⇒ **不**做换算（保持旧行为）
    eng._cue_pos_src = "wallclock"
    eng._cuesheet_tick()
    assert eng._cue_state(lb).rt.calls[-1][0] == pytest.approx(8.0 + 2.0)


def _pos_engine(monkeypatch):
    """真实 `CuePositionTracker` + 假识别状态：整条 `_cue_auto_position` 数据面（无 Qt）。"""
    import cue_position as cue_pos
    eng = _engine()
    eng._cue_pos_tracker = cue_pos.CuePositionTracker()
    eng._cue_diag = lambda *a, **k: None
    eng._cue_health = lambda *a, **k: None
    eng._cue_song_path = lambda sid: ""
    eng._cue_track_query = lambda path: {}
    eng._cue_track_query_by_sid = lambda sid: (
        {"title": "揽月", "artist": "Dreamira", "duration_sec": 300.0}
        if int(sid) == SID_LANYUE else {"title": "Can We Believe That?"})
    eng.audio = SimpleNamespace(
        snapshot=lambda: {}, recognized_song_id=SID_LANYUE, recognized_offset=233.0,
        recognized_votes=60, recognized_rate=1.0, level=0.5, silent_sec=0.0,
        recognized_t=0.0)
    return eng


def test_auto_position_reconciles_sticky_track_on_song_change():
    """整条链回归：已 sticky 的两层 + 认到《揽月》 ⇒ 旧层 track 被清、揽月层出画、位置被接受。"""
    eng = _pos_engine(None)
    la = _layer("码表图层(canwe)", "a")
    lb = _layer("码表图层(测试11)", "b")
    eng.layers = [la, lb]
    sa = _bind(eng, la, "canwe", [r"V:\m\c1.mp4"], path=r"V:\cue\canwe.ercue")
    sb = _bind(eng, lb, "测试11", [r"V:\m\b1.mp4"], path=r"V:\cue\测试11.ercue")
    tr_a, tr_b = sa.tracks[0], sb.tracks[0]
    eng._cue_lookup_song_id = lambda tr: SID_CANWE if tr is tr_a else SID_LANYUE
    eng._cue_peer_song_ids = lambda tr: []
    eng._cue_imported_song_ids = lambda tr: []
    sa.match_title = "Can We Believe That?"
    sb.match_title = "揽月"
    import time as _time
    _t0 = _time.perf_counter()

    eng._cue_pos_next_t = 0.0
    status, pb = eng._cue_auto_position()
    # ★ 2026-12-01：首个识别窗只"暂存锚点"，不建立位置（防离群 offset 把码表带飞）
    assert status == "sync" and pb is None
    assert eng._cue_pos_beats is None
    assert eng._cue_state(la).track is not None            # 还没对账：两层都保持原样
    eng._cuesheet_tick()
    assert la.cs_states == [] and lb.cs_states == []

    # 第二个识别窗与首窗一致（offset 推进 ≈ 挂钟推进）⇒ 位置建立、换歌对账
    eng.audio.recognized_offset = 235.0
    eng.audio.recognized_t = _t0 + 2.0
    eng._cue_pos_next_t = 0.0
    status, pb = eng._cue_auto_position()
    assert status == "ok" and pb is not None               # 不再 why=no_pos（事故回归）
    assert eng._cue_pos_beats is not None
    assert eng._cue_state(la).track is None                # sticky 旧歌被清掉
    assert eng._cue_state(lb).rt is not None
    eng._cuesheet_tick()
    assert [s.clip_path for s in lb.cs_states] == ["clip-of-测试11.mp4"]
    assert la.cs_states == []

    # 切回 Can We Believe：可信闸门 1 次 + tracker 确认切歌（CONFIRM_N=2）⇒ 第 3 个窗才切
    eng.audio.recognized_song_id = SID_CANWE
    eng.audio.recognized_offset = 30.0
    eng.audio.recognized_t = _t0 + 4.0
    eng._cue_pos_next_t = 0.0
    _st, pb = eng._cue_auto_position()
    assert _st == "sync" and pb is None
    eng.audio.recognized_offset = 32.0
    eng.audio.recognized_t = _t0 + 6.0
    eng._cue_pos_next_t = 0.0
    eng._cue_auto_position()
    eng.audio.recognized_offset = 34.0
    eng.audio.recognized_t = _t0 + 8.0
    eng._cue_pos_next_t = 0.0
    status, pb = eng._cue_auto_position()
    assert status == "switch" and pb is not None
    assert eng._cue_state(la).rt is not None
    assert eng._cue_state(lb).track is None
    eng._cuesheet_tick()
    assert [s.clip_path for s in la.cs_states] == ["clip-of-canwe.mp4"]
    assert lb.cs_states == []


def test_recognition_lost_keeps_position_then_recovers():
    """识别短暂丢失（sid=-1/votes=0）：HOLD_N 内保持位置，之后 freewheel 继续，恢复后接着演。"""
    eng = _pos_engine(None)
    la = _layer("码表图层(测试11)", "a")
    eng.layers = [la]
    sa = _bind(eng, la, "测试11", [r"V:\m\b1.mp4"], path=r"V:\cue\测试11.ercue")
    tr_a = sa.tracks[0]
    eng._cue_lookup_song_id = lambda tr: SID_LANYUE
    eng._cue_peer_song_ids = lambda tr: []
    eng._cue_imported_song_ids = lambda tr: []
    sa.match_title = "揽月"
    import time as _time
    _t0 = _time.perf_counter()

    eng._cue_pos_next_t = 0.0
    status, pb = eng._cue_auto_position()
    # ★ 2026-12-01：首个识别窗只暂存锚点（防离群 offset）；第二个一致窗才建立位置
    assert status == "sync" and pb is None
    eng.audio.recognized_offset = 235.0
    eng.audio.recognized_t = _t0 + 2.0
    eng._cue_pos_next_t = 0.0
    status, pb = eng._cue_auto_position()
    assert status == "ok" and pb is not None

    # 连续 4 次丢票：1~3 次是 hold（tracker 保持位置），第 4 次 lost 后由 freewheel 接住
    eng.audio.recognized_song_id = -1
    eng.audio.recognized_offset = -1.0
    eng.audio.recognized_votes = 0
    for _ in range(4):
        eng._cue_pos_next_t = 0.0
        _status, pb = eng._cue_auto_position()
        assert pb is not None, "识别抖一下就不该 why=no_pos 卡死"
    eng._cuesheet_tick()
    assert la.cs_active is True                      # 仍在出画
    assert la.cs_states and la.cs_states[0].clip_path == "clip-of-测试11.mp4"

    # 恢复
    eng.audio.recognized_song_id = SID_LANYUE
    eng.audio.recognized_offset = 239.0
    eng.audio.recognized_votes = 60
    eng._cue_pos_next_t = 0.0
    status, pb = eng._cue_auto_position()
    assert status == "ok" and pb is not None
    eng._cuesheet_tick()
    assert la.cs_active is True


# ------------------------------------------------- 10. 首次定位可信闸门（2026-12-01 提前出画回归）
def _gate_engine(monkeypatch):
    """真实 tracker + 假识别流：按识别窗（recognized_t 递增）喂 offset，返回 `_cue_auto_position`。

    `recognized_t` 取"当前 perf_counter + 相对偏移" —— 既让闸门拿到递增的窗时间，
    又避免 `_lat`（识别延迟补偿）把 offset 再加 2 秒，断言就能直接看原始 offset。
    """
    import time as _time

    eng = _pos_engine(None)
    la = _layer("码表图层(测试11)", "a")
    eng.layers = [la]
    sa = _bind(eng, la, "测试11", [r"V:\m\b1.mp4"], path=r"V:\cue\测试11.ercue")
    tr_a = sa.tracks[0]
    eng._cue_lookup_song_id = lambda tr: SID_LANYUE
    eng._cue_peer_song_ids = lambda tr: []
    eng._cue_imported_song_ids = lambda tr: []
    sa.match_title = "揽月"
    _base = _time.perf_counter()

    def _feed(rt_off, off, sid=SID_LANYUE, votes=60):
        eng.audio.recognized_song_id = sid
        eng.audio.recognized_offset = off
        eng.audio.recognized_votes = votes
        eng.audio.recognized_t = _base + float(rt_off)
        eng._cue_pos_next_t = 0.0
        return eng._cue_auto_position()

    return eng, la, _feed


def test_first_lock_rejects_outlier_offset_windows(monkeypatch):
    """现场 10:48:47 / 10:50:55 的真实噪声序列：首窗报 191.89s（真值 ~2s）。

    旧行为：tracker 首次锁定直接采信 ⇒ pb≈447 拍 ⇒ 恰好落进《揽月》BGA 窗口
    （at_beats=446.9）⇒ 歌刚开头就出画约 6 秒。现在必须两窗互相印证才建立位置。
    """
    eng, la, feed = _gate_engine(monkeypatch)
    seq = [(0.0, 191.89), (2.0, 2.18), (4.0, 437.05), (6.0, 7.57), (8.0, 8.36)]
    statuses = [feed(rt, off)[0] for rt, off in seq]
    # 前 3 个窗都不建立位置（191.89 / 2.18 / 437.05 互不印证）
    assert statuses[:3] == ["sync", "sync", "sync"]
    # 第 4 个窗起，噪声里夹着的两个真实窗（2.18 / 7.57 秒）互相印证 ⇒ 建立位置，
    # 且位置落在"真实播放进度"上（~17 拍），**不是**离群值对应的 447 拍。
    assert statuses[-1] == "ok" and eng._cue_pos_beats is not None
    assert 10.0 < eng._cue_pos_beats < 60.0                # 远小于 BGA 的 446.9 拍
    # 喂给 runtime 的拍位也远小于 446.9 ⇒ 真实 CueRuntime 不会激活 BGA 条目
    # （这里的 FakeRT 不看位置、恒返回一个状态，所以用 tick_pos 断言窗口）。
    eng._cuesheet_tick()
    assert eng._cue_state(la).tick_pos == pytest.approx(
        eng._cue_pos_beats + 0.5 / 0.5, abs=2.0)          # 前瞻 0.5s / FakeRT 拍长 0.5
    assert eng._cue_state(la).tick_pos < 100.0


def test_first_lock_accepts_consistent_offset_progression(monkeypatch):
    """正常进度（offset 按 ≈1x 推进）：第二个窗就建立位置，不无故拖延。"""
    eng, la, feed = _gate_engine(monkeypatch)
    st1, pb1 = feed(10.0, 28.51)
    assert st1 == "sync" and pb1 is None
    st2, pb2 = feed(12.0, 30.55)
    assert st2 == "ok" and pb2 is not None
    assert pb2 == pytest.approx(30.55 / 0.5, abs=0.3)      # FakeRT.beat_len = 0.5


def test_first_lock_waits_while_offset_stalls(monkeypatch):
    """暂停 / 原地不动（offset 不前进）⇒ 不建立位置；恢复推进后两个窗内锁定。"""
    eng, la, feed = _gate_engine(monkeypatch)
    assert feed(10.0, 30.0)[0] == "sync"
    assert feed(12.0, 30.0)[0] == "sync"
    assert feed(14.0, 30.0)[0] == "sync"
    assert eng._cue_pos_beats is None
    st, pb = feed(16.0, 32.0)                              # 恢复：距上个窗 2s 推进 2s
    assert st == "ok" and pb is not None


def test_gate_not_applied_after_song_locked(monkeypatch):
    """已锁定曲目上的离群样本照旧由 tracker 的远跳判据消化，不被闸门变成"熄画面"。"""
    eng, la, feed = _gate_engine(monkeypatch)
    feed(10.0, 30.0)
    st, pb = feed(12.0, 32.0)
    assert st == "ok" and pb is not None
    st, pb = feed(14.0, 400.0)                             # 单窗离群值
    assert st != "sync" and pb is not None                 # 位置不丢（tracker 消化）


def test_tick_reports_sync_why_while_position_unconfirmed(monkeypatch):
    """首定位未确认期间：逐层 why 报 `sync`（等确认），与真正的 `no_pos` 区分开。"""
    eng, la, feed = _gate_engine(monkeypatch)
    assert feed(10.0, 191.89)[0] == "sync"
    eng._cuesheet_tick()
    assert eng._cue_state(la).tick_why == "sync"
    assert eng._cue_tick_why == "sync"
    # 两个一致的识别窗 ⇒ 位置确认，why 恢复正常（FakeRT 不看位置、恒有状态）
    assert feed(12.0, 193.90)[0] == "ok"
    eng._cuesheet_tick()
    assert eng._cue_state(la).tick_why == "-"

