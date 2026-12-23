"""Build Up amplitude is sampled once for all routes, independent of timing."""
from types import SimpleNamespace
import pytest
import build_up_fx as fx
from show_output import prepare


@pytest.mark.parametrize('mode', [*fx.MODES.values(), fx.FLASH_MODE])
def test_strength_changes_only_amplitude(mode):
    plan = (mode, 21.5, .52, .43, .37, .94, 18.5)
    for value in (None, "standard", "future", 123, {}, []):
        assert fx.apply_strength(plan, {"build_up_strength": value}) is plan
    soft, strong = (fx.apply_strength(plan, {"build_up_strength": value})
                    for value in ("soft", "strong"))
    assert 0 < soft[2] < plan[2] < strong[2] <= 1
    assert soft[:2] == plan[:2] == strong[:2]
    assert soft[4:] == plan[4:] == strong[4:]
    if mode != fx.FLASH_MODE:
        assert soft[3] < plan[3] < strong[3]
    assert fx.apply_strength(None, {"build_up_strength": "strong"}) is None


@pytest.mark.parametrize("mode", [None, "single", "multi"])
@pytest.mark.parametrize("flash", [False, True])
def test_strength_at_publish_boundary(mode, flash):
    data = {"build_up_effect": "random"}
    show = SimpleNamespace(_out_cfg={"mode": mode} if mode else None,
                           _phase_set=lambda *_: None, cfg=data, _plan_rev=1, _plan_rev_ready=1)
    plan = (1, 10., .5, .3, .4, .5, 8.)
    def sample(snap, choice):
        assert choice == "random"
        if flash:
            return 225
        show._bu_effect = plan
        return 0
    show._build_up_flash_alpha = sample
    values = []
    for level in ("soft", "standard", "strong"):
        data["build_up_strength"] = level
        prepare(show, {})
        assert show._bu_flash_alpha == 0
        assert show._bu_effect[0] == (11 if flash else 1)
        values.append(show._bu_effect[2])
    assert 0 < values[0] < values[1] < values[2] <= 1.
    assert values[1] == (225 / 255 if flash else .5)
