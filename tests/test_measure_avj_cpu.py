"""Synthetic process times only. Do not query any live process here."""
from types import SimpleNamespace
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from measure_avj_cpu import percentages, sample


def test_machine_normalized_group_excludes_reused_or_new_pids():
    before = {10: (1, 0), 11: (2, 5000), 12: (3, 1)}
    after = {10: (1, 10_000_000), 11: (2, 5_005_000), 12: (8, 600), 13: (9, 75)}
    assert percentages(before, after, elapsed=2.0, cpus=4) == {10: 12.5, 11: 6.25}


def test_sampler_rejects_invalid_descendants_and_missing_root():
    api = SimpleNamespace(children=lambda: {10: [11, 12, 13], 11: [14], 20: [21]},
                          read={10: (2, 0), 11: (3, 0), 12: (1, 0), 14: (4, 0)}.get)
    result, skipped = sample(api, 10)
    assert set(result) == {10, 11, 14}
    assert skipped == 2
    with pytest.raises(RuntimeError):
        sample(api, 99)
