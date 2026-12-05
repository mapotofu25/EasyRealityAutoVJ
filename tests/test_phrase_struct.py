"""Phrase-structure type rules (unittest; pytest is not installed in this env)."""
import threading
import unittest

import numpy as np

import phrase_struct as ps

A = np.array([.2, .1, .1, .1, .1, .1, .1, .1])
B = np.array([.1, .1, .1, .1, .1, .1, .1, .3])
D = np.array([.02, .02, .02, .02, .02, .02, .02, .9])
RISE = np.array([.15, .1, .1, .1, .1, .1, .1, .15])


def make_f(blocks, frames=40, dt=0.1, flat=False):
    eb = np.repeat(np.asarray(blocks, float), frames, axis=0)
    n = eb.shape[0]
    f = {
        "dt": dt,
        "nf": n,
        "Eband": eb,
        "Elow": eb[:, 0].copy(),
        "Emid": eb[:, 1:4].mean(1),
        "Ehigh": eb[:, 4:].mean(1),
        "flux": np.ones(n),
        "flux_low": np.ones(n),
        "c_low": np.ones(n) * 100.0,
    }
    if flat:
        for k in ("Eband", "Elow", "Emid", "Ehigh"):
            f[k] = np.ones_like(f[k]) * 0.1
    return f


def stat(i, n, beats, e, rise=0.0, prev_e=0.5, next_e=0.5, tier="mid"):
    return {
        "index": i,
        "n": n,
        "beats": beats,
        "e": e,
        "rise": rise,
        "prev_e": prev_e,
        "next_e": next_e,
        "tier": tier,
    }


class TestClassifyFromStats(unittest.TestCase):
    def test_intro_and_outro(self):
        stats = [stat(0, 3, 32, 0.45), stat(1, 3, 32, 0.60), stat(2, 3, 32, 0.40)]
        self.assertEqual(ps.classify_from_stats(stats), ["intro", "groove", "outro"])

    def test_build_then_drop(self):
        stats = [
            stat(0, 3, 8, 0.40, rise=0.0, next_e=0.70),
            stat(1, 3, 16, 0.55, rise=0.30, next_e=0.82),
            stat(2, 3, 32, 0.82, prev_e=0.55, next_e=0.45),
        ]
        self.assertEqual(ps.classify_from_stats(stats), ["intro", "build", "drop"])

    def test_breakdown_break_groove(self):
        stats = [
            stat(0, 3, 32, 0.80, prev_e=0.70, next_e=0.30),
            stat(1, 3, 24, 0.35, prev_e=0.80, next_e=0.35),
            stat(2, 3, 8, 0.30, prev_e=0.35, next_e=0.35),
            stat(3, 3, 32, 0.65, prev_e=0.30, next_e=0.65),
        ]
        self.assertEqual(
            ps.classify_from_stats(stats), ["drop", "breakdown", "break", "groove"]
        )


class TestClassifySections(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(ps.classify_sections([], {}), [])

    def test_two_beat_not_intro(self):
        stats = [stat(0, 1, 2, 0.30)]
        self.assertEqual(ps.classify_from_stats(stats), ["groove"])


class TestDefrag(unittest.TestCase):
    def test_merge_short_fragment(self):
        f = make_f([A] * 4 + [A] * 1 + [A] * 4)
        grid = {"anchor": 0.0, "beat_len": 0.5}
        secs = [
            {"t0": 0.0, "t1": 16.0, "energy": 0.6, "tier": "mid", "name": "a"},
            {"t0": 16.0, "t1": 20.0, "energy": 0.58, "tier": "mid", "name": "b"},
            {"t0": 20.0, "t1": 36.0, "energy": 0.60, "tier": "mid", "name": "c"},
        ]
        got = ps.defrag_sections(secs, f, grid)
        self.assertEqual(len(got), 2)

    def test_keep_strong_build_fragment(self):
        f = make_f([A] * 4 + [RISE] * 2 + [B] * 4)
        grid = {"anchor": 0.0, "beat_len": 0.5}
        secs = [
            {"t0": 0.0, "t1": 16.0, "energy": 0.5, "tier": "mid", "name": "a"},
            {"t0": 16.0, "t1": 24.0, "energy": 0.7, "tier": "high", "name": "b"},
            {"t0": 24.0, "t1": 40.0, "energy": 0.8, "tier": "high", "name": "c"},
        ]
        got = ps.defrag_sections(secs, f, grid)
        self.assertEqual(len(got), 3)

    def test_merge_56_plus_8_when_timbre_same(self):
        f = make_f([A] * 8)
        grid = {"anchor": 0.0, "beat_len": 0.5}
        secs = [
            {"t0": 0.0, "t1": 28.0, "energy": 0.6, "tier": "mid", "name": "a"},
            {"t0": 28.0, "t1": 32.0, "energy": 0.6, "tier": "mid", "name": "b"},
        ]
        got = ps.defrag_sections(secs, f, grid)
        self.assertEqual(len(got), 1)
        self.assertAlmostEqual(got[0]["t1"], 32.0, places=3)

    def test_never_creates_over_64_beats(self):
        f = make_f([A] * 9)
        grid = {"anchor": 0.0, "beat_len": 0.5}
        secs = [
            {"t0": 0.0, "t1": 32.0, "energy": 0.7, "tier": "high", "name": "a"},
            {"t0": 32.0, "t1": 36.0, "energy": 0.7, "tier": "high", "name": "b"},
        ]
        got = ps.defrag_sections(secs, f, grid)
        self.assertEqual(len(got), 2)
        for s in got:
            self.assertLessEqual((s["t1"] - s["t0"]) / 0.5, 64.0 + 0.1)

    def test_tolerant_56_plus_8_never_exceeds_64(self):
        f = make_f([A] * 9)
        grid = {"anchor": 0.0, "beat_len": 0.5}
        secs = [
            {"t0": 0.0, "t1": 29.5, "energy": 0.6, "tier": "mid", "name": "a"},
            {"t0": 29.5, "t1": 35.0, "energy": 0.6, "tier": "mid", "name": "b"},
        ]
        got = ps.defrag_sections(secs, f, grid)
        self.assertEqual(len(got), 2)
        for s in got:
            self.assertLessEqual((s["t1"] - s["t0"]) / 0.5, 64.0 + 0.1)

    def test_no_grid_returns_copies_unchanged(self):
        f = make_f([A] * 4)
        secs = [
            {"t0": 0.0, "t1": 16.0, "energy": 0.6, "tier": "mid", "name": "a"},
            {"t0": 16.0, "t1": 20.0, "energy": 0.58, "tier": "mid", "name": "b"},
            {"t0": 20.0, "t1": 36.0, "energy": 0.60, "tier": "mid", "name": "c"},
        ]
        got = ps.defrag_sections(secs, f, None)
        self.assertEqual([(s["t0"], s["t1"]) for s in got],
                         [(s["t0"], s["t1"]) for s in secs])
        self.assertIsNot(got[0], secs[0])

    def test_zero_beat_len_returns_copies_unchanged(self):
        f = make_f([A] * 4)
        grid = {"anchor": 0.0, "beat_len": 0.0}
        secs = [
            {"t0": 0.0, "t1": 16.0, "energy": 0.6, "tier": "mid", "name": "a"},
            {"t0": 16.0, "t1": 20.0, "energy": 0.58, "tier": "mid", "name": "b"},
            {"t0": 20.0, "t1": 36.0, "energy": 0.60, "tier": "mid", "name": "c"},
        ]
        got = ps.defrag_sections(secs, f, grid)
        self.assertEqual([(s["t0"], s["t1"]) for s in got],
                         [(s["t0"], s["t1"]) for s in secs])

    def test_merge_eight_beat_break(self):
        # A flat 8-beat low transition between long highs is the kind of
        # fragment the user calls "碎"; it merges by default.  A short *drop*
        # with strong high contrast is still kept (next test).
        f = make_f([A] * 9)
        grid = {"anchor": 0.0, "beat_len": 0.5}
        secs = [
            {"t0": 0.0, "t1": 16.0, "energy": 0.8, "tier": "high", "name": "a"},
            {"t0": 16.0, "t1": 20.0, "energy": 0.2, "tier": "low", "name": "b"},
            {"t0": 20.0, "t1": 36.0, "energy": 0.8, "tier": "high", "name": "c"},
        ]
        got = ps.defrag_sections(secs, f, grid)
        self.assertEqual(len(got), 2)

    def test_merge_eight_beat_drop(self):
        # Static 8-beat high fragments are exactly what the user calls "碎";
        # they merge unless the fragment has a strong rise/fall.  A real
        # build fragment is covered by test_keep_strong_build_fragment.
        f = make_f([A] * 9)
        grid = {"anchor": 0.0, "beat_len": 0.5}
        secs = [
            {"t0": 0.0, "t1": 16.0, "energy": 0.4, "tier": "mid", "name": "a"},
            {"t0": 16.0, "t1": 20.0, "energy": 0.9, "tier": "high", "name": "b"},
            {"t0": 20.0, "t1": 36.0, "energy": 0.4, "tier": "mid", "name": "c"},
        ]
        got = ps.defrag_sections(secs, f, grid)
        self.assertEqual(len(got), 2)

    def test_split_48_at_32(self):
        f = make_f([A] * 4 + [D] * 2)
        grid = {"anchor": 0.0, "beat_len": 0.5}
        secs = [{"t0": 0.0, "t1": 24.0, "energy": 0.6, "tier": "mid", "name": "x"}]
        import sections as S

        old = S._TIMBRE_SPLIT_DIST
        S._TIMBRE_SPLIT_DIST = 0.6
        try:
            got = ps.defrag_sections(secs, f, grid)
        finally:
            S._TIMBRE_SPLIT_DIST = old
        self.assertEqual(len(got), 2)
        self.assertAlmostEqual(got[0]["t1"], 16.0, places=3)
        self.assertAlmostEqual(got[1]["t0"], 16.0, places=3)

    def test_keep_48_when_timbre_similar(self):
        f = make_f([A] * 6)
        grid = {"anchor": 0.0, "beat_len": 0.5}
        secs = [{"t0": 0.0, "t1": 24.0, "energy": 0.6, "tier": "mid", "name": "x"}]
        got = ps.defrag_sections(secs, f, grid)
        self.assertEqual(len(got), 1)
        self.assertAlmostEqual(got[0]["t1"], 24.0, places=3)

    def test_merge_56_plus_8_when_split_threshold_disabled(self):
        f = make_f([A] * 7 + [B])
        grid = {"anchor": 0.0, "beat_len": 0.5}
        secs = [
            {"t0": 0.0, "t1": 28.0, "energy": 0.6, "tier": "mid", "name": "a"},
            {"t0": 28.0, "t1": 32.0, "energy": 0.6, "tier": "mid", "name": "b"},
        ]
        import sections as S

        old = S._TIMBRE_SPLIT_DIST
        S._TIMBRE_SPLIT_DIST = 0.0
        try:
            got = ps.defrag_sections(secs, f, grid)
        finally:
            S._TIMBRE_SPLIT_DIST = old
        self.assertEqual(len(got), 1)
        self.assertAlmostEqual(got[0]["t1"], 32.0, places=3)

    def test_split_56_plus_8_when_timbre_differs(self):
        f = make_f([A] * 7 + [B])
        grid = {"anchor": 0.0, "beat_len": 0.5}
        secs = [
            {"t0": 0.0, "t1": 28.0, "energy": 0.6, "tier": "mid", "name": "a"},
            {"t0": 28.0, "t1": 32.0, "energy": 0.6, "tier": "mid", "name": "b"},
        ]
        import sections as S

        old = S._TIMBRE_SPLIT_DIST
        S._TIMBRE_SPLIT_DIST = 0.01
        try:
            got = ps.defrag_sections(secs, f, grid)
        finally:
            S._TIMBRE_SPLIT_DIST = old
        self.assertEqual(len(got), 2)
        self.assertAlmostEqual(got[0]["t1"], 16.0, places=3)


class TestAnnotate(unittest.TestCase):
    def test_empty_and_single(self):
        self.assertEqual(ps.annotate_sections([], {}, None), [])
        one = [{"t0": 0, "t1": 8, "energy": 0.5, "tier": "mid", "name": "x"}]
        self.assertEqual(len(ps.annotate_sections(one, {}, None)), 1)

    def test_local_beat_len_at_tempo_segment(self):
        grid = {
            "anchor": 0.0,
            "beat_len": 0.5,
            "segments": [
                {"t0": 0.0, "anchor": 0.0, "beat_len": 0.5},
                {"t0": 10.0, "anchor": 10.0, "beat_len": 0.25},
            ],
        }
        self.assertAlmostEqual(ps._beat_len_at(grid, 12.0), 0.25, places=6)
        self.assertAlmostEqual(ps._beat_len_at(grid, 5.0), 0.5, places=6)

    def test_local_beat_len_accepts_start_compat(self):
        grid = {
            "anchor": 0.0,
            "beat_len": 0.5,
            "segments": [
                {"start": 0.0, "anchor": 0.0, "beat_len": 0.5},
                {"start": 10.0, "anchor": 10.0, "beat_len": 0.25},
            ],
        }
        self.assertAlmostEqual(ps._beat_len_at(grid, 12.0), 0.25, places=6)

    def test_flat_features_return_groove(self):
        f = make_f([A] * 8, flat=True)
        grid = {"anchor": 0.0, "beat_len": 0.5}
        secs = [{"t0": 0.0, "t1": 32.0, "energy": 0.5, "tier": "mid", "name": "x"}]
        got = ps.annotate_sections(secs, f, grid)
        self.assertIn(got[0]["type"], ("intro", "outro", "groove"))

    def test_annotate_splits_64_on_timbre(self):
        f = make_f([A] * 4 + [B] * 4)
        grid = {"anchor": 0.0, "beat_len": 0.5}
        secs = [{"t0": 0.0, "t1": 32.0, "energy": 0.7, "tier": "high", "name": "x"}]
        import sections as S

        old = S._TIMBRE_SPLIT_DIST
        S._TIMBRE_SPLIT_DIST = 0.01
        try:
            got = ps.annotate_sections(secs, f, grid)
        finally:
            S._TIMBRE_SPLIT_DIST = old
        self.assertEqual(len(got), 2)
        self.assertAlmostEqual(got[0]["t1"], 16.0, places=3)

    def test_thread_safety_same_result(self):
        f = make_f([A] * 8)
        grid = {"anchor": 0.0, "beat_len": 0.5}
        secs = [{"t0": 0.0, "t1": 32.0, "energy": 0.5, "tier": "mid", "name": "x"}]
        out = []

        def run():
            out.append([x.get("type") for x in ps.annotate_sections(secs, f, grid)])

        ts = [threading.Thread(target=run) for _ in range(4)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(len({tuple(x) for x in out}), 1)
