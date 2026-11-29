# -*- coding: utf-8 -*-
"""单屏模式（「多屏输出」关闭）时，输出计划必须收敛为 legacy 单路。

现场问题（2026-11-29，用户）：普通演出台 / 单屏模式下，OBS 里仍能看到第二路
Spout 源（`dj`），第二块屏也还在渲染（且全透明）——纯浪费 GPU/CPU。

根因：下发给引擎的“输出计划”是**活动配置字典**（只有 mode/screens，没有
multi_enabled），GUI 十几个 `set_output_config(cfg)` 调用点不看开关就下发，
引擎照单全收 ⇒ 两路路由 + 两屏渲染。

修法：`output_model.gate_output_plan()` 在 `engine.set_output_config()` 里做
单点收敛——多屏输出关着时把计划当 None（走 v1.3 的 legacy 单路）。
"""
import threading
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import output_model


class _Cfg:
    """模拟 Config 对象：真实引擎里 `self.cfg` 是带 `.data` 的配置句柄。"""

    def __init__(self, data):
        self.data = data

    def __getitem__(self, key):
        return self.data[key]


def _data(multi):
    return {
        "output": {
            "multi_enabled": multi,
            "width": 1920,
            "height": 1080,
            "spout_enabled": True,
            "ndi_enabled": False,
            "configs": [{
                "id": "c1",
                "mode": "multi",
                "combined_size": [3840, 1080],
                "screens": [
                    {"id": "s1", "type": "main", "name": "EasyRealityAutoVJ", "spout": True},
                    {"id": "s2", "type": "independent", "name": "dj", "spout": True},
                ],
            }],
            "active_config": "c1",
        }
    }


def test_multi_output_active_reads_dict_and_config_object():
    assert output_model.multi_output_active(_data(True)) is True
    assert output_model.multi_output_active(_Cfg(_data(True))) is True
    assert output_model.multi_output_active(_data(False)) is False
    assert output_model.multi_output_active(_Cfg(_data(False))) is False
    # 缺字段 / 空值 / 异常输入都不能炸，一律按“未开启”处理
    assert output_model.multi_output_active({}) is False
    assert output_model.multi_output_active(None) is False
    assert output_model.multi_output_active({"output": {}}) is False


def test_gate_drops_multi_plan_in_single_mode():
    data = _data(False)
    plan = output_model.active_config(data)
    assert plan is not None and len(plan["screens"]) == 2
    assert output_model.gate_output_plan(data, plan) is None
    assert output_model.gate_output_plan(_Cfg(data), plan) is None


def test_gate_keeps_plan_when_multi_output_on():
    data = _data(True)
    plan = output_model.active_config(data)
    gated = output_model.gate_output_plan(data, plan)
    assert gated is plan
    assert len(gated["screens"]) == 2


def test_gate_passthrough_none_plan():
    assert output_model.gate_output_plan(_data(True), None) is None
    assert output_model.gate_output_plan(_data(False), None) is None


def _fake_engine(data):
    import engine as engine_mod

    eng = engine_mod.AutoVJEngine.__new__(engine_mod.AutoVJEngine)
    eng.cfg = _Cfg(data)
    eng._tick_lock = threading.RLock()
    eng._out_cfg = None
    eng._out_mode = "multi"
    eng._plan_rev = 0
    eng._plan_rev_ready = -1
    eng._plan_gate_logged = False
    return eng


def test_engine_ignores_multi_plan_in_single_mode():
    import engine as engine_mod

    data = _data(False)
    eng = _fake_engine(data)
    engine_mod.AutoVJEngine.set_output_config(eng, output_model.active_config(data))
    # 单屏模式：引擎手里没有多屏计划 ⇒ 下一 tick 走 legacy 单路（只有一个 Spout 源）
    assert eng._out_cfg is None
    assert eng._plan_rev == 1


def test_engine_accepts_plan_when_multi_output_on():
    import engine as engine_mod

    data = _data(True)
    eng = _fake_engine(data)
    engine_mod.AutoVJEngine.set_output_config(eng, output_model.active_config(data))
    assert eng._out_cfg is not None
    assert len(eng._out_cfg["screens"]) == 2


def test_engine_gate_clears_stale_plan_when_multi_turned_off():
    import engine as engine_mod

    data = _data(True)
    eng = _fake_engine(data)
    engine_mod.AutoVJEngine.set_output_config(eng, output_model.active_config(data))
    assert eng._out_cfg is not None
    # 关掉「多屏输出」后再推同一份配置（GUI 的其它调用点可能还会推）⇒ 计划必须清空
    eng.cfg.data["output"]["multi_enabled"] = False
    engine_mod.AutoVJEngine.set_output_config(eng, output_model.active_config(data))
    assert eng._out_cfg is None
