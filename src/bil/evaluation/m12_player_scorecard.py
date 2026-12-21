"""Player scorecard for M12 rating arms: later possessions with actual lineups (#768).

For each arm, a possession is predicted from the as-of offence and defence sums of the ten
players on the floor plus shared possession context. The two signal coefficients, level
and context coefficients are fit on strictly earlier seasons. Because the lineups are the
realized ones, this diagnoses ratings; it is not a pregame forecast.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np

from bil.evaluation.m11 import possession_ratings
from bil.evaluation.m11_inputs import load_rows
from bil.evaluation.m11_ratings import RatingAdapter, checked_snapshot
from bil.evaluation.sub13_consensus_eval import _load_m11_adapters
from bil.evaluation.sub13_development import write
from bil.models import m12_direct_margin_v2 as v2
from bil.models.rapm.multiseason import Rows

SEASONS = (2021, 2022, 2023, 2024, 2025)
SCORED = SEASONS[1:]
ROLE_CHANGE_MINUTES = 8.0
STABILITY_MINUTES = 500.0
# A subgroup needs at least this many of the ten players on the floor.
SUBGROUP_PLAYERS = {"rookie": 2, "moved": 5, "role_change": 3, "young": 4, "old": 2}


@dataclass(frozen=True)
class Panel:
    """Regular-season possessions and the subgroup flags shared by every arm."""

    rows: Rows
    selected: np.ndarray
    season: np.ndarray
    week: np.ndarray
    flags: dict[str, np.ndarray]
    season_minutes: dict[tuple[int, int], float]
    last_day: dict[int, date]


def _player_history(
    data: Path,
) -> tuple[dict[tuple[str, int], tuple[str, float, float | None]], dict[tuple[int, int], float]]:
    """As-of state per (game, player): team, season-to-date and prior-season minutes."""
    _, logs, _ = v2.load_extended_games_and_logs(data, list(range(2012, SEASONS[-1] + 1)))
    totals: dict[tuple[int, int], list[float]] = {}
    state: dict[tuple[str, int], tuple[str, float, float | None]] = {}
    first_team: dict[tuple[int, int], str] = {}
    last_team: dict[tuple[int, int], str] = {}
    for season in sorted(logs):
        ordered = sorted(
            (
                line
                for line in logs[season]
                if line.game_id.startswith("002") and line.minutes_ms > 0
            ),
            key=lambda line: (line.game_date, line.game_id),
        )
        for line in ordered:
            player, minutes = int(line.player_id), line.minutes_ms / 60000.0
            total, games = totals.get((season, player), [0.0, 0.0])
            previous = totals.get((season - 1, player))
            prior = previous[0] / previous[1] if previous else None
            state[line.game_id, player] = (
                line.team_id,
                total / games if games else float("nan"),
                prior,
            )
            totals[season, player] = [total + minutes, games + 1]
            first_team.setdefault((season, player), line.team_id)
            last_team[season, player] = line.team_id
    season_minutes = {key: value[0] for key, value in totals.items()}
    return state, season_minutes


def build_panel(data: Path) -> Panel:
    with TemporaryDirectory() as temp:
        rows = load_rows(data / "processed", list(SEASONS), Path(temp))
    selected = np.flatnonzero(~rows.playoff)
    state, season_minutes = _player_history(data)
    debut: dict[int, int] = {}
    for season, player in sorted(season_minutes):
        debut.setdefault(player, season)
    last_team: dict[tuple[int, int], str] = {}
    for (game, player), (team, _, _) in sorted(state.items()):
        last_team[int("20" + game[3:5]), player] = team

    n = selected.size
    flags = {name: np.zeros(n, dtype=bool) for name in ("new_lineup", *SUBGROUP_PLAYERS)}
    ages = _ages(data)
    seen: set[tuple[int, tuple[int, ...]]] = set()
    pending: list[tuple[int, tuple[int, ...]]] = []
    current_day = -1
    order = np.argsort(rows.day[selected], kind="stable")
    for i in order.tolist():
        at = selected[i]
        season, day = int(rows.season[at]), int(rows.day[at])
        if day != current_day:
            # A lineup counts as seen only from the next day on.
            seen.update(pending)
            pending, current_day = [], day
        game = rows.game_ids[rows.game[at]]
        count = dict.fromkeys(SUBGROUP_PLAYERS, 0)
        for unit in (rows.offense[at], rows.defense[at]):
            key = (season, tuple(sorted(unit.tolist())))
            if key not in seen:
                flags["new_lineup"][i] = True
                pending.append(key)
            for player in unit.tolist():
                if debut.get(player, season) == season and season > min(SEASONS):
                    count["rookie"] += 1
                age = ages.get((season, player))
                if age is not None:
                    count["young"] += age < 23
                    count["old"] += age >= 33
                entry = state.get((game, player))
                if entry is None:
                    continue
                team, now, prior = entry
                previous = last_team.get((season - 1, player))
                count["moved"] += previous is not None and previous != team
                if prior is not None:
                    count["role_change"] += abs(now - prior) >= ROLE_CHANGE_MINUTES
        for name, needed in SUBGROUP_PLAYERS.items():
            flags[name][i] = count[name] >= needed
    season_of = rows.season[selected]
    day_of = rows.day[selected]
    last_day = {s: date.fromordinal(int(day_of[season_of == s].max())) for s in SEASONS}
    return Panel(
        rows,
        selected,
        season_of,
        day_of - (day_of + 6) % 7,  # Monday of the ISO week
        flags,
        season_minutes,
        last_day,
    )


def _ages(data: Path) -> dict[tuple[int, int], float]:
    """Age on 1 January of each season, from the static birthdate capture."""
    import duckdb

    path = data / "processed/player-age-v2-2026-11-29/player_age.parquet"
    with duckdb.connect() as db:
        db.read_parquet(str(path)).create_view("ages")
        rows = db.execute(
            "SELECT player_id, birth_date FROM ages WHERE birth_date IS NOT NULL"
        ).fetchall()
    return {
        (season, int(player)): (date(season + 1, 1, 1) - born).days / 365.25
        for player, born in rows
        for season in SEASONS
    }


def squared_errors(panel: Panel, offense: np.ndarray, defense: np.ndarray) -> np.ndarray:
    """Walk-forward squared error per scored possession; NaN for the warm-up season."""
    y = panel.rows.y[panel.selected]
    x = np.column_stack(
        [np.ones(panel.selected.size), offense, defense, panel.rows.context[panel.selected]]
    )
    out = np.full(y.shape, np.nan)
    for season in SCORED:
        train, test = panel.season < season, panel.season == season
        gram = x[train].T @ x[train]
        penalty = 1e-6 * np.eye(x.shape[1])
        beta = np.linalg.solve(gram + penalty, x[train].T @ y[train])
        out[test] = (y[test] - x[test] @ beta) ** 2
    return out


def paired_weeks(
    a: np.ndarray, b: np.ndarray, week: np.ndarray, *, draws: int = 10000, seed: int = 535
) -> dict[str, Any]:
    """Week-clustered bootstrap of the possession RMSE difference ``a - b``."""
    _, index = np.unique(week, return_inverse=True)
    totals = np.stack(
        [np.bincount(index, a), np.bincount(index, b), np.bincount(index).astype(float)]
    )
    sample = np.random.default_rng(seed).integers(0, totals.shape[1], (draws, totals.shape[1]))
    sa, sb, count = (row[sample].sum(axis=1) for row in totals)
    difference = np.sqrt(sa / count) - np.sqrt(sb / count)
    return {
        "delta_rmse": float(np.sqrt(a.mean()) - np.sqrt(b.mean())),
        "ci95": np.quantile(difference, [0.025, 0.975]).tolist(),
        "n": int(a.size),
        "clusters": int(totals.shape[1]),
    }


def stability(panel: Panel, adapter: RatingAdapter) -> dict[str, float]:
    """Correlation of consecutive season-end ratings among 500-minute players."""
    ratings = {}
    for season in SEASONS:
        snap = checked_snapshot(adapter, season, panel.last_day[season])
        ratings[season] = dict(
            zip(snap.player_id.tolist(), snap.total_impact.tolist(), strict=True)
        )
    pairs = [
        (ratings[s - 1][p], value)
        for s in SEASONS[1:]
        for p, value in ratings[s].items()
        if p in ratings[s - 1]
        and panel.season_minutes.get((s, p), 0) >= STABILITY_MINUTES
        and panel.season_minutes.get((s - 1, p), 0) >= STABILITY_MINUTES
    ]
    values = np.asarray(pairs, dtype=np.float64)
    matrix = np.asarray(np.corrcoef(values[:, 0], values[:, 1]), dtype=np.float64)
    return {"correlation": float(matrix[0, 1]), "pairs": len(pairs)}


def score(
    panel: Panel,
    adapters: Mapping[str, RatingAdapter],
    contrasts: Sequence[tuple[str, str]] = (),
) -> dict[str, Any]:
    scored = np.isin(panel.season, SCORED)
    zero = np.zeros(panel.selected.size)
    errors = {"context_only": squared_errors(panel, zero, zero)}
    arms: dict[str, Any] = {}
    for name, adapter in adapters.items():
        signals = possession_ratings(panel.rows, panel.selected, adapter)
        offense, defense = signals.offense_signal, signals.defense_signal
        errors[name] = squared_errors(panel, offense, defense)
        arms[name] = {
            "offense_only_rmse": float(
                np.sqrt(np.mean(squared_errors(panel, offense, zero)[scored]))
            ),
            "defense_only_rmse": float(
                np.sqrt(np.mean(squared_errors(panel, zero, defense)[scored]))
            ),
            "missing_slot_share": float(
                (signals.fallback_offense[scored].mean() + signals.fallback_defense[scored].mean())
                / 2
            ),
            "stability": stability(panel, adapter),
        }
    masks = {"all": scored}
    masks |= {str(s): panel.season == s for s in SCORED}
    masks |= {name: scored & flag for name, flag in panel.flags.items()}
    for name, se in errors.items():
        arms.setdefault(name, {})["rmse"] = {
            k: float(np.sqrt(se[m].mean())) for k, m in masks.items() if m.any()
        }
    paired = {
        f"{a}_minus_{b}": {
            k: paired_weeks(errors[a][m], errors[b][m], panel.week[m])
            for k, m in masks.items()
            if m.any()
        }
        for a, b in contrasts
    }
    return {
        "scored_seasons": list(SCORED),
        "possessions": {k: int(m.sum()) for k, m in masks.items()},
        "arms": arms,
        "paired": paired,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("data", "fixture", "output"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    args = parser.parse_args(argv)
    panel = build_panel(args.data)
    adapters = _load_m11_adapters(args.data, args.fixture, SEASONS)
    contrasts = [(name, "context_only") for name in adapters]
    record = {"issue": 768, "tier": "retrospective_exposed", **score(panel, adapters, contrasts)}
    write(args.output, record)
    print(json.dumps({k: v["rmse"]["all"] for k, v in record["arms"].items()}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
