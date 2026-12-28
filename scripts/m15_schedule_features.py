"""Travel direction, body clock and schedule density as extra inputs of the APEX head (#1003).

Arrivals are assumed, not known: a team flies right after its last game, and the body clock moves
one hour a day towards local time. The pinned runner is used as it is; its design is captured.
Run: ``python scripts/m15_schedule_features.py REFRESH_ROOT [OUT.json]``.
"""

from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch
from zoneinfo import ZoneInfo

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]

from bil.models.apex import runner
from bil.models.apex.head import fit_h2_head_with_states

HOURS_A_DAY = 1.0
PRIOR_SD = 0.3
SEASONS = (2022, 2023, 2024)
DRAWS = 2000
GROUPS = {
    "direction": ("moved_east", "moved_west"),
    "body_clock": ("body_behind", "body_ahead"),
    "density": ("three_in_four", "four_in_six"),
}


def offset(zone: str, day: Any) -> float:
    """Hours from UTC at 19:00 local time on that day, so summer time is included."""
    at = datetime(day.year, day.month, day.day, 19, tzinfo=ZoneInfo(zone))
    return at.utcoffset().total_seconds() / 3600  # type: ignore[union-attr]


def team_clocks(games: pd.DataFrame) -> pd.DataFrame:
    """One team's season in order: hours moved since the last game, and how far the body lags."""
    moved, lag = [], []
    body = last = previous = None
    for row in games.itertuples():
        here = offset(row.timezone, row.game_date)
        if body is None or last is None or previous is None:
            body = last = here  # a season starts adapted
        else:
            room = HOURS_A_DAY * (row.game_date - previous).days
            body += float(np.clip(here - body, -room, room))
        moved.append(here - last)
        lag.append(here - body)
        last, previous = here, row.game_date
    out = games[["game_id", "team_id"]].copy()
    out["moved_east"], out["moved_west"] = np.maximum(moved, 0), np.maximum(-np.array(moved), 0)
    out["body_behind"], out["body_ahead"] = np.maximum(lag, 0), np.maximum(-np.array(lag), 0)
    out["three_in_four"] = games.three_in_four.fillna(False).astype(float)
    out["four_in_six"] = games.four_in_six.fillna(False).astype(float)
    return out


def clocks(context: Path) -> pd.DataFrame:
    with duckdb.connect() as db:
        games = db.execute(
            """SELECT game_id, game_date, season, team_id, timezone, three_in_four, four_in_six
            FROM read_parquet(?) WHERE season BETWEEN 2015 AND 2025
            ORDER BY season, team_id, game_date, game_id""",
            [str(context)],
        ).fetchdf()
    if games.timezone.isna().any():
        raise ValueError("a venue has no time zone")
    return pd.concat([team_clocks(g) for _, g in games.groupby(["season", "team_id"], sort=False)])


def extended(inputs: dict[str, Any], sides: dict[str, np.ndarray], names: Any) -> dict[str, Any]:
    """The captured design with more columns, each starting from zero."""
    out = inputs.copy()
    extra = [np.stack([sides[n][:, 0] - sides[n][:, 1], sides[n].sum(axis=1)], 1) for n in names]
    out["x_design"] = np.concatenate([inputs["x_design"], np.stack(extra, axis=2)], axis=2)
    out["names"] = [*inputs["names"], *names]
    out["b0"] = np.concatenate([inputs["b0"], np.zeros((2, len(names)))], axis=1)
    out["prior_sd"] = np.concatenate([inputs["prior_sd"], np.full(len(names), PRIOR_SD)])
    return out


def interval(
    new: Any, old: Any, weeks: Any, seed: int = 1003, measure: Any = np.sqrt
) -> list[float]:
    """The new mean loss less the old, on ``measure``'s scale, with whole weeks drawn again."""
    _, code = np.unique(weeks, return_inverse=True)
    n = np.bincount(code).astype(float)
    a, b = np.bincount(code, new), np.bincount(code, old)
    draws = np.random.default_rng(seed).integers(0, len(n), (DRAWS, len(n)))
    size = n[draws].sum(1)
    spread = measure(a[draws].sum(1) / size) - measure(b[draws].sum(1) / size)
    point = measure(np.mean(new)) - measure(np.mean(old))
    return [round(float(v), 4) for v in (point, *np.percentile(spread, [2.5, 97.5]))]


def captured(root: Path, last: int = 2024) -> tuple[pd.DataFrame, dict[str, Any]]:
    """The unchanged head's forecasts through season end ``last``, and the design it was fitted on."""
    archive = Path(str(root) + "-replay")
    with duckdb.connect() as db:
        cal = db.execute(
            "SELECT * FROM read_parquet(?) WHERE s BETWEEN 2014 AND ? ORDER BY d, g, hm DESC",
            [str(archive / "apex_v3_calendar_2027.parquet"), last],
        ).fetchdf()
    inputs: dict[str, Any] = {}

    def capture(**kwargs: Any) -> Any:
        inputs.update(kwargs)
        return fit_h2_head_with_states(**kwargs)

    paths = runner.RunnerPaths(Path.cwd(), root, archive)
    with patch.object(runner, "fit_h2_head_with_states", capture):
        base = runner.run_h2_with_frames(paths, cal, max_season_end=last)[0]
    return base, inputs


def periods(inputs: dict[str, Any]) -> dict[str, Any]:
    parts = {
        "regular": (inputs["seasons"] >= 2022) & ~inputs["is_playoffs"],
        "playoffs": (inputs["seasons"] >= 2022) & inputs["is_playoffs"],
    }
    return parts | {
        f"regular_{s}": (inputs["seasons"] == s) & ~inputs["is_playoffs"] for s in SEASONS
    }


def run(root: Path) -> dict[str, Any]:
    base, inputs = captured(root)
    table = clocks(root / "game_context.parquet").set_index(["game_id", "team_id"])
    sides = {}
    for name in table.columns:
        pair = [
            table[name].reindex(pd.MultiIndex.from_arrays([base.game_id_str, base[side]]))
            for side in ("home_team_id", "away_team_id")
        ]
        sides[name] = np.stack([p.to_numpy(float) for p in pair], axis=1)
        if not np.isfinite(sides[name]).all():
            raise ValueError(f"{name}: a game has no value")
    arms = {**GROUPS, "all": tuple(n for names in GROUPS.values() for n in names)}
    with ThreadPoolExecutor(4) as pool:
        fits = list(
            pool.map(lambda n: fit_h2_head_with_states(**extended(inputs, sides, n)), arms.values())
        )
    weeks = pd.to_datetime(base.game_date).dt.strftime("%G-%V").to_numpy()
    truth, fields = inputs["y"], ["h2_margin", "h2_total"]
    old = base[fields].to_numpy() - truth
    used = {n: round(float((sides[n] > 0).mean()), 4) for n in sides}
    result: dict[str, Any] = {"share_of_sides_not_zero": used, "baseline": {}}
    parts = periods(inputs)
    for part, rows in parts.items():
        result["baseline"][part] = {
            "games": int(rows.sum()),
            "rmse": [round(float(v), 4) for v in np.sqrt(np.mean(old[rows] ** 2, axis=0))],
        }
    for (arm, names), (found, _, states) in zip(arms.items(), fits, strict=True):
        if not np.array_equal(found.game_id, base.game_id):
            raise ValueError("changed games")
        err = found[fields].to_numpy() - truth
        state = states[2024]
        at = [state.names.index(n) for n in names]
        result[arm] = {
            "points_each_2024": {
                n: [round(float(v), 3) for v in state.coeff[:, i]]
                for n, i in zip(names, at, strict=True)
            },
            **{
                part: {
                    kind: interval(err[rows, i] ** 2, old[rows, i] ** 2, weeks[rows])
                    for i, kind in enumerate(("margin", "total"))
                }
                for part, rows in parts.items()
            },
        }
    return result


if __name__ == "__main__":
    text = json.dumps(run(Path(sys.argv[1])), indent=1)
    if len(sys.argv) > 2:
        Path(sys.argv[2]).write_text(text + "\n")
    print(text)
