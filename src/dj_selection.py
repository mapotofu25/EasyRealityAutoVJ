"""Select one live DJ deck from normalized observations, independent of Qt and I/O.

Use a fresh selector per source session. The caller supplies a complete current
snapshot, marks stale fields unknown, and reports transport gaps as disconnected.
"""
from dataclasses import dataclass
from math import isfinite
from typing import Literal, Mapping


@dataclass(frozen=True)
class DeckState:
    playing: bool | None
    audible: bool | None  # Actual main output, never just the headphone cue.
    contribution: float | None = None  # Effective comparable share in [0, 1].
    paused: bool = False  # Explicit pause only. Unload or missing packets don't count.

    @property
    def live(self) -> bool | None:
        if self.paused or self.playing is False or self.audible is False or self.contribution == 0:
            return False
        if self.playing is True and self.audible is True:
            return True
        return None


@dataclass(frozen=True)
class Selection:
    """Only 'follow' may advance the song clock. Actions describe states, not triggers."""
    deck_id: int | None
    action: Literal["follow", "hold", "fade"]
    reason: str


class DeckSelector:
    """Compare only trustworthy live decks. Thresholds are initial replay defaults."""

    def __init__(self, *, margin: float = 0.15, confirm_s: float = 0.5):
        if not 0 < margin <= 1 or not isfinite(confirm_s) or confirm_s < 0:
            raise ValueError("margin must be in (0, 1] and confirm_s finite and nonnegative")
        self.margin = margin
        self.confirm_s = confirm_s
        self._current: int | None = None
        self._candidate: int | None = None
        self._since_s = 0.0
        self._last_s = float("-inf")

    def _leader(self, live: dict[int, DeckState]) -> int | None:
        if len(live) <= 1:
            return next(iter(live), None)
        weights = {}
        for deck_id, deck in live.items():
            weight = deck.contribution
            if weight is None or not 0 < weight <= 1:
                return None
            weights[deck_id] = weight
        first, second = sorted(weights, key=weights.get, reverse=True)[:2]
        return first if weights[first] - weights[second] >= self.margin else None

    def update(self, decks: Mapping[int, DeckState], now_s: float, *,
               connected: bool = True, locked_deck: int | None = None) -> Selection:
        """Process a snapshot at local monotonic time in seconds, or its replay time."""
        if not isfinite(now_s) or now_s < self._last_s:
            raise ValueError("now_s must be finite and monotonic")
        self._last_s = now_s
        # Every interruption (including a tie or manual lock) cancels confirmation.
        previous_candidate = self._candidate
        self._candidate = None
        if not connected:
            return Selection(self._current, "hold", "disconnected")

        if locked_deck is not None:
            locked = decks.get(locked_deck)
            if locked and locked.paused:
                return Selection(locked_deck, "fade", "paused")
            # A manual choice can resolve unknown routing, never confirmed silence.
            if locked and locked.playing is True and locked.live is not False:
                # Unknown or absent locked decks must not block automatic recovery.
                self._current = locked_deck if locked.live is True else None
                return Selection(locked_deck, "follow", "locked")
            return Selection(locked_deck, "hold", "locked_unavailable")

        current = decks.get(self._current) if self._current is not None else None
        if self._current is not None and (current is None or current.live is None):
            return Selection(self._current, "hold", "incomplete")

        live = {key: d for key, d in decks.items() if d.live is True}
        leader = self._leader(live)
        if leader is None:
            if self._current in live:
                return Selection(self._current, "follow", "no_clear_lead")
            if current and current.paused and not live:
                return Selection(self._current, "fade", "paused")
            return Selection(self._current, "hold", "ambiguous" if live else "no_live_deck")

        if self._current not in live:
            reason = "initial" if self._current is None else "hard_cut"
        elif leader == self._current:
            return Selection(leader, "follow", "leading")
        else:
            if previous_candidate != leader:
                self._since_s = now_s
            if now_s < self._since_s + self.confirm_s:
                self._candidate = leader
                return Selection(self._current, "follow", "confirming")
            reason = "sustained_lead"
        self._current = leader
        return Selection(leader, "follow", reason)
