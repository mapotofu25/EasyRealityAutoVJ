"""Synthetic DJ mix replays. All timestamps are monotonic seconds."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from dj_selection import DeckSelector, DeckState


def live(weight=None):
    return DeckState(True, True, weight)


PREVIEW = DeckState(True, False, 1.0)
PAUSED = DeckState(False, False, paused=True)


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.selector = DeckSelector(margin=0.15, confirm_s=0.5)

    def check(self, t, decks, expected, action="follow", **options):
        decision = self.selector.update(decks, t, **options)
        self.assertEqual((decision.deck_id, decision.action), (expected, action), decision)
        return decision

    def test_preview_and_silent_deck_cannot_take_over(self):
        self.check(0, {1: live(), 2: PREVIEW}, 1)
        self.check(1, {1: live(0.1), 2: live(0)}, 1)
        self.check(2, {1: live(), 2: PAUSED}, 1)

    def test_cold_start_and_near_tie(self):
        self.check(0, {2: live(0.5), 1: live(0.5)}, None, "hold")
        self.check(1, {2: live(0.55), 1: live(0.45)}, None, "hold")
        self.check(2, {1: live(0.8), 2: live(0.2)}, 1)
        self.check(3, {2: live(0.55), 1: live(0.45)}, 1)

    def test_sustained_advantage_needs_a_continuous_window(self):
        self.check(0, {1: live()}, 1)
        lead = {1: live(0.2), 2: live(0.8)}
        self.check(1, lead, 1)
        self.check(1.25, {1: live(0.5), 2: live(0.5)}, 1)
        self.check(1.5, lead, 1)
        self.check(1.99, lead, 1)
        self.check(2, lead, 2)

    def test_four_decks_new_challenger_restarts_confirmation(self):
        self.check(0, {1: live()}, 1)
        self.check(1, {1: live(0.1), 2: live(0.7), 3: live(0.2), 4: PREVIEW}, 1)
        lead = {1: live(0.1), 2: live(0.2), 3: live(0.7), 4: PREVIEW}
        self.check(1.4, lead, 1)
        self.check(1.6, lead, 1)
        self.check(2, lead, 3)

    def test_hard_cut_and_pause_with_another_live_deck(self):
        self.check(0, {1: live()}, 1)
        self.check(0.01, {1: PREVIEW, 2: live()}, 2)
        self.check(0.02, {1: live(), 2: PAUSED}, 1)

    def test_only_explicit_pause_fades(self):
        self.check(0, {1: live()}, 1)
        self.check(1, {1: PREVIEW}, 1, "hold")
        self.check(2, {1: DeckState(False, False)}, 1, "hold")
        self.check(3, {1: PAUSED}, 1, "hold", connected=False)
        self.check(4, {1: PAUSED}, 1, "fade")
        self.check(5, {1: live()}, 1)

    def test_unknown_current_is_not_a_hard_cut(self):
        self.check(0, {1: live()}, 1)
        self.check(1, {2: live()}, 1, "hold")
        self.check(2, {1: DeckState(True, None), 2: live()}, 1, "hold")
        self.check(3, {1: DeckState(None, True), 2: live()}, 1, "hold")
        self.check(4, {1: live(), 2: live(0.9)}, 1)

    def test_manual_lock_and_unlock(self):
        decks = {1: live(0.9), 2: live(0.1)}
        self.check(0, decks, 1)
        self.check(1, decks, 2, locked_deck=2)
        self.check(2, decks, 2, locked_deck=2)
        self.check(3, decks, 2)
        self.check(3.5, decks, 1)
        self.check(4, {1: live(), 2: PREVIEW}, 2, "hold", locked_deck=2)
        self.check(5, {1: live(), 2: DeckState(True, None)}, 2, locked_deck=2)

    def test_disconnect_cancels_pending_switch(self):
        lead = {1: live(0.2), 2: live(0.8)}
        self.check(0, {1: live()}, 1)
        self.check(1, lead, 1)
        self.check(1.2, {}, 1, "hold", connected=False)
        self.check(2, lead, 1)
        self.check(2.5, lead, 2)

    def test_unlock_after_missing_or_unknown_route(self):
        self.check(0, {1: live()}, 1)
        self.check(1, {1: live()}, 2, "hold", locked_deck=2)
        self.check(2, {1: live()}, 1)
        decks = {1: live(), 2: DeckState(True, None)}
        self.check(3, decks, 2, locked_deck=2)
        self.check(4, decks, 1)

    def test_three_decks_need_a_lead_over_the_runner_up(self):
        self.check(0, {1: live()}, 1)
        decks = {1: live(0.1), 2: live(0.46), 3: live(0.44)}
        self.check(1, decks, 1)
        self.check(3, decks, 1)

    def test_threshold_validation(self):
        for margin, confirm_s in [(0, 1), (1.5, 1), (1, -1), (1, float("nan"))]:
            with self.assertRaises(ValueError):
                DeckSelector(margin=margin, confirm_s=confirm_s)

    def test_unknown_and_invalid_contribution_never_wins_a_comparison(self):
        for value in (None, float("nan"), float("inf"), 1.5, -1):
            self.check(0, {1: live(value), 2: live(0.4)}, None, "hold")

    def test_monotonic_timestamps(self):
        self.check(1, {1: live()}, 1)
        for timestamp in (0, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                self.selector.update({}, timestamp)
