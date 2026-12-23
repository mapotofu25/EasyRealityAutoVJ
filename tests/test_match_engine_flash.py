# -*- coding: utf-8 -*-
"""Flash-policy regressions for match_clips (high energy follows energy, drop prefers, build denies)."""
import unittest

from match_engine import match_clips
from tags_def import DYNAMIC_FLICKER, DYNAMIC_HIGH, DYNAMIC_LOW, DYNAMIC_MID


class Clip:
    def __init__(self, path, tags, role="bg", score=0.8):
        self.path = path
        self.kind = "video"
        self.excluded = False
        self.roles = {"bg": role == "bg", "fg": role == "fg"}
        self.tags = list(tags)
        self.manual_tags = []
        self.disabled_tags = []
        self.score = score

    def all_tags(self):
        return list(self.tags)


def library():
    return {
        "f1": Clip("f1", [DYNAMIC_HIGH, DYNAMIC_FLICKER]),
        "f2": Clip("f2", [DYNAMIC_HIGH, DYNAMIC_FLICKER]),
        "h1": Clip("h1", [DYNAMIC_HIGH]),
        "h2": Clip("h2", [DYNAMIC_HIGH]),
        "m1": Clip("m1", [DYNAMIC_MID]),
        "l1": Clip("l1", [DYNAMIC_LOW]),
    }


class TestMatchClipsFlash(unittest.TestCase):
    def test_high_drop_prefers_flicker(self):
        got = match_clips(0.9, library(), role="bg", n=10, tier="high",
                          allow_flash=True, prefer_flash=True)
        self.assertTrue(got)
        self.assertEqual(got[0].path[:1], "f")
        self.assertEqual({c.path for c in got[:2]}, {"f1", "f2"})
        self.assertIn("h1", [c.path for c in got])

    def test_intro_outro_high_energy_allow_flicker(self):
        # Intro/Outro no longer force-deny: at high energy they follow energy.
        for energy in (0.73, 0.9):
            got = match_clips(energy, library(), role="bg", n=10, tier="high",
                              allow_flash=True, prefer_flash=False)
            self.assertTrue(got)
            self.assertIn(DYNAMIC_FLICKER,
                          [t for c in got for t in c.all_tags()])
            self.assertTrue({"f1", "f2"} <= {c.path for c in got})

    def test_build_denies_flicker_at_high_energy(self):
        got = match_clips(0.9, library(), role="bg", n=10, tier="high",
                          allow_flash=False, prefer_flash=False)
        self.assertTrue(got)
        self.assertNotIn(DYNAMIC_FLICKER, [t for c in got for t in c.all_tags()])
        self.assertEqual({c.path for c in got[:2]}, {"h1", "h2"})

    def test_mid_drop_uses_mid_not_high(self):
        got = match_clips(0.6, library(), role="bg", n=10, tier="mid",
                          allow_flash=True, prefer_flash=False)
        self.assertTrue(got)
        self.assertFalse(any(DYNAMIC_HIGH in c.all_tags() for c in got))
        self.assertFalse(any(DYNAMIC_FLICKER in c.all_tags() for c in got))
        self.assertEqual(got[0].path, "m1")


if __name__ == "__main__":
    unittest.main()
