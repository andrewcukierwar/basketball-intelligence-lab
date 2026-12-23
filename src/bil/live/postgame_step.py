"""#794's hindsight for the export and the website, never an input to a forecast (#865, #797).

It runs as its own program and no other module may import it, so the forecasting code cannot
reach the descriptive one. ``tests/test_m12_actual.py`` checks that.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]

from bil.data import season_extension as extension
from bil.evaluation import m12_actual as actual
from bil.evaluation import m12_live as live
from bil.evaluation import m12_live_season
from bil.evaluation import m12_live_states as states
from bil.evaluation import m12_pure_families as pure
from bil.evaluation.sub13_development import write
from bil.live import steps
from bil.models.m12_game_attribution import BUCKETS, COMPONENTS, GameAttribution, WinModel

#: #796's selected live model as #794 used it for the last week of 2025-26 (run2/live.npz,
#: SHA-256 a123c3c2...). It is refitted when a finished season is added, not nightly.
BETA = (
    -0.27529348729939, -7.270815717538444, 4.024605923558519, 0.10685952049516395,
    -0.8760971638438629, 12.775083177306692, -2.1968238259519355, 0.5602540235979351,
    -0.22645595198456403, -0.027453224492923034, 0.03575699333275394,
)  # fmt: skip
VARIANCE = (
    3.1693300687659196, 3.40397969338373, 4.437902259770172, 7.076115978704286,
    10.67890506589414, 15.619235234928802, 22.80813049852251, 34.87552330729258,
    50.9483662745856, 73.15226137321419, 98.8578374792405, 128.8593043277628, 165.25870881002857,
)  # fmt: skip


def impact(c: steps.Config, a: argparse.Namespace) -> dict[str, Any]:
    """What players' minutes were worth so far this season."""
    folder = steps.enter(a)
    weeks = pure.load_suite(a.folder / "suite.pkl").weeks
    slim = [w[:5] for w in weeks if w[0] < a.day]
    made = actual.season_impact(folder / extension.PANEL_CACHE, slim, extension.YEAR)
    rows = [actual.postgame(r) for r in made["players"]]
    write(a.folder / "impact.json", {
        "players": rows, "checks": made["checks"], "prior_day": made["prior_day"],
    })  # fmt: skip
    return dict(made["checks"])


def bonuses(rows: Sequence[tuple[float, ...]]) -> dict[int, float]:
    """#796's bonus input before each possession: who shoots on the next foul, times the clock."""
    s = dict(zip(states.STATE[1:], np.array(rows).T, strict=True))
    length = np.where(s["period"] <= 4, 720.0, 300.0)
    quarter = (s["left"] - 720.0 * np.maximum(4 - s["period"], 0)) / length
    limit = np.where(s["period"] <= 4, states.BONUS, states.BONUS_OVERTIME)
    shoots = [
        (s[f"{side}_fouls"] >= limit) | (s[f"{side}_late_fouls"] >= states.BONUS_LATE)
        for side in ("away", "home")
    ]
    value = (shoots[0].astype(float) - shoots[1]) * quarter
    return dict(zip(s["seq"].astype(int).tolist(), value.tolist(), strict=True))


def checks(games: Sequence[GameAttribution], attempts: Sequence[Any]) -> dict[str, float]:
    """#794's accounting checks. Early in a season there may be nothing to check yet."""
    if not games:
        return {}
    made = {
        "largest_points_gap": max(abs(g.total(0) - g.margin) for g in games),
        "largest_win_gap": max(abs(g.total(1) - np.copysign(0.5, g.margin)) for g in games),
        "unallocated_points": np.mean([abs(sum(g.buckets[b][0] for b in BUCKETS)) for g in games]),
    }
    if len(attempts) >= 10:  # the calibration table has ten rows
        made["largest_calibration_gap"] = max(abs(a - b) for a, b in actual.calibration(attempts))
    return {k: float(v) for k, v in made.items()}


def save(rows: Sequence[Mapping[str, Any]], path: Path) -> None:
    """The columns are the same when there is no row yet."""
    columns = {"player_id": pa.int64(), "game_id": pa.string()} | {
        f"postgame_{w}_{n}": pa.float64()
        for w in ("points", "wpa") for n in ("total", *COMPONENTS)
    }  # fmt: skip
    empty = pa.schema(list(columns.items()))
    pq.write_table(pa.Table.from_pylist(list(rows), None if rows else empty), path)


def attribution(c: steps.Config, a: argparse.Namespace) -> dict[str, Any]:
    """Points and win probability credited to each player in every usable finished game."""
    folder = steps.enter(a)
    data, panel = folder / "data", folder / extension.PANEL_CACHE
    made = json.loads((a.folder / "joint.json").read_text()) | json.loads((a.folder / "v10.json").read_text())  # noqa: E501  # fmt: skip
    pregame: Mapping[str, Sequence[float]] = made[c.model]
    tables = states.read_tables(states.build_root(data, panel, extension.YEAR))
    done = [
        g for g in m12_live_season.load(a.folder / "shared.pkl").pool
        if g.season == extension.YEAR and g.day < a.day
    ]  # fmt: skip
    homes, models, bonus = {}, {}, {}
    for g in done:
        n = g.game_id_str
        if n not in tables["event"] or n not in tables["stint"]:
            continue
        homes[n] = (g.home_team, g.away_team, int(g.margin))
        models[n] = WinModel(BETA, VARIANCE, live.EDGES.tolist(), pregame[str(g.game_id)][0])
        rows, _, _ = states.game_states(
            g.home_team, tables["event"][n], tables["event_actor"].get(n, []),
            tables["possession"][n], tables["stint"][n], dict(tables["lineup"][n]),
        )  # fmt: skip
        bonus[n] = bonuses(rows)
    games, attempts, audit = actual.season_games(data, panel, extension.YEAR, homes, models, bonus)
    named = [actual.postgame(r) for g in games for r in actual.player_rows(g, extension.YEAR)]
    save(named, a.folder / "attribution.parquet")
    return {
        "finished": len(done), **{k: audit[k] for k in ("games", "shots", "unlocated_shots")},
        **checks(games, attempts),
    }  # fmt: skip


if __name__ == "__main__":
    raise SystemExit(steps.main(known={
        "impact": (impact, ("impact.json",)),
        "attribution": (attribution, ("attribution.parquet",)),
    }))  # fmt: skip
