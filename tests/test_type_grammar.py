# -*- coding: utf-8 -*-
"""Unit tests for the energy-region section grammar (no external runtime data)."""
import unittest

import type_grammar


def _secs(energies, step=15.0):
    out = []
    for i, e in enumerate(energies):
        out.append({"t0": i * step, "t1": (i + 1) * step,
                    "energy": e, "tier": "high" if e >= 0.72 else "low"})
    return out


class TestGrammar(unittest.TestCase):
    def test_low_energy_is_never_drop(self):
        secs = _secs([0.10, 0.20, 0.35, 0.28, 0.75, 0.80, 0.95, 0.90,
                      0.20, 0.25, 0.30, 0.20])
        types = type_grammar.label(secs, {"beat_len": 0.4, "bpm": 150})
        for e, t in zip([s["energy"] for s in secs], types):
            if e < 0.60:
                self.assertNotEqual(t, "drop", (e, t))

    def test_high_region_produces_a_drop(self):
        secs = _secs([0.20] * 4 + [0.75, 0.82, 0.95, 0.90] + [0.20, 0.20])
        types = type_grammar.label(secs, {"beat_len": 0.4, "bpm": 150})
        self.assertIn("drop", types)

    def test_merge_never_exceeds_64_beats(self):
        secs = _secs([0.80] * 10, step=15.0)
        out = type_grammar.apply(secs, {"beat_len": 0.4, "bpm": 150}, merge=True)
        for s in out:
            beats = (float(s["t1"]) - float(s["t0"])) / 0.4
            self.assertLessEqual(beats, 64.5, s)

    def test_low_lead_in_without_model_is_not_forced_build(self):
        # No model probabilities: the low/mid lead-in must NOT be hard-coded
        # as a buildup just because a drop follows it.
        secs = _secs([0.15, 0.20, 0.40, 0.82, 0.90, 0.20, 0.20])
        types = type_grammar.label(secs, {"beat_len": 0.4, "bpm": 150})
        self.assertNotEqual(types[2], "build", types)

    def test_confident_model_marks_low_lead_in_build(self):
        secs = _secs([0.15, 0.20, 0.40, 0.82, 0.90, 0.20, 0.20])
        secs[2]["p_build"] = 0.80
        secs[2]["p_drop"] = 0.10
        types = type_grammar.label(secs, {"beat_len": 0.4, "bpm": 150})
        self.assertEqual(types[2], "build", types)

    def test_model_can_override_structural_drop_to_build(self):
        secs = _secs([0.20] * 4 + [0.75, 0.82, 0.95, 0.90] + [0.20, 0.20])
        secs[7]["p_build"] = 0.80
        secs[7]["p_drop"] = 0.10
        types = type_grammar.label(secs, {"beat_len": 0.4, "bpm": 150})
        self.assertEqual(types[7], "build", types)

    def test_model_can_demote_structural_build_to_drop(self):
        secs = _secs([0.20] * 4 + [0.75, 0.82] + [0.20, 0.20])
        secs[4]["p_build"] = 0.10
        secs[4]["p_drop"] = 0.80
        types = type_grammar.label(secs, {"beat_len": 0.4, "bpm": 150})
        self.assertEqual(types[4], "drop", types)

    def test_first_short_trim_is_removed(self):
        secs = [{"t0": 0.0, "t1": 1.2, "energy": 0.0, "tier": "low"},
                {"t0": 1.2, "t1": 16.0, "energy": 0.2, "tier": "low"},
                {"t0": 16.0, "t1": 31.0, "energy": 0.8, "tier": "high"},
                {"t0": 31.0, "t1": 46.0, "energy": 0.9, "tier": "high"}]
        out = type_grammar.apply(secs, {"beat_len": 0.4, "bpm": 150}, merge=False)
        self.assertEqual(out[0]["t0"], 0.0)
        self.assertNotEqual(out[0]["type"], "drop")


if __name__ == "__main__":
    unittest.main()
