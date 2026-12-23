# -*- coding: utf-8 -*-
"""统一 DJ 状态 schema 的单元测试。"""

from dj.model import SCHEMA, empty_state, norm_crossfader, norm_eq, validate


def test_empty_state_has_four_decks():
    s = empty_state("abc", "virtualdj")
    assert s["schema"] == SCHEMA
    assert [d["id"] for d in s["decks"]] == [1, 2, 3, 4]
    assert s["decks"][0]["stems"] is None
    assert s["decks"][0]["effects"]["fx"]["slots"] == []


def test_crossfader_maps_to_signed():
    assert norm_crossfader(0.0) == -1.0
    assert norm_crossfader(0.5) == 0.0
    assert norm_crossfader(1.0) == 1.0


def test_eq_center_is_zero():
    assert norm_eq(0.5, 0.5) == 0.0
    assert norm_eq(1.0, 0.5) == 1.0
    assert norm_eq(0.0, 0.5) == -1.0


def test_validate_rejects_missing_deck_and_bad_range():
    s = empty_state("abc", "virtualdj")
    s["decks"].pop()
    s["mixer"]["crossfader"] = 2.0
    errs = validate(s)
    assert any("decks" in e for e in errs)
    assert any("crossfader" in e for e in errs)
