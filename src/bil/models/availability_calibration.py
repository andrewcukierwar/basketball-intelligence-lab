"""Issue #545 (M12.2.4): retrospective calibration of play/start probabilities.

Development calibration only. This module is distinct from the blocked
prospective #544 trial: it enrols no games, selects no dates, tunes nothing on
any future window, and modifies no #170/#543/#544 file. It quantifies, on
already-finished panels, how well simple predeclared estimators predict
whether a rostered/candidate player plays, starts given he plays, and his
minutes conditional on playing.

Frozen estimators (no fitting)
-------------------------------
Let ``G`` be the number of the team's last-10 earlier games (current season,
filled from the previous season, regular season only; cf. ``pregame_roles``
in ``bil.models.darko.box_forecast``), ``apps`` the player's positive-minute
appearances in those games, ``pos_apps`` his appearances in ``G`` games whose
opening lineup is covered, and ``starts`` his covered starts.

* history arm: ``P(play) = (apps + 1) / (G + 2)``;
  ``P(start | play) = (starts + 1) / (pos_apps + 3)`` (Laplace);
  conditional minutes ``= (sum(active minutes, regulation-normalized) + 32)
  / (apps + 2)`` -- the existing ``(+2*16)/(n+2)`` shrinkage to 16 minutes;
  ``P(start) = P(play) * P(start | play)`` (asserted
  ``0 <= P(start) <= P(play) <= 1``);
  unconditional expected minutes ``= P(play) * cond_minutes``.
  Minutes are regulation-normalized throughout:
  ``min * 48 / (48 + 5 * OT periods)`` (raw minutes are a sensitivity only).
* train base-rate arm: constants from a strictly-earlier train window
  (mean ``y_play``, mean start rate among played rows with known starts,
  mean active regulation minutes).
* #170 weight diagnostic arm (labelled diagnostic only, never a primary
  claim): ``P(play)`` replaced by the #170 status weight (a multiplier, not
  a probability -- ``WEIGHTS`` in ``availability_minutes``), history
  conditional components retained. Log loss clips probabilities to
  ``[EPSILON, 1 - EPSILON]`` with ``EPSILON = 0.01`` declared and the floored
  count reported (the ``m12_player_lines`` Poisson-floor precedent).

Separate predeclared variants (never bundled)
---------------------------------------------
* absence variant: conditional minutes shrunk further toward the train
  league active mean by extra pseudo-count ``k`` frozen per absence bucket
  (days since last play): never ``8``, 0-2d ``0``, 3-7d ``2``, 8-21d ``4``,
  22-45d ``6``, 46+d ``8``; i.e. ``cond = ((apps+2)*cond_hist + k*league) /
  (apps+2+k)``. Points other than conditional minutes are unchanged.
* moved-interval variant: point estimates identical to history; moved rows
  use moved-specific train-residual quantiles (falling back to pooled below
  30 moved residuals) while stable rows use pooled train quantiles,
  following the ``box_forecast`` widening pattern. The history arm itself
  uses pooled residual quantiles for every row.

Labels and denominators
-----------------------
``played = 1``; explicit ``dnp_cd`` / ``inactive_injured`` (postgame box-listed
evidence, #538/#489 ledger) ``= 0``; the historical candidate proxy
(nonappearance of a recent-team candidate in a positive-only box) ``= 0``
with its own label status, never conflated with an eligible-roster DNP.
``unknown`` / ``not_on_roster`` / missing box line are excluded from every
scoring denominator and counted in coverage -- never scored as 0. Strict
(#539 local-receipt) and retrospective-scenario snapshots are separate
slices; scoring raises rather than pooling them. The #539 snapshot carries
no starter/outcome fields by design; the later-starter T-30 arm is therefore
an explicit zero-row arm (no pregame-lineup captures exist locally).

Reconciliation is reported (team sum of unconditional expected minutes vs
240 regulation minutes, and vs a supplied #170 candidate sum where present)
but probabilities are never renormalized to force 240 in primary scoring.

Labels digest pinning is opt-in (#595): ``load_postgame_labels`` and the CLI
record the #538 label digests by default; passing
``expected_content_sha256`` / ``--expect-content-sha256`` recomputes the
#538 clock-independent content hash over the payload and fails closed on
mismatch before any panel is built (Dec-11 pin
``e0fb1b14...5847e``; see ``PINNED_DEC11_CONTENT_SHA256``).

Importing this module performs no filesystem access; all data loading lives
behind explicit functions / the CLI below and imports its heavy deps lazily.
"""

from __future__ import annotations

import argparse
import bisect
import csv
import json
import math
import re
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, fields, is_dataclass
from datetime import date, datetime
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

if TYPE_CHECKING:
    from bil.data.m12_pregame_snapshot import GameInputSnapshot

VERSION = "availability-calibration-issue-545-v1"
EASTERN = ZoneInfo("America/New_York")

EPSILON = 0.01
HISTORY_GAMES = 10
COND_PRIOR_MEAN = 16.0
COND_PRIOR_WEIGHT = 2.0
RELIABILITY_BIN_N = 30
MIN_EFFECTIVE_N = 200
MIN_INTERVAL_RESIDUAL_N = 30
COVERAGE90_ACCEPT = (0.85, 0.95)
TEAM_REGULATION_MINUTES = 240.0

BASIS_HISTORICAL = "historical_proxy_recent_team"
BASIS_STRICT = "verified_roster_strict"
BASIS_SCENARIO = "retrospective_scenario"

ARM_BASE = "train_base_rate"
ARM_HISTORY = "history"
ARM_WEIGHT = "weight170_diagnostic"
ARM_HISTORY_ABSENCE = "history_absence_shrunk"
ARM_HISTORY_MOVED = "history_moved_interval"
ARMS = (ARM_BASE, ARM_HISTORY, ARM_WEIGHT, ARM_HISTORY_ABSENCE, ARM_HISTORY_MOVED)

#: Frozen absence buckets: (name, min days inclusive, max days inclusive, k).
ABSENCE_BUCKETS: tuple[tuple[str, int | None, int | None, float], ...] = (
    ("never", None, None, 8.0),
    ("0-2d", 0, 2, 0.0),
    ("3-7d", 3, 7, 2.0),
    ("8-21d", 8, 21, 4.0),
    ("22-45d", 22, 45, 6.0),
    ("46+d", 46, None, 8.0),
)
ABSENCE_K: dict[str, float] = {name: k for name, _, _, k in ABSENCE_BUCKETS}

KNOWN_LABEL_STATUSES = frozenset(
    {
        "played",
        "dnp_cd",
        "inactive_injured",
        "unknown",
        "not_on_roster",
        "missing_box_line",
        "historical_proxy_nonappearance",
    }
)
_DIGEST = re.compile(r"[0-9a-f]{64}")


def normalize_minutes(raw_minutes: float, ot_periods: int) -> float:
    """Regulation-normalize minutes: ``raw * 48 / (48 + 5*OT)``."""
    if ot_periods < 0 or not math.isfinite(raw_minutes) or raw_minutes < 0:
        raise ValueError("minutes and overtime periods must be finite and nonnegative")
    return raw_minutes * 48.0 / (48.0 + 5.0 * ot_periods)


def clip_probability(probability: float, epsilon: float = EPSILON) -> float:
    if not (0.0 <= epsilon < 0.5):
        raise ValueError("epsilon must lie in [0, 0.5)")
    if not math.isfinite(probability) or not 0.0 <= probability <= 1.0:
        raise ValueError("probability must be finite and lie in [0, 1]")
    return min(max(probability, epsilon), 1.0 - epsilon)


def absence_bucket(days_since_last_play: int | None) -> str:
    if days_since_last_play is None:
        return "never"
    if days_since_last_play < 0:
        raise ValueError("days since last play cannot be negative")
    for name, low, high, _ in ABSENCE_BUCKETS:
        if low is None:
            continue
        if days_since_last_play >= low and (high is None or days_since_last_play <= high):
            return name
    raise AssertionError("unreachable absence bucket")  # pragma: no cover


# --- history inputs and strictly-earlier features ---------------------------


@dataclass(frozen=True)
class HistoryTeamGame:
    """One team's positive-minute box lines for one regular-season game."""

    season_start: int
    game_id: str
    team_id: str
    game_date: date
    minutes: tuple[tuple[int, float], ...]  # (player_id, raw minutes), sorted
    starters: frozenset[int] | None = None  # None = opening lineup not covered
    ot_periods: int = 0

    @classmethod
    def from_minutes(
        cls,
        *,
        season_start: int,
        game_id: str,
        team_id: str,
        game_date: date,
        minutes: Mapping[int, float],
        starters: frozenset[int] | None = None,
        ot_periods: int = 0,
    ) -> HistoryTeamGame:
        items = tuple(sorted((int(p), float(m)) for p, m in minutes.items() if m > 0))
        return cls(season_start, game_id, team_id, game_date, items, starters, ot_periods)


@dataclass(frozen=True)
class PlayerHistoryEntry:
    game_date: date
    game_id: str
    team_id: str
    minutes_norm: float
    started: bool | None


@dataclass(frozen=True)
class HistoryFeatures:
    team_games_considered: int
    apps: int
    active_minutes_norm: tuple[float, ...]
    pos_apps_covered: int
    starts_covered: int
    covered_team_games: int
    days_since_last_play: int | None
    games_since_last_play: int | None
    last_team: str | None
    moved: bool
    cold: bool

    @property
    def absence_bucket(self) -> str:
        return absence_bucket(self.days_since_last_play)


class HistoryIndex:
    """Strictly-earlier lookups over positive-minute team-game history."""

    def __init__(self, games: Sequence[HistoryTeamGame]) -> None:
        self._games = tuple(sorted(games, key=lambda g: (g.season_start, g.game_date, g.game_id)))
        by_season_team: dict[tuple[int, str], list[HistoryTeamGame]] = defaultdict(list)
        by_team: dict[str, list[HistoryTeamGame]] = defaultdict(list)
        by_player: dict[int, list[PlayerHistoryEntry]] = defaultdict(list)
        self._minutes: dict[tuple[str, str], dict[int, float]] = {}
        for game in self._games:
            by_season_team[(game.season_start, game.team_id)].append(game)
            by_team[game.team_id].append(game)
            raw = dict(game.minutes)
            self._minutes[(game.game_id, game.team_id)] = raw
            for player, minutes in raw.items():
                started = None if game.starters is None else player in game.starters
                by_player[player].append(
                    PlayerHistoryEntry(
                        game.game_date,
                        game.game_id,
                        game.team_id,
                        normalize_minutes(minutes, game.ot_periods),
                        started,
                    )
                )
        self._by_season_team = {k: tuple(v) for k, v in by_season_team.items()}
        self._by_team = {k: tuple(v) for k, v in by_team.items()}
        self._player_days = {p: [e.game_date for e in v] for p, v in by_player.items()}
        self._by_player = {p: tuple(v) for p, v in by_player.items()}

    def team_games_in_season(self, season_start: int) -> tuple[HistoryTeamGame, ...]:
        return tuple(g for g in self._games if g.season_start == season_start)

    def game_minutes(self, game_id: str, team_id: str) -> dict[int, float]:
        return self._minutes.get((game_id, team_id), {})

    def _last_team_games(
        self, season_start: int, team_id: str, day: date
    ) -> tuple[HistoryTeamGame, ...]:
        current = self._by_season_team.get((season_start, team_id), ())
        dates = [(g.game_date, g.game_id) for g in current]
        cut = bisect.bisect_left(dates, (day, ""))
        tail = current[:cut][-HISTORY_GAMES:]
        if len(tail) < HISTORY_GAMES:
            previous = self._by_season_team.get((season_start - 1, team_id), ())
            pdates = [(g.game_date, g.game_id) for g in previous]
            pcut = bisect.bisect_left(pdates, (day, ""))
            fill = previous[:pcut][-(HISTORY_GAMES - len(tail)) :]
            tail = fill + tail
        return tail

    def _player_before(self, player_id: int, day: date) -> tuple[PlayerHistoryEntry, ...]:
        entries = self._by_player.get(player_id, ())
        cut = bisect.bisect_left(self._player_days.get(player_id, []), day)
        return entries[:cut]

    def last_team(self, player_id: int, day: date) -> str | None:
        before = self._player_before(player_id, day)
        return before[-1].team_id if before else None

    def candidate_pool(self, season_start: int, team_id: str, day: date) -> frozenset[int]:
        players: set[int] = set()
        for game in self._last_team_games(season_start, team_id, day):
            for player in self._minutes.get((game.game_id, team_id), {}):
                if self.last_team(player, day) == team_id:
                    players.add(player)
        return frozenset(players)

    def features(
        self, season_start: int, team_id: str, day: date, player_id: int
    ) -> HistoryFeatures:
        last = self._last_team_games(season_start, team_id, day)
        active: list[float] = []
        pos_covered = 0
        starts_covered = 0
        covered_games = 0
        for game in last:
            if game.starters is not None:
                covered_games += 1
            raw = self._minutes.get((game.game_id, team_id), {})
            if player_id in raw:
                active.append(normalize_minutes(raw[player_id], game.ot_periods))
                if game.starters is not None:
                    pos_covered += 1
                    starts_covered += int(player_id in game.starters)
        before = self._player_before(player_id, day)
        days_since: int | None = None
        games_since: int | None = None
        last_team: str | None = None
        if before:
            last_play_day = before[-1].game_date
            last_team = before[-1].team_id
            days_since = (day - last_play_day).days
            team_all = self._by_team.get(team_id, ())
            team_dates = [(g.game_date, g.game_id) for g in team_all]
            lo = bisect.bisect_right(team_dates, (last_play_day, "\uffff"))
            hi = bisect.bisect_left(team_dates, (day, ""))
            games_since = max(0, hi - lo)
        recent = before[-5:]
        moved = bool(recent) and (last_team != team_id or any(e.team_id != team_id for e in recent))
        return HistoryFeatures(
            team_games_considered=len(last),
            apps=len(active),
            active_minutes_norm=tuple(active),
            pos_apps_covered=pos_covered,
            starts_covered=starts_covered,
            covered_team_games=covered_games,
            days_since_last_play=days_since,
            games_since_last_play=games_since,
            last_team=last_team,
            moved=moved,
            cold=not active,
        )


# --- labels -----------------------------------------------------------------


@dataclass(frozen=True)
class LabelOutcome:
    y_play: int | None
    y_start: int | None
    y_minutes_raw: float | None
    y_minutes_norm: float | None


def label_outcome(
    status: str,
    minutes_raw: float | None,
    started: bool | None,
    ot_periods: int = 0,
) -> LabelOutcome:
    """Map a postgame label to scoring outcomes; unknowns stay ``None``."""
    if status not in KNOWN_LABEL_STATUSES:
        raise ValueError(f"unknown label status {status!r}")
    if status == "played":
        if minutes_raw is not None and minutes_raw < 0:
            raise ValueError("played label cannot have negative minutes")
        # The #538 ledger includes a few reconciled appearances recorded at
        # 0.0 minutes (22 of 7,557 on Dec 11); played stays y_play=1 per the
        # frozen mapping and their recorded minutes are scored as 0.0.
        norm = normalize_minutes(minutes_raw, ot_periods) if minutes_raw is not None else None
        return LabelOutcome(1, None if started is None else int(started), minutes_raw, norm)
    if status in ("dnp_cd", "inactive_injured", "historical_proxy_nonappearance"):
        if minutes_raw not in (None, 0.0):
            raise ValueError("non-play label requires zero or missing minutes")
        return LabelOutcome(0, 0, 0.0, 0.0)
    return LabelOutcome(None, None, None, None)  # unknown / not_on_roster / missing


@dataclass(frozen=True)
class PostgameLabel:
    game_id: str
    team_id: str
    player_id: int
    status: str
    minutes_raw: float | None = None
    started: bool | None = None
    ot_periods: int = 0


# --- panel rows ------------------------------------------------------------


@dataclass(frozen=True)
class CalibrationRow:
    game_id: str
    team_id: str
    player_id: int
    game_date: date
    season_start: int | None
    slice_name: str
    basis: str
    label_status: str
    outcome: LabelOutcome
    features: HistoryFeatures
    status_pre: str | None = None
    weight_pre: float | None = None
    candidate_minutes_170: float | None = None

    def __post_init__(self) -> None:
        if self.basis not in (BASIS_HISTORICAL, BASIS_STRICT, BASIS_SCENARIO):
            raise ValueError(f"unknown calibration basis {self.basis!r}")
        if self.label_status not in KNOWN_LABEL_STATUSES:
            raise ValueError(f"unknown label status {self.label_status!r}")
        for name, value in (("y_play", self.outcome.y_play), ("y_start", self.outcome.y_start)):
            if value is not None and (type(value) is not int or value not in (0, 1)):
                raise ValueError(f"{name} must be 0, 1 or None")
        if self.weight_pre is not None and (
            not math.isfinite(self.weight_pre) or not 0.0 <= self.weight_pre <= 1.0
        ):
            raise ValueError("weight_pre must be finite and lie in [0, 1]")
        if self.candidate_minutes_170 is not None and (
            not math.isfinite(self.candidate_minutes_170) or self.candidate_minutes_170 < 0
        ):
            raise ValueError("candidate_minutes_170 must be finite and nonnegative")

    @property
    def y_play(self) -> int | None:
        return self.outcome.y_play

    @property
    def y_start(self) -> int | None:
        return self.outcome.y_start

    @property
    def y_minutes_norm(self) -> float | None:
        return self.outcome.y_minutes_norm

    @property
    def y_minutes_raw(self) -> float | None:
        return self.outcome.y_minutes_raw


@dataclass(frozen=True)
class PanelBuild:
    rows: tuple[CalibrationRow, ...]
    funnel: dict[str, Any] = field(default_factory=dict)


def season_label(season_start: int) -> str:
    return f"{season_start}-{(season_start + 1) % 100:02d}"


def build_historical_panel(index: HistoryIndex, score_seasons: Sequence[int]) -> PanelBuild:
    """Recent-team candidate panel (positive-only box proxy), per season.

    Candidates mirror ``pregame_roles`` with no dated roster: players in the
    last-10 team boxes whose last team before the game is this team. A
    candidate absent from the game's box is a
    ``historical_proxy_nonappearance`` (y_play=0), explicitly not an
    eligible-roster DNP. Positive appearances outside the candidate pool
    are counted in the funnel, never silently added.
    """
    rows: list[CalibrationRow] = []
    funnel: dict[str, Any] = {}
    for season in score_seasons:
        sl: dict[str, Any] = Counter()
        sl["team_games"] = 0
        for game in index.team_games_in_season(season):
            sl["team_games"] += 1
            actual = index.game_minutes(game.game_id, game.team_id)
            pool = index.candidate_pool(season, game.team_id, game.game_date)
            sl["outside_pool_positive_appearances"] += len(set(actual) - pool)
            for player in sorted(pool):
                played = player in actual
                started: bool | None = None
                if played and game.starters is not None:
                    started = player in game.starters
                raw = actual.get(player, 0.0)
                outcome = label_outcome(
                    "played" if played else "historical_proxy_nonappearance",
                    raw if played else 0.0,
                    started,
                    game.ot_periods,
                )
                rows.append(
                    CalibrationRow(
                        game_id=game.game_id,
                        team_id=game.team_id,
                        player_id=player,
                        game_date=game.game_date,
                        season_start=season,
                        slice_name=f"historical_{season_label(season)}",
                        basis=BASIS_HISTORICAL,
                        label_status="played" if played else "historical_proxy_nonappearance",
                        outcome=outcome,
                        features=index.features(season, game.team_id, game.game_date, player),
                    )
                )
                sl["eligible_candidates"] += 1
                sl["played" if played else "proxy_nonappearance"] += 1
        eligible = sl["eligible_candidates"]
        sl["positive_only_rows_lost"] = eligible - sl["played"]
        sl["positive_only_loss_fraction"] = (
            sl["positive_only_rows_lost"] / eligible if eligible else None
        )
        funnel[f"historical_{season_label(season)}"] = dict(sl)
    return PanelBuild(tuple(rows), funnel)


def _attribute_names(obj: Any) -> set[str]:
    names: set[str] = set()
    if is_dataclass(obj) and not isinstance(obj, type):
        names.update(f.name for f in fields(obj))
    names.update(vars(obj) if hasattr(obj, "__dict__") else [])
    return names


def assert_no_starter_fields(snapshot: Any) -> None:
    """Fail closed if a #539-style snapshot ever grows starter/outcome fields."""
    objects: list[Any] = [snapshot]
    objects.extend(getattr(snapshot, "teams", ()) or ())
    for team in getattr(snapshot, "teams", ()) or ():
        objects.extend(getattr(team, "members", ()) or ())
    for obj in objects:
        for name in _attribute_names(obj):
            if "start" in name.casefold():
                raise ValueError(
                    f"snapshot carries forbidden starter field {name!r}; "
                    "later starter news cannot enter the T-30 panel"
                )


def build_snapshot_panel(
    snapshots: Sequence[GameInputSnapshot],
    labels: Sequence[PostgameLabel],
    index: HistoryIndex,
    *,
    slice_name: str,
    tier: str,
) -> PanelBuild:
    """Join #539 snapshot members to #538 labels under one evidence tier.

    ``tier`` is ``"strict"`` or ``"retrospective_scenario"``; every snapshot
    must carry that evidence tier and only its usable teams contribute rows.
    The two tiers are never mixed in one build (scoring also refuses mixed
    slices). Unknown / missing labels keep their row with ``y_play=None``.
    """
    if tier not in ("strict", "retrospective_scenario"):
        raise ValueError("tier must be 'strict' or 'retrospective_scenario'")
    basis = BASIS_STRICT if tier == "strict" else BASIS_SCENARIO
    label_map = {(lab.game_id, lab.team_id, lab.player_id): lab for lab in labels}
    if len(label_map) != len(labels):
        raise ValueError("duplicate postgame labels")
    rows: list[CalibrationRow] = []
    funnel: dict[str, Any] = Counter()
    funnel["games"] = 0
    for snapshot in snapshots:
        assert_no_starter_fields(snapshot)
        snap_tier = getattr(snapshot, "evidence_tier", None)
        if tier == "strict" and snap_tier != "strict":
            if any(t.strict_usable for t in snapshot.teams):
                raise ValueError(
                    "strict_usable team in a non-strict snapshot; "
                    "strict and scenario are never pooled"
                )
            funnel["games_excluded_tier"] += 1
            continue
        if (
            tier != "strict"
            and snap_tier == "strict"
            and any(t.strict_usable for t in snapshot.teams)
        ):
            raise ValueError(
                "strict_usable team in a strict-tier snapshot passed to the "
                "retrospective-scenario builder; strict and scenario are "
                "never pooled"
            )
        funnel["games"] += 1
        origin = snapshot.origin
        if origin is None:
            funnel["games_without_origin"] += 1
            continue
        game_day = origin.astimezone(EASTERN).date()
        for team in snapshot.teams:
            usable = team.strict_usable if tier == "strict" else team.scenario_usable
            funnel["team_games"] += 1
            if not usable:
                funnel[f"team_excluded:{team.fallback_reason or 'unusable'}"] += 1
                continue
            funnel["usable_team_games"] += 1
            for member in team.members:
                funnel["eligible_roster_rows"] += 1
                label = label_map.get((snapshot.game_id, team.team_id, member.player_id))
                if label is None:
                    status, outcome = "missing_box_line", LabelOutcome(None, None, None, None)
                else:
                    status = label.status
                    outcome = label_outcome(
                        label.status, label.minutes_raw, label.started, label.ot_periods
                    )
                funnel[f"label:{status}"] += 1
                if outcome.y_play is None:
                    funnel["unscored_play_rows"] += 1
                else:
                    funnel["scored_play_rows"] += 1
                rows.append(
                    CalibrationRow(
                        game_id=snapshot.game_id,
                        team_id=team.team_id,
                        player_id=member.player_id,
                        game_date=game_day,
                        season_start=snapshot.season,
                        slice_name=slice_name,
                        basis=basis,
                        label_status=status,
                        outcome=outcome,
                        features=index.features(
                            snapshot.season or 2026, team.team_id, game_day, member.player_id
                        ),
                        status_pre=member.status,
                        weight_pre=member.weight,
                    )
                )
    eligible = funnel["eligible_roster_rows"]
    played = funnel["label:played"]
    funnel_dict: dict[str, Any] = dict(funnel)
    funnel_dict["positive_only_rows_lost"] = eligible - played
    funnel_dict["positive_only_loss_fraction"] = (
        (eligible - played) / eligible if eligible else None
    )
    return PanelBuild(tuple(rows), {slice_name: funnel_dict})


# --- estimators -------------------------------------------------------------


@dataclass(frozen=True)
class TrainStats:
    p_play_base: float
    p_start_given_play_base: float | None
    cond_minutes_base: float  # league active (regulation-normalized) mean
    n_play_scored: int
    n_played: int
    n_start_scored: int
    n_started: int
    train_slices: tuple[str, ...]


@dataclass(frozen=True)
class PointEstimate:
    arm: str
    p_play: float
    p_start_given_play: float | None
    p_start: float | None
    cond_minutes: float

    def __post_init__(self) -> None:
        if not 0.0 <= self.p_play <= 1.0:
            raise ValueError("p_play must lie in [0, 1]")
        if self.p_start is not None and not 0.0 <= self.p_start <= self.p_play:
            raise ValueError("invariant violated: require 0 <= P(start) <= P(play) <= 1")
        if self.cond_minutes < 0 or not math.isfinite(self.cond_minutes):
            raise ValueError("conditional minutes must be finite and nonnegative")

    @property
    def expected_minutes(self) -> float:
        return self.p_play * self.cond_minutes


def _require_y_play(row: CalibrationRow) -> int:
    value = row.y_play
    assert value is not None
    return value


def _require_y_start(row: CalibrationRow) -> int:
    value = row.y_start
    assert value is not None
    return value


def _require_minutes_norm(row: CalibrationRow) -> float:
    value = row.y_minutes_norm
    assert value is not None
    return value


def _require_minutes_raw(row: CalibrationRow) -> float:
    value = row.y_minutes_raw
    assert value is not None
    return value


def _require_candidate170(row: CalibrationRow) -> float:
    value = row.candidate_minutes_170
    assert value is not None
    return value


def train_stats(train_rows: Sequence[CalibrationRow]) -> TrainStats:
    """Train-window base rates; fail closed on empty denominators."""
    scored = [r for r in train_rows if r.y_play is not None]
    played = [r for r in scored if r.y_play == 1 and r.y_minutes_norm is not None]
    if not scored:
        raise ValueError("train window has no play-scored rows")
    if not played:
        raise ValueError("train window has no played rows for conditional minutes")
    start_scored = [r for r in played if r.y_start is not None]
    cond = math.fsum(_require_minutes_norm(r) for r in played) / len(played)
    return TrainStats(
        p_play_base=math.fsum(float(_require_y_play(r)) for r in scored) / len(scored),
        p_start_given_play_base=(
            math.fsum(float(_require_y_start(r)) for r in start_scored) / len(start_scored)
            if start_scored
            else None
        ),
        cond_minutes_base=cond,
        n_play_scored=len(scored),
        n_played=len(played),
        n_start_scored=len(start_scored),
        n_started=sum(_require_y_start(r) for r in start_scored),
        train_slices=tuple(sorted({r.slice_name for r in train_rows})),
    )


def _history_components(row: CalibrationRow) -> tuple[float, float, float]:
    f = row.features
    p_play = (f.apps + 1) / (f.team_games_considered + 2)
    p_start_given = (f.starts_covered + 1) / (f.pos_apps_covered + 3)
    cond = (math.fsum(f.active_minutes_norm) + COND_PRIOR_MEAN * COND_PRIOR_WEIGHT) / (
        f.apps + COND_PRIOR_WEIGHT
    )
    return p_play, p_start_given, cond


def estimate(row: CalibrationRow, arm: str, train: TrainStats) -> PointEstimate:
    if arm == ARM_BASE:
        p_start = (
            None
            if train.p_start_given_play_base is None
            else train.p_play_base * train.p_start_given_play_base
        )
        return PointEstimate(
            arm, train.p_play_base, train.p_start_given_play_base, p_start, train.cond_minutes_base
        )
    p_play_h, p_start_given_h, cond_h = _history_components(row)
    if arm == ARM_HISTORY or arm == ARM_HISTORY_MOVED:
        return PointEstimate(arm, p_play_h, p_start_given_h, p_play_h * p_start_given_h, cond_h)
    if arm == ARM_HISTORY_ABSENCE:
        k = ABSENCE_K[row.features.absence_bucket]
        weighted = (row.features.apps + COND_PRIOR_WEIGHT) * cond_h
        cond = (weighted + k * train.cond_minutes_base) / (
            row.features.apps + COND_PRIOR_WEIGHT + k
        )
        return PointEstimate(arm, p_play_h, p_start_given_h, p_play_h * p_start_given_h, cond)
    if arm == ARM_WEIGHT:
        if row.weight_pre is None:
            raise ValueError("weight170_diagnostic requires a pregame status weight")
        return PointEstimate(
            arm, row.weight_pre, p_start_given_h, row.weight_pre * p_start_given_h, cond_h
        )
    raise ValueError(f"unknown calibration arm {arm!r}")


# --- scoring ----------------------------------------------------------------


def _quantile(sorted_values: Sequence[float], q: float) -> float:
    if not sorted_values:
        raise ValueError("quantile of empty values")
    if len(sorted_values) == 1:
        return sorted_values[0]
    pos = q * (len(sorted_values) - 1)
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(sorted_values) - 1)
    frac = pos - lo
    return sorted_values[lo] * (1.0 - frac) + sorted_values[hi] * frac


def conditional_interval_quantiles(
    train_rows: Sequence[CalibrationRow], arm: str, train: TrainStats, *, moved_specific: bool
) -> dict[str, dict[str, tuple[float, float]]]:
    """Train-residual quantiles for conditional-minutes intervals (80/90%).

    Residuals are ``y_minutes_norm - cond_minutes`` on train rows with
    ``y_play == 1``. With ``moved_specific``, moved rows use moved-only
    quantiles when at least ``MIN_INTERVAL_RESIDUAL_N`` moved residuals
    exist (else pooled); stable rows always use pooled quantiles.
    """

    def residuals(rows: Sequence[CalibrationRow]) -> list[float]:
        out: list[float] = []
        for r in rows:
            if r.y_play == 1 and r.y_minutes_norm is not None:
                try:
                    est = estimate(r, arm, train)
                except ValueError:
                    continue
                out.append(r.y_minutes_norm - est.cond_minutes)
        return sorted(out)

    groups: dict[str, Sequence[CalibrationRow]] = {"pooled": train_rows}
    if moved_specific:
        # No "stable" group: stable rows deliberately use pooled quantiles
        # (see _interval), so computing stable-specific quantiles is dead.
        groups["moved"] = [r for r in train_rows if r.features.moved]
    result: dict[str, dict[str, tuple[float, float]]] = {}
    pooled_res = residuals(train_rows)
    for level, (qlo, qhi) in (("80", (0.10, 0.90)), ("90", (0.05, 0.95))):
        entry: dict[str, tuple[float, float]] = {}
        if not pooled_res:
            # e.g. the weight diagnostic on a train window without status
            # weights: intervals are unavailable, never borrowed from test.
            entry["pooled"] = (0.0, 0.0)
            result[level] = entry
            continue
        for name, grows in groups.items():
            res = pooled_res if name == "pooled" else residuals(grows)
            if name != "pooled" and len(res) < MIN_INTERVAL_RESIDUAL_N:
                res = pooled_res
            entry[name] = (_quantile(res, qlo), _quantile(res, qhi))
        result[level] = entry
    return result


def _interval(
    cond: float,
    moved: bool,
    quantiles: dict[str, dict[str, tuple[float, float]]],
    level: str,
    *,
    moved_specific: bool,
) -> tuple[float, float]:
    entry = quantiles[level]
    lo_r, hi_r = entry["moved" if moved and moved_specific else "pooled"]
    return (max(0.0, cond + lo_r), max(max(0.0, cond + lo_r), cond + hi_r))


def _brier_logloss(pairs: Sequence[tuple[float, int]]) -> dict[str, Any]:
    if not pairs:
        return {"n": 0, "brier": None, "log_loss": None, "epsilon": EPSILON, "floored_n": 0}
    brier = math.fsum((p - y) ** 2 for p, y in pairs) / len(pairs)
    floored = sum(1 for p, _ in pairs if p < EPSILON or p > 1.0 - EPSILON)
    ll = math.fsum(
        -(y * math.log(clip_probability(p)) + (1 - y) * math.log(clip_probability(1.0 - p)))
        for p, y in pairs
    ) / len(pairs)
    return {
        "n": len(pairs),
        "brier": brier,
        "log_loss": ll,
        "epsilon": EPSILON,
        "floored_n": floored,
    }


def _reliability(pairs: Sequence[tuple[float, int]]) -> list[dict[str, Any]]:
    bins: list[dict[str, Any]] = []
    for i in range(10):
        lo, hi = i / 10, (i + 1) / 10
        members = [(p, y) for p, y in pairs if (lo <= p < hi or (i == 9 and p == 1.0))]
        entry: dict[str, Any] = {"bin": i, "range": [lo, hi], "n": len(members)}
        if len(members) < RELIABILITY_BIN_N:
            entry.update({"mean_p": None, "observed_rate": None, "suppressed": True})
        else:
            entry.update(
                {
                    "mean_p": math.fsum(p for p, _ in members) / len(members),
                    "observed_rate": math.fsum(float(y) for _, y in members) / len(members),
                    "suppressed": False,
                }
            )
        bins.append(entry)
    return bins


def _slice_metrics(scored: Sequence[tuple[CalibrationRow, PointEstimate]]) -> dict[str, Any]:
    def summarize(rows: Sequence[tuple[CalibrationRow, PointEstimate]]) -> dict[str, Any]:
        play = [(e.p_play, _require_y_play(r)) for r, e in rows if r.y_play is not None]
        played = [(r, e) for r, e in rows if r.y_play == 1 and r.y_minutes_norm is not None]
        return {
            "n_rows": len(rows),
            "n_play_scored": len(play),
            "play_brier": _brier_logloss(play)["brier"],
            "n_played": len(played),
            "conditional_mae": (
                math.fsum(abs(_require_minutes_norm(r) - e.cond_minutes) for r, e in played)
                / len(played)
                if played
                else None
            ),
        }

    out: dict[str, Any] = {}
    out["all"] = summarize(scored)
    out["cold"] = summarize([s for s in scored if s[0].features.cold])
    out["not_cold"] = summarize([s for s in scored if not s[0].features.cold])
    out["moved"] = summarize([s for s in scored if s[0].features.moved])
    out["stable"] = summarize([s for s in scored if not s[0].features.moved])
    by_bucket: dict[str, Any] = {}
    for name, *_ in ABSENCE_BUCKETS:
        by_bucket[name] = summarize([s for s in scored if s[0].features.absence_bucket == name])
    out["absence_bucket"] = by_bucket
    for status in sorted({r.status_pre for r, _ in scored if r.status_pre is not None}):
        out[f"status:{status}"] = summarize([s for s in scored if s[0].status_pre == status])
    return out


def score_slice(
    rows: Sequence[CalibrationRow], train_rows: Sequence[CalibrationRow]
) -> dict[str, Any]:
    """Score every arm on one test slice against strictly-earlier train rows.

    Raises on mixed slice/basis test rows (strict and scenario are never
    pooled) and when any train row is dated on/after the first test row.
    Empty scoring denominators fail closed to ``None`` metrics with ``n=0``.
    """
    if not rows:
        return {
            "slice": None,
            "basis": None,
            "fail_closed": True,
            "reason": "empty test slice",
            "arms": {},
            "verdict": "retain simple probabilities and wider uncertainty (no scored rows)",
        }
    keys = {(r.slice_name, r.basis) for r in rows}
    if len(keys) != 1:
        raise ValueError(f"refusing to pool mixed slices/bases: {sorted(keys)}")
    slice_name, basis = next(iter(keys))
    if train_rows and max(r.game_date for r in train_rows) >= min(r.game_date for r in rows):
        raise ValueError("train rows must be dated strictly before the test slice")
    train = train_stats(train_rows)
    arms_out: dict[str, Any] = {}
    for arm in ARMS:
        scored: list[tuple[CalibrationRow, PointEstimate]] = []
        for r in rows:
            if arm == ARM_WEIGHT and r.weight_pre is None:
                continue
            scored.append((r, estimate(r, arm, train)))
        quantiles = conditional_interval_quantiles(
            train_rows, arm, train, moved_specific=(arm == ARM_HISTORY_MOVED)
        )
        play_pairs = [(e.p_play, _require_y_play(r)) for r, e in scored if r.y_play is not None]
        start_pairs = [
            (float(e.p_start), _require_y_start(r))
            for r, e in scored
            if r.y_start is not None and e.p_start is not None
        ]
        played_rows = [(r, e) for r, e in scored if r.y_play == 1 and r.y_minutes_norm is not None]
        coverage: dict[str, Any] = {}
        intervals_available = quantiles["80"].get("pooled") not in (None, (0.0, 0.0))
        for level in ("80", "90"):
            if not intervals_available:
                coverage[level] = {
                    "n": len(played_rows),
                    "coverage": None,
                    "intervals_available": False,
                }
                continue
            hits = 0
            for r, e in played_rows:
                lo, hi = _interval(
                    e.cond_minutes,
                    r.features.moved,
                    quantiles,
                    level,
                    moved_specific=(arm == ARM_HISTORY_MOVED),
                )
                hits += int(lo <= _require_minutes_norm(r) <= hi)
            coverage[level] = {
                "n": len(played_rows),
                "coverage": hits / len(played_rows) if played_rows else None,
                "intervals_available": True,
            }
        # Team-sum reconciliation (reported, never renormalized).
        teams: dict[tuple[str, str], list[tuple[CalibrationRow, PointEstimate]]] = defaultdict(list)
        for r, e in scored:
            teams[(r.game_id, r.team_id)].append((r, e))
        sum_errors: list[float] = []
        candidate_errors: list[float] = []
        for members in teams.values():
            expected_sum = math.fsum(e.expected_minutes for _, e in members)
            sum_errors.append(abs(expected_sum - TEAM_REGULATION_MINUTES))
            if all(r.candidate_minutes_170 is not None for r, _ in members):
                candidate_sum = math.fsum(_require_candidate170(r) for r, _ in members)
                candidate_errors.append(abs(expected_sum - candidate_sum))
        play_metrics = _brier_logloss(play_pairs)
        arms_out[arm] = {
            "diagnostic_only": arm == ARM_WEIGHT,
            "n_rows_considered": len(scored),
            "play": play_metrics,
            "play_reliability_10bin": _reliability(play_pairs),
            "start": _brier_logloss(start_pairs),
            "start_reliability_10bin": _reliability(start_pairs),
            "conditional_minutes": {
                "n_played": len(played_rows),
                "mae_norm": (
                    math.fsum(
                        abs(_require_minutes_norm(r) - e.cond_minutes) for r, e in played_rows
                    )
                    / len(played_rows)
                    if played_rows
                    else None
                ),
                "mae_raw": (
                    math.fsum(
                        abs(_require_minutes_raw(r) - e.cond_minutes)
                        for r, e in played_rows
                        if r.y_minutes_raw is not None
                    )
                    / max(1, sum(1 for r, _ in played_rows if r.y_minutes_raw is not None))
                    if any(r.y_minutes_raw is not None for r, _ in played_rows)
                    else None
                ),
            },
            "interval_coverage": coverage,
            "team_reconciliation": {
                "n_team_games": len(teams),
                "mae_vs_240": (math.fsum(sum_errors) / len(sum_errors) if sum_errors else None),
                "mae_vs_candidate170_sum": (
                    math.fsum(candidate_errors) / len(candidate_errors)
                    if candidate_errors
                    else None
                ),
                "n_team_games_with_candidate170": len(candidate_errors),
            },
            "slices": _slice_metrics(scored),
            "effective_n_gate": MIN_EFFECTIVE_N,
            "effective_n_pass": play_metrics["n"] >= MIN_EFFECTIVE_N,
        }
    n_eff = arms_out[ARM_HISTORY]["play"]["n"]
    hist_brier = arms_out[ARM_HISTORY]["play"]["brier"]
    base_brier = arms_out[ARM_BASE]["play"]["brier"]
    hist_cov90 = arms_out[ARM_HISTORY]["interval_coverage"]["90"]["coverage"]
    if n_eff < MIN_EFFECTIVE_N:
        verdict = "retain simple probabilities and wider uncertainty (effective n below gate)"
    elif hist_brier is None or base_brier is None or hist_brier > base_brier:
        verdict = (
            "retain simple probabilities and wider uncertainty "
            "(history play Brier worse than train base rate on this slice)"
        )
    elif hist_cov90 is None or not COVERAGE90_ACCEPT[0] <= hist_cov90 <= COVERAGE90_ACCEPT[1]:
        verdict = (
            "retain simple probabilities and wider uncertainty "
            "(history 90% interval coverage outside [0.85, 0.95])"
        )
    else:
        verdict = "simple history probabilities retained as primary; see per-arm metrics"
    return {
        "slice": slice_name,
        "basis": basis,
        "n_rows": len(rows),
        "train": {
            "slices": list(train.train_slices),
            "p_play_base": train.p_play_base,
            "p_start_given_play_base": train.p_start_given_play_base,
            "cond_minutes_base": train.cond_minutes_base,
            "n_play_scored": train.n_play_scored,
            "n_played": train.n_played,
        },
        "arms": arms_out,
        "verdict": verdict,
    }


@dataclass(frozen=True)
class LaterStarterReceipt:
    game_id: str
    team_id: str
    player_id: int
    started: bool
    available_at: datetime
    origin: datetime


def later_starter_t30_arm(
    snapshots: Sequence[GameInputSnapshot], receipts: Sequence[LaterStarterReceipt] = ()
) -> dict[str, Any]:
    """Explicit zero-row later-starter arm for the T-30 origin.

    No pregame-lineup captures exist locally and the #539 snapshot has no
    starter fields, so confirmed starters can only ever enter through a
    separately registered later origin (#489) -- never this T-30 panel.
    Receipts are classified by clock for transparency and always excluded.
    """
    for snap in snapshots:
        assert_no_starter_fields(snap)
    post_origin = sum(1 for r in receipts if r.available_at > r.origin)
    return {
        "arm": "later_confirmed_starters",
        "origin": "T-30",
        "origin_note": "separate later origin required; T-30 arm consumes no starter receipts",
        "rows": 0,
        "reason": (
            "no pregame-lineups captures exist locally; postgame started is a label only, "
            "never a T-30 feature"
        ),
        "receipts_seen": len(receipts),
        "excluded_post_origin_receipts": post_origin,
        "excluded_at_or_before_origin_receipts": len(receipts) - post_origin,
    }


# --- real-data loaders (lazy; never at import) -------------------------------


def _repo_root() -> Path:
    for parent in Path(__file__).resolve().parents:
        if (parent / "scripts" / "replay_m12_snapshot_539.py").is_file():
            return parent
    raise FileNotFoundError("repository root with scripts/replay_m12_snapshot_539.py not found")


def _sha256_file(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


_SEASON_DIRS: dict[int, tuple[str, tuple[str, ...], tuple[str, ...]]] = {
    # season_start -> (label, raw snapshot candidates, processed starter candidates)
    2022: ("2022-23", ("issue-5-v2",), ("issue-52-rebuild-v1",)),
    2023: ("2023-24", ("issue-52-v1",), ("issue-52-v1",)),
    2024: ("2024-25", ("issue-52-v1",), ("issue-52-v1",)),
    2025: ("2025-26", ("issue-133-r3-v1",), ("issue-133-r3-v1",)),
}


def _load_starters(
    processed_root: Path, label: str, candidates: Sequence[str]
) -> dict[tuple[str, str], frozenset[int]]:
    import duckdb

    for sub in candidates:
        stints = processed_root / label / sub / "stint.parquet"
        lineups = processed_root / label / sub / "lineup.parquet"
        if not stints.is_file() or not lineups.is_file():
            continue
        result: dict[tuple[str, str], frozenset[int]] = {}
        with duckdb.connect() as db:
            rows = db.execute(
                """SELECT s.game_id, l.team_id, l.player_ids
                FROM read_parquet(?) s JOIN read_parquet(?) l
                  ON s.game_id = l.game_id AND s.stream_revision = l.stream_revision
                  AND l.lineup_id IN (s.home_lineup_id, s.away_lineup_id)
                WHERE s.stint_seq = 1 AND s.period = 1 AND s.start_elapsed_ms = 0""",
                [str(stints), str(lineups)],
            ).fetchall()
        for gid, team, players in rows:
            lineup = frozenset(int(p) for p in players)
            if len(lineup) == 5:
                key = (str(gid), str(team))
                if key in result and result[key] != lineup:
                    raise ValueError(f"conflicting opening lineups for {key}")
                result[key] = lineup
        return result
    return {}


def load_history_games(
    data_root: Path, processed_root: Path
) -> tuple[tuple[HistoryTeamGame, ...], dict[str, Any]]:
    """Load regular-season positive box lines + OT + opening lineups, 2022-2025."""
    import duckdb

    games: list[HistoryTeamGame] = []
    provenance: dict[str, Any] = {}
    for season, (label, raw_candidates, starter_candidates) in sorted(_SEASON_DIRS.items()):
        raw_dir = None
        for candidate in raw_candidates:
            candidate_path = data_root / "raw" / label / candidate
            if candidate_path.is_dir():
                raw_dir = candidate_path
                break
        if raw_dir is None:
            raise FileNotFoundError(f"no raw box snapshot for {label} under {data_root / 'raw'}")
        player_log = raw_dir / "player_game_logs.parquet"
        team_log = raw_dir / "team_game_logs.parquet"
        starters = _load_starters(processed_root, label, starter_candidates)
        ot_by_key: dict[tuple[str, str], int] = {}
        with duckdb.connect() as db:
            for gid, team, minutes in db.execute(
                "SELECT game_id, team_id, min FROM read_parquet(?) WHERE left(game_id, 3) = '002'",
                [str(team_log)],
            ).fetchall():
                ot = int(round((float(minutes) - 48.0) / 5.0))
                # A few source team logs carry player-sum rounding near 48
                # (e.g. 48.25); OT periods are still the nearest 48+5k length.
                if ot < 0 or abs(float(minutes) - (48.0 + 5.0 * ot)) > 0.5:
                    raise ValueError(f"unexpected team minutes {minutes} for {gid}/{team}")
                ot_by_key[(str(gid), str(team))] = ot
            player_rows = db.execute(
                "SELECT game_id, player_id, team_id, game_date, min FROM read_parquet(?) "
                "WHERE left(game_id, 3) = '002' AND min > 0",
                [str(player_log)],
            ).fetchall()
        grouped: dict[tuple[str, str, date], dict[int, float]] = defaultdict(dict)
        for gid, pid, team, day, minutes in player_rows:
            grouped[(str(gid), str(team), day)][int(pid)] = float(minutes)
        n_starters = 0
        for (gid, team, day), minutes in sorted(grouped.items()):
            lineup = starters.get((gid, team))
            n_starters += int(lineup is not None)
            games.append(
                HistoryTeamGame.from_minutes(
                    season_start=season,
                    game_id=gid,
                    team_id=team,
                    game_date=day,
                    minutes=minutes,
                    starters=lineup,
                    ot_periods=ot_by_key.get((gid, team), 0),
                )
            )
        provenance[label] = {
            "raw_dir": str(raw_dir),
            "player_game_logs_sha256": _sha256_file(player_log),
            "team_game_logs_sha256": _sha256_file(team_log),
            "positive_player_rows": len(player_rows),
            "team_games": len(grouped),
            "team_games_with_opening_lineup": n_starters,
        }
    return tuple(games), provenance


#: Pinned Dec-11 labels content hash from the #545 run (see
#: ``docs/research/issue-545-availability-calibration.md``). Informational
#: only: enforcement is opt-in via ``expected_content_sha256`` / the CLI
#: ``--expect-content-sha256`` flag, never a default.
PINNED_DEC11_CONTENT_SHA256 = "e0fb1b14ab8db0192078dbcdb5a6a9c9ddd4f745252d3201e7071e79d5e5847e"


class LabelsContentHashMismatchError(ValueError):
    """Recomputed #538 labels content hash differs from the expected pin."""


#: Alias for callers that refer to the pin check generically.
ContentHashMismatchError = LabelsContentHashMismatchError


def compute_labels_content_sha256(payload: Mapping[str, Any]) -> str:
    """Recompute the #538 clock-independent labels content hash verbatim.

    Mirrors ``bil.data.postgame_verification.content_hash`` exactly — the
    computation that produced the pinned Dec-11 ``e0fb1b14...5847e`` digest
    recorded in ``manifest.json`` as ``content_sha256`` during the #545 run:
    canonical JSON (``sort_keys=True``, ``allow_nan=False``, trailing
    newline) of ``{labels minus available_at, clocks, games}``, SHA-256
    hex. List order is preserved as emitted; dict key order is
    canonicalized, so the result is deterministic. Duplicated here rather
    than imported so module import stays free of filesystem access and
    heavy deps (the #538 module imports ``duckdb`` at top level).
    """
    stripped = {
        "labels": [
            {k: v for k, v in row.items() if k != "available_at"}
            for row in payload.get("labels", [])
        ],
        "clocks": payload.get("clocks", []),
        "games": payload.get("games", []),
    }
    body = (json.dumps(stripped, sort_keys=True, allow_nan=False) + "\n").encode()
    return sha256(body).hexdigest()


def load_postgame_labels(
    labels_dir: Path, expected_content_sha256: str | None = None
) -> tuple[tuple[PostgameLabel, ...], dict[str, Any]]:
    """Read a #538 ``build_postgame_labels`` output directory (temp artifact).

    Pinning is opt-in: with ``expected_content_sha256=None`` (default) the
    manifest digests are recorded only, exactly as before. When a pin is
    provided, the content hash is recomputed over the payload (see
    ``compute_labels_content_sha256``) and this fails closed with
    ``LabelsContentHashMismatchError`` — before any label is returned, so
    no panel can be built — if the recomputed hash, or a manifest-declared
    ``content_sha256``, differs from the pin.
    """
    expected: str | None = None
    if expected_content_sha256 is not None:
        expected = expected_content_sha256.strip().lower()
        if not _DIGEST.fullmatch(expected):
            raise LabelsContentHashMismatchError(
                f"expected_content_sha256 must be a 64-char lowercase hex "
                f"SHA-256, got {expected_content_sha256!r}"
            )
    manifest = json.loads((labels_dir / "manifest.json").read_text())
    payload = json.loads((labels_dir / str(manifest["labels_object"])).read_text())
    recomputed: str | None = None
    if expected is not None:
        recomputed = compute_labels_content_sha256(payload)
        declared = manifest.get("content_sha256")
        if declared is not None and str(declared).strip().lower() != expected:
            raise LabelsContentHashMismatchError(
                f"labels manifest content_sha256 {declared!r} != expected pin "
                f"{expected}; refusing to build a panel from labels in {labels_dir}"
            )
        if recomputed != expected:
            raise LabelsContentHashMismatchError(
                f"labels content_sha256 mismatch for {labels_dir}: recomputed "
                f"{recomputed} != expected pin {expected}; refusing to build a panel"
            )
    ot_by_game = {
        str(g["game_id"]): max(0, int(g.get("max_period") or 4) - 4)
        for g in payload.get("games", [])
        if g.get("game_id")
    }
    labels = tuple(
        PostgameLabel(
            game_id=str(r["game_id"]),
            team_id=str(r["team_id"]),
            player_id=int(r["player_id"]),
            status=str(r["status"]),
            minutes_raw=float(r["minutes"]) if r.get("minutes") is not None else None,
            started=r.get("started") if isinstance(r.get("started"), bool) else None,
            ot_periods=ot_by_game.get(str(r["game_id"]), 0),
        )
        for r in payload.get("labels", [])
    )
    provenance = {
        "labels_dir": str(labels_dir),
        "manifest_sha256": _sha256_file(labels_dir / "manifest.json"),
        "labels_object": manifest.get("labels_object"),
        "labels_object_sha256": manifest.get("labels_object_sha256"),
        "content_sha256": manifest.get("content_sha256"),
        "binding_inputs": manifest.get("binding", {}).get("inputs"),
        "label_status_counts": manifest.get("label_status_counts"),
    }
    if expected is not None:
        # Opt-in path only: the default (unpinned) provenance above is
        # byte-identical to the pre-#595 behaviour.
        provenance["content_sha256_recomputed"] = recomputed
        provenance["expected_content_sha256"] = expected
    return labels, provenance


def load_2026_snapshots(
    data_root: Path, availability_root: Path
) -> tuple[dict[str, tuple[Any, ...]], dict[str, Any]]:
    """Rebuild #539 Nov 27-30 scenario and Dec 1 strict snapshots via the
    ``scripts/replay_m12_snapshot_539.py`` loaders (adapted, read-only)."""
    import importlib.util
    import sys

    pdf_dependency = availability_root / "pdf-dependency"
    if pdf_dependency.is_dir():
        sys.path.insert(0, str(pdf_dependency))
    script = _repo_root() / "scripts" / "replay_m12_snapshot_539.py"
    spec = importlib.util.spec_from_file_location("replay539_545", script)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load replay script {script}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    from bil.data.pragmatic_roster import load_local_capture_movements

    events, skipped = load_local_capture_movements(
        data_root / "raw/local-captures", since_date=date(2026, 10, 1)
    )
    nov_inputs, bm_info = module.bill_mill_inputs(
        data_root / "raw/bill-mill-roster-observations/alias-study-v1"
    )
    dec1_wrapped, dec1_info = module.dec1_input(data_root)
    nov_days = [date(2026, 11, 27), date(2026, 11, 28), date(2026, 11, 29), date(2026, 11, 30)]

    def run(days: Sequence[date], inputs: Any, *, proxy: bool) -> tuple[Any, ...]:
        snaps: list[Any] = []
        for day in days:
            day_snaps, _ = module.run_day(
                availability_root, day, inputs, events, allow_publisher_proxy=proxy
            )
            snaps.extend(day_snaps)
        return tuple(snaps)

    scenario = run(nov_days, nov_inputs, proxy=True)
    strict_dec1 = run([date(2026, 12, 1)], [*nov_inputs, dec1_wrapped], proxy=False)
    provenance = {
        "bill_mill": bm_info,
        "dec1_receipt": dec1_info,
        "movements_loaded": len(events),
        "movements_skipped": len(skipped),
        "availability_root_note": "private #55 archive; aggregates only published",
    }
    return {
        "2026_nov27_30_scenario": scenario,
        "2026_dec1_strict": strict_dec1,
    }, provenance


def _panel_csv_rows(
    slices: Mapping[str, tuple[CalibrationRow, ...]], train_by_slice: Mapping[str, TrainStats]
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for slice_name, rows in slices.items():
        train = train_by_slice[slice_name]
        for r in rows:
            hist = estimate(r, ARM_HISTORY, train)
            base = estimate(r, ARM_BASE, train)
            rec: dict[str, Any] = {
                "slice": slice_name,
                "game_id": r.game_id,
                "team_id": r.team_id,
                "player_id": r.player_id,
                "game_date": r.game_date.isoformat(),
                "basis": r.basis,
                "label_status": r.label_status,
                "y_play": r.y_play,
                "y_start": r.y_start,
                "y_minutes_norm": r.y_minutes_norm,
                "y_minutes_raw": r.y_minutes_raw,
                "status_pre": r.status_pre,
                "weight_pre": r.weight_pre,
                "apps_last10": r.features.apps,
                "team_games_last10": r.features.team_games_considered,
                "pos_apps_covered": r.features.pos_apps_covered,
                "starts_covered": r.features.starts_covered,
                "days_since_last_play": r.features.days_since_last_play,
                "games_since_last_play": r.features.games_since_last_play,
                "absence_bucket": r.features.absence_bucket,
                "cold": r.features.cold,
                "moved": r.features.moved,
                "history_p_play": hist.p_play,
                "history_p_start": hist.p_start,
                "history_cond_minutes": hist.cond_minutes,
                "history_expected_minutes": hist.expected_minutes,
                "base_p_play": base.p_play,
                "base_p_start": base.p_start,
                "base_cond_minutes": base.cond_minutes,
            }
            rec["weight_p_play"] = None
            rec["weight_p_start"] = None
            if r.weight_pre is not None:
                w = estimate(r, ARM_WEIGHT, train)
                rec["weight_p_play"] = w.p_play
                rec["weight_p_start"] = w.p_start
            out.append(rec)
    return out


def run_real(
    *,
    data_root: Path,
    labels_dir: Path,
    availability_root: Path,
    output_dir: Path,
    expected_content_sha256: str | None = None,
) -> dict[str, Any]:
    """Full retrospective run; evidence writes only below ``output_dir`` (/tmp)."""
    if output_dir.exists():
        raise FileExistsError(f"refusing to overwrite evidence directory {output_dir}")
    # Fail fast on the labels pin (#612): verify before repo-root resolution
    # (``scripts/`` is not shipped in the installed wheel, so ``_repo_root``
    # raises there), history/snapshot loading, panel construction, or any
    # output creation. ``load_postgame_labels`` needs only ``labels_dir``.
    labels, labels_provenance = load_postgame_labels(
        labels_dir, expected_content_sha256=expected_content_sha256
    )
    repo_root = _repo_root()
    resolved = output_dir.resolve()
    if resolved.is_relative_to(repo_root):
        raise ValueError("evidence output must be outside the repository (use /tmp)")
    import tempfile

    temp_roots = {
        Path(tempfile.gettempdir()).resolve(),
        Path("/tmp").resolve(),
        Path("/private/tmp").resolve(),
    }
    if not any(resolved.is_relative_to(root) for root in temp_roots):
        raise ValueError("evidence output must be under a temp directory (/tmp)")
    games, history_provenance = load_history_games(data_root, data_root / "processed")
    index = HistoryIndex(games)
    snapshots_by_slice, snapshot_provenance = load_2026_snapshots(data_root, availability_root)

    historical = build_historical_panel(index, [2023, 2024])
    train_2023 = tuple(r for r in historical.rows if r.slice_name == "historical_2023-24")
    test_2024 = tuple(r for r in historical.rows if r.slice_name == "historical_2024-25")
    train_pooled_gold = tuple(r for r in historical.rows if r.y_play is not None)

    panels: dict[str, PanelBuild] = {
        "historical_2024-25": PanelBuild(test_2024, historical.funnel),
    }
    train_for: dict[str, tuple[CalibrationRow, ...]] = {"historical_2024-25": train_2023}
    tier_by_slice = {
        "2026_nov27_30_scenario": "retrospective_scenario",
        "2026_dec1_strict": "strict",
    }
    for slice_name, snaps in snapshots_by_slice.items():
        panels[slice_name] = build_snapshot_panel(
            snaps, labels, index, slice_name=slice_name, tier=tier_by_slice[slice_name]
        )
        train_for[slice_name] = train_pooled_gold

    scores: dict[str, Any] = {}
    train_stats_by_slice: dict[str, TrainStats] = {}
    for slice_name, panel in panels.items():
        train_rows = train_for[slice_name]
        train_stats_by_slice[slice_name] = train_stats(train_rows)
        scores[slice_name] = score_slice(panel.rows, train_rows)
    later = later_starter_t30_arm(snapshots_by_slice["2026_dec1_strict"])

    summary: dict[str, Any] = {
        "version": VERSION,
        "issue": "#545",
        "frozen_constants": {
            "epsilon": EPSILON,
            "history_games": HISTORY_GAMES,
            "cond_prior_mean": COND_PRIOR_MEAN,
            "cond_prior_weight": COND_PRIOR_WEIGHT,
            "absence_buckets": [
                {"name": n, "min_days": lo, "max_days": hi, "k": k}
                for n, lo, hi, k in ABSENCE_BUCKETS
            ],
            "reliability_bin_n_suppression": RELIABILITY_BIN_N,
            "min_effective_n": MIN_EFFECTIVE_N,
            "min_interval_residual_n": MIN_INTERVAL_RESIDUAL_N,
            "coverage90_accept": list(COVERAGE90_ACCEPT),
        },
        "scope": (
            "retrospective development calibration only; no enrollment, no date "
            "selection, no tuning on future windows; distinct from blocked #544"
        ),
        "provenance": {
            "history": history_provenance,
            "labels": labels_provenance,
            "snapshots_539": snapshot_provenance,
        },
        "funnels": {name: panel.funnel for name, panel in panels.items()},
        "later_starter_arm": later,
        "scores": scores,
        "input_digests_note": "history parquet digests + label manifest/content digests above",
    }

    output_dir.mkdir(parents=True)
    csv_path = output_dir / "panel.csv"
    rows_csv = _panel_csv_rows(
        {name: panel.rows for name, panel in panels.items()}, train_stats_by_slice
    )
    with csv_path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows_csv[0]) if rows_csv else ["slice"])
        writer.writeheader()
        writer.writerows(rows_csv)
    summary_path = output_dir / "summary.json"
    summary_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    summary["evidence"] = {
        "summary_sha256": _sha256_file(summary_path),
        "panel_csv_sha256": _sha256_file(csv_path),
        "panel_rows": len(rows_csv),
    }
    # Rewrite summary with its own digest excluded from itself is impossible;
    # the digest above covers the payload written before this field was added.
    # Record both digests in the manifest instead for exactness.
    manifest = {
        "version": VERSION,
        "summary_sha256": summary["evidence"]["summary_sha256"],
        "panel_csv_sha256": summary["evidence"]["panel_csv_sha256"],
        "panel_rows": len(rows_csv),
    }
    (output_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return summary


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument(
        "--labels-dir",
        type=Path,
        required=True,
        help="#538 Dec-11 labels directory (rebuilt into /tmp)",
    )
    parser.add_argument(
        "--availability-root",
        type=Path,
        required=True,
        help="private #55 archive root; outputs go to /tmp only",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        required=True,
        help="new evidence directory under /tmp (refuses overwrite)",
    )
    parser.add_argument(
        "--expect-content-sha256",
        default=None,
        help=(
            "opt-in pin: fail closed unless the recomputed #538 labels "
            f"content hash equals this SHA-256 (Dec-11 pin: {PINNED_DEC11_CONTENT_SHA256}). "
            "When absent (default), label digests are recorded only and "
            "pinning is not enforced"
        ),
    )
    args = parser.parse_args(argv)
    summary = run_real(
        data_root=args.data_root,
        labels_dir=args.labels_dir,
        availability_root=args.availability_root,
        output_dir=args.output_dir,
        expected_content_sha256=args.expect_content_sha256,
    )
    print(json.dumps(summary["evidence"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
