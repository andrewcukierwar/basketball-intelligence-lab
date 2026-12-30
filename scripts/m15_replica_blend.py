"""The refitted replica as a third member beside APEX and JALEN (#1047).

    python scripts/m15_replica_blend.py {spread,score} UPSTREAM FORECASTS WALK OUT

WALK holds a folder a season with the replica's ratings, every weight from earlier seasons
(``m15_replica_walk.py``, ``m15_replica_tonight.py --cut``). FORECASTS are the stored walk-forward margins
of APEX's H2 head and JALEN v1. The replica's forecast is its ratings with tonight's opponent times the
expected minutes, with home court and rest, weighed weekly on earlier games since 2018-19.

``spread`` tells how far the blends' forecasts lie apart and so how small a difference the test can
see; its weights use earlier weeks, but it scores nothing. ``score`` is run once. No EPM value and no market data is read,
and nothing of 2024-26.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

import duckdb
import m15_replica_final as final
import m15_replica_games27 as games
import m15_stage2 as first
import numpy as np
import pandas as pd

from bil.models import slice_1038 as sl

FROM, MAIN, NOW = 2019, (2022, 2023, 2024), 2027
SEASONS = (*range(FROM, MAIN[-1] + 1), NOW)
GAMES = {"2021-24": 3690, "2026-27": 464}  # JALEN has no forecast of one game this season
HALF, THIRDS = final.HALF, final.THIRDS
MEMBERS = ("replica", "APEX", "JALEN")


def joined(upstream: Path, forecasts: Path, walk: Path, root: Path) -> pd.DataFrame:
    """One row a regular-season game in order of time, with both stored forecasts."""
    t = pd.concat([games.table(upstream, walk / str(s), (s,)) for s in SEASONS], ignore_index=True)
    g = games.games(t, games.about(upstream, root))
    f = duckdb.execute(f"SELECT game_id::BIGINT game, h2_margin \"APEX\", v1_margin \"JALEN\" FROM '{forecasts}' WHERE season_end IN {SEASONS}").df()  # fmt: skip
    g = g.merge(f, on="game", how="left", validate="one_to_one")
    g["week"] = (g.gd - pd.Timestamp("1990-01-01")).dt.days // 7
    return g


def forecast(g: pd.DataFrame) -> pd.DataFrame:
    """The members and their blends. Each week knows the results of earlier weeks only."""
    y, week = g.y.to_numpy(float), g.week.to_numpy()
    x = np.column_stack([g.o + g.d + g.tonight, g.court, g.rest]).astype(float)
    begin = int(week[(g.season == FROM + 1).to_numpy()].min())
    f = pd.DataFrame({"replica": sl.head(x, y, week, begin, 0, 0.0), "APEX": g.APEX, "JALEN": g.JALEN})  # fmt: skip
    f[HALF] = (f.APEX + f.JALEN) / 2
    f[THIRDS] = (f.replica + f.APEX + f.JALEN) / 3
    f["replica + APEX"] = (f.replica + f.APEX) / 2
    f["replica + JALEN"] = (f.replica + f.JALEN) / 2
    some = f[list(MEMBERS)].notna().all(axis=1).to_numpy()
    learned = np.full(len(f), np.nan)
    start = int(week[(g.season == MAIN[0]).to_numpy()].min())
    learned[some] = final.stacked(f.loc[some, list(MEMBERS)].to_numpy(float), y[some], week[some], start)  # fmt: skip
    return f.assign(**{"learned weights": learned})


def windows(g: pd.DataFrame, f: pd.DataFrame) -> dict[str, np.ndarray]:
    some = f.notna().all(axis=1) & g.y.notna()
    out = {"2021-24": (some & g.season.isin(MAIN)).to_numpy(), "2026-27": (some & (g.season == NOW)).to_numpy()}  # fmt: skip
    for k, v in out.items():
        if v.sum() != GAMES[k]:
            raise ValueError(f"{v.sum()} games of {k} with all forecasts, not {GAMES[k]}")
    return out


def seen(g: pd.DataFrame, f: pd.DataFrame) -> dict[str, Any]:
    """How far apart the forecasts are. A difference in RMSE has a standard error of about their
    distance over the root of the games."""
    out: dict[str, Any] = {}
    for name, on in windows(g, f).items():
        z = f[on]
        gap = {k: float(np.sqrt(((z[k] - z[HALF]) ** 2).mean())) for k in z if k != HALF}
        out[name] = {k: {"distance": v, "half of the 95% interval": 1.96 * v / np.sqrt(on.sum())} for k, v in gap.items()}  # fmt: skip
        out[name]["paired games"] = hashlib.sha256(np.sort(g.game.to_numpy()[on]).astype("<i8").tobytes()).hexdigest()[:16]  # fmt: skip
    return out


def scored(g: pd.DataFrame, f: pd.DataFrame) -> dict[str, Any]:
    said: dict[str, Any] = {}
    y = g.y.to_numpy(float)
    for name, on in windows(g, f).items():
        square = {k: (y - f[k].to_numpy(float))[on] ** 2 for k in f}
        many = first.drawn(g.week.to_numpy()[on], square, np.ones(int(on.sum())))
        season = g.season.to_numpy()[on]
        made: dict[str, Any] = {"games": int(on.sum())}
        for k, v in square.items():
            gap = np.sqrt(many[k]) - np.sqrt(many[HALF])
            made[k] = {"rmse": float(np.sqrt(v.mean())), "against the half": float(np.sqrt(v.mean()) - np.sqrt(square[HALF].mean())),
                       "interval": np.quantile(gap, [0.025, 0.975]).tolist(), "share of draws better": float((gap < 0).mean()),
                       "by season": {int(s): float(np.sqrt(v[season == s].mean()) - np.sqrt(square[HALF][season == s].mean())) for s in np.unique(season)}}  # fmt: skip
        miss = np.column_stack([(y - f[k].to_numpy(float))[on] for k in MEMBERS])
        made["correlation of errors"] = np.corrcoef(miss.T).round(4).tolist()
        said[name] = made
    main = said["2021-24"][THIRDS]
    said["result"] = "passes" if main["interval"][1] < 0 else "undecided" if main["against the half"] < 0 else "fails"  # fmt: skip
    return said


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--repo-root", type=Path, default=games.ROOT)
    parser.add_argument("mode", choices=("spread", "score"))
    for name in ("upstream", "forecasts", "walk", "out"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    if a.mode == "score" and a.out.exists():
        raise SystemExit("the test is run once")
    g = joined(a.upstream, a.forecasts, a.walk, a.repo_root)
    f = forecast(g)
    said = seen(g, f) if a.mode == "spread" else scored(g, f)
    if a.mode == "score":
        a.out.write_text(json.dumps(said, indent=1))
    print(json.dumps(said, indent=1))


if __name__ == "__main__":
    main()
