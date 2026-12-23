"""Section `type` schema and naming regressions (unittest)."""
import unittest

import numpy as np

import phrase_struct as PS
import sections as S
from test_phrase_struct import A, B, make_f


class TestTypeSchema(unittest.TestCase):
    def test_normalize_preserves_known_type(self):
        got = S.normalize(
            [{"t0": 0, "t1": 8, "energy": 0.5, "tier": "mid",
              "name": "x", "type": "drop"}],
            dur=8,
        )
        self.assertEqual(got[0]["type"], "drop")

    def test_normalize_drops_unknown_type(self):
        got = S.normalize(
            [{"t0": 0, "t1": 8, "energy": 0.5, "tier": "mid",
              "name": "x", "type": "solo"}],
            dur=8,
        )
        self.assertNotIn("type", got[0])

    def test_normalize_keeps_trans_ms(self):
        got = S.normalize(
            [{"t0": 0, "t1": 8, "energy": 0.5, "tier": "mid",
              "name": "x", "trans_ms": 250, "type": "groove"}],
            dur=8,
        )
        self.assertEqual(got[0]["trans_ms"], 250)
        self.assertEqual(got[0]["type"], "groove")

    def test_renumber_names_uses_type(self):
        xs = [
            {"t0": 0, "t1": 8, "energy": 0.4, "tier": "low", "type": "intro"},
            {"t0": 8, "t1": 16, "energy": 0.8, "tier": "high", "type": "drop"},
            {"t0": 16, "t1": 24, "energy": 0.8, "tier": "high", "type": "drop"},
            {"t0": 24, "t1": 32, "energy": 0.4, "tier": "low", "type": "outro"},
        ]
        S._renumber_names(xs)
        self.assertEqual(
            [x["name"] for x in xs], ["Intro", "Drop 1", "Drop 2", "Outro"]
        )

    def test_old_names_unchanged_without_type(self):
        xs = [
            {"t0": 0, "t1": 8, "energy": 0.4, "tier": "low"},
            {"t0": 8, "t1": 16, "energy": 0.8, "tier": "high"},
        ]
        S._renumber_names(xs)
        self.assertEqual(xs[0]["name"], "Intro")
        self.assertEqual(xs[1]["name"], "drop 1")

    def test_flash_policy(self):
        for typ in ("build",):
            self.assertEqual(
                S.section_flash_policy({"type": typ, "tier": "high"}), "deny")
        self.assertEqual(
            S.section_flash_policy({"type": "drop", "tier": "high"}), "prefer")
        self.assertEqual(
            S.section_flash_policy({"type": "drop", "tier": "mid"}), "neutral")
        self.assertEqual(
            S.section_flash_policy({"type": "drop", "tier": "low"}), "neutral")
        for typ in ("intro", "outro", "groove", "breakdown", "break", "verse", "chorus"):
            self.assertEqual(
                S.section_flash_policy({"type": typ, "tier": "high"}), "neutral")
        self.assertEqual(S.section_flash_policy({}), "neutral")

    def test_type_energy_rules(self):
        grid = {"bpm": 150.0, "beat_len": 0.4}
        rows = [
            {"t0": 0.0, "t1": 3.2, "energy": 0.63, "tier": "mid",
             "type": "drop"},
            {"t0": 3.2, "t1": 6.4, "energy": 0.74, "tier": "high",
             "type": "breakdown"},
            {"t0": 6.4, "t1": 19.2, "energy": 0.66, "tier": "mid",
             "type": "drop"},
            {"t0": 19.2, "t1": 22.4, "energy": 0.88, "tier": "high",
             "type": "drop"},
        ]
        out = PS._apply_type_energy_rules(rows, grid)
        self.assertEqual(out[0]["type"], "breakdown")
        self.assertEqual(out[1]["energy"], PS.BREAKDOWN_MAX_ENERGY)
        self.assertEqual(out[1]["tier"], "mid")
        self.assertEqual(out[2]["type"], "drop")
        self.assertEqual(out[3]["type"], "drop")

    def test_material_tier(self):
        # breakdown 永不选高动态
        self.assertEqual(
            S.section_material_tier({"type": "breakdown", "tier": "high"}), "mid")
        self.assertEqual(
            S.section_material_tier({"type": "breakdown", "tier": "low"}), "low")
        # build→高能量 drop 强制 mid；→mid drop 不强制
        self.assertEqual(
            S.section_material_tier(
                {"type": "build", "tier": "high"},
                {"type": "drop", "tier": "high"}), "mid")
        self.assertEqual(
            S.section_material_tier(
                {"type": "build", "tier": "high"},
                {"type": "drop", "tier": "mid"}), "high")
        # drop 只有 high 留 high；mid/low 回到自身
        self.assertEqual(
            S.section_material_tier({"type": "drop", "tier": "high"}), "high")
        self.assertEqual(
            S.section_material_tier({"type": "drop", "tier": "mid"}), "mid")
        self.assertEqual(
            S.section_material_tier({"type": "drop", "tier": "low"}), "low")


class TestGridFromMeta(unittest.TestCase):
    def test_preserves_variable_tempo_segments(self):
        segs = [{"t0": 10.0, "t1": 30.0, "bpm": 240.0,
                 "beat_len": 0.25, "anchor": 10.0}]
        got = S.grid_from_meta({
            "grid": {"anchor": 0.5, "beat_len": 0.5, "bpm": 120.0,
                     "segments": segs},
        })
        self.assertEqual(got["segments"], segs)

    def test_no_segments_key_when_grid_has_none(self):
        got = S.grid_from_meta({
            "grid": {"anchor": 0.5, "beat_len": 0.5, "bpm": 120.0},
        })
        self.assertNotIn("segments", got)


class TestTypeForT0(unittest.TestCase):
    def setUp(self):
        from section_ui import _type_for_t0
        self._type_for_t0 = _type_for_t0
        self.rows = [
            {"t0": 0.0, "type": "intro"},
            {"t0": 8.0, "type": "drop"},
            {"t0": 16.0, "type": "breakdown"},
            {"t0": 24.0},
        ]

    def test_exact_match(self):
        self.assertEqual(self._type_for_t0(self.rows, 8.0), "drop")

    def test_nearest_within_tolerance(self):
        self.assertEqual(self._type_for_t0(self.rows, 8.05), "drop")

    def test_outside_tolerance_is_absent(self):
        self.assertIsNone(self._type_for_t0(self.rows, 9.0))

    def test_closest_row_without_type_does_not_borrow_neighbour(self):
        self.assertIsNone(self._type_for_t0(self.rows, 24.05))

    def test_invalid_t0_is_absent(self):
        self.assertIsNone(self._type_for_t0(self.rows, "nope"))


class TestSectionIsDrop(unittest.TestCase):
    def test_tier_high_wins_and_type_can_add(self):
        # tier=high keeps the old stable behavior even if the heuristic type
        # says build/groove.
        self.assertTrue(
            S.section_is_drop({"type": "groove", "tier": "high", "name": "Drop 1"})
        )
        # A mid-tier section can become a drop only via type=drop.
        self.assertTrue(S.section_is_drop({"type": "drop", "tier": "mid", "name": "x"}))
        # type=groove suppresses a legacy "Drop" name on a mid section.
        self.assertFalse(
            S.section_is_drop({"type": "groove", "tier": "mid", "name": "Drop 1"})
        )

    def test_old_fallback(self):
        self.assertTrue(S.section_is_drop({"tier": "high", "name": "中段 1"}))
        self.assertTrue(S.section_is_drop({"tier": "mid", "name": "drop 1"}))
        self.assertFalse(S.section_is_drop({"tier": "mid", "name": "中段 1"}))
        self.assertFalse(S.section_is_drop(None))


class TestTimbreHelpers(unittest.TestCase):
    def test_same_shape_distance_is_zero(self):
        f = make_f([A] * 8)
        d = S.timbre_dist_spans(f, 0.0, 16.0, 16.0, 32.0, 0.1)
        self.assertAlmostEqual(d, 0.0, places=6)

    def test_split_timbre_halves_uses_existing_threshold(self):
        f = make_f([A] * 4 + [B] * 4)
        segs = [{"t0": 0.0, "t1": 32.0, "energy": 0.7,
                 "tier": "high", "name": "x"}]
        old = S._TIMBRE_SPLIT_DIST
        S._TIMBRE_SPLIT_DIST = 0.01
        try:
            got = S._split_timbre_halves(segs, f, None, 0.1, 0.0, 0.5)
        finally:
            S._TIMBRE_SPLIT_DIST = old
        self.assertEqual(len(got), 2)
        self.assertAlmostEqual(got[0]["t1"], 16.0, places=3)
