"""The unchanged APEX head refitted on each rating arm, against the unchanged ratings (#1031, #1032).

``python scripts/m15_rating_score.py BUNDLE OUT.json LAST NAME=FOLDER ...``. The first folder must be
the replay ``base``. LAST 2024 judges 2021-22 to 2023-24; 2026 describes 2024-25 and 2025-26.
A folder written as ``recentred:FOLDER`` takes half of the position gap in defence out of its ratings.
"""

from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from m15_context_bundle import errors, passes
from m15_rating_arms import positions
from m15_schedule_features import captured

DEFENCE = ("d_shooting", "d_turnovers", "d_rebounding", "d_free_throws")
NEW_MINUTES = 0.10  # of a team's minutes, held by first-year players


def recentred(folder: Path) -> Path:
    """Half of the gap between position means in defence removed, day by day."""
    out = folder.with_name(folder.name + "-recentred")
    if out.exists():
        return out
    out.mkdir()
    for file in folder.iterdir():
        if not file.name.startswith("ratings_"):
            (out / file.name).symlink_to(file.resolve())
    r = pd.read_parquet(folder / "ratings_apex_daily_2027.parquet")
    r["position"] = positions(Path.cwd(), r.player_id.to_numpy())
    r = r.merge(
        pd.read_parquet(folder / "minutes_v2_2027.parquet", columns=["game_date", "player_id", "min_t30"])
        .assign(game_date=lambda f: pd.to_datetime(f.game_date).dt.date),
        on=["game_date", "player_id"], how="left",
    ).drop_duplicates(["season_end", "game_date", "player_id"])  # fmt: skip
    weight = r.min_t30.fillna(0) + 1e-6
    day, place = [r.season_end, r.game_date], [r.season_end, r.game_date, r.position]
    moved = pd.Series(0.0, index=r.index)
    for c in DEFENCE:
        top = r[c] * weight
        gap = top.groupby(place).transform("sum") / weight.groupby(place).transform("sum") - (
            top.groupby(day).transform("sum") / weight.groupby(day).transform("sum")
        )
        r[c] -= 0.5 * gap
        moved += 0.5 * gap
    r["d_rating"] -= moved
    r["net_rating"] -= moved
    r.drop(columns=["position", "min_t30"]).to_parquet(
        out / "ratings_apex_daily_2027.parquet", index=False
    )
    return out


def arm(folder: Path, bundle: Path, last: int) -> tuple[pd.DataFrame, dict[str, Any]]:
    archive = Path(str(folder) + "-replay")
    if not archive.exists():
        archive.symlink_to(Path(str(bundle) + "-replay").resolve())
    return captured(folder, last)


def slices(base: pd.DataFrame, inputs: dict[str, Any], folder: Path, judged: Any) -> dict[str, Any]:
    seasons, po = inputs["seasons"], inputs["is_playoffs"]
    regular = np.isin(seasons, judged) & ~po
    day = pd.to_datetime(base.game_date)
    first = day.groupby(seasons).transform("min")
    early = ((day - first).dt.days < 60).to_numpy()
    with duckdb.connect() as db:
        new = db.execute(
            """WITH debut AS (SELECT player_id, min(season_end) s FROM read_parquet(?) GROUP BY 1)
            SELECT game_id, team_id, coalesce(sum(min_t30) FILTER (coalesce(d.s, 9999) >= m.season_end), 0)
              / sum(min_t30) AS share
            FROM read_parquet(?) m LEFT JOIN debut d USING (player_id) GROUP BY 1, 2""",
            [str(folder / "logs_2027.parquet"), str(folder / "minutes_v2_2027.parquet")],
        ).fetchdf().groupby("game_id").share.max()  # fmt: skip
    rookies = new.reindex(base.game_id_str).fillna(0).to_numpy() >= NEW_MINUTES
    return {
        "regular": regular,
        "first_60_days": regular & early,
        "later": regular & ~early,
        "first_year_players": regular & rookies,
        **{f"regular_{s}": regular & (seasons == s) for s in judged},
        "playoffs": np.isin(seasons, judged) & po,
    }


def run(bundle: Path, last: int, folders: dict[str, str]) -> dict[str, Any]:
    ready = {
        k: recentred(Path(v[len("recentred:") :])) if v.startswith("recentred:") else Path(v)
        for k, v in folders.items()
    }
    # The capture swaps a module's function, so the designs are made one after the other.
    fits = {k: arm(v, bundle, last) for k, v in ready.items()}
    name = next(iter(fits))
    base, inputs = fits[name]
    judged = (2022, 2023, 2024) if last == 2024 else tuple(range(2025, last + 1))
    parts = slices(base, inputs, ready[name], judged)
    truth = inputs["y"]
    result: dict[str, Any] = {
        "games": {k: int(v.sum()) for k, v in parts.items()},
        "rmse": {
            k: round(float(np.sqrt(np.mean((base.h2_margin - truth[:, 0])[r] ** 2))), 4)
            for k, r in parts.items()
        },
    }

    def score(k: str) -> Any:
        if not np.array_equal(fits[k][0].game_id, base.game_id):
            raise ValueError(f"{k}: other games")
        return errors(fits[k][0], base, truth, parts)

    others = [k for k in fits if k != name]
    with ThreadPoolExecutor(4) as pool:
        result["arms"] = dict(zip(others, pool.map(score, others), strict=True))
    result["passes_limits"] = {k: passes(v) for k, v in result["arms"].items()}
    return result


if __name__ == "__main__":
    out_ = Path(sys.argv[2])
    said = run(Path(sys.argv[1]), int(sys.argv[3]), dict(a.split("=", 1) for a in sys.argv[4:]))
    out_.write_text(json.dumps(said, indent=1) + "\n")
    for k_, v_ in said["arms"].items():
        print(k_, said["passes_limits"][k_], {p: x["margin"] for p, x in v_.items()}, v_["regular"])
