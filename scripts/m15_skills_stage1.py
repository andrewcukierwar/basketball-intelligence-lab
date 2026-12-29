"""Stage 1 of the skills challenger: forecast every skill, then score against three controls (#1031).

    python scripts/m15_skills_stage1.py fit TABLE OUT [--seasons 2019 2020 2021] [--stats ...]
    python scripts/m15_skills_stage1.py score OUT [--seasons 2019 2020 2021]

``fit`` writes one file of forecasts per stat and season and prints only times. ``score`` reads them.
The settings are registered on #1031 before the first score. No EPM output and no market data is read.
"""

from __future__ import annotations

import argparse
import json
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from bil.data.mirror_capture import sha256_path
from bil.data.player_games import SHARES, STATS
from bil.models import skills_1031 as sk
from bil.models.apex_upstream.config import ENRICH

ROOT = Path(__file__).resolve().parents[1]
AGES = Path("data/processed/player-age-v2-2026-11-29/player_age.parquet")
#: Only for the seasons without rebound chances
OLD = ("oreb_rate", "dreb_rate")
SCORED = tuple(s for s in STATS if s not in OLD)
#: APEX's half-life in days and pads in possessions. Its tracking rates are 36-game averages pulled to
#: zero, which feed a regression and are no forecasts, so those stats have two controls.
APEX_PADS = {
    "two_rate": 300, "three_rate": 250, "ft_rate": 300, "two_pct": 250, "three_pct": 250, "ft_pct": 120,
    "assists": 300, "turnovers": 300, "steals": 450, "fouls": 350, "blocks": 450 * 0.53,
}  # fmt: skip
APEX_LIFE = 450.0
CHOOSE, DRAWS = (2019, 2020, 2021), 2000


def traits(c: dict[str, np.ndarray]) -> np.ndarray:
    """What is known of each player before his season."""
    height = (c["height"] - 78) / 3
    pos = c["position"].astype(str)
    big, wing = np.char.find(pos, "C") >= 0, np.char.find(pos, "F") >= 0
    pick = np.where(c["pick"] > 0, np.log(61 / np.clip(c["pick"], 1, 60)) / 2, 0.0)
    rookie, second = c["exp"] == 0, c["exp"] == 1
    out: np.ndarray = np.column_stack(
        [height, height**2, (c["weight"] - 215) / 25 - height, big, wing, pick, c["pick"] == 0,
         rookie, second, np.log1p(c["exp"]) - 1.5, rookie * pick, rookie * height]
    ).astype(float)  # fmt: skip
    return out


def load(table: Path, root: Path, through: int) -> tuple[duckdb.DuckDBPyConnection, sk.Games]:
    db = duckdb.connect()
    db.execute("SET threads=2")
    db.execute(
        f"""CREATE TABLE t AS SELECT p.*,
            coalesce(date_diff('day', a.birth_date::DATE, game_date) / 365.25,
                22.5 + p.season_end - 1 - i.from_year) AS age,
            i.height_in, i.weight_lb, i.position, i.from_year, d.pick
        FROM read_parquet('{table}') p
        LEFT JOIN read_parquet('{root / AGES}') a USING (player_id)
        LEFT JOIN read_parquet('{root / ENRICH / "player_index.parquet"}') i USING (player_id)
        LEFT JOIN (SELECT player_id, min(overall_pick) pick
            FROM read_parquet('{root / ENRICH / "draft_history.parquet"}')
            WHERE overall_pick > 0 GROUP BY 1) d USING (player_id)
        WHERE p.season_end <= {through}
        -- The end of a game of December 19, 2007 was replayed in March; Shawn Marion had changed teams
        QUALIFY row_number() OVER (PARTITION BY player_id, game_date ORDER BY m DESC) = 1
        ORDER BY player_id, game_date"""
    )
    c = db.execute(
        """SELECT player_id, date_diff('day', DATE '1990-01-01', game_date) AS day, season_end,
            is_playoffs, opponent_id, off_poss + def_poss AS poss, age,
            coalesce(height_in, 78)::DOUBLE height, coalesce(try_cast(weight_lb AS DOUBLE), 215) weight,
            coalesce(position, '') position,
            least(greatest(season_end - 1 - coalesce(from_year::INT, season_end - 1), 0), 10) exp,
            coalesce(pick, 0) pick FROM t"""
    ).fetchnumpy()
    whole = {k: c[k].astype(np.int64) for k in ("player_id", "day", "season_end", "opponent_id")}
    return db, sk.Games(
        whole["player_id"], whole["day"], whole["season_end"], c["is_playoffs"].astype(bool),
        whole["opponent_id"], c["poss"].astype(float), c["age"].astype(float), traits(c),
    )  # fmt: skip


def one(job: tuple[str, tuple[int, ...], Path, Path, Path]) -> dict[str, Any]:
    stat, seasons, table, root, out = job
    began = time.time()
    db, g = load(table, root, max(seasons))
    c = db.execute(f"SELECT n_{stat} n, d_{stat} d, game_id FROM t").fetchnumpy()
    n, d = (np.ma.filled(c[k].astype(float), np.nan) for k in "nd")
    s = sk.Stat(n, d, stat in SHARES)
    lg = sk.league(g, s)
    opp = sk.opponent(g, s, lg)
    params = {}
    for season in seasons:
        p = sk.prepare(g, s, lg, opp, season)
        fit = sk.tune(g, s, lg, p, season)
        row, rate, effective = sk.apply(g, s, p, fit, season)
        apex = (APEX_LIFE, float(APEX_PADS[stat])) if stat in APEX_PADS else None
        arms = {"new": rate, "league": np.nan_to_num(lg[row])}
        for name, rows, control in sk.controls(g, s, lg, season, apex):
            if (rows != row).any():
                raise ValueError(f"{name} forecasts other rows")
            arms[name] = control
        keep = s.held[row] & ~np.isnan(lg[row])
        facing = rate + opp[row] if s.share else rate * opp[row]
        arms["new, opponent known"] = np.clip(facing, 0.01, 0.99) if s.share else facing
        np.savez_compressed(
            out / f"{stat}-{season}.npz", player=g.player[row][keep], day=g.day[row][keep],
            game=c["game_id"][row][keep], playoffs=g.playoffs[row][keep], n=n[row][keep],
            d=d[row][keep], effective=effective[keep], exp=g.traits[row][keep, 7],
            **{f"arm {k}": v[keep] for k, v in arms.items()},
        )  # fmt: skip
        params[season] = {
            "half-life days": 10 ** fit.params[0], "half-life possessions": 10 ** fit.params[1],
            "pull": 10 ** fit.params[2], "age": fit.age.tolist(), "mean": fit.mean.tolist(),
        }  # fmt: skip
    (out / f"{stat}.json").write_text(json.dumps(params, indent=1))
    return {"stat": stat, "seconds": round(time.time() - began, 1)}


def table_of(out: Path, stat: str, seasons: tuple[int, ...]) -> dict[str, np.ndarray]:
    parts = [
        np.load(out / f"{stat}-{s}.npz") for s in seasons if (out / f"{stat}-{s}.npz").exists()
    ]
    return {k: np.concatenate([p[k] for p in parts]) for k in parts[0].files}


def interval(change: np.ndarray, size: np.ndarray, week: np.ndarray) -> tuple[float, float]:
    """95% of draws of whole weeks."""
    _, at = np.unique(week, return_inverse=True)
    top, base = np.bincount(at, change), np.bincount(at, size)
    draw = np.random.default_rng(1031).integers(0, len(top), (DRAWS, len(top)))
    low, high = np.quantile(top[draw].sum(1) / base[draw].sum(1), [0.025, 0.975])
    return float(low), float(high)


def score(out: Path, seasons: tuple[int, ...]) -> list[dict[str, Any]]:
    """Losses are given as a share of what the best control gains on the league rate alone."""
    made = []
    for stat in SCORED:
        if not (out / f"{stat}.json").exists():
            continue
        t = table_of(out, stat, seasons)
        share = stat in SHARES
        lost = {
            k[4:]: sk.loss(t["n"], t["d"], np.maximum(v, 1e-6), share)
            for k, v in t.items() if k.startswith("arm ")
        }  # fmt: skip
        names = [k for k in lost if k in ("season to date", "earlier engine", "APEX rates")]
        best = min([*names, "league"], key=lambda k: lost[k].sum())
        gain = lost["league"].sum() - lost[best].sum()
        week = t["day"] // 7
        change = lost["new"] - lost[best]
        low, high = interval(change, t["d"], week)
        size = t["d"].sum()
        unit = abs(gain) / size if best != "league" else 1.0
        slices = {"first 60 days": _opening(t["day"]), "first-year players": t["exp"] > 0,
                  "little history": t["effective"] <= np.quantile(t["effective"], 0.2)}  # fmt: skip
        made.append(
            {"stat": stat, "rows": len(week), "best control": best,
             "loss": {k: float(v.sum() / size) for k, v in lost.items()},
             "change": float(change.sum() / size), "low": low, "high": high, "passes": high < 0,
             "gain over best, % of its gain on the league": 100 * -change.sum() / size / unit,
             "slices": {k: float(change[at].sum() / t["d"][at].sum()) / unit * -100
                        for k, at in slices.items() if at.any()}}
        )  # fmt: skip
    return made


def _opening(day: np.ndarray) -> np.ndarray:
    """Days within 60 of the first game after a summer."""
    days = np.unique(day)
    start = days[np.r_[True, np.diff(days) > 60]]
    out: np.ndarray = day - start[np.searchsorted(start, day, side="right") - 1] < 60
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--repo-root", type=Path, default=ROOT)
    sub = parser.add_subparsers(dest="mode", required=True)
    p = sub.add_parser("fit")
    p.add_argument("table", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--stats", nargs="+", default=list(SCORED), choices=SCORED)
    p.add_argument("--workers", type=int, default=3)
    q = sub.add_parser("score")
    q.add_argument("out", type=Path)
    for x in (p, q):
        x.add_argument("--seasons", type=int, nargs="+", default=list(CHOOSE))
    a = parser.parse_args()
    seasons = tuple(a.seasons)
    if a.mode == "score":
        print(json.dumps(score(a.out, seasons), indent=1))
        return
    if max(seasons) > 2024:
        raise SystemExit("2024-25 and later stay closed until the design is frozen")
    a.out.mkdir(parents=True, exist_ok=True)
    jobs = [(s, seasons, a.table, a.repo_root, a.out) for s in a.stats]
    with ProcessPoolExecutor(a.workers) as pool:
        for said in pool.map(one, jobs):
            print(json.dumps(said), flush=True)
    (a.out / "inputs.json").write_text(json.dumps({"table": sha256_path(a.table)}, indent=1))


if __name__ == "__main__":
    main()
