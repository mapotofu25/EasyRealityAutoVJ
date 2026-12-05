"""Structure DP length-prior regressions (unittest)."""
import unittest

import numpy as np

import structure_seg as ss


class TestDpLengthPenalty(unittest.TestCase):
    def test_penalty_prefers_four_plus_four(self):
        x = np.zeros((8, 1))
        x[4:] = 0.2
        free = ss._dp_cuts(x, lam=0.1, allowed=(4, 8), len_penalty=None)
        penal = ss._dp_cuts(x, lam=0.1, allowed=(4, 8), len_penalty={8: 1.0})
        self.assertEqual(free, [0, 8])
        self.assertEqual(penal, [0, 4, 8])
