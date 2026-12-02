"""Availability-aware pregame minutes benchmark scorer (#170, ADR-0051).

Evaluates ``GameForecast`` outputs produced by ``bil.models.availability_minutes.forecast_minutes``
against realized postgame box-score minutes, reporting:
* Team-level and game-level coverage (``availability``, ``availability_with_unmatched``,
  unmatched player counts/rates, fallback counts).
* Player-level minutes MAE and RMSE (candidate vs. naive 10-game rolling baseline) over the
  union of projected and realized players on every team-game.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from bil.models.availability_minutes import GameForecast


@dataclass(frozen=True)
class TeamMinutesScore:
    game_id: str
    team_id: str
    coverage: str
    players_evaluated: int
    unmatched_players: int
    baseline_mae: float
    candidate_mae: float
    baseline_rmse: float
    candidate_rmse: float


def score_team_minutes(
    game_id: str,
    team_id: str,
    *,
    baseline: Mapping[int, float],
    candidate: Mapping[int, float],
    actual: Mapping[int, float],
    coverage: str,
    unmatched_players: int = 0,
) -> TeamMinutesScore:
    """Compute player-level minutes MAE and RMSE on the union of projected and realized players."""
    players = sorted(set(baseline) | set(candidate) | set(actual))
    if not players:
        return TeamMinutesScore(
            game_id, team_id, coverage, 0, unmatched_players, 0.0, 0.0, 0.0, 0.0
        )
    b_abs = [abs(baseline.get(p, 0.0) - actual.get(p, 0.0)) for p in players]
    c_abs = [abs(candidate.get(p, 0.0) - actual.get(p, 0.0)) for p in players]
    b_sq = [(baseline.get(p, 0.0) - actual.get(p, 0.0)) ** 2 for p in players]
    c_sq = [(candidate.get(p, 0.0) - actual.get(p, 0.0)) ** 2 for p in players]
    n = len(players)
    return TeamMinutesScore(
        game_id=game_id,
        team_id=team_id,
        coverage=coverage,
        players_evaluated=n,
        unmatched_players=unmatched_players,
        baseline_mae=math.fsum(b_abs) / n,
        candidate_mae=math.fsum(c_abs) / n,
        baseline_rmse=math.sqrt(math.fsum(b_sq) / n),
        candidate_rmse=math.sqrt(math.fsum(c_sq) / n),
    )


def benchmark_forecasts(
    forecasts: Sequence[GameForecast],
    actual_minutes: Mapping[tuple[str, str], Mapping[int, float]],
) -> dict[str, Any]:
    """Aggregate coverage and minutes accuracy across a cohort of frozen ``GameForecast``s."""
    usable_labels = {"availability", "availability_with_unmatched"}
    team_scores: list[TeamMinutesScore] = []
    coverage_counts: dict[str, int] = {}
    both_teams_usable = 0
    total_unmatched_players = 0
    total_player_rows = 0

    b_abs_all: list[float] = []
    c_abs_all: list[float] = []
    b_sq_all: list[float] = []
    c_sq_all: list[float] = []
    ub_abs: list[float] = []
    uc_abs: list[float] = []

    for fc in forecasts:
        usable_in_game = 0
        for tid, tf in fc.teams.items():
            coverage_counts[tf.coverage] = coverage_counts.get(tf.coverage, 0) + 1
            is_usable = tf.coverage in usable_labels
            if is_usable:
                usable_in_game += 1
            total_unmatched_players += len(tf.unmatched_players)
            actual = actual_minutes.get((fc.game_id, tid))
            if actual is None:
                continue
            sc = score_team_minutes(
                fc.game_id,
                tid,
                baseline=tf.baseline,
                candidate=tf.candidate,
                actual=actual,
                coverage=tf.coverage,
                unmatched_players=len(tf.unmatched_players),
            )
            team_scores.append(sc)
            players = sorted(set(tf.baseline) | set(tf.candidate) | set(actual))
            total_player_rows += len(players)
            for p in players:
                act = actual.get(p, 0.0)
                b_err = tf.baseline.get(p, 0.0) - act
                c_err = tf.candidate.get(p, 0.0) - act
                b_abs_all.append(abs(b_err))
                c_abs_all.append(abs(c_err))
                b_sq_all.append(b_err * b_err)
                c_sq_all.append(c_err * c_err)
                if is_usable:
                    ub_abs.append(abs(b_err))
                    uc_abs.append(abs(c_err))
        if usable_in_game == 2:
            both_teams_usable += 1

    n_games = len(forecasts)
    n_obs = len(b_abs_all)
    n_usable = len(ub_abs)
    b_mae = math.fsum(b_abs_all) / n_obs if n_obs else None
    c_mae = math.fsum(c_abs_all) / n_obs if n_obs else None
    b_rmse = math.sqrt(math.fsum(b_sq_all) / n_obs) if n_obs else None
    c_rmse = math.sqrt(math.fsum(c_sq_all) / n_obs) if n_obs else None
    ub_mae = math.fsum(ub_abs) / n_usable if n_usable else None
    uc_mae = math.fsum(uc_abs) / n_usable if n_usable else None

    return {
        "games": n_games,
        "both_teams_usable_games": both_teams_usable,
        "both_teams_usable_rate": both_teams_usable / n_games if n_games else 0.0,
        "coverage_counts": coverage_counts,
        "total_unmatched_report_players": total_unmatched_players,
        "scored_team_games": len(team_scores),
        "scored_player_rows": total_player_rows,
        "baseline_mae": b_mae,
        "candidate_mae": c_mae,
        "delta_mae": (c_mae - b_mae) if (b_mae is not None and c_mae is not None) else None,
        "baseline_rmse": b_rmse,
        "candidate_rmse": c_rmse,
        "delta_rmse": (c_rmse - b_rmse) if (b_rmse is not None and c_rmse is not None) else None,
        "usable_baseline_mae": ub_mae,
        "usable_candidate_mae": uc_mae,
        "usable_delta_mae": (uc_mae - ub_mae)
        if (ub_mae is not None and uc_mae is not None)
        else None,
    }
