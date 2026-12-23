"""Join a single DJ playhead to version lookups without leaking stale results."""
from collections.abc import Mapping
from dataclasses import dataclass
from math import isfinite

from dj_identity import VersionMatch
from dj_selection import DeckSelector, DeckState, Selection


@dataclass(frozen=True)
class DeckFrame:
    """Fresh normalized readings. Increment revision on every load, even the same song."""
    state: DeckState
    revision: int | None
    position_s: float | None
    bpm: float | None  # Effective tempo, already includes pitch adjustment.
    filter_position: float | None


@dataclass(frozen=True)
class FollowFrame:
    selection: Selection
    route: object | None = None
    position_s: float | None = None
    bpm: float | None = None
    filter_position: float | None = None

    def cue(self, lookup_route: object | None, match: VersionMatch) -> tuple[int, float] | None:
        """Use the opaque key captured when scheduling the lookup, never the latest key."""
        if self.route is None or self.route is not lookup_route:
            return None
        pos = match.cue_position(self.position_s)
        if match.song_id is None or pos is None:
            return None
        return match.song_id, pos


class FollowSession:
    """Single writer, one instance per sender session. No I/O in this decision."""
    def __init__(self, selector: DeckSelector | None = None):
        self._selector = selector or DeckSelector()
        self._target = None
        self._route = None

    def update(self, decks: Mapping[int, DeckFrame], now_s: float, *,
               connected: bool = True, locked_deck: int | None = None) -> FollowFrame:
        choice = self._selector.update({k: v.state for k, v in decks.items()}, now_s,
                                       connected=connected, locked_deck=locked_deck)
        if choice.action != "follow":
            self._target = self._route = None
            return FollowFrame(choice)

        deck = decks[choice.deck_id]
        target = (choice.deck_id, deck.revision) if deck.revision is not None else None
        if target != self._target:
            self._target = target
            # A new object also invalidates queued results after A -> B -> A.
            self._route = object() if target is not None else None
        bpm = deck.bpm
        if type(bpm) not in (int, float) or not isfinite(bpm) or bpm <= 0:
            bpm = None
        return FollowFrame(choice, self._route, deck.position_s, bpm, deck.filter_position)
