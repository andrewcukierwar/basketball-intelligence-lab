"""Projected minutes once the official starting fives are out, about 30 minutes before tip (#915).

A regular starter left off the five often does not play at all. The chance that he still plays is
learned from earlier days. Each starter gets at least a starter's low share. Without a complete
five the T−30 projection is returned as it was, so a late or broken feed changes nothing.
"""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field

LAST = 5  # recent appearances that decide who is a regular starter
REGULAR = 0.6  # share of those he must have started
FEWEST = 3  # appearances needed before anyone counts as one
FLOOR = 16.0  # minutes for a starter projected below this
UNLISTED = 18.0  # minutes for a starter the projection left out
TEAM = 240.0


@dataclass
class Fives:
    """Who started lately, and how often a regular starter left off the five still played."""

    played: float = 3.0
    left_off: float = 6.0
    history: defaultdict[tuple[str, int], deque[bool]] = field(
        default_factory=lambda: defaultdict(lambda: deque(maxlen=LAST))
    )

    @property
    def odds(self) -> float:
        return self.played / self.left_off

    def regular(self, team: str, player: int) -> bool:
        recent = self.history.get((team, player), ())
        return len(recent) >= FEWEST and sum(recent) >= REGULAR * len(recent)

    def minutes(
        self,
        team: str,
        projected: Mapping[int, float],
        five: Collection[int] | None,
        inactive: Collection[int] | None = None,
    ) -> dict[int, float]:
        """``projected`` given the official ``five`` and optional ``inactive`` list.

        Unchanged unless ``five`` names exactly five distinct players. Players on ``inactive``
        who are not in ``five`` get zero minutes before renormalizing to ``TEAM``.
        """
        if five is None or len(set(five)) != 5:
            return dict(projected)
        ruled_out = set(inactive) - set(five) if inactive else set()
        out = {}
        for player, amount in projected.items():
            if player in five:
                out[player] = max(amount, FLOOR)
            elif player in ruled_out:
                out[player] = 0.0
            else:
                out[player] = amount * (self.odds if self.regular(team, player) else 1.0)
        for player in five:
            out.setdefault(player, UNLISTED)
        total = sum(out.values())
        return {player: amount * TEAM / total for player, amount in out.items()}

    def learn(
        self, team: str, projected: Iterable[int], five: Collection[int], appeared: Collection[int]
    ) -> None:
        """One finished game. Call it only for games on earlier days than the next forecast."""
        if len(set(five)) != 5:
            return
        for player in projected:
            if player not in five and self.regular(team, player):
                self.left_off += 1
                self.played += player in appeared
        for player in appeared:
            self.history[team, player].append(player in five)
