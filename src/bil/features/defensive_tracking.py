"""Versioned defensive tracking feature and denominator contract (issue #216).

The contract covers public aggregates only: directed per-game matchup rows,
season-total hustle counters and season-total rim defense. Absent tracking is
never zero. A defender-game with no matchup rows is ``MISSING``; a supplied
zero exposure is ``ZERO_EXPOSURE``; both yield ``None`` rates. Season totals
include games after any prediction origin, so :func:`season_total_rate` refuses
(raises) unless the source season is strictly earlier than the target season.
:func:`rows_as_of` filters game-level rows by evidence tier and visibility date.
The revision rule, pins and fallback are obligations for callers, not enforced
here. Contract text and evidence:
``docs/research/defensive-tracking-refresh-audit.md``.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from enum import StrEnum

CONTRACT_VERSION = "defensive-tracking-contract-v1"
PER_100 = 100.0


class Availability(StrEnum):
    """Why a tracking value is, or is not, usable."""

    OBSERVED = "observed"  # source rows exist and exposure is positive
    ZERO_EXPOSURE = "zero_exposure"  # source supplied rows but the denominator is zero
    MISSING = "missing"  # no source row: an unknown opportunity, never zero
    INVALID = "invalid"  # source row failed numeric validation


class Tier(StrEnum):
    """Evidence tier of a game-level row. Only ``CAPTURED`` is a strict as-of tier."""

    RETROSPECTIVE = "retrospective"  # pinned archive fetched after the fact; no visibility date
    COMMIT_DATED = "commit_dated"  # mirror commit date, unverified; Inferred, not strict
    CAPTURED = "captured"  # project-recorded immutable capture with its own retrieval time


class Link(StrEnum):
    """Result of joining a positive-minute box appearance to tracking."""

    LINKED = "linked"
    MISSING = "missing"
    TEAM_MISMATCH = "team_mismatch"


@dataclass(frozen=True)
class FeatureSpec:
    """One contract feature with an explicit numerator and denominator."""

    name: str
    family: str
    numerator: str
    denominator: str
    scale: float
    grain: str
    source_fields: tuple[str, ...]


FEATURES: tuple[FeatureSpec, ...] = (
    FeatureSpec(
        "matchup_opp_tov_per100",
        "matchup",
        "matchup_turnovers",
        "partial_possessions",
        PER_100,
        "defender-game",
        ("matchup_turnovers", "partial_possessions"),
    ),
    FeatureSpec(
        "matchup_fga_per100",
        "matchup",
        "matchup_field_goals_attempted",
        "partial_possessions",
        PER_100,
        "defender-game",
        ("matchup_field_goals_attempted", "partial_possessions"),
    ),
    FeatureSpec(
        "matchup_fg_rate",
        "matchup",
        "matchup_field_goals_made",
        "matchup_field_goals_attempted",
        1.0,
        "defender-game",
        ("matchup_field_goals_made", "matchup_field_goals_attempted"),
    ),
    FeatureSpec(
        "rim_fg_rate",
        "rim",
        "def_rim_fgm",
        "def_rim_fga",
        1.0,
        "player-season-type",
        ("def_rim_fgm", "def_rim_fga"),
    ),
    FeatureSpec(
        "rim_attempts_per_min",
        "rim",
        "def_rim_fga",
        "min",
        1.0,
        "player-season-type",
        ("def_rim_fga", "min"),
    ),
    *(
        FeatureSpec(
            f"hustle_{counter}_per_min",
            "hustle",
            counter,
            "min",
            1.0,
            "player-season-type",
            (counter, "min"),
        )
        for counter in (
            "contested_shots",
            "deflections",
            "charges_drawn",
            "loose_balls_recovered",
            "def_boxouts",
        )
    ),
)

#: Feature families the public sources cannot support (optical, not aggregated).
UNAVAILABLE_FEATURES: tuple[str, ...] = (
    "closest_defender_distance_by_defender",
    "contest_quality_or_closeout",
    "help_rotation_and_deterrence",
    "player_trajectories",
)


@dataclass(frozen=True)
class PairRow:
    """One directed offense-versus-defense matchup row from one game."""

    game_id: str
    off_player_id: int
    def_player_id: int
    off_team_id: int
    def_team_id: int
    partial_possessions: float
    field_goals_made: float
    field_goals_attempted: float
    turnovers: float
    tier: Tier = Tier.RETROSPECTIVE
    visible_from: date | None = None

    def valid(self) -> bool:
        """Finite, nonnegative opportunity fields with makes not above attempts."""
        values = (
            self.partial_possessions,
            self.field_goals_made,
            self.field_goals_attempted,
            self.turnovers,
        )
        return (
            all(math.isfinite(value) and value >= 0 for value in values)
            and self.field_goals_made <= self.field_goals_attempted
            and self.off_team_id != self.def_team_id
        )


@dataclass(frozen=True)
class DefenderGame:
    """Numerators and denominators summed over a defender's directed rows."""

    game_id: str
    player_id: int
    team_id: int
    status: Availability
    exposure: float
    turnovers: float
    field_goals_attempted: float
    field_goals_made: float

    def rate(self, name: str) -> float | None:
        """Return a contract matchup feature, or ``None`` when not estimable."""
        if name not in MATCHUP_FEATURES:
            raise KeyError(name)
        if self.status is not Availability.OBSERVED:
            return None
        return _matchup_rate(
            name, self.exposure, self.turnovers, self.field_goals_attempted, self.field_goals_made
        )


MATCHUP_FEATURES = ("matchup_opp_tov_per100", "matchup_fga_per100", "matchup_fg_rate")


def _matchup_rate(
    name: str, exposure: float, turnovers: float, attempts: float, makes: float
) -> float | None:
    if name == "matchup_opp_tov_per100":
        return PER_100 * turnovers / exposure if exposure > 0 else None
    if name == "matchup_fga_per100":
        return PER_100 * attempts / exposure if exposure > 0 else None
    if name == "matchup_fg_rate":
        return makes / attempts if attempts > 0 else None
    raise KeyError(name)


@dataclass(frozen=True)
class DefenderTotals:
    """Numerators and denominators summed over observed defender-games."""

    games: int
    exposure: float
    turnovers: float
    field_goals_attempted: float
    field_goals_made: float

    def rate(self, name: str) -> float | None:
        return _matchup_rate(
            name, self.exposure, self.turnovers, self.field_goals_attempted, self.field_goals_made
        )


def sum_observed(defender_games: Iterable[DefenderGame]) -> DefenderTotals:
    """Combine games by summing numerators and denominators of ``OBSERVED`` games only."""
    games = [g for g in defender_games if g.status is Availability.OBSERVED]
    return DefenderTotals(
        len(games),
        sum(g.exposure for g in games),
        sum(g.turnovers for g in games),
        sum(g.field_goals_attempted for g in games),
        sum(g.field_goals_made for g in games),
    )


def rows_as_of(
    rows: Iterable[PairRow],
    origin: date,
    tiers: frozenset[Tier] = frozenset({Tier.CAPTURED}),
) -> list[PairRow]:
    """Keep rows whose tier is allowed and that were visible strictly before ``origin``.

    The cutoff is strict, matching the project's ``game_date < as_of`` convention: a row
    first captured on the origin date may describe that day's games, so it never passes.
    Rows without a ``visible_from`` date never pass. The default admits only the
    strict ``CAPTURED`` tier; callers must opt in to ``COMMIT_DATED``.
    """
    return [
        row
        for row in rows
        if row.tier in tiers and row.visible_from is not None and row.visible_from < origin
    ]


@dataclass(frozen=True)
class BoxAppearance:
    """A positive-minute player appearance from the box-score universe."""

    game_id: str
    player_id: int
    team_id: int
    minutes: float


@dataclass(frozen=True)
class Joined:
    """A box appearance with its matchup evidence, if any."""

    box: BoxAppearance
    link: Link
    defender_game: DefenderGame | None

    @property
    def availability(self) -> Availability:
        if self.link is not Link.LINKED or self.defender_game is None:
            return Availability.MISSING
        return self.defender_game.status


def aggregate_defender_games(
    rows: Iterable[PairRow],
    appearances: Mapping[tuple[str, int], int] | None = None,
) -> dict[tuple[str, int], DefenderGame]:
    """Sum directed rows to defender-games; invalid or duplicated rows poison the game.

    Preserves numerators and denominators so later aggregation can re-sum them. When
    ``appearances`` maps ``(game_id, player_id)`` to the player's team for positive-minute
    box appearances, a row whose offensive or defensive participant is not on the stated
    team in the box score also poisons the defender-game.
    """
    sums: dict[tuple[str, int], list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0])
    teams: dict[tuple[str, int], set[int]] = defaultdict(set)
    bad: set[tuple[str, int]] = set()
    seen: set[tuple[str, int, int]] = set()
    for row in rows:
        key = (row.game_id, row.def_player_id)
        teams[key].add(row.def_team_id)
        pair = (row.game_id, row.off_player_id, row.def_player_id)
        unlinked = appearances is not None and (
            appearances.get((row.game_id, row.def_player_id)) != row.def_team_id
            or appearances.get((row.game_id, row.off_player_id)) != row.off_team_id
        )
        if pair in seen or not row.valid() or unlinked:
            bad.add(key)
        seen.add(pair)
        total = sums[key]
        total[0] += row.partial_possessions
        total[1] += row.turnovers
        total[2] += row.field_goals_attempted
        total[3] += row.field_goals_made
    result: dict[tuple[str, int], DefenderGame] = {}
    for key, (exposure, turnovers, attempts, makes) in sums.items():
        team_ids = teams[key]
        if key in bad or len(team_ids) != 1:
            status = Availability.INVALID
        elif exposure > 0:
            status = Availability.OBSERVED
        else:
            status = Availability.ZERO_EXPOSURE
        result[key] = DefenderGame(
            key[0], key[1], min(team_ids), status, exposure, turnovers, attempts, makes
        )
    return result


def join_defender_games(
    box: Iterable[BoxAppearance], defender_games: dict[tuple[str, int], DefenderGame]
) -> list[Joined]:
    """Left-join positive-minute box appearances to matchup evidence.

    Appearances without a row stay ``MISSING``; they are never imputed as zero.
    """
    joined: list[Joined] = []
    for appearance in box:
        if appearance.minutes <= 0:
            continue
        found = defender_games.get((appearance.game_id, appearance.player_id))
        if found is None:
            joined.append(Joined(appearance, Link.MISSING, None))
        elif found.team_id != appearance.team_id:
            joined.append(Joined(appearance, Link.TEAM_MISMATCH, found))
        else:
            joined.append(Joined(appearance, Link.LINKED, found))
    return joined


@dataclass(frozen=True, order=True)
class Season:
    """An NBA season identified by its start year (2023 means 2023-24)."""

    start_year: int

    def __post_init__(self) -> None:
        if isinstance(self.start_year, bool) or not isinstance(self.start_year, int):
            raise ValueError(f"Season start year must be an int, got {self.start_year!r}")
        if not 1946 <= self.start_year <= 2100:
            raise ValueError(f"Implausible season start year {self.start_year}")

    @classmethod
    def from_end_year(cls, end_year: int) -> Season:
        """Season from the end-year convention used by the Bill Mill and SportsDataverse files."""
        return cls(end_year - 1)

    @classmethod
    def from_label(cls, label: str) -> Season:
        """Parse ``"2023-24"``; the two-digit suffix must follow the start year."""
        head, _, tail = label.partition("-")
        if not (head.isdigit() and len(head) == 4 and tail.isdigit() and len(tail) == 2):
            raise ValueError(f"Bad season label {label!r}")
        if int(tail) != (int(head) + 1) % 100:
            raise ValueError(f"Inconsistent season label {label!r}")
        return cls(int(head))


def season_total_usable(source: Season, target: Season) -> bool:
    """Season totals include every game of their season, so only earlier ones are usable."""
    return source.start_year < target.start_year


def season_total_rate(
    count: float | None, exposure: float | None, *, source: Season, target: Season
) -> float | None:
    """Exposure rate for a season-total counter; refuses same-or-later source seasons.

    Raises ``ValueError`` unless ``source`` is strictly earlier than ``target``. Then
    returns ``None`` unless both inputs are observed: a null counter or a non-positive
    exposure is not estimable, while a zero count with positive exposure is ``0.0``.
    """
    if not season_total_usable(source, target):
        raise ValueError(f"Season total {source} cannot inform {target}: not strictly earlier")
    if count is None or exposure is None:
        return None
    if not (math.isfinite(count) and math.isfinite(exposure)) or count < 0 or exposure <= 0:
        return None
    return count / exposure
