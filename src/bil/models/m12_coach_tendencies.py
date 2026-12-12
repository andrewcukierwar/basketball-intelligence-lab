"""Coach tendencies for pace, three-point share and minutes forecasts (#562, M12.6.2).

Retrospective development evidence under ``docs/research/m12-contract.md``
(#535), labelled ``retrospective_date_proxy`` throughout: the pinned boxes
carry final game dates, not witnessed pregame revision clocks, so no
prospective-availability claim is made.

Question: does a coach's *earlier* tendency, observed away from the current
team-season, improve dated forecasts of (1) shared game pace, (2) per
team-game three-point share and (3) bench depth / starter workload, against
the same team/roster inputs with no coach feature? The coach term is a
leave-current-team-season-out deviation from the contemporaneous league
component, shrunk at ``K_COACH`` pseudo-games and blended into the prior
centre exactly where ``bil.models.m12_pace._raw_tendency`` puts the carried
team prior deviation (``league + 0.5 * team_prior_dev``). It therefore
matters most at season onsets and after midseason changes and decays as
current-season games accumulate. There is no universal coach bonus: coaches
with no leave-out history, acting stand-ins and null-ID appointments fall
back to the no-coach control, flagged per row.

The pregame coach comes only from
``bil.data.game_context.pregame_coach`` over the pinned appointment ledger
(``docs/research/game-context-coach-appointments.json``, SHA-256 pinned
below, verified fail-closed before use). ``game_night_coach`` is never used
as a feature. Acting-coach rows and null-ID appointments are never imputed
an identity. Dates are strictly-earlier only: a prediction for a game dated
``D`` uses played games dated ``< D`` and appointments public before ``D``
(``known_on < D``), so same-day changes and post-cutoff absences cannot move
it.

CLI (writes only to caller-chosen paths, refusing overwrites)::

    python -m bil.models.m12_coach_tendencies --data-root "$ROOT/data" \
        --coaches docs/research/game-context-coach-appointments.json \
        --output /tmp/m12-coach562/evidence.json
"""

from __future__ import annotations

import argparse
import json
import time
from collections import Counter, defaultdict, deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import numpy as np

from bil.data.game_context import load_coaches, pregame_coach
from bil.data.pace_four_factors import TeamTarget
from bil.models.m12_pace import (
    BOOTSTRAP_DRAWS,
    EVAL_SEASONS,
    EVAL_SETS,
    K_LEAGUE_GAMES,
    K_TEAM_RECENT_GAMES,
    K_TEAM_STD_GAMES,
    LEAGUE_RECENT_MIN_GAMES,
    LEAGUE_RECENT_WEIGHT,
    LEAGUE_RECENT_WINDOW_DAYS,
    OPPONENT_ADJUSTMENT_COEF,
    PRIOR_DEV_CARRY,
    RECENT_BLEND_WEIGHT,
    RECENT_WINDOW_GAMES,
    ScheduledGame,
    SharedGameTarget,
    _arm_metrics,
    _History,
    build_fixed_controls,
    load_verified_season_data,
    paired_week_bootstrap,
    predict_schedule,
    shared_game_targets,
    verify_file_hash,
)

VERSION = "m12-coach-tendencies-issue-562-v1"
EVIDENCE_CLASS = (
    "retrospective_date_proxy development evidence on pinned artifacts; "
    "final box dates, not witnessed pregame clocks; no prospective claim"
)
# Pinned appointment ledger (#524); verified fail-closed before any use.
COACH_LEDGER_SHA256 = "6f1044dad34e52a51b9b984a137615def79f2b73688448cdcf60fd0a1ead2e3b"
# Frozen coach-term constants (chosen a priori, never fit on scored outcomes).
K_COACH = 10.0  # pseudo-games shrinking the leave-team-season-out coach deviation
COACH_MIX_WEIGHT = 0.5  # weight on coach deviation in the blended prior deviation
MIDSEASON_NEW_TENURE_DAYS = 30  # mirrors the #524 validate slice (tenure <= 30)
MINUTES_EVAL_SEASONS = (2021, 2022, 2023, 2024)
MINUTES_HISTORY_SEASONS = (2020, 2021, 2022, 2023, 2024)
MINUTES_SETS: tuple[tuple[str, tuple[int, ...]], ...] = (
    ("development_2021_22", (2021,)),
    ("development_2022_23", (2022,)),
    ("gold_2023_24", (2023,)),
    ("gold_2024_25", (2024,)),
    ("gold_pooled", (2023, 2024)),
)
SLICES = ("overall", "stable", "midseason_change", "interim", "unknown")
# Bench depth is a PROXY: Appearance rows carry no starter flag, so
# "starter workload" is the top-5 minutes share and "bench depth" its complement.
BENCH_PROXY_NOTE = "bench share = 1 - top5 minutes share (PROXY: Appearance drops the starter flag)"


# --- pregame coach resolution ----------------------------------------------------


@dataclass(frozen=True)
class CoachInfo:
    """Pregame coach for one team on one date (never the game-night coach)."""

    team_id: int
    coach_id: str | None
    coach_name: str | None
    role: str | None  # "appointed" | "acting" | None (unknown)
    eligible: bool  # appointed with a numeric ID: a coach feature may be used
    fallback: str | None  # named reason when not eligible
    tenure_days: int | None
    midseason: bool | None
    interim: bool
    offseason_change: bool | None
    slice: str  # stable | midseason_change | interim | unknown


def slice_for(*, interim: bool, midseason: bool | None, tenure_days: int | None) -> str:
    """Pregame slice: interim first, then new midseason coach (tenure <= 30)."""
    if interim:
        return "interim"
    if midseason and tenure_days is not None and tenure_days <= MIDSEASON_NEW_TENURE_DAYS:
        return "midseason_change"
    return "stable"


def coach_at(
    coaches: Mapping[int, list[dict[str, Any]]], team_id: str | int, day: date
) -> CoachInfo:
    """Resolve ``pregame_coach`` (``known_on < day`` masking) into a CoachInfo.

    Acting stand-ins are labelled ``interim`` but are never an eligible coach
    feature (no imputed identity); null-ID appointments likewise fall back.
    """
    team = int(team_id)
    found = pregame_coach(coaches.get(team, []), day)
    if found is None:
        return CoachInfo(
            team_id=team,
            coach_id=None,
            coach_name=None,
            role=None,
            eligible=False,
            fallback="coach:unknown_pregame",
            tenure_days=None,
            midseason=None,
            interim=False,
            offseason_change=None,
            slice="unknown",
        )
    entry, role = found
    coach_id = entry.get("head_coach_id")
    coach_id_str = str(coach_id) if coach_id is not None else None
    name = entry.get("coach_name")
    name_str = name if isinstance(name, str) else None
    if role == "acting":
        return CoachInfo(
            team_id=team,
            coach_id=coach_id_str,
            coach_name=name_str,
            role="acting",
            eligible=False,
            fallback="coach:acting_fallback",
            tenure_days=None,
            midseason=None,
            interim=True,
            offseason_change=None,
            slice="interim",
        )
    tenure_from = date.fromisoformat(str(entry.get("tenure_from", entry["effective_from"])))
    tenure_days = (day - tenure_from).days
    interim = bool(entry["interim"])
    midseason = bool(entry["midseason"])
    return CoachInfo(
        team_id=team,
        coach_id=coach_id_str,
        coach_name=name_str,
        role="appointed",
        eligible=coach_id_str is not None,
        fallback=None if coach_id_str is not None else "coach:null_id_fallback",
        tenure_days=tenure_days,
        midseason=midseason,
        interim=interim,
        offseason_change=bool(entry["offseason_change"]),
        slice=slice_for(interim=interim, midseason=midseason, tenure_days=tenure_days),
    )


def game_slice(infos: Sequence[CoachInfo]) -> str:
    """Game-level slice from both teams' pregame slices (interim dominates)."""
    for wanted in ("interim", "midseason_change", "unknown", "stable"):
        if any(info.slice == wanted for info in infos):
            return wanted
    return "stable"


def load_coach_ledger(path: Path) -> dict[int, list[dict[str, Any]]]:
    """Verify the pinned appointment-ledger digest, then load it (fail-closed)."""
    verify_file_hash(path, COACH_LEDGER_SHA256)
    return load_coaches(path)


# --- coach deviation: leave-current-team-season-out, shrunk ----------------------


@dataclass(frozen=True)
class CoachEntry:
    """One strictly-earlier team-game deviation credited to its pregame coach."""

    team_id: str
    season: int
    dev: float


def leave_team_season_out(
    entries: Sequence[CoachEntry], team_id: str, season: int
) -> tuple[float, int]:
    """(mean deviation, n) over entries outside the current team-season."""
    kept = [e.dev for e in entries if not (e.team_id == team_id and e.season == season)]
    if not kept:
        return 0.0, 0
    return float(np.mean(kept)), len(kept)


def shrunk_coach_deviation(mean_dev: float, n: int, k: float = K_COACH) -> float:
    """``n / (n + K_COACH) * mean_dev``; 0 with no leave-out history."""
    if n <= 0:
        return 0.0
    return n / (n + k) * mean_dev


def blended_prior_dev(team_prior_raw_dev: float | None, coach_dev: float | None) -> float:
    """Prior deviation blended exactly at the m12_pace ``_raw_tendency`` centre.

    No coach history: the carried team prior deviation
    ``PRIOR_DEV_CARRY * team_prior_raw_dev`` (the frozen control centre).
    With coach history: ``(1 - w) * carried + w * coach_dev`` at
    ``COACH_MIX_WEIGHT``. The blend lives in the prior centre, whose weight
    decays as current-season games accumulate (the STD shrinkage), so the
    coach term matters at onsets/changes and fades within a tenure.
    """
    carried = PRIOR_DEV_CARRY * team_prior_raw_dev if team_prior_raw_dev is not None else 0.0
    if coach_dev is None:
        return carried
    return (1.0 - COACH_MIX_WEIGHT) * carried + COACH_MIX_WEIGHT * coach_dev


@dataclass(frozen=True)
class _CoachLookup:
    info: CoachInfo
    mean_dev: float
    n: int
    shrunk_dev: float | None  # None when n == 0 (no history: control centre unchanged)


def _lookup(
    coaches: Mapping[int, list[dict[str, Any]]],
    entries_by_coach: Mapping[str, list[CoachEntry]],
    team_id: str,
    season: int,
    day: date,
) -> _CoachLookup:
    info = coach_at(coaches, team_id, day)
    if not info.eligible or info.coach_id is None:
        return _CoachLookup(info, 0.0, 0, None)
    mean_dev, n = leave_team_season_out(entries_by_coach.get(info.coach_id, ()), team_id, season)
    return _CoachLookup(info, mean_dev, n, shrunk_coach_deviation(mean_dev, n) if n else None)


def _coach_flags(label: str, lookup: _CoachLookup) -> list[str]:
    flags: list[str] = []
    if lookup.info.fallback is not None:
        flags.append(f"{label}:{lookup.info.fallback}")
    elif lookup.n == 0:
        flags.append(f"{label}:coach:no_leave_out_history")
    return flags


# --- contemporaneous league component (m12_pace handoff form) --------------------


@dataclass(frozen=True)
class LeagueComponent:
    value: float
    prior_mean: float | None
    prior_season: int | None
    expanding_mean: float | None
    n_std: int
    flags: tuple[str, ...]


class _LeagueHistory:
    """Strictly-earlier values by season; dates must be added in nondecreasing order."""

    def __init__(self) -> None:
        self.by_season: dict[int, list[float]] = defaultdict(list)
        self._all_sum = 0.0
        self._all_n = 0
        self._recent: deque[tuple[date, float]] = deque()
        self._recent_sum = 0.0

    def prior_season(self, season: int) -> int | None:
        earlier = [s for s, vals in self.by_season.items() if s < season and vals]
        return max(earlier) if earlier else None

    def season_mean(self, season: int | None) -> float | None:
        if season is None:
            return None
        vals = self.by_season.get(season, [])
        return float(np.mean(vals)) if vals else None

    def component(self, season: int, day: date, *, fallback: float | None) -> LeagueComponent:
        """m12_pace handoff: season-to-date shrunk to prior season (K games),
        then the 30-day recent blend once enough recent values exist."""
        cutoff = day - timedelta(days=LEAGUE_RECENT_WINDOW_DAYS)
        while self._recent and self._recent[0][0] < cutoff:
            self._recent_sum -= self._recent.popleft()[1]
        prior_season = self.prior_season(season)
        prior_mean = self.season_mean(prior_season)
        std_vals = self.by_season.get(season, [])
        std_mean = float(np.mean(std_vals)) if std_vals else None
        expanding = self._all_sum / self._all_n if self._all_n else None
        flags: list[str] = []
        if std_mean is not None and prior_mean is not None:
            value = (len(std_vals) * std_mean + K_LEAGUE_GAMES * prior_mean) / (
                len(std_vals) + K_LEAGUE_GAMES
            )
        elif std_mean is not None:
            value = std_mean
        elif prior_mean is not None:
            value = prior_mean
            flags.append("league:prior_only_handoff")
        elif expanding is not None:
            value = expanding
        elif fallback is not None:
            value = fallback
            flags.append("league:no_history_fixed_fallback")
        else:
            value = 0.0
            flags.append("league:no_history_zero_fallback")
        if len(self._recent) >= LEAGUE_RECENT_MIN_GAMES:
            recent_mean = self._recent_sum / len(self._recent)
            value = (1.0 - LEAGUE_RECENT_WEIGHT) * value + LEAGUE_RECENT_WEIGHT * recent_mean
        return LeagueComponent(
            value, prior_mean, prior_season, expanding, len(std_vals), tuple(flags)
        )

    def add(self, day: date, season: int, value: float) -> None:
        self.by_season[season].append(value)
        self._all_sum += value
        self._all_n += 1
        self._recent.append((day, value))
        self._recent_sum += value


# --- generic per-team-game sweep (three-point share, bench proxy) ----------------


@dataclass(frozen=True)
class TeamGameObs:
    """One dated team-game observation (actual target value + optional control)."""

    game_id: str
    team_id: str
    season: int
    game_date: date
    value: float
    control_value: float | None = None  # minutes: bench share from project_minutes
    turnover_new_share: float | None = None
    roster_drops: int | None = None


@dataclass(frozen=True)
class TeamGamePrediction:
    game_id: str
    team_id: str
    season: int
    game_date: date
    actual: float
    control: float
    coach: float
    slice: str
    coach_id: str | None
    coach_n: int
    coach_dev_shrunk: float | None
    league_component_value: float
    n_std: int
    fallback_flags: tuple[str, ...] = ()
    projected_control: float | None = None
    turnover_new_share: float | None = None
    roster_drops: int | None = None


def _shrunk_std(
    std_sum: float, n_std: int, prior_centered_value: float, k: float = K_TEAM_STD_GAMES
) -> float:
    if n_std == 0:
        return prior_centered_value
    return (std_sum + k * prior_centered_value) / (n_std + k)


def sweep_team_games(
    obs: Sequence[TeamGameObs],
    coaches: Mapping[int, list[dict[str, Any]]],
    *,
    eval_seasons: Sequence[int],
    minutes_mode: bool,
    league_fallback: float | None = None,
) -> list[TeamGamePrediction]:
    """Date-grouped sweep: history (incl. coach entries) holds only dates < D.

    Three-point mode: control/coach differ only in the prior centre (the
    ``_raw_tendency`` spot). Minutes mode: control is the external
    ``project_minutes`` bench share; the coach arm adds the shrunk leave-out
    bench deviation decayed by the STD prior weight
    ``K_TEAM_STD / (n_std + K_TEAM_STD)`` — aggregate share only, no
    player-level redistribution.
    """
    by_date: dict[date, list[TeamGameObs]] = defaultdict(list)
    for row in obs:
        by_date[row.game_date].append(row)
    league = _LeagueHistory()
    team_season: dict[tuple[int, str], list[float]] = defaultdict(list)
    entries_by_coach: dict[str, list[CoachEntry]] = defaultdict(list)
    eval_set = set(eval_seasons)
    predictions: list[TeamGamePrediction] = []
    for day in sorted(by_date):
        rows = by_date[day]
        components = {
            season: league.component(season, day, fallback=league_fallback)
            for season in {r.season for r in rows}
        }
        pending: list[tuple[TeamGameObs, _CoachLookup, LeagueComponent]] = []
        for row in rows:
            comp = components[row.season]
            lookup = _lookup(coaches, entries_by_coach, row.team_id, row.season, day)
            flags = _coach_flags("team", lookup)
            flags.extend(comp.flags)
            std_vals = team_season.get((row.season, row.team_id), [])
            n_std = len(std_vals)
            prior_team = (
                team_season.get((comp.prior_season, row.team_id), [])
                if comp.prior_season is not None
                else []
            )
            raw_dev: float | None = None
            if prior_team and comp.prior_mean is not None:
                raw_dev = float(np.mean(prior_team)) - comp.prior_mean
            projected: float | None = None
            if minutes_mode:
                projected = row.control_value
                if projected is None:
                    control = comp.value
                    flags.append("minutes:no_projection_league_fallback")
                else:
                    control = projected
                decay = K_TEAM_STD_GAMES / (n_std + K_TEAM_STD_GAMES)
                coach_dev = lookup.shrunk_dev if lookup.shrunk_dev is not None else 0.0
                coach = min(1.0, max(0.0, control + decay * coach_dev))
            else:
                prior_control = comp.value + blended_prior_dev(raw_dev, None)
                prior_coach = comp.value + blended_prior_dev(raw_dev, lookup.shrunk_dev)
                control = _shrunk_std(sum(std_vals), n_std, prior_control)
                coach = _shrunk_std(sum(std_vals), n_std, prior_coach)
            pending.append((row, lookup, comp))
            if row.season in eval_set:
                predictions.append(
                    TeamGamePrediction(
                        game_id=row.game_id,
                        team_id=row.team_id,
                        season=row.season,
                        game_date=row.game_date,
                        actual=row.value,
                        control=control,
                        coach=coach,
                        slice=lookup.info.slice,
                        coach_id=lookup.info.coach_id,
                        coach_n=lookup.n,
                        coach_dev_shrunk=lookup.shrunk_dev,
                        league_component_value=comp.value,
                        n_std=n_std,
                        fallback_flags=tuple(flags),
                        projected_control=projected,
                        turnover_new_share=row.turnover_new_share,
                        roster_drops=row.roster_drops,
                    )
                )
        for row, lookup, comp in pending:
            league.add(day, row.season, row.value)
            team_season[(row.season, row.team_id)].append(row.value)
            if lookup.info.eligible and lookup.info.coach_id is not None:
                entries_by_coach[lookup.info.coach_id].append(
                    CoachEntry(row.team_id, row.season, row.value - comp.value)
                )
    predictions.sort(key=lambda p: (p.game_date, p.game_id, p.team_id))
    return predictions


def three_p_observations(targets: Sequence[TeamTarget]) -> list[TeamGameObs]:
    """Per team-game ``100 * fg3a / fga`` from #552 box rows (regular season)."""
    obs: list[TeamGameObs] = []
    for row in targets:
        if row.game_id[:3] != "002" or row.season_start_year is None or row.game_date is None:
            continue
        if row.fg3a is None or row.fga is None or row.fga <= 0:
            continue
        obs.append(
            TeamGameObs(
                game_id=row.game_id,
                team_id=row.team_id,
                season=row.season_start_year,
                game_date=row.game_date,
                value=100.0 * row.fg3a / row.fga,
            )
        )
    obs.sort(key=lambda o: (o.game_date, o.game_id, o.team_id))
    return obs


# --- pace sweep (m12_pace candidate with the coach prior centre) -----------------


@dataclass(frozen=True)
class PacePrediction:
    game_id: str
    season: int
    game_date: date
    team_ids: tuple[str, str]
    coach: float
    control_candidate: float  # replication of the m12_pace candidate (no coach term)
    slice: str
    coach_ids: tuple[str | None, str | None]
    coach_ns: tuple[int, int]
    coach_devs_shrunk: tuple[float | None, float | None]
    league_component_value: float
    n_std: tuple[int, int]
    fallback_flags: tuple[str, ...] = ()


@dataclass(frozen=True)
class _PaceComp:
    n_std: int
    tendency: float
    rolling10: float | None
    prior_raw: float | None
    raw_std: float | None


def _pace_components(
    history: _History,
    team_id: str,
    season: int,
    prior_season: int | None,
    league_prior_pace: float | None,
    league_component_value: float,
    prior_centered_for: Callable[[str, float | None], float],
) -> _PaceComp:
    """Verbatim m12_pace ``_team_components`` shape; only the prior centre differs.

    ``prior_centered_for(team, team_prior_raw_dev)`` returns the team's prior
    centre (control centre, or the coach-blended centre). With no coach term
    this reproduces the frozen m12_pace candidate tendency exactly.
    """
    raw_cache: dict[str, float] = {}

    def prior_centered(team: str) -> float:
        prior_games = (
            history.team_season.get((prior_season, team), []) if prior_season is not None else []
        )
        prior_raw = float(np.mean([g.pace48 for g in prior_games])) if prior_games else None
        raw_dev: float | None = None
        if prior_raw is not None and league_prior_pace is not None:
            raw_dev = prior_raw - league_prior_pace
        return prior_centered_for(team, raw_dev)

    def raw(team: str) -> float:
        if team not in raw_cache:
            std = history.team_season.get((season, team), [])
            center = prior_centered(team)
            if std:
                raw_cache[team] = (sum(g.pace48 for g in std) + K_TEAM_STD_GAMES * center) / (
                    len(std) + K_TEAM_STD_GAMES
                )
            else:
                raw_cache[team] = center
        return raw_cache[team]

    def adjusted(entries: Sequence[Any]) -> float | None:
        if not entries:
            return None
        return float(
            np.mean(
                [
                    g.pace48
                    - OPPONENT_ADJUSTMENT_COEF * (raw(g.opponent_id) - league_component_value)
                    for g in entries
                ]
            )
        )

    std = history.team_season.get((season, team_id), [])
    prior_games = history.team_season.get((prior_season, team_id), []) if prior_season else []
    prior_raw = float(np.mean([g.pace48 for g in prior_games])) if prior_games else None
    center = prior_centered(team_id)
    adj_std_raw = adjusted(std)
    adj_std = (
        (len(std) * adj_std_raw + K_TEAM_STD_GAMES * center) / (len(std) + K_TEAM_STD_GAMES)
        if adj_std_raw is not None
        else center
    )
    recent = history.team_all.get(team_id, [])[-RECENT_WINDOW_GAMES:]
    adj_recent_raw = adjusted(recent)
    adj_recent = (
        (len(recent) * adj_recent_raw + K_TEAM_RECENT_GAMES * adj_std)
        / (len(recent) + K_TEAM_RECENT_GAMES)
        if adj_recent_raw is not None
        else adj_std
    )
    tendency = (1.0 - RECENT_BLEND_WEIGHT) * adj_std + RECENT_BLEND_WEIGHT * adj_recent
    rolling10 = float(np.mean([g.pace48 for g in recent])) if recent else None
    raw_std = float(np.mean([g.pace48 for g in std])) if std else None
    return _PaceComp(len(std), tendency, rolling10, prior_raw, raw_std)


def predict_pace_coach(
    scheduled: Sequence[ScheduledGame],
    shared: Sequence[SharedGameTarget],
    coaches: Mapping[int, list[dict[str, Any]]],
    *,
    fixed_fallback: float,
    eval_seasons: Sequence[int] = EVAL_SEASONS,
) -> list[PacePrediction]:
    """Pace sweep: m12_pace candidate replicated, prior centre coach-blended.

    ``control_candidate`` is the same replication with no coach term (equal
    to ``coach`` whenever neither team has leave-out coach history).
    """
    history = _History()
    league = _LeagueHistory()
    entries_by_coach: dict[str, list[CoachEntry]] = defaultdict(list)
    shared_by_date: dict[date, list[SharedGameTarget]] = defaultdict(list)
    for shared_game in shared:
        shared_by_date[shared_game.game_date].append(shared_game)
    sched_by_date: dict[date, list[ScheduledGame]] = defaultdict(list)
    for sched_game in scheduled:
        sched_by_date[sched_game.game_date].append(sched_game)
    eval_set = set(eval_seasons)
    predictions: list[PacePrediction] = []
    for day in sorted(set(shared_by_date) | set(sched_by_date)):
        seasons_today = {g.season_start_year for g in sched_by_date.get(day, [])} | {
            g.season_start_year for g in shared_by_date.get(day, [])
        }
        components = {s: league.component(s, day, fallback=fixed_fallback) for s in seasons_today}
        lookups: dict[tuple[str, int], _CoachLookup] = {}

        def lookup_for(team_id: str, season: int) -> _CoachLookup:
            key = (team_id, season)
            if key not in lookups:
                lookups[key] = _lookup(coaches, entries_by_coach, team_id, season, day)
            return lookups[key]

        for game in sched_by_date.get(day, []):
            if game.season_start_year not in eval_set:
                continue
            season = game.season_start_year
            comp = components[season]
            team_lookups = [lookup_for(t, season) for t in game.team_ids]
            flags: list[str] = list(comp.flags)
            for idx, lk in enumerate(team_lookups):
                flags.extend(_coach_flags(f"team{idx}", lk))

            def center_coach(team: str, raw_dev: float | None, season: int = season) -> float:
                lk = lookup_for(team, season)
                return comp.value + blended_prior_dev(raw_dev, lk.shrunk_dev)

            def center_control(
                team: str, raw_dev: float | None, league_value: float = comp.value
            ) -> float:
                return league_value + blended_prior_dev(raw_dev, None)

            control_comps = [
                _pace_components(
                    history,
                    t,
                    season,
                    comp.prior_season,
                    comp.prior_mean,
                    comp.value,
                    center_control,
                )
                for t in game.team_ids
            ]
            coach_comps = [
                _pace_components(
                    history, t, season, comp.prior_season, comp.prior_mean, comp.value, center_coach
                )
                for t in game.team_ids
            ]
            for idx, cc in enumerate(control_comps):
                if cc.n_std == 0 and cc.prior_raw is not None:
                    flags.append(f"team{idx}:no_current_season_history_prior_carry")
                elif cc.n_std == 0:
                    flags.append(f"team{idx}:no_history_league_fallback")
            predictions.append(
                PacePrediction(
                    game_id=game.game_id,
                    season=season,
                    game_date=day,
                    team_ids=game.team_ids,
                    coach=(coach_comps[0].tendency + coach_comps[1].tendency) / 2.0,
                    control_candidate=(control_comps[0].tendency + control_comps[1].tendency) / 2.0,
                    slice=game_slice([lk.info for lk in team_lookups]),
                    coach_ids=(team_lookups[0].info.coach_id, team_lookups[1].info.coach_id),
                    coach_ns=(team_lookups[0].n, team_lookups[1].n),
                    coach_devs_shrunk=(team_lookups[0].shrunk_dev, team_lookups[1].shrunk_dev),
                    league_component_value=comp.value,
                    n_std=(control_comps[0].n_std, control_comps[1].n_std),
                    fallback_flags=tuple(flags),
                )
            )
        for shared_game in shared_by_date.get(day, []):
            comp = components[shared_game.season_start_year]
            league.add(day, shared_game.season_start_year, shared_game.pace48)
            history.add(shared_game)
            for team_id in shared_game.team_ids:
                info = coach_at(coaches, team_id, day)
                if info.eligible and info.coach_id is not None:
                    entries_by_coach[info.coach_id].append(
                        CoachEntry(
                            team_id, shared_game.season_start_year, shared_game.pace48 - comp.value
                        )
                    )
    predictions.sort(key=lambda p: (p.game_date, p.game_id))
    return predictions


# --- minutes observations (project_minutes control, oracle bench proxy) ----------


def bench_and_starter_shares(minutes: Mapping[int, float]) -> tuple[float, float]:
    """(bench share, top-5 share) of a minutes dict; shares use its own total.

    ``oracle_minutes``/``project_minutes`` rescale every team-game to 240
    (including overtime games), so the shares are comparable across
    regulation and OT team-games. PROXY: no starter flag exists on
    Appearance rows, so "starter workload" is the top-5 minutes share.
    """
    total = float(sum(minutes.values()))
    if total <= 0:
        raise ValueError("minutes dict must have a positive total")
    top5 = sum(sorted(minutes.values(), reverse=True)[:5])
    starter = top5 / total
    return 1.0 - starter, starter


def load_minutes_index(
    raw_root: Path, seasons: Sequence[int] = MINUTES_HISTORY_SEASONS
) -> tuple[Any, dict[str, Any]]:
    """Build ``BoxIndex`` from the pinned player logs, season by season.

    Uses the hash-pinned ``checked_logs`` snapshots where registered and the
    ``issue-52`` outer logs for 2023-24/2024-25 (#240). A season whose logs
    cannot be loaded is recorded as excluded with its reason — never faked.
    Returns (BoxIndex | None, per-season availability).
    """
    from bil.models.expected_impact_outer import ADDENDUM, outer_logs, parse_config
    from bil.models.spm_build import LOG_PINS, checked_logs
    from bil.models.team_outcomes import BoxIndex

    logs: dict[int, list[Any]] = {}
    availability: dict[str, Any] = {}
    try:
        addendum = parse_config(ADDENDUM.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - recorded below as excluded seasons
        addendum = {"box_logs": {}}
    for season in seasons:
        try:
            if season in LOG_PINS:
                rows, info = checked_logs(raw_root, season)
            elif str(season) in addendum.get("box_logs", {}):
                rows, info = outer_logs(raw_root, season, addendum["box_logs"][str(season)])
            else:
                availability[str(season)] = {"available": False, "reason": "no pinned player log"}
                continue
            logs[season] = rows
            availability[str(season)] = {
                "available": True,
                "appearances": len(rows),
                "games": len({r.game_id for r in rows}),
                "info": info,
            }
        except Exception as exc:  # noqa: BLE001 - recorded, season excluded
            availability[str(season)] = {
                "available": False,
                "reason": f"{type(exc).__name__}: {exc}",
            }
    if not logs:
        return None, availability
    return BoxIndex.build(logs), availability


def minutes_observations(index: Any) -> tuple[list[TeamGameObs], dict[str, int]]:
    """Regular-season team-games: oracle bench proxy + project_minutes control."""
    from bil.models.team_outcomes import oracle_minutes, project_minutes

    obs: list[TeamGameObs] = []
    skipped = 0
    for (season, team), games in sorted(index.team_games.items()):
        for day, game_id in games:
            if game_id[:3] != "002":
                continue
            oracle = oracle_minutes(index, game_id, team)
            if not oracle:
                skipped += 1
                continue
            bench, _starter = bench_and_starter_shares(oracle)
            projection = project_minutes(index, season, team, day)
            projected_bench: float | None = None
            turnover_share: float | None = None
            if projection.minutes:
                projected_bench, _ = bench_and_starter_shares(projection.minutes)
                earlier_players: set[int] = set()
                for past_day, past_game in games:
                    if past_day >= day:
                        break
                    earlier_players.update(index.minutes.get((past_game, team), {}))
                total_proj = sum(projection.minutes.values())
                turnover_share = (
                    sum(v for p, v in projection.minutes.items() if p not in earlier_players)
                    / total_proj
                    if total_proj > 0
                    else None
                )
            obs.append(
                TeamGameObs(
                    game_id=game_id,
                    team_id=team,
                    season=season,
                    game_date=day,
                    value=bench,
                    control_value=projected_bench,
                    turnover_new_share=turnover_share,
                    roster_drops=projection.roster_drops,
                )
            )
    obs.sort(key=lambda o: (o.game_date, o.game_id, o.team_id))
    return obs, {"skipped_no_oracle": skipped}


# --- scoring ----------------------------------------------------------------------


def _paired(
    actual: Sequence[float],
    coach: Sequence[float],
    control: Sequence[float],
    dates: Sequence[date],
    draws: int,
) -> dict[str, Any]:
    return paired_week_bootstrap(list(actual), list(coach), list(control), list(dates), draws=draws)


def _metrics(actual: Sequence[float], predicted: Sequence[float]) -> dict[str, Any]:
    return _arm_metrics(list(actual), list(predicted))


def _slice_entry(
    actual: Sequence[float],
    coach: Sequence[float],
    control: Sequence[float],
    dates: Sequence[date],
    draws: int,
) -> dict[str, Any]:
    if not actual:
        return {"n": 0, "coach_mae": None, "control_mae": None, "paired_week": None}
    paired = _paired(actual, coach, control, dates, draws) if len(actual) >= 2 else None
    return {
        "n": len(actual),
        "coach_mae": _metrics(actual, coach)["mae"],
        "control_mae": _metrics(actual, control)["mae"],
        "paired_week": paired,
    }


def score_team_predictions(
    predictions: Sequence[TeamGamePrediction],
    sets: Sequence[tuple[str, tuple[int, ...]]],
    *,
    draws: int = BOOTSTRAP_DRAWS,
) -> dict[str, Any]:
    """Per-set overall + pooled per-slice coach-vs-control (identical keys)."""
    out_sets: dict[str, Any] = {}
    for set_name, seasons in sets:
        rows = [p for p in predictions if p.season in seasons]
        if not rows:
            out_sets[set_name] = {"seasons": list(seasons), "n": 0}
            continue
        actual = [p.actual for p in rows]
        out_sets[set_name] = {
            "seasons": list(seasons),
            "n": len(rows),
            "coach": _metrics(actual, [p.coach for p in rows]),
            "control": _metrics(actual, [p.control for p in rows]),
            "paired_week_coach_minus_control": _paired(
                actual,
                [p.coach for p in rows],
                [p.control for p in rows],
                [p.game_date for p in rows],
                draws,
            ),
        }
    slices: dict[str, Any] = {}
    for slice_name in SLICES:
        slice_rows: Sequence[TeamGamePrediction] = (
            predictions
            if slice_name == "overall"
            else [p for p in predictions if p.slice == slice_name]
        )
        slices[slice_name] = _slice_entry(
            [p.actual for p in slice_rows],
            [p.coach for p in slice_rows],
            [p.control for p in slice_rows],
            [p.game_date for p in slice_rows],
            draws,
        )
    return {"sets": out_sets, "slices_pooled_eval": slices}


def score_pace_predictions(
    predictions: Sequence[PacePrediction],
    shared_by_game: Mapping[str, SharedGameTarget],
    m12_by_game: Mapping[str, Mapping[str, float]],
    *,
    draws: int = BOOTSTRAP_DRAWS,
) -> dict[str, Any]:
    """Coach vs the frozen m12_pace candidate (primary test of the coach term:
    same inputs without coach features) and vs rolling_team (secondary context;
    inherits the #553 candidate's own deficit vs rolling)."""
    joined: list[tuple[PacePrediction, SharedGameTarget, Mapping[str, float]]] = []
    for p in predictions:
        target = shared_by_game.get(p.game_id)
        arms = m12_by_game.get(p.game_id)
        if target is not None and arms is not None:
            joined.append((p, target, arms))
    out_sets: dict[str, Any] = {}
    for set_name, seasons in EVAL_SETS:
        rows = [(p, t, a) for p, t, a in joined if p.season in seasons]
        if not rows:
            out_sets[set_name] = {"seasons": list(seasons), "n": 0, "games_predicted": 0}
            continue
        actual = [t.pace48 for _, t, _ in rows]
        dates = [p.game_date for p, _, _ in rows]
        coach_vals = [p.coach for p, _, _ in rows]
        entry: dict[str, Any] = {
            "seasons": list(seasons),
            "n": len(rows),
            "games_predicted": len([p for p in predictions if p.season in seasons]),
            "coach": _metrics(actual, coach_vals),
            "rolling_team": _metrics(actual, [a["rolling_team"] for _, _, a in rows]),
            "candidate_m12": _metrics(actual, [a["candidate"] for _, _, a in rows]),
            "paired_week_coach_minus_rolling": _paired(
                actual, coach_vals, [a["rolling_team"] for _, _, a in rows], dates, draws
            ),
            "paired_week_coach_minus_candidate": _paired(
                actual, coach_vals, [a["candidate"] for _, _, a in rows], dates, draws
            ),
        }
        out_sets[set_name] = entry
    slices: dict[str, Any] = {}
    for slice_name in SLICES:
        rows = (
            joined if slice_name == "overall" else [r for r in joined if r[0].slice == slice_name]
        )
        if not rows:
            slices[slice_name] = {
                "n": 0,
                "coach_mae": None,
                "rolling_mae": None,
                "paired_week": None,
            }
            continue
        actual = [t.pace48 for _, t, _ in rows]
        coach_vals = [p.coach for p, _, _ in rows]
        rolling = [a["rolling_team"] for _, _, a in rows]
        entry = _slice_entry(actual, coach_vals, rolling, [p.game_date for p, _, _ in rows], draws)
        entry["candidate_mae"] = _metrics(actual, [a["candidate"] for _, _, a in rows])["mae"]
        slices[slice_name] = entry
    return {"sets": out_sets, "slices_pooled_eval": slices, "games_scored": len(joined)}


def _flag_counts(flag_tuples: Sequence[tuple[str, ...]]) -> dict[str, int]:
    counts: Counter[str] = Counter()
    for flags in flag_tuples:
        counts.update(set(flags))
    return dict(sorted(counts.items()))


def _turnover_summary(predictions: Sequence[TeamGamePrediction]) -> dict[str, Any]:
    shares = [p.turnover_new_share for p in predictions if p.turnover_new_share is not None]
    drops = [p.roster_drops for p in predictions if p.roster_drops is not None]
    return {
        "n_team_games_with_projection": len(shares),
        "mean_new_to_team_season_share": float(np.mean(shares)) if shares else None,
        "mean_roster_drops": float(np.mean(drops)) if drops else None,
        "total_roster_drops": int(sum(drops)) if drops else 0,
        "note": "share of projected (240-scaled) minutes from players with no earlier "
        "appearance for the team in the current season, plus project_minutes roster_drops",
    }


# --- evidence runner ----------------------------------------------------------------


def run_evidence(
    data_root: Path,
    coaches_path: Path,
    output: Path,
    *,
    predictions_csv: Path | None = None,
    bootstrap_draws: int = BOOTSTRAP_DRAWS,
) -> dict[str, Any]:
    """Verify pins, sweep all three targets, score, and write evidence JSON."""
    if output.exists():
        raise FileExistsError(f"refusing to overwrite evidence: {output}")
    if predictions_csv is not None and predictions_csv.exists():
        raise FileExistsError(f"refusing to overwrite predictions: {predictions_csv}")
    cwd = Path.cwd().resolve()
    if output.resolve().is_relative_to(cwd):
        raise ValueError(f"evidence output must be outside the repository working tree: {output}")
    if predictions_csv is not None and predictions_csv.resolve().is_relative_to(cwd):
        raise ValueError(f"predictions output must be outside the working tree: {predictions_csv}")
    started = time.perf_counter()
    coaches = load_coach_ledger(coaches_path)
    loaded = load_verified_season_data(data_root)
    shared, target_accounting = shared_game_targets(loaded.targets, loaded.home_by_game_team)
    fixed = build_fixed_controls(shared, loaded.boxes)
    m12_predictions = predict_schedule(loaded.scheduled, shared, fixed, seasons=EVAL_SEASONS)
    m12_by_game = {p.game_id: p.pace_by_arm for p in m12_predictions}

    pace_predictions = predict_pace_coach(
        loaded.scheduled, shared, coaches, fixed_fallback=fixed.pace48_true_refit
    )
    shared_by_game = {g.game_id: g for g in shared}
    pace_scores = score_pace_predictions(
        pace_predictions, shared_by_game, m12_by_game, draws=bootstrap_draws
    )

    three_obs = three_p_observations(loaded.targets)
    three_predictions = sweep_team_games(
        three_obs, coaches, eval_seasons=EVAL_SEASONS, minutes_mode=False
    )
    three_scores = score_team_predictions(three_predictions, EVAL_SETS, draws=bootstrap_draws)

    index, minutes_availability = load_minutes_index(data_root / "raw")
    minutes_predictions: list[TeamGamePrediction] = []
    minutes_scores: dict[str, Any] = {"available": False, "reason": "no minutes index built"}
    turnover: dict[str, Any] = _turnover_summary([])
    minutes_skip: dict[str, int] = {}
    player_mae_control: float | None = None
    if index is not None:
        minutes_obs, minutes_skip = minutes_observations(index)
        minutes_predictions = sweep_team_games(
            minutes_obs, coaches, eval_seasons=MINUTES_EVAL_SEASONS, minutes_mode=True
        )
        minutes_scores = {
            "available": True,
            "bench_share": score_team_predictions(
                minutes_predictions, MINUTES_SETS, draws=bootstrap_draws
            ),
            "bench_proxy_note": BENCH_PROXY_NOTE,
            "starter_share_note": "starter share = 1 - bench share; its MAE delta is the "
            "negated bench-share delta, reported via the bench arm",
            "skipped_no_oracle": minutes_skip,
        }
        turnover = _turnover_summary(minutes_predictions)
        # Player-level minutes MAE of the control distribution vs oracle (context
        # bar): the coach arm is aggregate-share-only, so its player distribution
        # is the control's by construction and no player-level delta is claimed.
        from bil.models.team_outcomes import oracle_minutes, project_minutes

        errors: list[float] = []
        for (season, team), games in sorted(index.team_games.items()):
            if season not in MINUTES_EVAL_SEASONS:
                continue
            for day, game_id in games:
                if game_id[:3] != "002":
                    continue
                oracle = oracle_minutes(index, game_id, team)
                projected = project_minutes(index, season, team, day).minutes
                players = set(oracle) | set(projected)
                if players:
                    errors.extend(abs(projected.get(p, 0.0) - oracle.get(p, 0.0)) for p in players)
        player_mae_control = float(np.mean(errors)) if errors else None
        minutes_scores["player_minutes_mae_control_vs_oracle"] = player_mae_control
        minutes_scores["player_level_redistribution"] = {
            "implemented": False,
            "reason": "aggregate bench-share arm only; player-level redistribution is "
            "fitted only if the aggregate arm shows signal on this evidence",
        }

    def coverage_of_team_preds(preds: Sequence[TeamGamePrediction]) -> dict[str, Any]:
        by_season: dict[str, Any] = {}
        for season in sorted({p.season for p in preds}):
            rows = [p for p in preds if p.season == season]
            by_season[str(season)] = {
                "team_games_predicted_and_scored": len(rows),
                "games": len({p.game_id for p in rows}),
                "rows_with_any_fallback": sum(1 for p in rows if p.fallback_flags),
                "flag_counts": _flag_counts([p.fallback_flags for p in rows]),
                "coach_history_rows": sum(1 for p in rows if p.coach_n > 0),
            }
        return by_season

    pace_coverage: dict[str, Any] = {}
    for season in sorted({p.season for p in pace_predictions}):
        rows = [p for p in pace_predictions if p.season == season]
        scored_rows = [p for p in rows if p.game_id in shared_by_game]
        pace_coverage[str(season)] = {
            "games_predicted": len(rows),
            "games_scored": len(scored_rows),
            "paired_coverage_pct": 100.0 * len(scored_rows) / len(rows) if rows else 0.0,
            "rows_with_any_fallback": sum(1 for p in rows if p.fallback_flags),
            "flag_counts": _flag_counts([p.fallback_flags for p in rows]),
            "coach_history_rows": sum(1 for p in rows if any(n > 0 for n in p.coach_ns)),
            "target_accounting": target_accounting.get(str(season), {}),
        }

    evidence: dict[str, Any] = {
        "version": VERSION,
        "evidence_class": EVIDENCE_CLASS,
        "config": {
            "COACH_LEDGER_SHA256": COACH_LEDGER_SHA256,
            "K_COACH": K_COACH,
            "COACH_MIX_WEIGHT": COACH_MIX_WEIGHT,
            "MIDSEASON_NEW_TENURE_DAYS": MIDSEASON_NEW_TENURE_DAYS,
            "K_TEAM_STD_GAMES": K_TEAM_STD_GAMES,
            "K_LEAGUE_GAMES": K_LEAGUE_GAMES,
            "bootstrap_draws": bootstrap_draws,
            "bootstrap_method": "monday_sunday_week_resampling (m12_pace paired_week_bootstrap)",
            "pace_target": "shared both-admitted #552 pace48; coach arm = frozen "
            "m12_pace candidate with coach-blended prior centre; primary test of "
            "the coach term is coach-vs-candidate (same inputs without coach "
            "features); coach-vs-rolling_team is secondary context inheriting "
            "the #553 candidate deficit",
            "three_p_target": "100*fg3a/fga per team-game from #552 box rows; "
            "control = same shrunk-STD construction without the coach term",
            "minutes_target": "bench proxy = 1 - top5 share of oracle_minutes "
            "(240-scaled incl OT); control = project_minutes bench share; coach = "
            "aggregate share shrunk/decayed toward coach deviation (no player-level "
            "redistribution)",
            "coach_deviation": "strictly-earlier pregame-coach games outside the "
            "current team-season, deviation from the contemporaneous league "
            "component, shrunk n/(n+K_COACH), mixed 0.5 into the prior centre",
            "origin": "game_date Eastern midnight; strictly earlier played dates "
            "and appointments known_on < game_date only",
            "margin_claims": "none (out of scope; prior margin test inconclusive)",
        },
        "coach_ledger": {
            "sha256_verified": COACH_LEDGER_SHA256,
            "teams": len(coaches),
            "appointments": sum(len(v) for v in coaches.values()),
        },
        "input_digests": loaded.digests,
        "minutes_season_availability": minutes_availability,
        "coverage": {
            "pace_by_season": pace_coverage,
            "three_p_by_season": coverage_of_team_preds(three_predictions),
            "minutes_by_season": coverage_of_team_preds(minutes_predictions),
        },
        "results": {
            "pace": pace_scores,
            "three_p_share": three_scores,
            "minutes": minutes_scores,
        },
        "roster_turnover": turnover,
        "runtime_seconds": round(time.perf_counter() - started, 1),
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if predictions_csv is not None:
        import csv

        rows_out: list[dict[str, Any]] = []
        for p in pace_predictions:
            target = shared_by_game.get(p.game_id)
            rows_out.append(
                {
                    "target": "pace",
                    "game_id": p.game_id,
                    "team_id": ";".join(p.team_ids),
                    "season": p.season,
                    "game_date": p.game_date.isoformat(),
                    "actual": target.pace48 if target else "",
                    "coach": p.coach,
                    "control": m12_by_game.get(p.game_id, {}).get("rolling_team", ""),
                    "control_candidate_m12": m12_by_game.get(p.game_id, {}).get("candidate", ""),
                    "slice": p.slice,
                    "coach_ids": ";".join(c or "" for c in p.coach_ids),
                    "coach_n": ";".join(str(n) for n in p.coach_ns),
                    "fallback_flags": ";".join(p.fallback_flags),
                }
            )
        for label, preds in (
            ("three_p_share", three_predictions),
            ("minutes_bench", minutes_predictions),
        ):
            for tp in preds:
                rows_out.append(
                    {
                        "target": label,
                        "game_id": tp.game_id,
                        "team_id": tp.team_id,
                        "season": tp.season,
                        "game_date": tp.game_date.isoformat(),
                        "actual": tp.actual,
                        "coach": tp.coach,
                        "control": tp.control,
                        "control_candidate_m12": "",
                        "slice": tp.slice,
                        "coach_ids": tp.coach_id or "",
                        "coach_n": tp.coach_n,
                        "fallback_flags": ";".join(tp.fallback_flags),
                    }
                )
        predictions_csv.parent.mkdir(parents=True, exist_ok=True)
        with predictions_csv.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows_out[0].keys()))
            writer.writeheader()
            writer.writerows(rows_out)
    return evidence


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument(
        "--coaches", type=Path, required=True, help="pinned appointment ledger JSON"
    )
    parser.add_argument("--output", type=Path, required=True, help="evidence JSON (must not exist)")
    parser.add_argument("--predictions-csv", type=Path, help="prediction CSV (must not exist)")
    parser.add_argument("--bootstrap-draws", type=int, default=BOOTSTRAP_DRAWS)
    args = parser.parse_args(argv)
    evidence = run_evidence(
        args.data_root.resolve(),
        args.coaches.resolve(),
        args.output.resolve(),
        predictions_csv=args.predictions_csv.resolve() if args.predictions_csv else None,
        bootstrap_draws=args.bootstrap_draws,
    )
    print(
        json.dumps(
            {
                "coach_ledger": evidence["coach_ledger"],
                "minutes_availability": {
                    k: v.get("available")
                    for k, v in evidence["minutes_season_availability"].items()
                },
                "runtime_seconds": evidence["runtime_seconds"],
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
