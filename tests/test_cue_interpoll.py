from types import SimpleNamespace
from unittest.mock import patch
import pytest
import engine


def sample(now, **options):
    state = dict(_cue_pos_next_t=10.2, _cue_pos_src="fp", _cue_pos_beats=24.,
                 _cue_fw_on=False, _cue_fw_rate=1.2, _cue_pos_bl=.5,
                 _cue_fw_pos=24., _cue_fw_t=10.,
                 _cue_pos_tracker=SimpleNamespace(pos_beats_at=lambda t: 24+(t-10)*2.1))
    state.update(options)
    obj = SimpleNamespace(**state)
    with patch.object(engine.time, "perf_counter", return_value=now):
        engine.AutoVJEngine._cue_auto_position(obj)
    return obj._cue_pos_beats


def test_tracker_advances_between_recognition_updates():
    assert [sample(10+i/30) for i in range(6)] == pytest.approx([24+i*.07 for i in range(6)])


def test_lost_position_uses_only_last_accepted_rate():
    assert sample(10.1, _cue_fw_on=True) == pytest.approx(24.24)
    assert sample(10.1, _cue_pos_tracker=SimpleNamespace(pos_beats_at=lambda t: None)) == 24.


@pytest.mark.parametrize("src", ["dj", "manual", "fp_sync", "wallclock"])
def test_other_position_sources_do_not_move(src):
    assert sample(10.1, _cue_pos_src=src) == 24.


def test_no_position_is_not_reacquired_between_polls():
    assert sample(10.1, _cue_pos_beats=None) is None
    assert sample(10.1, _cue_manual_clock=True) == 24.

