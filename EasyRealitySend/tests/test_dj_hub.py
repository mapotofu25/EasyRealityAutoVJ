# -*- coding: utf-8 -*-
"""Hub：字段 TTL、mashup 权重、tempo 参考。"""

from dj.hub import DjHub


def test_continuous_fields_expire_but_text_survives():
    h = DjHub("s", "virtualdj")
    h.set_deck(1, t=100.0, playing=True, fader=0.8, bpm=128.0)
    h.set_deck(1, t=100.0, track={"title": "T", "artist": "A"})
    snap = h.snapshot(100.0)
    assert snap["decks"][0]["fader"] == 0.8
    assert h.snapshot(116.6)["decks"][0]["fader"] is None
    assert h.snapshot(116.6)["decks"][0]["track"]["title"] == "T"


def test_mashup_weights_normalize():
    h = DjHub("s", "virtualdj")
    h.set_deck(1, t=100.0, playing=True, fader=0.8, trim=0.5)
    h.set_deck(2, t=100.0, playing=True, fader=0.2, trim=0.5)
    mix = h.snapshot(100.0)["mix"]
    assert mix["audible"] == [1, 2]
    assert abs(sum(mix["weights"].values()) - 1.0) < 1e-6
    assert mix["dominant"] == 1


def test_tempo_synced_only_when_bpms_match():
    h = DjHub("s", "virtualdj")
    h.set_deck(1, t=100.0, playing=True, fader=1.0, bpm=128.0, sync=True)
    h.set_deck(2, t=100.0, playing=True, fader=1.0, bpm=128.0, sync=True)
    assert h.snapshot(100.0)["mix"]["tempo"]["synced"] is True
    h.set_deck(2, t=100.0, bpm=130.0, sync=False)
    assert h.snapshot(100.0)["mix"]["tempo"]["synced"] is False

def test_stems_merge_per_name():
    h = DjHub("s", "virtualdj")
    h.set_deck(1, t=100.0, stems={"v": 0.5})
    h.set_deck(1, t=100.0, stems={"b": 0.8})
    s = h.snapshot(100.0)["decks"][0]["stems"]
    assert s["v"] == 0.5 and s["b"] == 0.8

def test_rate_computed_from_bpm_and_base():
    h = DjHub("s", "virtualdj")
    h.set_deck(1, t=100.0, bpm=128.0, base_bpm=120.0)
    assert abs(h.snapshot(100.0)["decks"][0]["rate"] - 128.0 / 120.0) < 1e-6

def test_set_caps_marks_supported_fields():
    h = DjHub("s", "virtualdj")
    h.set_caps(eq=True, stems=True)
    caps = h.snapshot(100.0)["caps"]
    assert caps["eq"] is True and caps["stems"] is True
    assert caps["fx"] is False

def test_mashup_weights_four_decks():
    h = DjHub("s", "virtualdj")
    for i in range(1, 5):
        h.set_deck(i, t=100.0, playing=True, fader=1.0, trim=0.5, bpm=128.0)
    mix = h.snapshot(100.0)["mix"]
    assert mix["audible"] == [1, 2, 3, 4]
    assert set(mix["weights"]) == {"1", "2", "3", "4"}
    assert all(abs(v - 0.25) < 1e-6 for v in mix["weights"].values())
    assert mix["dominant"] == 1
