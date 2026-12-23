# -*- coding: utf-8 -*-
"""DJ 仪表盘 UI：只读渲染 Hub 快照，不发网络请求。"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from dj.model import empty_state
from dj_ui.deck_card import DeckCard
from dj_ui.main_window import DjMainWindow


def test_deck_card_null_as_dash(qtbot):
    w = DeckCard(1)
    qtbot.addWidget(w)
    s = empty_state("s", "virtualdj")
    w.update_state(s["decks"][0], s["caps"])
    assert w.title_label.text() == "—"
    assert w.bpm_label.text() == "—"
    assert w.rate_label.text() == "—"


def test_main_window_renders_deck_and_mix(qtbot):
    w = DjMainWindow()
    qtbot.addWidget(w)
    s = empty_state("s", "virtualdj")
    d = s["decks"][0]
    d.update({"playing": True, "loaded": True, "bpm": 128.0, "rate": 1.0,
              "fader": 0.8, "trim": 0.6, "eq": {"low": -0.2, "mid": 0.0,
                                               "high": 0.1}})
    d["track"]["title"] = "Test Track"
    d["track"]["artist"] = "Tester"
    d["loop"].update({"on": True, "beats": 8, "pos": 0.4, "iter": 2, "step": 1})
    s["mix"] = {"audible": [1], "weights": {"1": 1.0}, "dominant": 1,
                "tempo": {"deck": 1, "bpm": 128.0, "synced": False, "decks": []}}
    w.set_state(s)
    assert w.cards[0].title_label.text() == "Test Track"
    assert "128" in w.cards[0].bpm_label.text()
    assert "LOOP" in w.cards[0].loop_label.text()
    assert w.mixer.audible_label.text() == "1"
    assert w.mixer.dominant_label.text() == "1"


def test_main_window_attach_hub_timer(qtbot):
    w = DjMainWindow()
    qtbot.addWidget(w)

    class _Hub:
        def snapshot(self):
            return empty_state("s", "virtualdj")

    w.attach_hub(_Hub())
    assert w.timer.isActive()
    w.detach()
    assert not w.timer.isActive()

def test_stem_off_is_dimmed(qtbot):
    from dj.model import empty_state
    w = DeckCard(1)
    qtbot.addWidget(w)
    s = empty_state("s", "virtualdj")
    d = s["decks"][0]
    d["stems"] = {"v": 0.7, "m": 0.0, "b": 0.4, "d": 0.2}
    d["stems_on"] = {"v": True, "m": False, "b": True, "k": True, "h": False}
    w.update_state(d, s["caps"])
    assert w.stem_bars["v"]._on is True
    assert w.stem_bars["m"]._on is False
    assert w.stem_bars["d"]._on is False

def test_stem_pad_on_overrides_volume(qtbot):
    w = DeckCard(1)
    qtbot.addWidget(w)
    s = empty_state("s", "virtualdj")
    d = s["decks"][0]
    d["stems"] = {"v": 0.7, "m": 0.5, "b": 0.4, "d": 0.2}
    d["stems_vol"] = {"v": 0.8, "m": 0.8, "b": 0.8, "k": 0.8, "h": 0.8}
    d["stems_pad"] = {"v": True, "m": False, "b": False, "k": False, "h": False}
    w.update_state(d, s["caps"])
    assert w.stem_bars["v"]._on is True
    assert w.stem_bars["m"]._on is False
    assert w.stem_bars["d"]._on is False

def test_stem_all_conditions_must_be_true(qtbot):
    w = DeckCard(1)
    qtbot.addWidget(w)
    s = empty_state("s", "virtualdj")
    d = s["decks"][0]
    d["stems"] = {"v": 0.0, "m": 0.5, "b": 0.5, "d": 0.5}
    d["stems_vol"] = {"v": 0.0, "m": 0.8, "b": 0.8, "k": 0.8, "h": 0.8}
    d["stems_pad"] = {"v": False, "m": False, "b": False, "k": False, "h": False}
    w.update_state(d, s["caps"])
    assert w.stem_bars["v"]._on is False   # volume 0 -> off
    assert w.stem_bars["m"]._on is False   # pad 关闭 -> off

def test_duration_stays_original_when_rate_changes(qtbot):
    w = DeckCard(1)
    qtbot.addWidget(w)
    s = empty_state("s", "virtualdj")
    d = s["decks"][0]
    d["rate"] = 1.2
    d["pos"] = 60.0
    d["track"]["duration"] = 240.0
    w.update_state(d, s["caps"])
    assert "4:00.0" in w.pos_label.text()
    assert "1:00.0" in w.pos_label.text()

def test_stem_http_without_levels(qtbot):
    w = DeckCard(1)
    qtbot.addWidget(w)
    s = empty_state("s", "virtualdj")
    d = s["decks"][0]
    d["stems"] = None
    d["stems_pad"] = {"v": True, "m": False, "b": True, "k": True, "h": False}
    d["stems_vol"] = {"v": 0.5, "m": 0.5, "b": 0.5, "k": 0.5, "h": 0.5}
    w.update_state(d, s["caps"])
    assert w.stem_bars["v"]._on is True
    assert w.stem_bars["m"]._on is False
    assert "50%" in w.stem_bars["v"].value.text()
