"""Dated game-pace and league-level forecasts for M12 (#553, M12.4.2).

Retrospective development evidence under ``docs/research/m12-contract.md``
(#535). This module owns only two outputs, for regular-season (``002``) games:

* a shared expected regulation pace (possessions per team per 48 minutes,
  identical for both teams) with a predictive interval, and
* a league scoring level (points per possession) forecast, kept separately
  identifiable from pace so downstream totals/margins can change one at a
  time while trailing efficiency is held fixed.

Targets are the verified two-sided rows of ``bil.data.pace_four_factors``
(#552): a shared target exists only when *both* sides are headline-admitted,
and its pace is the mean of the two true possession counts over the official
duration, normalised by ``48 / (48 + 5 * OT periods)``. One-sided and
missing targets are never scored as pace and never enter feature history;
they are accounted for separately. Estimated/reported possession counts are
never substituted (stable-RAPM rows are never a possession denominator).

Chronology is the contract daily origin: Eastern midnight on the official
``game_date``. Every feature uses games with ``game_date`` strictly earlier
than the target date (same-date games are invisible, even if played earlier
that day), so mutating later records cannot change an earlier prediction.

Controls (all issue a prediction for every scheduled game, fallback included,
so arms are always compared on identical keys):

* ``fixed_39_per48`` -- the primary fixed comparator: the mean regulation
  pace48 refit on #39's development games (2021-22 and 2022-23, admitted
  shared targets, OT-normalised). #39's original 99.93 possessions per
  team-game is preserved separately (see :data:`ORIGINAL_39_PACE`) and is
  replicated from the reported box ``poss`` column in the fixed-controls
  table; it is never scored against a per-48 target in its per-game unit.
* ``rolling_team`` -- the simple average of each team's last-10-games mean
  pace48 (strictly earlier), with STD/prior/league/fixed fallbacks.
* ``league_expanding`` -- the expanding strictly-earlier league mean pace48.
* ``season_to_date`` -- the average of the two teams' raw current-season
  means, with prior/league/fixed fallbacks.

Downstream sensitivity is reported twice, separately: (a) with a trailing
team-efficiency control defined in this module, and (b) matched to the
frozen #536 projected player signal (``ensemble_all_projected``, loaded only
through ``read_fixture``/``verify_fixture`` when ``--reference-fixture`` is
supplied), holding its projected ratings/minutes and calibration heads fixed
and changing pace alone (level alone cannot move a margin; see
:func:`score_player_signal`).

The candidate (``candidate``) is a frozen rule, fixed before any outcome was
scored and not tuned on evaluation outcomes: a league handoff component that
shrinks the current-season league mean toward the prior-season league mean
(the #395 opening-fortnight lesson: early-season levels are shrunk to the
prior instead of chasing the noisy first fortnight), plus opponent-adjusted,
shrinkage-stabilised team tendencies that blend season-to-date and recent-10
form. All constants are named below with their rationale in the research
note (``docs/research/m12-pace-forecast.md``). Falsification rule: where the
candidate shows no stable gain over the simple controls, the simple
estimates are retained; a totals improvement alone justifies no claim about
margin or player talent.

Evidence sets follow the contract: expanding development folds 2021-22 and
2022-23, Gold 2023-24 and 2024-25 separately and pooled, and Silver 2025-26
separately. All are retrospective development evidence for M12 (historical
publication proxies are labelled as such); nothing here enrols games.

CLI (writes only to caller-chosen paths outside the repository)::

    python -m bil.models.m12_pace --data-root "$ROOT/data" \
        --output /tmp/m12-pace553/evidence.json
"""

from __future__ import annotations

import argparse
import json
import math
import time
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from datetime import time as day_time
from hashlib import sha256
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
from numpy.typing import NDArray

from bil.data.pace_four_factors import BoxTeamGame, TeamTarget, build_targets

VERSION = "m12-pace-issue-553-v1"
EASTERN = ZoneInfo("America/New_York")
REGULATION_MINUTES = 48.0
OVERTIME_MINUTES_EACH = 5.0
# #39's frozen pace: reported possessions per team-game (OT games at full
# duration), averaged over its 2021-22/2022-23 regular-season box logs.
# Preserved only for the original #39 margin control (#535); the scored
# fixed comparator is the per-48 refit below.
ORIGINAL_39_PACE_PER_TEAM_GAME = 99.93
DEV_SEASONS = (2021, 2022)  # #39 development season start years
EVAL_SETS: tuple[tuple[str, tuple[int, ...]], ...] = (
    ("development_2021_22", (2021,)),
    ("development_2022_23", (2022,)),
    ("gold_2023_24", (2023,)),
    ("gold_2024_25", (2024,)),
    ("gold_pooled", (2023, 2024)),
    ("silver_2025_26", (2025,)),
)
EVAL_SEASONS = (2021, 2022, 2023, 2024, 2025)
CONTROLS = ("fixed_39_per48", "rolling_team", "league_expanding", "season_to_date")
ARMS = ("candidate", *CONTROLS)
# Frozen candidate constants (chosen a priori, never fit on scored outcomes).
K_LEAGUE_GAMES = 100.0  # prior-season pseudo-games in the league handoff blend
LEAGUE_RECENT_WINDOW_DAYS = 30
LEAGUE_RECENT_MIN_GAMES = 20
LEAGUE_RECENT_WEIGHT = 0.2
K_TEAM_STD_GAMES = 8.0  # prior-carry pseudo-games shrinking team STD tendency
RECENT_WINDOW_GAMES = 10
K_TEAM_RECENT_GAMES = 4.0  # pseudo-games shrinking recent tendency toward STD
RECENT_BLEND_WEIGHT = 0.5  # recent vs season-to-date weight in team tendency
PRIOR_DEV_CARRY = 0.5  # fraction of a team's prior-season deviation carried over
OPPONENT_ADJUSTMENT_COEF = 0.5  # pace is shared: half the opponent deviation
LEVEL_PRIOR_PSEUDO_GAMES = 100.0
LEVEL_RECENT_WINDOW_DAYS = 30
LEVEL_RECENT_MIN_GAMES = 10
LEVEL_RECENT_WEIGHT = 0.25
EFFICIENCY_PRIOR_POSSESSIONS = 800.0  # ~8 games at league level
MIN_SD_HISTORY_GAMES = 30
FALLBACK_PACE_SD = 6.0
Z90 = 1.6448536269514722  # 5th/95th normal percentiles for the 90% interval
BOOTSTRAP_DRAWS = 10_000
BOOTSTRAP_SEED = 535
OPENING_FORTNIGHT_DAYS = 14  # days 0-14 from the season's first scheduled game
DISRUPTION_MAX_REST_DAYS = 5  # either team idle at least this many days
DISRUPTION_REST_GAP_DAYS = 3  # or a rest-days gap at least this large

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]


# --- shared keys, clocks and duration ------------------------------------------


def eastern_midnight_iso(day: date) -> str:
    """ISO instant of Eastern midnight on ``day`` (the daily forecast origin)."""
    return datetime.combine(day, day_time.min, tzinfo=EASTERN).isoformat()


def monday_week(day: date) -> date:
    """Monday of the Monday-Sunday Eastern week containing ``day``."""
    return day - timedelta(days=day.weekday())


def ot_periods(minutes: float) -> int:
    """Overtime periods in a box-minutes total (48 regulation, +5 per OT)."""
    if minutes < 52.5:
        return 0
    return max(1, round((minutes - REGULATION_MINUTES) / OVERTIME_MINUTES_EACH))


def regulation_scale(minutes: float) -> float:
    """Factor converting a full-duration count to regulation-48: 48/(48+5*OT)."""
    return REGULATION_MINUTES / (REGULATION_MINUTES + OVERTIME_MINUTES_EACH * ot_periods(minutes))


def pace48_from_possessions(possessions: float, minutes: float) -> float:
    """Regulation-48 pace for a possession count over its official duration."""
    return possessions * regulation_scale(minutes)


def season_label(season_start_year: int) -> str:
    return f"{season_start_year}-{(season_start_year + 1) % 100:02d}"


def _sha256_file(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def verify_file_hash(path: Path, expected_sha256: str) -> str:
    """Return the file digest, raising unless it equals the pinned digest."""
    actual = _sha256_file(path)
    if actual != expected_sha256:
        raise ValueError(f"SHA-256 {actual} differs from the pin {expected_sha256} for {path}")
    return actual


# --- targets -------------------------------------------------------------------


@dataclass(frozen=True)
class SharedGameTarget:
    """One verified two-sided game target (#552), the scoring unit for pace.

    ``team_ids``, ``poss_by_team`` and ``pts_by_team`` are aligned tuples.
    ``pace48`` is the mean of the two true possession counts over the
    official duration, normalised per 48 regulation minutes.
    """

    game_id: str
    season_start_year: int
    game_date: date
    team_ids: tuple[str, str]
    home_team_id: str | None
    away_team_id: str | None
    minutes: float
    poss_by_team: tuple[float, float]
    pts_by_team: tuple[int, int]

    @property
    def ot_periods(self) -> int:
        return ot_periods(self.minutes)

    @property
    def poss_mean(self) -> float:
        return (self.poss_by_team[0] + self.poss_by_team[1]) / 2.0

    @property
    def pace48(self) -> float:
        return pace48_from_possessions(self.poss_mean, self.minutes)

    @property
    def total_possessions(self) -> float:
        return self.poss_by_team[0] + self.poss_by_team[1]

    @property
    def total_points(self) -> int:
        return self.pts_by_team[0] + self.pts_by_team[1]

    @property
    def points_per_possession(self) -> float:
        return self.total_points / self.total_possessions

    def team_index(self, team_id: str) -> int:
        return self.team_ids.index(team_id)

    def regulation_total(self) -> float:
        """Actual total points normalised to regulation (OT-aware scoring)."""
        return self.total_points * regulation_scale(self.minutes)

    def regulation_margin_home_minus_away(self) -> float | None:
        """Actual home-minus-away margin normalised to regulation, if oriented."""
        if self.home_team_id is None or self.away_team_id is None:
            return None
        margin = (
            self.pts_by_team[self.team_index(self.home_team_id)]
            - self.pts_by_team[self.team_index(self.away_team_id)]
        )
        return margin * regulation_scale(self.minutes)


@dataclass(frozen=True)
class ScheduledGame:
    """One scheduled regular-season game: the prediction universe key."""

    game_id: str
    season_start_year: int
    game_date: date
    team_ids: tuple[str, str]  # (home, away) if oriented, else sorted
    home_team_id: str | None
    away_team_id: str | None


def _team_points(row: TeamTarget) -> int:
    """Box points from published counts: 2*2PM + 3*3PM + FTM (identity-checked in #552)."""
    assert row.fgm is not None and row.fg3m is not None and row.ftm is not None
    return 2 * (row.fgm - row.fg3m) + 3 * row.fg3m + row.ftm


def shared_game_targets(
    targets: Sequence[TeamTarget],
    home_by_game_team: Mapping[tuple[str, str], bool],
    *,
    season_start_years: Sequence[int] | None = None,
) -> tuple[list[SharedGameTarget], dict[str, dict[str, int]]]:
    """Pair admitted #552 rows into shared targets; account for every regular game.

    A shared target requires exactly two rows, both headline-admitted. Games
    with one admitted side, no admitted side, or a missing paired row are
    counted in the returned per-season accounting and produce no target.
    """
    by_game: dict[str, list[TeamTarget]] = defaultdict(list)
    for row in targets:
        if row.game_id[:3] != "002":
            continue
        if season_start_years is not None and row.season_start_year not in season_start_years:
            continue
        by_game[row.game_id].append(row)
    shared: list[SharedGameTarget] = []
    accounting: dict[str, dict[str, int]] = {}
    for game_id in sorted(by_game):
        rows = by_game[game_id]
        season = rows[0].season_start_year
        assert season is not None
        bucket = accounting.setdefault(
            str(season),
            {
                "season": season,
                "regular_games_in_box": 0,
                "paired_games": 0,
                "both_admitted_shared": 0,
                "one_side_admitted": 0,
                "neither_side_admitted": 0,
                "unpaired_games": 0,
            },
        )
        bucket["regular_games_in_box"] += 1
        if len(rows) != 2:
            bucket["unpaired_games"] += 1
            continue
        bucket["paired_games"] += 1
        admitted = [row for row in rows if row.admitted]
        if len(admitted) == 1:
            bucket["one_side_admitted"] += 1
            continue
        if not admitted:
            bucket["neither_side_admitted"] += 1
            continue
        a, b = rows
        assert a.poss_true is not None and b.poss_true is not None
        assert a.minutes is not None and b.minutes is not None and a.game_date is not None
        bucket["both_admitted_shared"] += 1
        home_flags = [home_by_game_team.get((game_id, row.team_id)) for row in rows]
        home_team: str | None = None
        away_team: str | None = None
        if home_flags[0] is True and home_flags[1] is False:
            home_team, away_team = a.team_id, b.team_id
        elif home_flags[1] is True and home_flags[0] is False:
            home_team, away_team = b.team_id, a.team_id
        if home_team is not None:
            assert away_team is not None
            ordered = sorted(rows, key=lambda r: 0 if r.team_id == home_team else 1)
        else:
            ordered = sorted(rows, key=lambda r: r.team_id)
        assert ordered[0].poss_true is not None and ordered[1].poss_true is not None
        shared.append(
            SharedGameTarget(
                game_id=game_id,
                season_start_year=season,
                game_date=a.game_date,
                team_ids=(ordered[0].team_id, ordered[1].team_id),
                home_team_id=home_team,
                away_team_id=away_team,
                minutes=(a.minutes + b.minutes) / 2.0,
                poss_by_team=(float(ordered[0].poss_true), float(ordered[1].poss_true)),
                pts_by_team=(_team_points(ordered[0]), _team_points(ordered[1])),
            )
        )
    shared.sort(key=lambda g: (g.game_date, g.game_id))
    return shared, accounting


def scheduled_games_from_boxes(
    boxes: Sequence[BoxTeamGame],
    home_by_game_team: Mapping[tuple[str, str], bool],
) -> tuple[list[ScheduledGame], dict[str, int]]:
    """The regular-season prediction universe from box rows (both sides scheduled)."""
    by_game: dict[str, list[BoxTeamGame]] = defaultdict(list)
    for row in boxes:
        if row.game_id[:3] == "002":
            by_game[row.game_id].append(row)
    scheduled: list[ScheduledGame] = []
    counts = {"regular_games_in_box": 0, "scheduled": 0, "malformed": 0, "unoriented": 0}
    for game_id in sorted(by_game):
        rows = by_game[game_id]
        counts["regular_games_in_box"] += 1
        if len(rows) != 2 or rows[0].game_date is None or rows[0].game_date != rows[1].game_date:
            counts["malformed"] += 1
            continue
        assert rows[0].season_start_year is not None and rows[0].game_date is not None
        flags = [home_by_game_team.get((game_id, row.team_id)) for row in rows]
        home_team: str | None = None
        away_team: str | None = None
        if flags[0] is True and flags[1] is False:
            home_team, away_team = rows[0].team_id, rows[1].team_id
        elif flags[1] is True and flags[0] is False:
            home_team, away_team = rows[1].team_id, rows[0].team_id
        if home_team is None or away_team is None:
            counts["unoriented"] += 1
            sorted_ids = sorted(row.team_id for row in rows)
            team_ids: tuple[str, str] = (sorted_ids[0], sorted_ids[1])
        else:
            team_ids = (home_team, away_team)
        scheduled.append(
            ScheduledGame(
                game_id=game_id,
                season_start_year=rows[0].season_start_year,
                game_date=rows[0].game_date,
                team_ids=team_ids,
                home_team_id=home_team,
                away_team_id=away_team,
            )
        )
        counts["scheduled"] += 1
    scheduled.sort(key=lambda g: (g.game_date, g.game_id))
    return scheduled, counts


# --- fixed #39 controls --------------------------------------------------------


@dataclass(frozen=True)
class FixedControls:
    """Frozen #39 comparison constants (fit once on development games only)."""

    pace48_true_refit: float  # primary fixed per-48 comparator (admitted true poss)
    pace48_reported_refit: float  # #39 reported-poss per-48 refit (diagnostic)
    reported_per_team_game_mean: float  # replication of #39's 99.93 unit
    original_39_per_team_game: float = ORIGINAL_39_PACE_PER_TEAM_GAME
    level_ppp_dev: float = 0.0  # possession-weighted league ppp on dev shared games
    pace48_sd_dev: float = FALLBACK_PACE_SD
    dev_shared_games: int = 0
    dev_reported_team_games: int = 0


def build_fixed_controls(
    shared: Sequence[SharedGameTarget], boxes: Sequence[BoxTeamGame]
) -> FixedControls:
    """Refit the fixed per-48 mean on #39's development games (2021-22, 2022-23).

    Every game is multiplied by ``48 / (48 + 5 * OT periods)`` before
    averaging, per the #535 team-line rule. The reported-possession refit
    replicates #39's own ``poss`` unit; the true-possession refit is the
    like-for-like comparator against the verified #552 target.
    """
    dev_shared = [g for g in shared if g.season_start_year in DEV_SEASONS]
    if not dev_shared:
        raise ValueError("no admitted shared targets on #39 development games")
    dev_boxes = [
        row
        for row in boxes
        if row.game_id[:3] == "002"
        and row.season_start_year in DEV_SEASONS
        and row.possession_reported is not None
        and row.minutes is not None
    ]
    reported_per48: list[float] = []
    reported_means: list[float] = []
    for row in dev_boxes:
        assert row.possession_reported is not None and row.minutes is not None
        reported_means.append(float(row.possession_reported))
        reported_per48.append(
            pace48_from_possessions(float(row.possession_reported), float(row.minutes))
        )
    total_poss = sum(g.total_possessions for g in dev_shared)
    sd = float(np.std([g.pace48 for g in dev_shared])) if len(dev_shared) > 1 else FALLBACK_PACE_SD
    return FixedControls(
        pace48_true_refit=float(np.mean([g.pace48 for g in dev_shared])),
        pace48_reported_refit=float(np.mean(reported_per48)) if reported_per48 else 0.0,
        reported_per_team_game_mean=(float(np.mean(reported_means)) if reported_means else 0.0),
        level_ppp_dev=sum(g.total_points for g in dev_shared) / total_poss,
        pace48_sd_dev=sd if sd > 0 else FALLBACK_PACE_SD,
        dev_shared_games=len(dev_shared),
        dev_reported_team_games=len(dev_boxes),
    )


# --- feature history (strictly earlier games only) -----------------------------


@dataclass(frozen=True)
class _TeamGame:
    game_id: str
    game_date: date
    season_start_year: int
    pace48: float
    opponent_id: str
    pts_for: int
    poss_for: float
    pts_against: int
    poss_against: float


class _History:
    """Incremental strictly-earlier admitted games, swept in date order."""

    def __init__(self) -> None:
        self.all_games: list[SharedGameTarget] = []
        self.by_season: dict[int, list[SharedGameTarget]] = defaultdict(list)
        self.team_season: dict[tuple[int, str], list[_TeamGame]] = defaultdict(list)
        self.team_all: dict[str, list[_TeamGame]] = defaultdict(list)

    def add(self, game: SharedGameTarget) -> None:
        self.all_games.append(game)
        self.by_season[game.season_start_year].append(game)
        for index, team_id in enumerate(game.team_ids):
            other = 1 - index
            entry = _TeamGame(
                game_id=game.game_id,
                game_date=game.game_date,
                season_start_year=game.season_start_year,
                pace48=game.pace48,
                opponent_id=game.team_ids[other],
                pts_for=game.pts_by_team[index],
                poss_for=game.poss_by_team[index],
                pts_against=game.pts_by_team[other],
                poss_against=game.poss_by_team[other],
            )
            self.team_season[(game.season_start_year, team_id)].append(entry)
            self.team_all[team_id].append(entry)

    def prior_season(self, season: int) -> int | None:
        """Most recent completed season before ``season`` with admitted games."""
        earlier = [s for s in self.by_season if s < season and self.by_season[s]]
        return max(earlier) if earlier else None


def _mean(values: Sequence[float]) -> float | None:
    return float(np.mean(values)) if values else None


def _ppp(games: Sequence[SharedGameTarget]) -> float | None:
    poss = sum(g.total_possessions for g in games)
    return sum(g.total_points for g in games) / poss if poss > 0 else None


def _recent_games(
    games: Sequence[SharedGameTarget], cutoff: date, days: int
) -> list[SharedGameTarget]:
    start = cutoff - timedelta(days=days)
    return [g for g in games if start <= g.game_date < cutoff]


@dataclass
class _TeamComponents:
    n_std: int = 0
    raw_std: float | None = None
    adj_std: float | None = None
    n_recent: int = 0
    adj_recent: float | None = None
    prior_raw: float | None = None
    tendency: float | None = None
    rolling10: float | None = None


def _raw_tendency(
    history: _History,
    team_id: str,
    season: int,
    prior_season: int | None,
    league_prior_pace: float | None,
    league_component: float,
) -> float:
    """Shrunk raw team pace: STD mean shrunk to the carried prior deviation."""
    std = history.team_season.get((season, team_id), [])
    prior_games = history.team_season.get((prior_season, team_id), []) if prior_season else []
    prior_dev = 0.0
    if prior_games and league_prior_pace is not None:
        prior_mean = _mean([g.pace48 for g in prior_games]) or league_prior_pace
        prior_dev = PRIOR_DEV_CARRY * (prior_mean - league_prior_pace)
    prior_centered = league_component + prior_dev
    if std:
        return (sum(g.pace48 for g in std) + K_TEAM_STD_GAMES * prior_centered) / (
            len(std) + K_TEAM_STD_GAMES
        )
    return prior_centered


def _team_components(
    history: _History,
    team_id: str,
    season: int,
    prior_season: int | None,
    league_prior_pace: float | None,
    league_component: float,
    raw_cache: dict[str, float],
) -> _TeamComponents:
    def raw(team: str) -> float:
        if team not in raw_cache:
            raw_cache[team] = _raw_tendency(
                history, team, season, prior_season, league_prior_pace, league_component
            )
        return raw_cache[team]

    std = history.team_season.get((season, team_id), [])
    prior_games = history.team_season.get((prior_season, team_id), []) if prior_season else []
    prior_raw = _mean([g.pace48 for g in prior_games])
    prior_dev = 0.0
    if prior_raw is not None and league_prior_pace is not None:
        prior_dev = PRIOR_DEV_CARRY * (prior_raw - league_prior_pace)
    prior_centered = league_component + prior_dev

    def adjusted(entries: Sequence[_TeamGame]) -> float | None:
        if not entries:
            return None
        return _mean(
            [
                g.pace48 - OPPONENT_ADJUSTMENT_COEF * (raw(g.opponent_id) - league_component)
                for g in entries
            ]
        )

    adj_std_raw = adjusted(std)
    adj_std = (
        (len(std) * adj_std_raw + K_TEAM_STD_GAMES * prior_centered) / (len(std) + K_TEAM_STD_GAMES)
        if adj_std_raw is not None
        else prior_centered
    )
    recent_entries = history.team_all.get(team_id, [])[-RECENT_WINDOW_GAMES:]
    adj_recent_raw = adjusted(recent_entries)
    adj_recent = (
        (len(recent_entries) * adj_recent_raw + K_TEAM_RECENT_GAMES * adj_std)
        / (len(recent_entries) + K_TEAM_RECENT_GAMES)
        if adj_recent_raw is not None
        else adj_std
    )
    rolling10 = _mean([g.pace48 for g in recent_entries])
    tendency = (1.0 - RECENT_BLEND_WEIGHT) * adj_std + RECENT_BLEND_WEIGHT * adj_recent
    return _TeamComponents(
        n_std=len(std),
        raw_std=_mean([g.pace48 for g in std]),
        adj_std=adj_std,
        n_recent=len(recent_entries),
        adj_recent=adj_recent,
        prior_raw=prior_raw,
        tendency=tendency,
        rolling10=rolling10,
    )


def _efficiency_deviations(
    history: _History, team_id: str, season: int, prior_season: int | None, league_ppp_now: float
) -> tuple[float, float]:
    """Trailing offence/defence deviations from league ppp, per 100 possessions.

    Season-to-date points per possession shrunk toward the current league
    level at ``EFFICIENCY_PRIOR_POSSESSIONS``; with no current-season games the
    prior season's deviation is carried at ``PRIOR_DEV_CARRY``. Return/offence
    and allowed/defence are in points per 100.
    """

    def shrunk(
        entries: Sequence[_TeamGame], prior_entries: Sequence[_TeamGame]
    ) -> tuple[float, float]:
        if entries:
            off = (
                sum(g.pts_for for g in entries) + EFFICIENCY_PRIOR_POSSESSIONS * league_ppp_now
            ) / (sum(g.poss_for for g in entries) + EFFICIENCY_PRIOR_POSSESSIONS)
            allowed = (
                sum(g.pts_against for g in entries) + EFFICIENCY_PRIOR_POSSESSIONS * league_ppp_now
            ) / (sum(g.poss_against for g in entries) + EFFICIENCY_PRIOR_POSSESSIONS)
            return off - league_ppp_now, allowed - league_ppp_now
        if prior_entries:
            prior_season_games = history.by_season[prior_season] if prior_season is not None else []
            prior_league = _ppp(prior_season_games)
            if prior_league:
                off = sum(g.pts_for for g in prior_entries) / sum(g.poss_for for g in prior_entries)
                allowed = sum(g.pts_against for g in prior_entries) / sum(
                    g.poss_against for g in prior_entries
                )
                return (
                    PRIOR_DEV_CARRY * (off - prior_league),
                    PRIOR_DEV_CARRY * (allowed - prior_league),
                )
        return 0.0, 0.0

    std = history.team_season.get((season, team_id), [])
    prior = history.team_season.get((prior_season, team_id), []) if prior_season else []
    off_dev, def_dev = shrunk(std, prior)
    return off_dev * 100.0, def_dev * 100.0


# --- predictions ----------------------------------------------------------------


@dataclass(frozen=True)
class GamePrediction:
    """One dated shared pace + league-level forecast for a scheduled game."""

    game_id: str
    season_start_year: int
    game_date: date
    cutoff_eastern_midnight: str
    team_ids: tuple[str, str]
    home_team_id: str | None
    away_team_id: str | None
    pace_by_arm: dict[str, float]  # candidate + every control, same keys always
    pace_p5: float
    pace_p50: float
    pace_p95: float
    pace_sd: float
    level_ppp_candidate: float
    level_ppp_fixed: float
    home_off_dev100: float | None
    away_off_dev100: float | None
    home_def_dev100: float | None
    away_def_dev100: float | None
    # Deviations aligned with ``team_ids`` (orientation-free totals/margin inputs).
    off_dev100_by_team: tuple[float, float]
    def_dev100_by_team: tuple[float, float]
    league_prior_pace: float | None
    league_std_pace: float | None
    league_recent_pace: float | None
    league_expanding_pace: float | None
    league_component_pace: float
    home_std_games: int | None
    away_std_games: int | None
    home_tendency_pace: float | None
    away_tendency_pace: float | None
    days_since_opening: int
    opening_fortnight: bool
    no_current_history: bool
    rest_home_days: int | None
    rest_away_days: int | None
    schedule_disruption: bool
    fallback_flags: tuple[str, ...] = field(default_factory=tuple)


def _predict_one(
    game: ScheduledGame,
    history: _History,
    fixed: FixedControls,
    *,
    season_opening: date,
    previous_scheduled_by_team: Mapping[str, date],
) -> GamePrediction:
    season = game.season_start_year
    cutoff = game.game_date
    flags: list[str] = []
    prior_season = history.prior_season(season)
    prior_games = history.by_season[prior_season] if prior_season is not None else []
    std_games = history.by_season.get(season, [])
    recent30 = _recent_games(history.all_games, cutoff, LEAGUE_RECENT_WINDOW_DAYS)
    league_prior_pace = _mean([g.pace48 for g in prior_games])
    league_std_pace = _mean([g.pace48 for g in std_games])
    league_recent_pace = _mean([g.pace48 for g in recent30])
    league_expanding_pace = _mean([g.pace48 for g in history.all_games])
    if league_std_pace is not None and league_prior_pace is not None:
        league_component = (
            len(std_games) * league_std_pace + K_LEAGUE_GAMES * league_prior_pace
        ) / (len(std_games) + K_LEAGUE_GAMES)
    elif league_std_pace is not None:
        league_component = league_std_pace
    elif league_prior_pace is not None:
        league_component = league_prior_pace
        flags.append("league:prior_only_handoff")
    elif league_expanding_pace is not None:
        league_component = league_expanding_pace
    else:
        league_component = fixed.pace48_true_refit
        flags.append("league:no_history_fixed_fallback")
    if league_recent_pace is not None and len(recent30) >= LEAGUE_RECENT_MIN_GAMES:
        league_component = (
            1.0 - LEAGUE_RECENT_WEIGHT
        ) * league_component + LEAGUE_RECENT_WEIGHT * league_recent_pace

    raw_cache: dict[str, float] = {}
    components = {
        team_id: _team_components(
            history, team_id, season, prior_season, league_prior_pace, league_component, raw_cache
        )
        for team_id in game.team_ids
    }
    for label, team_id in (("home", game.home_team_id), ("away", game.away_team_id)):
        if team_id is None:
            continue
        comp = components[team_id]
        if comp.n_std == 0 and comp.prior_raw is not None:
            flags.append(f"{label}:no_current_season_history_prior_carry")
        elif comp.n_std == 0:
            flags.append(f"{label}:no_history_league_fallback")

    tendencies = [components[t].tendency for t in game.team_ids]
    assert tendencies[0] is not None and tendencies[1] is not None
    candidate = (tendencies[0] + tendencies[1]) / 2.0

    def rolling_arm(team_id: str) -> float:
        comp = components[team_id]
        if comp.rolling10 is not None:
            return comp.rolling10
        if comp.raw_std is not None:
            return comp.raw_std
        if comp.prior_raw is not None:
            return comp.prior_raw
        return league_component

    def std_arm(team_id: str) -> float:
        comp = components[team_id]
        if comp.raw_std is not None:
            return comp.raw_std
        if comp.prior_raw is not None:
            return comp.prior_raw
        return league_component

    pace_by_arm = {
        "candidate": candidate,
        "fixed_39_per48": fixed.pace48_true_refit,
        "rolling_team": (rolling_arm(game.team_ids[0]) + rolling_arm(game.team_ids[1])) / 2.0,
        "league_expanding": league_expanding_pace
        if league_expanding_pace is not None
        else fixed.pace48_true_refit,
        "season_to_date": (std_arm(game.team_ids[0]) + std_arm(game.team_ids[1])) / 2.0,
    }

    # League scoring level (points per possession), shrunk like pace.
    level_prior = _ppp(prior_games)
    level_std = _ppp(std_games)
    level_recent = _ppp(recent30)
    if level_std is not None and level_prior is not None:
        level_candidate = (len(std_games) * level_std + LEVEL_PRIOR_PSEUDO_GAMES * level_prior) / (
            len(std_games) + LEVEL_PRIOR_PSEUDO_GAMES
        )
    elif level_std is not None:
        level_candidate = level_std
    elif level_prior is not None:
        level_candidate = level_prior
        flags.append("level:prior_only")
    else:
        level_candidate = fixed.level_ppp_dev
        flags.append("level:fixed_fallback")
    if level_recent is not None and len(recent30) >= LEVEL_RECENT_MIN_GAMES:
        level_candidate = (
            1.0 - LEVEL_RECENT_WEIGHT
        ) * level_candidate + LEVEL_RECENT_WEIGHT * level_recent
    league_ppp_now = level_std if level_std is not None else (level_prior or fixed.level_ppp_dev)

    devs = {
        team_id: _efficiency_deviations(history, team_id, season, prior_season, league_ppp_now)
        for team_id in game.team_ids
    }

    def dev(team_id: str | None, index: int) -> float | None:
        if team_id is None:
            return None
        return devs[team_id][index]

    home_id, away_id = game.home_team_id, game.away_team_id
    # Predictive dispersion from strictly earlier pace values (prior + current).
    sd_pool = [g.pace48 for g in prior_games] + [g.pace48 for g in std_games]
    if len(sd_pool) < MIN_SD_HISTORY_GAMES:
        sd_pool = [g.pace48 for g in history.all_games]
    pace_sd = float(np.std(sd_pool)) if len(sd_pool) >= 2 else fixed.pace48_sd_dev
    if not pace_sd or math.isnan(pace_sd):
        pace_sd = FALLBACK_PACE_SD

    rests: dict[str, int | None] = {}
    for team_id in game.team_ids:
        previous = previous_scheduled_by_team.get(team_id)
        rests[team_id] = (cutoff - previous).days if previous is not None else None
    rest_values = [r for r in rests.values() if r is not None]
    disruption = bool(rest_values) and (
        min(rest_values) <= 1
        or max(rest_values) >= DISRUPTION_MAX_REST_DAYS
        or (
            len(rest_values) == 2
            and abs(rest_values[0] - rest_values[1]) >= DISRUPTION_REST_GAP_DAYS
        )
    )
    days_since_opening = (cutoff - season_opening).days
    home_comp = components.get(home_id) if home_id else None
    away_comp = components.get(away_id) if away_id else None
    return GamePrediction(
        game_id=game.game_id,
        season_start_year=season,
        game_date=cutoff,
        cutoff_eastern_midnight=eastern_midnight_iso(cutoff),
        team_ids=game.team_ids,
        home_team_id=home_id,
        away_team_id=away_id,
        pace_by_arm=pace_by_arm,
        pace_p5=candidate - Z90 * pace_sd,
        pace_p50=candidate,
        pace_p95=candidate + Z90 * pace_sd,
        pace_sd=pace_sd,
        level_ppp_candidate=level_candidate,
        level_ppp_fixed=fixed.level_ppp_dev,
        home_off_dev100=dev(home_id, 0),
        away_off_dev100=dev(away_id, 0),
        home_def_dev100=dev(home_id, 1),
        away_def_dev100=dev(away_id, 1),
        off_dev100_by_team=(
            devs[game.team_ids[0]][0],
            devs[game.team_ids[1]][0],
        ),
        def_dev100_by_team=(
            devs[game.team_ids[0]][1],
            devs[game.team_ids[1]][1],
        ),
        league_prior_pace=league_prior_pace,
        league_std_pace=league_std_pace,
        league_recent_pace=league_recent_pace,
        league_expanding_pace=league_expanding_pace,
        league_component_pace=league_component,
        home_std_games=home_comp.n_std if home_comp else None,
        away_std_games=away_comp.n_std if away_comp else None,
        home_tendency_pace=home_comp.tendency if home_comp else None,
        away_tendency_pace=away_comp.tendency if away_comp else None,
        days_since_opening=days_since_opening,
        opening_fortnight=0 <= days_since_opening <= OPENING_FORTNIGHT_DAYS,
        no_current_history=any(components[t].n_std == 0 for t in game.team_ids),
        rest_home_days=rests.get(home_id) if home_id else None,
        rest_away_days=rests.get(away_id) if away_id else None,
        schedule_disruption=disruption,
        fallback_flags=tuple(flags),
    )


def predict_schedule(
    scheduled: Sequence[ScheduledGame],
    shared: Sequence[SharedGameTarget],
    fixed: FixedControls,
    *,
    seasons: Sequence[int] | None = None,
) -> list[GamePrediction]:
    """Issue a prediction for every scheduled game in ``seasons`` (default: all).

    ``scheduled`` should be the full schedule universe (all loaded seasons):
    season-opening dates and rest days are read from it, while predictions
    are returned only for ``seasons``. History is swept chronologically and
    a game enters history only after its full Eastern date has passed, so
    features never see same-date or later games.
    """
    ordered_shared = sorted(shared, key=lambda g: (g.game_date, g.game_id))
    ordered_scheduled = sorted(scheduled, key=lambda g: (g.game_date, g.game_id))
    opening_by_season: dict[int, date] = {}
    previous_by_team: dict[str, date] = {}
    previous_at_game: dict[str, dict[str, date]] = {}
    for game in ordered_scheduled:
        opening_by_season.setdefault(game.season_start_year, game.game_date)
        previous_at_game[game.game_id] = {
            team_id: previous_by_team[team_id]
            for team_id in game.team_ids
            if team_id in previous_by_team
        }
        for team_id in game.team_ids:
            previous_by_team[team_id] = game.game_date
    history = _History()
    pointer = 0
    predictions: list[GamePrediction] = []
    for game in ordered_scheduled:
        while pointer < len(ordered_shared) and ordered_shared[pointer].game_date < game.game_date:
            history.add(ordered_shared[pointer])
            pointer += 1
        if seasons is not None and game.season_start_year not in seasons:
            continue
        predictions.append(
            _predict_one(
                game,
                history,
                fixed,
                season_opening=opening_by_season[game.season_start_year],
                previous_scheduled_by_team=previous_at_game[game.game_id],
            )
        )
    return predictions


# --- downstream totals/margins (pace and level changed one at a time) --------


def downstream_scores(
    pace48: float,
    league_ppp: float,
    home_off_dev100: float,
    away_def_dev100: float,
    away_off_dev100: float,
    home_def_dev100: float,
) -> tuple[float, float, float, float]:
    """Regulation home/away points, total and home margin at fixed efficiency.

    Team scoring rates are the league level plus half the sum of the
    offence deviation and the opponent's defence deviation (points per 100
    possessions). Pace and league level enter separately and multiplicatively,
    so their effects on totals and margins are reported per arm, never pooled
    into a single claim.
    """
    home_ppp100 = league_ppp * 100.0 + 0.5 * (home_off_dev100 + away_def_dev100)
    away_ppp100 = league_ppp * 100.0 + 0.5 * (away_off_dev100 + home_def_dev100)
    home_points = pace48 * home_ppp100 / 100.0
    away_points = pace48 * away_ppp100 / 100.0
    return home_points, away_points, home_points + away_points, home_points - away_points


DOWNSTREAM_ARMS = ("control", "pace_only", "level_only", "both")


def downstream_arms(
    prediction: GamePrediction, fixed: FixedControls
) -> dict[str, tuple[float, float | None]]:
    """``arm -> (regulation total, regulation home margin or None if unoriented)``.

    Totals use the team-aligned deviations and need no orientation; the
    margin is ``None`` when home/away designation is unknown. The fixed
    pace/level in the control and single-change arms are fit on #39's
    development games, so on development folds those arms (including every
    dev downstream use of the fixed level) are **in-sample**; they are
    frozen-beforehand only on Gold/Silver.
    """
    combos = {
        "control": (fixed.pace48_true_refit, fixed.level_ppp_dev),
        "pace_only": (prediction.pace_by_arm["candidate"], fixed.level_ppp_dev),
        "level_only": (fixed.pace48_true_refit, prediction.level_ppp_candidate),
        "both": (prediction.pace_by_arm["candidate"], prediction.level_ppp_candidate),
    }
    off_a, off_b = prediction.off_dev100_by_team
    def_a, def_b = prediction.def_dev100_by_team
    out: dict[str, tuple[float, float | None]] = {}
    for arm, (pace, level) in combos.items():
        # Label team A as "home" for the symmetric computation; the margin
        # sign is flipped below when A is actually the away team.
        _, _, total, margin_a_minus_b = downstream_scores(pace, level, off_a, def_b, off_b, def_a)
        margin: float | None = margin_a_minus_b
        if prediction.home_team_id is not None and prediction.away_team_id is not None:
            if prediction.home_team_id != prediction.team_ids[0]:
                margin = -margin_a_minus_b
        else:
            margin = None
        out[arm] = (total, margin)
    return out


# --- #536 frozen projected player signal: pace-only / level-only margins -------
#
# The #536 fixture (``bil.evaluation.m12_reference``) stores calibrated
# projected home margins per arm at the frozen pace (manifest ``pace``,
# possessions per team-game). Each arm's margin is ``a + b * raw`` where the
# raw player signal ``raw = net100_diff * pace / 100`` holds projected player
# ratings and minutes fixed, and the ensemble is ``intercept + sum(w * raw)``
# (reconstruction is verified in the loader below). Changing pace alone
# therefore rescales raw exactly; changing the league level alone cannot
# move a margin at fixed signals (it enters totals only, and the fixture
# stores no projected totals -- see the research note).


@dataclass(frozen=True)
class PlayerSignalGame:
    """One regular-season #536 projected ensemble margin, keyed by game."""

    game_id: str  # canonical zero-padded game ID
    season_start_year: int
    projected_margin: float  # ensemble_all_projected at the frozen pace
    fixture_margin: float  # final home-away margin stored in the fixture


def player_signal_margin_at_pace(
    projected_margin: float, ensemble_intercept: float, frozen_pace: float, pace48: float
) -> float:
    """Projected margin with player ratings/minutes fixed and pace changed alone.

    ``ensemble = intercept + sum(w * raw)`` and ``raw`` is proportional to
    pace, so the new margin is ``intercept + (pace48 / frozen_pace) *
    (projected - intercept)``. The intercept (home/head terms) does not scale.

    Units: ``frozen_pace`` is #39's reported possessions **per team-game**
    (99.928…) and is used *only* to reconstruct the original raw signal from
    the stored projected margin. ``pace48`` inputs must be true possessions
    **per 48** so that arms compared against each other share one unit; the
    difference of two such arms is ``(pace_a - pace_b) / frozen_pace`` times
    the raw signal, with no per-game/per-48 mixing between the arms.
    """
    if frozen_pace <= 0:
        raise ValueError("frozen pace must be positive")
    return ensemble_intercept + (pace48 / frozen_pace) * (projected_margin - ensemble_intercept)


def load_player_signal_fixture(path: Path) -> tuple[dict[str, PlayerSignalGame], dict[str, Any]]:
    """Load and verify the #536 fixture via ``read_fixture``/``verify_fixture``.

    Fails closed unless the fixture passes the #536 pins and the raw-stack
    reconstruction of ``ensemble_all_projected`` from the manifest heads and
    weights is exact. Returns regular-season Gold/Silver signals keyed by
    canonical game ID (playoff cohorts are excluded: this module is 002-only).
    """
    from bil.evaluation.m12_reference import (
        COHORT_LABELS,
        GOLD,
        SILVER,
        read_fixture,
        verify_fixture,
    )

    fixture = read_fixture(path)
    summary = verify_fixture(fixture)
    manifest: dict[str, Any] = fixture.manifest
    games: dict[str, Any] = fixture.games
    weights = manifest["weights"]
    members: list[str] = list(weights["members"]["all"])
    game_weights: list[float] = [float(v) for v in weights["game_weights"]["all"]]
    heads: Mapping[str, Any] = manifest["heads"]["projected"]
    ensemble_intercept = game_weights[0]
    frozen_pace = float(manifest["pace"])
    projected_ensemble = np.asarray(games["ensemble_all_projected"], dtype=np.float64)
    reconstructed = np.full(len(projected_ensemble), ensemble_intercept, dtype=np.float64)
    for index, arm in enumerate(members):
        head_a = float(heads[arm]["a"])
        head_b = float(heads[arm]["b"])
        if head_b == 0:
            raise ValueError(f"#536 head for {arm} has zero slope; cannot invert pace")
        raw = (np.asarray(games[f"projected_{arm}"], dtype=np.float64) - head_a) / head_b
        reconstructed = reconstructed + game_weights[index + 1] * raw
    max_error = (
        float(np.max(np.abs(reconstructed - projected_ensemble))) if len(reconstructed) else 0.0
    )
    if max_error > 1e-6:
        raise ValueError(f"#536 ensemble reconstruction drifted (max error {max_error})")
    regular_codes = {COHORT_LABELS.index(GOLD), COHORT_LABELS.index(SILVER)}
    cohorts = np.asarray(games["cohort"])
    game_ids = np.asarray(games["game_id"])
    seasons = np.asarray(games["season"])
    margins = np.asarray(games["margin"], dtype=np.float64)
    signals: dict[str, PlayerSignalGame] = {}
    for row in range(len(game_ids)):
        if int(cohorts[row]) not in regular_codes:
            continue
        canonical_id = str(int(game_ids[row])).zfill(10)
        signals[canonical_id] = PlayerSignalGame(
            game_id=canonical_id,
            season_start_year=int(seasons[row]),
            projected_margin=float(projected_ensemble[row]),
            fixture_margin=float(margins[row]),
        )
    info: dict[str, Any] = {
        "manifest_sha256": str(manifest.get("manifest_sha256", "")),
        "frozen_pace_per_team_game": frozen_pace,
        "ensemble_intercept": ensemble_intercept,
        "ensemble_members": members,
        "reconstruction_max_error": max_error,
        "verify_max_gap": summary.get("max_gap"),
        "regular_signals": len(signals),
        "cohorts": {
            label: int(np.sum(cohorts == code)) for code, label in enumerate(COHORT_LABELS)
        },
    }
    return signals, info


PLAYER_SIGNAL_SETS: tuple[tuple[str, tuple[int, ...]], ...] = (
    ("gold_2023_24", (2023,)),
    ("gold_2024_25", (2024,)),
    ("gold_pooled", (2023, 2024)),
    ("silver_2025_26", (2025,)),
)


def score_player_signal(
    predictions: Sequence[GamePrediction],
    shared: Sequence[SharedGameTarget],
    signals: Mapping[str, PlayerSignalGame],
    fixed: FixedControls,
    *,
    ensemble_intercept: float,
    frozen_pace: float,
    bootstrap_draws: int = BOOTSTRAP_DRAWS,
) -> dict[str, Any]:
    """Matched #536 downstream sensitivity on the available overlap (separate from team arms).

    Player ratings/minutes and calibration heads are held fixed. Units are
    kept apart explicitly: ``control`` is the frozen projected margin at
    #39's reported per-team-game pace (99.928…), which is used **only** to
    reconstruct the original raw signal. Both pace arms put true
    possessions **per 48** in the numerator — ``pace_only`` at the dated
    candidate pace and ``pace_only_fixed`` at the fixed per-48 refit — so
    their paired contrast is same-unit. ``level_only`` is identically the
    control for margins (the league level cancels in a difference; the
    fixture stores no projected totals, so no player-signal total is scored).
    Primary scoring uses the OT-aware regulation-normalised actual margin;
    the final-margin view and the pace-vs-control contrast are diagnostics
    (they mix the per-48/per-game unit change with the pace change).
    """
    shared_by_game = {g.game_id: g for g in shared}
    prediction_by_game = {p.game_id: p for p in predictions}
    sets: dict[str, Any] = {}
    for set_name, seasons in PLAYER_SIGNAL_SETS:
        rows: list[tuple[GamePrediction, SharedGameTarget, PlayerSignalGame]] = []
        unoriented_excluded = 0
        for game_id, signal in sorted(signals.items()):
            if signal.season_start_year not in seasons:
                continue
            prediction = prediction_by_game.get(game_id)
            target = shared_by_game.get(game_id)
            if prediction is None or target is None:
                continue
            if prediction.home_team_id is None or target.home_team_id is None:
                unoriented_excluded += 1
                continue
            rows.append((prediction, target, signal))
        fixture_games = sum(1 for s in signals.values() if s.season_start_year in seasons)
        if not rows:
            sets[set_name] = {
                "seasons": list(seasons),
                "fixture_regular_games": fixture_games,
                "overlap_scored": 0,
                "unoriented_excluded": unoriented_excluded,
            }
            continue
        actual_reg: list[float] = []
        actual_final: list[float] = []
        orientation_mismatches = 0
        for _, target, signal in rows:
            reg = target.regulation_margin_home_minus_away()
            assert reg is not None  # overlap rows are oriented on both sides below
            actual_reg.append(reg)
            final = float(
                target.pts_by_team[target.team_index(target.home_team_id or "")]
                - target.pts_by_team[target.team_index(target.away_team_id or "")]
            )
            actual_final.append(final)
            if abs(signal.fixture_margin - final) > 1e-6:
                orientation_mismatches += 1
        arms: dict[str, list[float]] = {
            "control": [s.projected_margin for _, _, s in rows],
            "pace_only": [
                player_signal_margin_at_pace(
                    s.projected_margin, ensemble_intercept, frozen_pace, p.pace_by_arm["candidate"]
                )
                for p, _, s in rows
            ],
            "pace_only_fixed": [
                player_signal_margin_at_pace(
                    s.projected_margin,
                    ensemble_intercept,
                    frozen_pace,
                    fixed.pace48_true_refit,
                )
                for _, _, s in rows
            ],
            "level_only": [s.projected_margin for _, _, s in rows],
        }
        pace_changes = [a - c for a, c in zip(arms["pace_only"], arms["control"], strict=True)]
        entry: dict[str, Any] = {
            "seasons": list(seasons),
            "fixture_regular_games": fixture_games,
            "overlap_scored": len(rows),
            "unoriented_excluded": unoriented_excluded,
            "orientation_mismatches_vs_box": orientation_mismatches,
            "margin_regulation": {
                arm: _arm_metrics(actual_reg, values) for arm, values in arms.items()
            },
            "margin_final_diagnostic": {
                arm: _arm_metrics(actual_final, arms[arm]) for arm in ("control", "pace_only")
            },
            "pace_only_effect_vs_control": {
                "mean_margin_change": float(np.mean(pace_changes)),
                "mean_abs_margin_change": float(np.mean(np.abs(pace_changes))),
            },
            "level_only_effect_vs_control": {
                "mean_margin_change": 0.0,
                "mean_abs_margin_change": 0.0,
                "note": "exact identity: league level cancels in home-minus-away at fixed signals",
            },
            "totals": "unavailable: #536 fixture stores no projected totals or off/def split",
        }
        # Primary same-unit contrast: dated candidate pace vs fixed per-48
        # pace, both true per-48 numerators over the same reconstructed raw
        # signal (frozen per-game pace appears only in that reconstruction).
        same_unit_deltas = [
            a - b for a, b in zip(arms["pace_only"], arms["pace_only_fixed"], strict=True)
        ]
        entry["pace_only_vs_pace_only_fixed"] = {
            "mean_delta": float(np.mean(same_unit_deltas)),
            "mean_abs_delta": float(np.mean(np.abs(same_unit_deltas))),
            "week": paired_week_bootstrap(
                actual_reg,
                arms["pace_only"],
                arms["pace_only_fixed"],
                [p.game_date for p, _, _ in rows],
                draws=bootstrap_draws,
            ),
            "game_sensitivity": paired_game_bootstrap(
                actual_reg, arms["pace_only"], arms["pace_only_fixed"], draws=bootstrap_draws
            ),
        }
        entry["diagnostic_pace_only_minus_control_unit_mixed"] = {
            "note": (
                "diagnostic only: control is at the frozen reported "
                "per-team-game pace, pace_only at true per-48 pace; the "
                "same-unit contrast above is primary"
            ),
            "week": paired_week_bootstrap(
                actual_reg,
                arms["pace_only"],
                arms["control"],
                [p.game_date for p, _, _ in rows],
                draws=bootstrap_draws,
            ),
            "game_sensitivity": paired_game_bootstrap(
                actual_reg, arms["pace_only"], arms["control"], draws=bootstrap_draws
            ),
        }
        sets[set_name] = entry
    return {
        "signal": "ensemble_all_projected (#536 frozen projected player minutes/ratings)",
        "ensemble_intercept": ensemble_intercept,
        "frozen_pace_per_team_game": frozen_pace,
        "units": (
            "frozen_pace (reported possessions per team-game) reconstructs the "
            "original raw signal only; pace_only and pace_only_fixed both use "
            "true possessions per 48 numerators and are the same-unit contrast"
        ),
        "sets": sets,
    }


# --- paired uncertainty (#535: Monday-Sunday week resampling) -------------------


def _paired_bootstrap(
    actual: FloatArray,
    candidate: FloatArray,
    control: FloatArray,
    cluster_index: IntArray,
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Paired MAE/RMSE deltas (candidate minus control) resampling whole clusters."""
    if len(actual) == 0:
        return {"delta_mae": None, "ci95_mae": None, "delta_rmse": None, "ci95_rmse": None}
    n_clusters = int(np.max(cluster_index)) + 1
    err_c = candidate - actual
    err_x = control - actual
    sums = np.zeros((n_clusters, 5), dtype=np.float64)
    np.add.at(
        sums,
        cluster_index,
        np.column_stack(
            [
                np.ones(len(actual)),
                np.abs(err_c),
                np.abs(err_x),
                err_c * err_c,
                err_x * err_x,
            ]
        ),
    )
    rng = np.random.default_rng(seed)
    mae_deltas = np.empty(draws, dtype=np.float64)
    rmse_deltas = np.empty(draws, dtype=np.float64)
    chunk = 500
    for start in range(0, draws, chunk):
        size = min(chunk, draws - start)
        picks = rng.integers(0, n_clusters, size=(size, n_clusters))
        sampled = sums[picks].sum(axis=1)
        mae_deltas[start : start + size] = (
            sampled[:, 1] / sampled[:, 0] - sampled[:, 2] / sampled[:, 0]
        )
        rmse_deltas[start : start + size] = np.sqrt(sampled[:, 3] / sampled[:, 0]) - np.sqrt(
            sampled[:, 4] / sampled[:, 0]
        )
    return {
        "delta_mae": float(np.mean(np.abs(err_c)) - np.mean(np.abs(err_x))),
        "ci95_mae": [float(v) for v in np.percentile(mae_deltas, [2.5, 97.5])],
        "delta_rmse": float(np.sqrt(np.mean(err_c**2)) - np.sqrt(np.mean(err_x**2))),
        "ci95_rmse": [float(v) for v in np.percentile(rmse_deltas, [2.5, 97.5])],
        "n_clusters": n_clusters,
        "draws": draws,
        "seed": seed,
    }


def paired_week_bootstrap(
    actual: Sequence[float],
    candidate: Sequence[float],
    control: Sequence[float],
    game_dates: Sequence[date],
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """#535 primary uncertainty: resample complete Monday-Sunday Eastern weeks."""
    weeks = sorted({monday_week(d) for d in game_dates})
    position = {week: i for i, week in enumerate(weeks)}
    cluster = np.asarray([position[monday_week(d)] for d in game_dates], dtype=np.int64)
    result = _paired_bootstrap(
        np.asarray(actual, dtype=np.float64),
        np.asarray(candidate, dtype=np.float64),
        np.asarray(control, dtype=np.float64),
        cluster,
        draws=draws,
        seed=seed,
    )
    result["method"] = "monday_sunday_week_resampling"
    result["n_weeks"] = len(weeks)
    return result


def paired_game_bootstrap(
    actual: Sequence[float],
    candidate: Sequence[float],
    control: Sequence[float],
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Sensitivity: resample whole games with replacement (same seed stream)."""
    cluster = np.arange(len(actual), dtype=np.int64)
    result = _paired_bootstrap(
        np.asarray(actual, dtype=np.float64),
        np.asarray(candidate, dtype=np.float64),
        np.asarray(control, dtype=np.float64),
        cluster,
        draws=draws,
        seed=seed,
    )
    result["method"] = "whole_game_resampling_sensitivity"
    return result


# --- scoring --------------------------------------------------------------------


def _arm_metrics(actual: Sequence[float], predicted: Sequence[float]) -> dict[str, Any]:
    errors = np.asarray(predicted, dtype=np.float64) - np.asarray(actual, dtype=np.float64)
    return {
        "n": int(len(errors)),
        "mae": float(np.mean(np.abs(errors))) if len(errors) else None,
        "rmse": float(np.sqrt(np.mean(errors**2))) if len(errors) else None,
        "bias": float(np.mean(errors)) if len(errors) else None,
    }


SLICES = (
    "overall",
    "opening_fortnight",
    "no_current_history",
    "schedule_disruption",
    "overtime_actual",
    "regulation_only",
)


def _slice_rows(
    predictions: Sequence[GamePrediction],
    shared_by_game: Mapping[str, SharedGameTarget],
) -> list[tuple[GamePrediction, SharedGameTarget]]:
    return [(p, shared_by_game[p.game_id]) for p in predictions if p.game_id in shared_by_game]


def score_predictions(
    predictions: Sequence[GamePrediction],
    shared: Sequence[SharedGameTarget],
    fixed: FixedControls,
    *,
    bootstrap_draws: int = BOOTSTRAP_DRAWS,
) -> dict[str, Any]:
    """Score every arm on identical joined keys, per contract evidence set and slice.

    Every use of the fixed pace/level on the development folds (fixed pace
    arm, downstream control/level-only arms, ``level_bias_fixed``) is
    in-sample because the constants are fit on those same dev games; on
    Gold/Silver the same constants are frozen beforehand.
    """
    shared_by_game = {g.game_id: g for g in shared}
    out_sets: dict[str, Any] = {}
    for set_name, seasons in EVAL_SETS:
        set_predictions = [p for p in predictions if p.season_start_year in seasons]
        joined = _slice_rows(set_predictions, shared_by_game)
        if not joined:
            out_sets[set_name] = {"seasons": list(seasons), "games_scored": 0}
            continue
        actual = [g.pace48 for _, g in joined]
        entry: dict[str, Any] = {
            "seasons": list(seasons),
            "games_predicted": len(set_predictions),
            "games_scored": len(joined),
            "pace": {
                arm: _arm_metrics(actual, [p.pace_by_arm[arm] for p, _ in joined]) for arm in ARMS
            },
            "interval_coverage_90": float(
                np.mean([p.pace_p5 <= g.pace48 <= p.pace_p95 for p, g in joined])
            ),
            "interval_mean_width": float(np.mean([p.pace_p95 - p.pace_p5 for p, _ in joined])),
            "level_bias_candidate": float(
                np.mean([p.level_ppp_candidate - g.points_per_possession for p, g in joined])
            ),
            "level_bias_fixed": float(
                np.mean([p.level_ppp_fixed - g.points_per_possession for p, g in joined])
            ),
            "level_mae_candidate": float(
                np.mean([abs(p.level_ppp_candidate - g.points_per_possession) for p, g in joined])
            ),
        }
        # Downstream: pace-only and level-only arms vs control, OT-aware actuals.
        totals_actual = [g.regulation_total() for _, g in joined]
        arms_by_game = {p.game_id: downstream_arms(p, fixed) for p, _ in joined}
        oriented = [
            (p, g) for p, g in joined if p.home_team_id is not None and g.home_team_id is not None
        ]
        margins_actual: list[float] = []
        for _, g in oriented:
            margin = g.regulation_margin_home_minus_away()
            assert margin is not None
            margins_actual.append(margin)
        downstream: dict[str, Any] = {}
        for arm in DOWNSTREAM_ARMS:
            margins_pred: list[float] = []
            for p, _ in oriented:
                margin_pred = arms_by_game[p.game_id][arm][1]
                assert margin_pred is not None
                margins_pred.append(margin_pred)
            downstream[arm] = {
                "total": _arm_metrics(
                    totals_actual,
                    [arms_by_game[p.game_id][arm][0] for p, _ in joined],
                ),
                "margin_home_minus_away": _arm_metrics(margins_actual, margins_pred)
                if oriented
                else {"n": 0, "mae": None, "rmse": None, "bias": None},
            }
        effects: dict[str, Any] = {}
        for arm in DOWNSTREAM_ARMS:
            if arm == "control":
                effects[arm] = {
                    "mean_total_change": 0.0,
                    "mean_margin_change": 0.0,
                    "mean_abs_total_change": 0.0,
                    "mean_abs_margin_change": 0.0,
                }
                continue
            margin_changes: list[float] = []
            for p, _ in oriented:
                arm_margin = arms_by_game[p.game_id][arm][1]
                control_margin = arms_by_game[p.game_id]["control"][1]
                assert arm_margin is not None and control_margin is not None
                margin_changes.append(arm_margin - control_margin)
            total_changes = [
                arms_by_game[p.game_id][arm][0] - arms_by_game[p.game_id]["control"][0]
                for p, _ in joined
            ]
            effects[arm] = {
                "mean_total_change": float(np.mean(total_changes)),
                "mean_margin_change": float(np.mean(margin_changes)) if margin_changes else 0.0,
                "mean_abs_total_change": float(np.mean(np.abs(total_changes))),
                "mean_abs_margin_change": float(np.mean(np.abs(margin_changes)))
                if margin_changes
                else 0.0,
            }
        downstream["effects_vs_control"] = effects
        entry["downstream_regulation"] = downstream
        # Slices (point estimates; uncertainty is reported for overall primary metrics).
        slices: dict[str, Any] = {}
        for slice_name in SLICES:
            if slice_name == "overall":
                rows = joined
            elif slice_name == "opening_fortnight":
                rows = [(p, g) for p, g in joined if p.opening_fortnight]
            elif slice_name == "no_current_history":
                rows = [(p, g) for p, g in joined if p.no_current_history]
            elif slice_name == "schedule_disruption":
                rows = [(p, g) for p, g in joined if p.schedule_disruption]
            elif slice_name == "overtime_actual":
                rows = [(p, g) for p, g in joined if g.ot_periods >= 1]
            else:
                rows = [(p, g) for p, g in joined if g.ot_periods == 0]
            if not rows:
                slices[slice_name] = {"games": 0}
                continue
            rows_actual = [g.pace48 for _, g in rows]
            slices[slice_name] = {
                "games": len(rows),
                "pace_mae": {
                    arm: _arm_metrics(rows_actual, [p.pace_by_arm[arm] for p, _ in rows])["mae"]
                    for arm in ARMS
                },
                "candidate_interval_coverage_90": float(
                    np.mean([p.pace_p5 <= g.pace48 <= p.pace_p95 for p, g in rows])
                ),
            }
        entry["slices"] = slices
        # Paired uncertainty for the primary pace metrics, per #535.
        dates = [p.game_date for p, _ in joined]
        paired: dict[str, Any] = {}
        for control in ("fixed_39_per48", "rolling_team"):
            week = paired_week_bootstrap(
                actual,
                [p.pace_by_arm["candidate"] for p, _ in joined],
                [p.pace_by_arm[control] for p, _ in joined],
                dates,
                draws=bootstrap_draws,
            )
            game_sens = paired_game_bootstrap(
                actual,
                [p.pace_by_arm["candidate"] for p, _ in joined],
                [p.pace_by_arm[control] for p, _ in joined],
                draws=bootstrap_draws,
            )
            cand_mae = entry["pace"]["candidate"]["mae"]
            ctrl_mae = entry["pace"][control]["mae"]
            paired[control] = {
                "week": week,
                "game_sensitivity": game_sens,
                "relative_mae_reduction": (
                    float((ctrl_mae - cand_mae) / ctrl_mae) if ctrl_mae else None
                ),
            }
        entry["paired_candidate_minus_control"] = paired
        out_sets[set_name] = entry
    return {
        "version": VERSION,
        "fixed_controls": {
            "fit_scope_note": (
                "fit on #39 development games (2021-22/2022-23): in-sample for "
                "development folds (fixed pace arm, downstream fixed "
                "pace/level arms, level_bias_fixed); frozen beforehand for Gold/Silver"
            ),
            "pace48_true_refit": fixed.pace48_true_refit,
            "pace48_reported_refit": fixed.pace48_reported_refit,
            "reported_per_team_game_mean": fixed.reported_per_team_game_mean,
            "original_39_per_team_game": fixed.original_39_per_team_game,
            "level_ppp_dev": fixed.level_ppp_dev,
            "pace48_sd_dev": fixed.pace48_sd_dev,
            "dev_shared_games": fixed.dev_shared_games,
            "dev_reported_team_games": fixed.dev_reported_team_games,
        },
        "sets": out_sets,
    }


def coverage_accounting(
    scheduled: Sequence[ScheduledGame],
    predictions: Sequence[GamePrediction],
    shared: Sequence[SharedGameTarget],
    target_accounting: Mapping[str, Mapping[str, int]],
) -> dict[str, dict[str, Any]]:
    """Per-season eligible/predicted/scored counts including fallbacks."""
    shared_ids = {g.game_id for g in shared}
    predicted_ids = {p.game_id for p in predictions}
    out: dict[str, dict[str, Any]] = {}
    for season in sorted({g.season_start_year for g in scheduled}):
        season_scheduled = [g for g in scheduled if g.season_start_year == season]
        scored = [g for g in season_scheduled if g.game_id in shared_ids]
        issued = [g for g in season_scheduled if g.game_id in predicted_ids]
        accounting = target_accounting.get(str(season), {})
        out[str(season)] = {
            "season": season,
            "eligible_scheduled_games": len(season_scheduled),
            "predictions_issued": len(issued),
            "fallback_predictions": len(issued) - len(scored),
            "scored_shared_games": len(scored),
            "paired_coverage_pct": 100.0 * len(scored) / len(season_scheduled)
            if season_scheduled
            else 0.0,
            "one_side_admitted_games": int(accounting.get("one_side_admitted", 0)),
            "neither_side_admitted_games": int(accounting.get("neither_side_admitted", 0)),
            "unpaired_games": int(accounting.get("unpaired_games", 0)),
        }
    return out


# --- verified real-data loading -------------------------------------------------


@dataclass(frozen=True)
class LoadedData:
    targets: list[TeamTarget]
    boxes: list[BoxTeamGame]
    scheduled: list[ScheduledGame]
    schedule_counts: dict[str, int]
    digests: dict[str, dict[str, str]]
    home_by_game_team: dict[tuple[str, str], bool]


def _load_home_map(path: Path) -> dict[tuple[str, str], bool]:
    import duckdb

    with duckdb.connect() as connection:
        connection.execute("SET threads=2")
        rows = connection.execute(
            "SELECT game_id, team_id, home FROM read_parquet(?)", [str(path)]
        ).fetchall()
    home_map: dict[tuple[str, str], bool] = {}
    for game_id, team_id, home in rows:
        truthy = home is True or home == 1 or str(home).lower() == "true"
        home_map[(str(game_id), str(team_id))] = bool(truthy and home is not None)
    return home_map


def load_verified_season_data(
    data_root: Path, *, seasons: Sequence[int] | None = None
) -> LoadedData:
    """Load pinned box+PBP targets with every input hash verified before use.

    Registers are taken from ``bil.models.lebron.luck.season_sources`` (itself
    hash-pinned): each season's pilot manifest, possession table (as listed
    in that manifest) and team box log (``BOX_PINS`` team digest) must match
    their pins or loading fails closed.
    """
    from bil.data.pace_four_factors import load_box_team_games, load_pbp_team_games
    from bil.models.lebron.luck import BOX_PINS, season_sources

    targets: list[TeamTarget] = []
    boxes: list[BoxTeamGame] = []
    home_map: dict[tuple[str, str], bool] = {}
    digests: dict[str, dict[str, str]] = {}
    total_counts = {"regular_games_in_box": 0, "scheduled": 0, "malformed": 0, "unoriented": 0}
    for source in season_sources():
        if seasons is not None and source.year not in seasons:
            continue
        pilot_dir = data_root / "processed" / source.label / source.pilot_build
        manifest_path = pilot_dir / "manifest.json"
        manifest_sha = verify_file_hash(manifest_path, source.pilot_manifest_sha256)
        listed = {
            str(a["filename"]): str(a["sha256"])
            for a in json.loads(manifest_path.read_bytes())["output_artifacts"]
        }
        possession_path = pilot_dir / "possession.parquet"
        possession_sha = verify_file_hash(possession_path, listed["possession.parquet"])
        snapshot = BOX_PINS[source.year][0]
        box_path = data_root / "raw" / source.label / snapshot / "team_game_logs.parquet"
        box_sha = verify_file_hash(box_path, BOX_PINS[source.year][2])
        digests[str(source.year)] = {
            "box_team_log_sha256": box_sha,
            "possession_sha256": possession_sha,
            "pilot_manifest_sha256": manifest_sha,
            "box_snapshot": snapshot,
            "pilot_build": source.pilot_build,
        }
        season_boxes = load_box_team_games(box_path, source="historical_box")
        season_pbps = load_pbp_team_games(possession_path)
        boxes.extend(season_boxes)
        targets.extend(build_targets(season_boxes, season_pbps))
        for key, value in _load_home_map(box_path).items():
            home_map[key] = value
    scheduled, counts = scheduled_games_from_boxes(boxes, home_map)
    for count_key in total_counts:
        total_counts[count_key] += counts.get(count_key, 0)
    return LoadedData(
        targets=targets,
        boxes=boxes,
        scheduled=scheduled,
        schedule_counts=total_counts,
        digests=digests,
        home_by_game_team=home_map,
    )


def _prediction_rows(predictions: Sequence[GamePrediction]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for p in predictions:
        rows.append(
            {
                "game_id": p.game_id,
                "season_start_year": p.season_start_year,
                "season": season_label(p.season_start_year),
                "game_date": p.game_date.isoformat(),
                "cutoff_eastern_midnight": p.cutoff_eastern_midnight,
                "home_team_id": p.home_team_id or "",
                "away_team_id": p.away_team_id or "",
                **{f"pace_{arm}": p.pace_by_arm[arm] for arm in ARMS},
                "pace_p5": p.pace_p5,
                "pace_p50": p.pace_p50,
                "pace_p95": p.pace_p95,
                "pace_sd": p.pace_sd,
                "level_ppp_candidate": p.level_ppp_candidate,
                "level_ppp_fixed": p.level_ppp_fixed,
                "opening_fortnight": int(p.opening_fortnight),
                "no_current_history": int(p.no_current_history),
                "schedule_disruption": int(p.schedule_disruption),
                "fallback_flags": ";".join(p.fallback_flags),
            }
        )
    return rows


def run_evidence(
    data_root: Path,
    output: Path,
    *,
    predictions_csv: Path | None = None,
    bootstrap_draws: int = BOOTSTRAP_DRAWS,
    reference_fixture: Path | None = None,
) -> dict[str, Any]:
    """Reproducible real-data evidence: verify pins, predict, score, write JSON."""
    if output.exists():
        raise FileExistsError(f"refusing to overwrite evidence: {output}")
    if predictions_csv is not None and predictions_csv.exists():
        raise FileExistsError(f"refusing to overwrite predictions: {predictions_csv}")
    started = time.perf_counter()
    loaded = load_verified_season_data(data_root)
    shared, target_accounting = shared_game_targets(loaded.targets, loaded.home_by_game_team)
    fixed = build_fixed_controls(shared, loaded.boxes)
    predictions = predict_schedule(loaded.scheduled, shared, fixed, seasons=EVAL_SEASONS)
    scored = score_predictions(predictions, shared, fixed, bootstrap_draws=bootstrap_draws)
    evidence: dict[str, Any] = {
        "version": VERSION,
        "evidence_class": (
            "retrospective development evidence on pinned artifacts; "
            "historical publication proxies are not prospective forecasts"
        ),
        "config": {
            "K_LEAGUE_GAMES": K_LEAGUE_GAMES,
            "K_TEAM_STD_GAMES": K_TEAM_STD_GAMES,
            "K_TEAM_RECENT_GAMES": K_TEAM_RECENT_GAMES,
            "RECENT_WINDOW_GAMES": RECENT_WINDOW_GAMES,
            "PRIOR_DEV_CARRY": PRIOR_DEV_CARRY,
            "OPPONENT_ADJUSTMENT_COEF": OPPONENT_ADJUSTMENT_COEF,
            "LEVEL_PRIOR_PSEUDO_GAMES": LEVEL_PRIOR_PSEUDO_GAMES,
            "bootstrap_draws": bootstrap_draws,
            "bootstrap_seed": BOOTSTRAP_SEED,
            "target": "002 regular only; both-admitted #552 sides; mean true poss over official duration, per 48",
            "origin": "Eastern midnight on game_date; strictly earlier played dates only",
        },
        "input_digests": loaded.digests,
        "schedule_counts": loaded.schedule_counts,
        "target_accounting": target_accounting,
        "coverage_by_season": coverage_accounting(
            [g for g in loaded.scheduled if g.season_start_year in EVAL_SEASONS],
            predictions,
            shared,
            target_accounting,
        ),
        "results": scored,
        "runtime_seconds": round(time.perf_counter() - started, 1),
    }
    if reference_fixture is not None:
        signals, fixture_info = load_player_signal_fixture(reference_fixture)
        evidence["player_signal_536"] = {
            "available": True,
            "fixture_path": str(reference_fixture),
            "verification": fixture_info,
            **score_player_signal(
                predictions,
                shared,
                signals,
                fixed,
                ensemble_intercept=float(fixture_info["ensemble_intercept"]),
                frozen_pace=float(fixture_info["frozen_pace_per_team_game"]),
                bootstrap_draws=bootstrap_draws,
            ),
        }
    else:
        evidence["player_signal_536"] = {
            "available": False,
            "reason": "no --reference-fixture supplied; player-signal sensitivity not scored",
        }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if predictions_csv is not None:
        rows = _prediction_rows(predictions)
        predictions_csv.parent.mkdir(parents=True, exist_ok=True)
        import csv

        with predictions_csv.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)
    return evidence


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="evidence JSON (must not exist)")
    parser.add_argument("--predictions-csv", type=Path, help="prediction CSV (must not exist)")
    parser.add_argument("--bootstrap-draws", type=int, default=BOOTSTRAP_DRAWS)
    parser.add_argument(
        "--reference-fixture",
        type=Path,
        help="verified #536 fixture directory (read_fixture/verify_fixture)",
    )
    args = parser.parse_args(argv)
    evidence = run_evidence(
        args.data_root.resolve(),
        args.output.resolve(),
        predictions_csv=args.predictions_csv.resolve() if args.predictions_csv else None,
        bootstrap_draws=args.bootstrap_draws,
        reference_fixture=args.reference_fixture.resolve() if args.reference_fixture else None,
    )
    print(
        json.dumps(
            {
                "fixed": evidence["results"]["fixed_controls"],
                "coverage_by_season": evidence["coverage_by_season"],
                "runtime_seconds": evidence["runtime_seconds"],
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
