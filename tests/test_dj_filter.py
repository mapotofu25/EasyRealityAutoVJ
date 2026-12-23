from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from dj_filter import FilterBinding, FilterController, apply_override


class FilterTests(unittest.TestCase):
    def setUp(self):
        self.choose = Mock(side_effect=lambda pool, k: pool[:k])
        self.controller = FilterController(
            ("bloom", "chromatic", "softfocus", "spectrum", "deform"),
            choose=self.choose,
        )
        self.fixed = FilterBinding("fixed", left="softfocus", right="chromatic")
        self.random = FilterBinding("random", pool=("bloom", "chromatic"))

    def read(self, position, now=0.0, binding=None, route=("src", 1, 0), audio=False):
        return self.controller.update(binding or self.random, route=route, position=position,
                                      now=now, has_audio=audio)

    def test_fixed_both_directions_full_range(self):
        for position, effect, strength in ((0, "softfocus", 1), (0.35, "softfocus", 0.3),
                                            (0.65, "chromatic", 0.3), (1, "chromatic", 1)):
            (name, value), = self.read(position, binding=self.fixed).items()
            self.assertEqual(name, effect)
            self.assertAlmostEqual(value, strength)
        self.choose.assert_not_called()

    def test_random_stays_latched_until_stable_center(self):
        self.assertEqual(self.read(0.25), {"bloom": 0.5, "chromatic": 0.5})
        self.assertEqual(self.read(1, 0.1), {"bloom": 1, "chromatic": 1})
        self.assertIsNone(self.read(0.5, 0.2))
        self.assertIsNone(self.read(0.495, 0.22))
        self.assertEqual(self.read(0, 0.24), {"bloom": 1, "chromatic": 1})
        self.choose.assert_called_once_with(self.random.pool, 2)
        self.assertIsNone(self.read(0.505, 0.3))
        self.assertIsNone(self.read(0.5, 0.4))
        self.read(0.75, 0.5)
        self.assertEqual(self.choose.call_count, 2)

    def test_unknown_or_disabled_never_applies(self):
        for binding in (FilterBinding(), FilterBinding("random"), FilterBinding("fixed"),
                        FilterBinding("fixed", right="invalid")):
            self.assertIsNone(self.read(0.75, binding=binding))
        self.choose.assert_not_called()

    def test_invalid_samples_release_old_gesture(self):
        for bad in (None, True, "0.5", -0.01, 1.01, float("nan"), float("inf")):
            self.read(0)
            self.assertIsNone(self.read(bad))
            self.choose.reset_mock()
            self.read(0)
            self.choose.assert_called_once()

    def test_change_song_deck_session_disconnect_or_disable(self):
        for route in (("src", 1, 0), ("src", 1, 1), ("src", 2, 1), ("new", 2, 1)):
            self.read(0, route=route)
        self.assertEqual(self.choose.call_count, 4)
        self.assertIsNone(self.read(0, route=None))
        self.read(0, route=("new", 2, 1))
        self.assertIsNone(self.read(0, binding=FilterBinding()))
        self.read(0)
        self.assertEqual(self.choose.call_count, 6)

    def test_missing_audio_does_not_select_spectrum_or_reroll(self):
        binding = FilterBinding("random", pool=("spectrum", "deform", "bad", "bloom"))
        self.read(0, binding=binding)
        self.choose.assert_called_once_with(("bloom",), 1)
        self.controller.reset()
        self.assertEqual(self.read(0, binding=binding, audio=True), {"deform": 1, "bloom": 1})
        self.assertEqual(self.read(0, binding=binding), {"bloom": 1})
        self.assertEqual(self.read(0, binding=binding, audio=True), {"deform": 1, "bloom": 1})
        self.assertEqual(self.choose.call_count, 2)

    def test_override_after_global_and_manual_strengths(self):
        override = self.read(0.75, binding=self.fixed)
        for global_level in (0, 0.5, 1):
            active = [("chromatic", 0.6 * global_level), ("bloom", 0.1)] if global_level else []
            original = list(active)
            self.assertEqual(apply_override(active, override),
                             [("chromatic", 0.5)] + original[1:])
            self.assertEqual(active, original)
            self.assertEqual(apply_override(active, self.read(0.5, binding=self.fixed)), original)
        self.assertEqual(apply_override([("bloom", 0.1)], override),
                         [("bloom", 0.1), ("chromatic", 0.5)])

    def test_distinct_pair_and_audio_loss(self):
        binding = FilterBinding("random", pool=("bloom", "bloom", "deform", "chromatic"))
        pair = self.read(0.75, binding=binding, audio=True)
        self.assertEqual(pair, {"bloom": 0.5, "deform": 0.5})
        self.assertEqual(apply_override([("bloom", 0.1)], pair),
                         [("bloom", 0.5), ("deform", 0.5)])
        self.assertEqual(self.read(0, binding=binding), {"bloom": 1})
        self.choose.assert_called_once_with(("bloom", "deform", "chromatic"), 2)
