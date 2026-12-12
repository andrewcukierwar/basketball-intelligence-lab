"""Chronological offline development screen for the M12 role arm (#543, §5).

Predeclared before any outcome was computed (no retuning on this cohort):

- Cohort: the final two reviewed #484 ledger seasons, 2024-25 and 2025-26,
  regular season (``002``), complete/accepted streams only.  Digests of every
  input file are verified against the pinned manifests / ``BOX_PINS`` at load
  time and recorded in the summary.
- History for a dev date ``d``: same-team direct transitions from cohort
  games with ``game_date`` in ``[d - 365d, d)`` and ``observed_date < d``.
  This is a *retrospective proxy only*: the historical captures' real
  ``available_at`` clocks postdate the games, so nothing here claims
  prospective as-of validity (§7 readiness is #544's gate, not this screen).
  A 365-day burn-in guard excludes dev dates earlier than
  ``earliest loaded history game_date + 365d`` (loaded history starts with
  the 2022-23 ledger season, so both full dev seasons are evaluated).
- Dev baseline ``b`` (prior-box proxy): players with positive minutes for
  the team in its last ten completed earlier regular-season (``002``) box
  games (previous season's last ten only when no current-season games),
  omitting players whose most recent earlier positive-minutes appearance was
  for another team; minutes per team game over the selected games including
  zeros, rescaled to 240.  Historical tiers use the same ``002`` box logs:
  365-day total minutes divided by all observed ``002`` team games in the
  window (``b_bar``).
- Unit: the whole direct transition ``Out -> In``.  Eligible set
  ``E`` = players with dev ``b > 0`` who are off court in the
  pre-transition lineup.  ``q``, ``u`` and ``s`` are recomputed *entirely on
  ``E``* (role/team denominators restricted to ``E``); proportional is
  ``b_r / sum_E b``; target is ``1 / |In & E|`` on each entrant in ``In & E``
  and 0 elsewhere on ``E``.  Candidate-active requires, for *every*
  ``x in Out``: positive dev ``b_x``, ``N_x >= 20`` and a defined ``s_x`` on
  ``E``.  Empty ``E`` or empty ``In & E`` is ``zero_eligible_target``
  (excluded from MAE, counted in the denominator and against the active
  fraction).  Loss is MAE over ``E`` per transition, averaged over
  candidate-active transitions.  Gate: candidate - proportional MAE < 0
  and active fraction >= 50% of all direct transitions, else the arm does
  not advance.  No parameter is tuned on this cohort (kappa/Nmin/fallbacks
  are the frozen protocol constants).

Usage (read-only against a data root; write the summary outside the repo)::

    python -m bil.models.availability_role_dev_screen \
        --data-root data --output /tmp/m12-dev-screen/summary.json
"""

from __future__ import annotations

import argparse
import json
import math
from bisect import bisect_left
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import duckdb

from bil.models.availability_role_minutes import (
    BUDGET,
    HISTORY_DAYS,
    N_MIN,
    DirectHistory,
    DirectTransition,
    ShareSums,
    StintRecord,
    direct_transitions,
    share_sums,
    snap_support,
    substitution_shares,
    tier_for_minutes,
)
from bil.models.lebron.luck import BOX_PINS, _verify, season_sources

DEV_SEASONS = (2024, 2025)
HISTORY_SEASONS = (2022, 2023)
BOX_SEASONS = (2023, 2024, 2025)
CATEGORY_ACTIVE = "active"
CATEGORY_ZERO_ELIGIBLE = "zero_eligible_target"
CATEGORY_NO_POSITIVE_B = "inactive_no_positive_baseline"
CATEGORY_THIN_SUPPORT = "inactive_thin_support"
CATEGORY_UNDEFINED_SHARE = "inactive_undefined_share"
VACANCY_BINS = ("[0,15)", "[15,25)", "[25,inf)")
TIME_BINS = ("[0,12)", "[12,24)", "[24,48]")


def _label(season_start: int) -> str:
    return f"{season_start}-{(season_start + 1) % 100:02d}"


@dataclass(frozen=True)
class CohortGame:
    game_id: str
    game_date: date
    season_start: int
    home_team_id: str
    away_team_id: str
    observed_date: date
    stints: tuple[StintRecord, ...]


@dataclass(frozen=True)
class BoxGame:
    game_id: str
    game_date: date
    season_start: int
    team_id: str
    minutes: Mapping[int, float]


@dataclass(frozen=True)
class LoadedData:
    games: tuple[CohortGame, ...]
    pins: Mapping[str, str]


def _pilot_paths(data_root: Path, season_start: int) -> tuple[Path, Path, dict[str, str]]:
    source = next(s for s in season_sources() if s.year == season_start)
    pilot = data_root / "processed" / source.label / source.pilot_build
    _verify(pilot / "manifest.json", source.pilot_manifest_sha256)
    manifest: dict[str, Any] = json.loads((pilot / "manifest.json").read_bytes())
    listed = {a["filename"]: a["sha256"] for a in manifest["output_artifacts"]}
    return pilot / "game.parquet", pilot / "game_stream.parquet", listed


def load_cohort(data_root: Path) -> LoadedData:
    """Load and digest-verify ledger games for history + dev seasons.

    Only regular-season (``002``), complete/accepted-stream games whose
    ``stint_ledger`` rows join the game's official revision are kept.  The
    reviewed pilot builds carry exactly one stream revision per game; more
    than one eligible revision for a game fails closed here.
    """
    pins: dict[str, str] = {}
    seasons = sorted(set(HISTORY_SEASONS) | set(DEV_SEASONS))
    games: list[CohortGame] = []
    with duckdb.connect() as db:
        db.execute("SET threads = 2")
        for season_start in seasons:
            label = _label(season_start)
            game_path, stream_path, listed = _pilot_paths(data_root, season_start)
            _verify(game_path, listed["game.parquet"])
            _verify(stream_path, listed["game_stream.parquet"])
            pins[f"pilot:{label}:game.parquet"] = listed["game.parquet"]
            pins[f"pilot:{label}:game_stream.parquet"] = listed["game_stream.parquet"]
            reviewed = data_root / "processed" / "stint-split-v1-reviewed" / label
            reviewed_manifest: dict[str, Any] = json.loads(
                (reviewed / "manifest.json").read_bytes()
            )
            source = next(s for s in season_sources() if s.year == season_start)
            if reviewed_manifest["pilot_manifest_sha256"] != source.pilot_manifest_sha256:
                raise ValueError(f"{label}: reviewed ledger pilot pin differs from registration")
            stint_path = reviewed / "stint_ledger.parquet"
            _verify(stint_path, reviewed_manifest["output_sha256"]["stint_ledger"])
            pins[f"stint:{label}:stint_ledger.parquet"] = reviewed_manifest["output_sha256"][
                "stint_ledger"
            ]
            game_by_id: dict[str, tuple[int, date, str, str]] = {}
            for row in db.sql(
                "SELECT game_id, revision, game_date, home_team_id, away_team_id"
                f" FROM '{game_path}' WHERE season_type = 'regular'"
            ).fetchall():
                if str(row[0]).startswith("002"):
                    game_by_id[str(row[0])] = (
                        int(row[1]),
                        row[2],
                        str(row[3]),
                        str(row[4]),
                    )
            stream_by_game: dict[str, tuple[int, date]] = {}
            for row in db.sql(
                "SELECT game_id, revision, official_game_revision, observed_date,"
                f" complete, quality FROM '{stream_path}'"
            ).fetchall():
                game_id = str(row[0])
                info = game_by_id.get(game_id)
                if info is None or not row[4] or row[5] != "accepted":
                    continue
                if int(row[2]) != info[0]:
                    continue
                if game_id in stream_by_game:
                    raise ValueError(f"{label}: multiple eligible stream revisions for {game_id}")
                stream_by_game[game_id] = (int(row[1]), row[3])
            stints_by_game: dict[str, list[StintRecord]] = defaultdict(list)
            for row in db.sql(
                "SELECT game_id, stream_revision, stint_seq, period, start_elapsed_ms,"
                f" home_players, away_players FROM '{stint_path}'"
                " ORDER BY game_id, stream_revision, stint_seq"
            ).fetchall():
                game_id = str(row[0])
                stream = stream_by_game.get(game_id)
                if stream is None or int(row[1]) != stream[0]:
                    continue
                stints_by_game[game_id].append(
                    StintRecord(
                        game_id=game_id,
                        stream_revision=int(row[1]),
                        stint_seq=int(row[2]),
                        period=int(row[3]),
                        start_elapsed_ms=int(row[4]),
                        home_players=tuple(int(p) for p in row[5]),
                        away_players=tuple(int(p) for p in row[6]),
                    )
                )
            for game_id, stream in sorted(stream_by_game.items()):
                rows = stints_by_game.get(game_id)
                if not rows:
                    continue
                _, game_date, home_id, away_id = game_by_id[game_id]
                games.append(
                    CohortGame(
                        game_id=game_id,
                        game_date=game_date,
                        season_start=season_start,
                        home_team_id=home_id,
                        away_team_id=away_id,
                        observed_date=stream[1],
                        stints=tuple(rows),
                    )
                )
    games.sort(key=lambda g: (g.game_date, g.game_id))
    return LoadedData(games=tuple(games), pins=pins)


def load_box_games(data_root: Path) -> tuple[tuple[BoxGame, ...], dict[str, str]]:
    """Load positive-minutes ``002`` box rows for the pinned box seasons."""
    pins: dict[str, str] = {}
    grouped: dict[tuple[str, str], dict[int, float]] = {}
    meta: dict[tuple[str, str], tuple[date, int]] = {}
    with duckdb.connect() as db:
        db.execute("SET threads = 2")
        for season_start in BOX_SEASONS:
            snapshot, player_sha, _team_sha = BOX_PINS[season_start]
            label = _label(season_start)
            path = data_root / "raw" / label / snapshot / "player_game_logs.parquet"
            _verify(path, player_sha)
            pins[f"box:{label}:player_game_logs.parquet"] = player_sha
            for row in db.sql(
                "SELECT game_id, player_id, team_id, game_date, min"
                f" FROM '{path}' WHERE substr(game_id, 1, 3) = '002' AND min > 0"
            ).fetchall():
                key = (str(row[0]), str(row[2]))
                grouped.setdefault(key, {})[int(str(row[1]))] = float(row[4])
                meta[key] = (row[3], season_start)
    box_games = tuple(
        BoxGame(
            game_id=game_id,
            game_date=meta[(game_id, team_id)][0],
            season_start=meta[(game_id, team_id)][1],
            team_id=team_id,
            minutes=dict(minutes),
        )
        for (game_id, team_id), minutes in sorted(grouped.items())
    )
    return box_games, pins


# --- Pure §5 helpers (unit-tested without the private data) ------------------------


def vacancy_bin(mean_baseline: float) -> str:
    if mean_baseline < 15.0:
        return VACANCY_BINS[0]
    if mean_baseline < 25.0:
        return VACANCY_BINS[1]
    return VACANCY_BINS[2]


def time_remaining_bin(period: int, start_elapsed_ms: int) -> str:
    if period > 4:
        return TIME_BINS[0]
    remaining = 48.0 - start_elapsed_ms / 60_000.0
    if remaining < 12.0:
        return TIME_BINS[0]
    if remaining < 24.0:
        return TIME_BINS[1]
    return TIME_BINS[2]


@dataclass(frozen=True)
class TransitionScore:
    category: str
    candidate_mae: float | None = None
    proportional_mae: float | None = None
    vacancy_mean: float | None = None
    time_bin: str | None = None


def evaluate_transition(
    *,
    out_players: Sequence[int],
    in_players: Sequence[int],
    pre_lineup: Sequence[int],
    baseline: Mapping[int, float],
    history: DirectHistory,
    period: int,
    start_elapsed_ms: int,
    sums: ShareSums | None = None,
) -> TransitionScore:
    """Score one whole transition on ``E`` (see module docstring)."""
    pre_set = set(pre_lineup)
    eligible = tuple(sorted(p for p, value in baseline.items() if value > 0 and p not in pre_set))
    eligible_set = set(eligible)
    entrants = [p for p in in_players if p in eligible_set]
    if not eligible or not entrants:
        return TransitionScore(category=CATEGORY_ZERO_ELIGIBLE)
    if any(baseline.get(p, 0.0) <= 0 for p in out_players):
        return TransitionScore(category=CATEGORY_NO_POSITIVE_B)
    if any(snap_support(history.support.get(p, 0.0)) < N_MIN for p in out_players):
        return TransitionScore(category=CATEGORY_THIN_SUPPORT)
    if sums is None:
        sums = share_sums(history)
    per_leaver: list[dict[int, float]] = []
    for leaver in out_players:
        share = substitution_shares(
            leaver,
            baseline_minutes=baseline[leaver],
            receivers=eligible,
            history=history,
            sums=sums,
        )
        if share is None:
            return TransitionScore(category=CATEGORY_UNDEFINED_SHARE)
        per_leaver.append(share)
    target_value = 1.0 / len(entrants)
    entrant_set = set(entrants)
    baseline_total = math.fsum(baseline[p] for p in eligible)
    candidate_errors: list[float] = []
    proportional_errors: list[float] = []
    for receiver in eligible:
        candidate = math.fsum(s[receiver] for s in per_leaver) / len(per_leaver)
        proportional = baseline[receiver] / baseline_total
        target = target_value if receiver in entrant_set else 0.0
        candidate_errors.append(abs(candidate - target))
        proportional_errors.append(abs(proportional - target))
    return TransitionScore(
        category=CATEGORY_ACTIVE,
        candidate_mae=math.fsum(candidate_errors) / len(eligible),
        proportional_mae=math.fsum(proportional_errors) / len(eligible),
        vacancy_mean=math.fsum(baseline[p] for p in out_players) / len(out_players),
        time_bin=time_remaining_bin(period, start_elapsed_ms),
    )


@dataclass
class BoxIndex002:
    """Positive-minutes regular-season box lookups for dev baselines/tiers."""

    by_season_team: dict[tuple[int, str], list[BoxGame]] = field(default_factory=dict)
    by_team: dict[str, list[BoxGame]] = field(default_factory=dict)
    appearances: dict[int, list[tuple[date, str]]] = field(default_factory=dict)
    appearance_days: dict[int, list[date]] = field(default_factory=dict)

    @classmethod
    def build(cls, box_games: Sequence[BoxGame]) -> BoxIndex002:
        index = cls()
        for game in sorted(box_games, key=lambda g: (g.game_date, g.game_id)):
            index.by_season_team.setdefault((game.season_start, game.team_id), []).append(game)
            index.by_team.setdefault(game.team_id, []).append(game)
            for player in game.minutes:
                index.appearances.setdefault(player, []).append((game.game_date, game.team_id))
        index.appearance_days = {
            player: [d for d, _ in rows] for player, rows in index.appearances.items()
        }
        return index

    def last_team(self, player: int, day: date) -> str | None:
        rows = self.appearances.get(player, [])
        pos = bisect_left(self.appearance_days.get(player, []), day)
        return rows[pos - 1][1] if pos else None

    def dev_baseline(self, *, season_start: int, team: str, day: date) -> dict[int, float]:
        selected = [
            g for g in self.by_season_team.get((season_start, team), []) if g.game_date < day
        ][-10:]
        if not selected:
            selected = [
                g
                for g in self.by_season_team.get((season_start - 1, team), [])
                if g.game_date < day
            ][-10:]
        if not selected:
            return {}
        totals: dict[int, float] = defaultdict(float)
        for game in selected:
            for player, minutes in game.minutes.items():
                totals[player] += minutes
        kept = {
            player: total / len(selected)
            for player, total in totals.items()
            if total > 0 and self.last_team(player, day) == team
        }
        total = math.fsum(kept.values())
        if total <= 0:
            return {}
        return {player: value * BUDGET / total for player, value in kept.items()}

    def historical_bbar(self, *, team: str, day: date) -> dict[int, float]:
        start = day - timedelta(days=HISTORY_DAYS)
        window = [g for g in self.by_team.get(team, []) if start <= g.game_date < day]
        if not window:
            return {}
        totals: dict[int, float] = defaultdict(float)
        for game in window:
            for player, minutes in game.minutes.items():
                totals[player] += minutes
        return {player: total / len(window) for player, total in totals.items() if total > 0}


def _transition_team(transition: DirectTransition, game: CohortGame) -> str:
    return game.home_team_id if transition.side == "home" else game.away_team_id


def game_contributions(
    game: CohortGame, transitions: Sequence[DirectTransition]
) -> tuple[tuple[int, int, float], ...]:
    """Fractional ``(x, r, 1/k)`` pair contributions of one team's transitions."""
    return tuple(
        (leaver, receiver, 1.0 / len(t.in_players))
        for t in transitions
        if len(t.out_players) == len(t.in_players) and t.out_players
        for leaver in t.out_players
        for receiver in t.in_players
    )


def window_contributions(
    history_games: Sequence[CohortGame],
    *,
    team: str,
    dev_date: date,
) -> list[tuple[int, int, float]]:
    """``(x, r, 1/k)`` contributions admissible for ``dev_date`` (pure).

    A game contributes only when ``game_date`` is in
    ``[dev_date - 365d, dev_date)`` *and* ``observed_date < dev_date``; a
    later game can therefore never change an earlier snapshot (leakage test).
    """
    contributions: list[tuple[int, int, float]] = []
    start = dev_date - timedelta(days=HISTORY_DAYS)
    for game in history_games:
        if not (start <= game.game_date < dev_date and game.observed_date < dev_date):
            continue
        team_transitions = [
            t for t in direct_transitions(game.stints) if _transition_team(t, game) == team
        ]
        contributions.extend(game_contributions(game, team_transitions))
    return contributions


def snapshot_history(
    contributions: Sequence[tuple[int, int, float]],
    bbar: Mapping[int, float],
) -> DirectHistory:
    """Build a ``DirectHistory`` from window contributions and ``b_bar``."""
    weights: dict[tuple[int, int], float] = defaultdict(float)
    raw_support: dict[int, float] = defaultdict(float)
    leavers: set[int] = set()
    for leaver, receiver, weight in contributions:
        weights[leaver, receiver] += weight
        raw_support[leaver] += weight
        leavers.add(leaver)
    support = {player: snap_support(value) for player, value in raw_support.items()}
    return DirectHistory(
        weights=dict(weights),
        support=support,
        historical_tier={
            player: tier_for_minutes(float(bbar.get(player, 0.0))) for player in leavers
        },
        has_source=True,
    )


@dataclass(frozen=True)
class _DatedContribs:
    game_date: date
    observed_date: date
    contribs: tuple[tuple[int, int, float], ...]


class HistoryWindow:
    """Incremental 365-day window equivalent to ``window_contributions``."""

    def __init__(self, dated: Sequence[_DatedContribs]) -> None:
        self._dated = sorted(dated, key=lambda item: (item.game_date, item.observed_date))
        self._pointer = 0
        self._pending: list[_DatedContribs] = []
        self._active: list[_DatedContribs] = []
        self.weights: dict[tuple[int, int], float] = defaultdict(float)
        self._last_day: date | None = None

    def snapshot(self, day: date) -> dict[tuple[int, int], float]:
        if self._last_day is not None and day < self._last_day:
            raise ValueError(
                "history window days must be non-decreasing; refusing to reuse future rows"
            )
        self._last_day = day
        while self._pointer < len(self._dated) and self._dated[self._pointer].game_date < day:
            self._pending.append(self._dated[self._pointer])
            self._pointer += 1
        still_pending: list[_DatedContribs] = []
        for item in self._pending:
            if item.observed_date < day:
                self._active.append(item)
                for leaver, receiver, weight in item.contribs:
                    self.weights[leaver, receiver] += weight
            else:
                still_pending.append(item)
        self._pending = still_pending
        start = day - timedelta(days=HISTORY_DAYS)
        kept: list[_DatedContribs] = []
        for item in self._active:
            if item.game_date < start:
                for leaver, receiver, weight in item.contribs:
                    remaining = self.weights[(leaver, receiver)] - weight
                    if remaining > 1e-12:
                        self.weights[(leaver, receiver)] = remaining
                    else:
                        del self.weights[(leaver, receiver)]
            else:
                kept.append(item)
        self._active = kept
        return dict(self.weights)


class BoxWindow:
    """Incremental 365-day ``b_bar`` window for one team."""

    def __init__(self, games: Sequence[BoxGame]) -> None:
        self._games = sorted(games, key=lambda g: (g.game_date, g.game_id))
        self._pointer = 0
        self._active: list[BoxGame] = []
        self._totals: dict[int, float] = defaultdict(float)
        self._last_day: date | None = None

    def snapshot(self, day: date) -> dict[int, float]:
        if self._last_day is not None and day < self._last_day:
            raise ValueError(
                "history window days must be non-decreasing; refusing to reuse future rows"
            )
        self._last_day = day
        while self._pointer < len(self._games) and self._games[self._pointer].game_date < day:
            game = self._games[self._pointer]
            self._active.append(game)
            for player, minutes in game.minutes.items():
                self._totals[player] += minutes
            self._pointer += 1
        start = day - timedelta(days=HISTORY_DAYS)
        kept: list[BoxGame] = []
        for game in self._active:
            if game.game_date < start:
                for player, minutes in game.minutes.items():
                    remaining = self._totals[player] - minutes
                    if remaining > 1e-9:
                        self._totals[player] = remaining
                    else:
                        del self._totals[player]
            else:
                kept.append(game)
        self._active = kept
        if not kept:
            return {}
        return {player: total / len(kept) for player, total in self._totals.items() if total > 0}


# --- Screen driver ------------------------------------------------------------------


@dataclass
class _Slice:
    n: int = 0
    candidate: float = 0.0
    proportional: float = 0.0

    def add(self, candidate: float, proportional: float) -> None:
        self.n += 1
        self.candidate += candidate
        self.proportional += proportional

    def render(self) -> dict[str, Any]:
        if self.n == 0:
            return {"n": 0, "candidate_mae": None, "proportional_mae": None, "delta": None}
        cand = self.candidate / self.n
        prop = self.proportional / self.n
        return {
            "n": self.n,
            "candidate_mae": cand,
            "proportional_mae": prop,
            "delta": cand - prop,
        }


def run_screen(data_root: Path) -> dict[str, Any]:
    loaded = load_cohort(data_root)
    box_games, box_pins = load_box_games(data_root)
    pins = {**loaded.pins, **box_pins}
    box = BoxIndex002.build(box_games)
    games = loaded.games
    if not games:
        raise ValueError("no eligible ledger games loaded")
    burn_in_start = min(g.game_date for g in games) + timedelta(days=HISTORY_DAYS)
    teams = sorted({g.home_team_id for g in games} | {g.away_team_id for g in games})
    counters: dict[str, int] = defaultdict(int)
    by_season: dict[int, dict[str, Any]] = {
        s: {"games": 0, "counters": defaultdict(int)} for s in DEV_SEASONS
    }
    for game in games:
        if game.season_start in by_season:
            by_season[game.season_start]["games"] += 1
    active_records: list[tuple[int, str, str, float, float]] = []
    transitions_by_game = {g.game_id: direct_transitions(g.stints) for g in games}

    def bump(season_start: int, key: str) -> None:
        counters[key] += 1
        by_season[season_start]["counters"][key] += 1

    for team in teams:
        team_games = [g for g in games if g.home_team_id == team or g.away_team_id == team]
        dated: list[_DatedContribs] = []
        team_transitions: dict[str, list[DirectTransition]] = {}
        for game in team_games:
            rows = [
                t for t in transitions_by_game[game.game_id] if _transition_team(t, game) == team
            ]
            team_transitions[game.game_id] = rows
            dated.append(
                _DatedContribs(
                    game_date=game.game_date,
                    observed_date=game.observed_date,
                    contribs=game_contributions(game, rows),
                )
            )
        window = HistoryWindow(dated)
        box_window = BoxWindow(box.by_team.get(team, []))
        dev_by_day: dict[date, list[CohortGame]] = defaultdict(list)
        for game in team_games:
            if game.season_start in DEV_SEASONS:
                dev_by_day[game.game_date].append(game)
        for day in sorted(dev_by_day):
            weights = window.snapshot(day)
            bbar = box_window.snapshot(day)
            if day < burn_in_start:
                for game in dev_by_day[day]:
                    for transition in team_transitions[game.game_id]:
                        if len(transition.out_players) == len(transition.in_players) and (
                            transition.out_players
                        ):
                            bump(game.season_start, "excluded_burn_in")
                continue
            raw_support: dict[int, float] = defaultdict(float)
            for (leaver, _receiver), weight in weights.items():
                raw_support[leaver] += weight
            support = {player: snap_support(value) for player, value in raw_support.items()}
            history = DirectHistory(
                weights=weights,
                support=support,
                historical_tier={
                    player: tier_for_minutes(float(bbar.get(player, 0.0))) for player in support
                },
                has_source=True,
            )
            sums = share_sums(history)
            for game in dev_by_day[day]:
                baseline = box.dev_baseline(season_start=game.season_start, team=team, day=day)
                for transition in team_transitions[game.game_id]:
                    if len(transition.out_players) != len(transition.in_players) or (
                        not transition.out_players
                    ):
                        bump(game.season_start, "malformed_transitions")
                        continue
                    bump(game.season_start, "all_direct_transitions")
                    score = evaluate_transition(
                        out_players=transition.out_players,
                        in_players=transition.in_players,
                        pre_lineup=transition.pre_lineup,
                        baseline=baseline,
                        history=history,
                        period=transition.period,
                        start_elapsed_ms=transition.start_elapsed_ms,
                        sums=sums,
                    )
                    bump(game.season_start, score.category)
                    if score.category == CATEGORY_ACTIVE:
                        assert score.candidate_mae is not None
                        assert score.proportional_mae is not None
                        assert score.vacancy_mean is not None and score.time_bin is not None
                        active_records.append(
                            (
                                game.season_start,
                                vacancy_bin(score.vacancy_mean),
                                score.time_bin,
                                score.candidate_mae,
                                score.proportional_mae,
                            )
                        )

    def slice_from(predicate: Any) -> dict[str, Any]:
        sl = _Slice()
        for season_start, vac_bin, time_bin, cand, prop in active_records:
            if predicate(season_start, vac_bin, time_bin):
                sl.add(cand, prop)
        return sl.render()

    overall = slice_from(lambda *_: True)
    active_n = int(overall["n"])
    all_n = int(counters["all_direct_transitions"])
    active_fraction = (active_n / all_n) if all_n else 0.0
    delta = overall["delta"]
    gate_pass = bool(all_n and isinstance(delta, float) and delta < 0 and active_fraction >= 0.5)
    summary: dict[str, Any] = {
        "issue": 543,
        "protocol": "docs/research/m12-minutes-protocol.md §5 (predeclared: recompute "
        "q,u,s entirely on E; every x in Out requires positive dev b; no retuning)",
        "cohort": {
            "dev_seasons": [_label(s) for s in DEV_SEASONS],
            "history_seasons_loaded": [
                _label(s) for s in sorted(set(HISTORY_SEASONS) | set(DEV_SEASONS))
            ],
            "games_by_season": {_label(s): by_season[s]["games"] for s in DEV_SEASONS},
            "burn_in_start": burn_in_start.isoformat(),
            "earliest_history_game_date": min(g.game_date for g in games).isoformat(),
            "proxy_clock": "game_date in [d-365d, d) and observed_date < d (retrospective only)",
        },
        "pins": dict(sorted(pins.items())),
        "denominators": {
            "pooled": dict(sorted(counters.items())),
            "active_fraction": active_fraction,
        },
        "by_season": {
            _label(s): {
                "counters": dict(sorted(by_season[s]["counters"].items())),
                "overall": slice_from(lambda ss, _v, _t, s=s: ss == s),
                "vacancy": {
                    b: slice_from(lambda ss, v, _t, s=s, b=b: ss == s and v == b)
                    for b in VACANCY_BINS
                },
                "time_remaining": {
                    b: slice_from(lambda ss, _v, t, s=s, b=b: ss == s and t == b) for b in TIME_BINS
                },
            }
            for s in DEV_SEASONS
        },
        "overall": overall,
        "vacancy_size_and_role": {
            b: slice_from(lambda _s, v, _t, b=b: v == b) for b in VACANCY_BINS
        },
        "time_remaining": {b: slice_from(lambda _s, _v, t, b=b: t == b) for b in TIME_BINS},
        "gate": {
            "candidate_minus_proportional_mae": delta,
            "delta_negative": bool(isinstance(delta, float) and delta < 0),
            "active_fraction": active_fraction,
            "active_fraction_at_least_half": active_fraction >= 0.5,
            "pass": gate_pass,
        },
    }
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    summary = run_screen(args.data_root)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"output": str(args.output), "gate": summary["gate"]}, sort_keys=True))


if __name__ == "__main__":
    main()
