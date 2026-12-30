"""Gap audit against private EPM exports: whose ratings forecast margins better? (#1047)

    python scripts/m15_epm_audit_games.py UPSTREAM JALEN SECOND EXPORTS FORECASTS OUT

All ratings are taken on the dates of the export files, which hold what was known before that day's
games, and serve for the games of the next seven days. They go through one small game model with
the same T-30 minutes. Reads only EPM and own columns of FORECASTS, never a market column (ADR-0084).
The main reading is retrospective: each week's games
are forecast with weights from all other weeks, later ones too, as #1047 fixed it. A second reading
uses earlier weeks only. Diagnosis under ADR-0148: nothing here fits, tunes or selects a model. Prints aggregates only.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
CONTEXT = "data/processed/game-context-v4-coach-two-column-r3/game_context.parquet"
SEASONS = {"2023-24": ("structure", 2024), "2026-27": ("live-version", 2027)}
AHEAD, DRAWS = 7, 4000


def exports(folder: Path, season: int) -> pd.DataFrame:
    parts = []
    for f in sorted(folder.glob("*.csv")):
        e = pd.read_csv(f, usecols=["season", "nba_id", "oepm", "depm"])
        parts.append(e[e.season == season].assign(date=pd.Timestamp(f.stem[-10:])))
    return pd.concat(parts).rename(columns={"nba_id": "player_id"})


def load(a: argparse.Namespace, folder: str, season: int) -> tuple[pd.DataFrame, dict[str, Any]]:
    """One row a game: every system's difference in rating times minutes."""
    epm = exports(a.exports / folder, season)
    dates = np.sort(epm.date.unique())
    db = duckdb.connect()
    lists = db.execute(f"""SELECT game_id::BIGINT game, game_date::TIMESTAMP gd, team_id, player_id, min_t30 m
        FROM '{a.upstream}/minutes_v2_2027.parquet' WHERE season_end = {season} AND min_t30 > 0""").df()
    spot = np.searchsorted(dates, lists.gd.to_numpy(), side="right") - 1
    lists["date"] = pd.to_datetime(
        np.where(spot >= 0, dates[np.maximum(spot, 0)], np.datetime64("NaT", "ns"))
    )
    lists = lists[(lists.gd - lists.date).dt.days < AHEAD]
    apex = db.execute(f"""SELECT player_id, game_date::TIMESTAMP date, o_rating, d_rating
        FROM '{a.upstream}/ratings_apex_daily_2027.parquet' WHERE season_end = {season}""").df()

    def latest(t: pd.DataFrame, v: pd.DataFrame) -> pd.DataFrame:
        """A player's rating on the file's date, or his last one before it."""
        t, v = (p.assign(date=p.date.astype("datetime64[ns]")).sort_values("date") for p in (t, v))
        return pd.merge_asof(t, v, on="date", by="player_id", tolerance=pd.Timedelta("60D"))

    t = latest(lists.merge(epm[["player_id", "date", "oepm", "depm"]], how="left"), apex)
    systems = ["EPM", "APEX"]
    t["EPM"], t["APEX"] = t.oepm + t.depm, t.o_rating + t.d_rating
    if season <= 2024:
        t = latest(t, db.execute(f"SELECT player_id, before_games_on::TIMESTAMP date, net AS JALEN FROM '{a.jalen}'").df())  # fmt: skip
        with np.load(a.second) as z:
            v = pd.DataFrame({"player_id": z["player"], "date": pd.Timestamp("1990-01-01") + pd.to_timedelta(z["day"], "D"),
                              "second": z["value"][:, :2].sum(1)}).dropna()  # fmt: skip
        t = latest(t, v)
        systems += ["JALEN", "second"]
    # A game counts when both teams are in the file; single missing players get APEX's value
    has = t[t.EPM.notna()].groupby(["game", "team_id"]).m.sum().unstack(fill_value=0)
    full = has.gt(150).sum(axis=1)
    t = t[t.game.isin(full[full == 2].index)].copy()
    gone = {s: round(float(t.m[t[s].isna()].sum() / t.m.sum()), 4) for s in systems}
    for s in systems:
        # The usual difference from APEX, and the usual rating, from games up to this day only
        ok = t[s].notna() & t.APEX.notna()
        w = t.m.where(ok, 0.0)
        sums = pd.DataFrame(
            {"m": w, "gap": (t[s] - t.APEX).fillna(0) * w, "own": t[s].fillna(0) * w}
        )
        sums = sums.groupby(t.gd).sum().cumsum()
        t[s] = t[s].fillna(t.APEX + t.gd.map(sums.gap / sums.m)).fillna(t.gd.map(sums.own / sums.m))
    # Home, rest and results from the box scores; neutral sites where the context table has them
    c = db.execute(f"""WITH g AS (SELECT DISTINCT game_id::BIGINT game, team_id, home, game_date::DATE d
            FROM '{a.upstream}/logs_2027.parquet' WHERE season_end = {season}),
        r AS (SELECT *, coalesce(d - lag(d) OVER (PARTITION BY team_id ORDER BY d) = 1, false)::INT b2b FROM g)
        SELECT h.game, h.team_id home, 1 - coalesce(n.neutral, 0) court, a.b2b - h.b2b rest
        FROM r h JOIN r a ON a.game = h.game AND NOT a.home LEFT JOIN (SELECT game_id::BIGINT game,
            max(neutral_site::INT) neutral FROM '{a.repo_root / CONTEXT}' GROUP BY 1) n ON n.game = h.game
        WHERE h.home""").df()
    y = db.execute(f"""SELECT game_id::BIGINT game, sum(CASE WHEN home THEN pts ELSE -pts END) y
        FROM '{a.upstream}/logs_2027.parquet' WHERE season_end = {season} GROUP BY 1""").df()
    t = t.merge(c, on="game")
    sign = np.where(t.team_id == t.home, 1, -1) * t.m / 48
    for s in systems:
        t[s] *= sign
    g = t.groupby("game").agg({**dict.fromkeys(systems, "sum"), "gd": "first", "court": "first", "rest": "first"})  # fmt: skip
    g = g.reset_index().merge(y, on="game").sort_values("gd").reset_index(drop=True)
    return g, {"games": len(g), "dates": len(dates), "share of minutes missing": gone}


def held_out(x: np.ndarray, y: np.ndarray, week: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Forecast of each week from all others, and the weights on everything."""
    out = np.zeros(len(y))
    for w in np.unique(week):
        old = week != w
        out[~old] = x[~old] @ np.linalg.lstsq(x[old], y[old], rcond=None)[0]
    return out, np.linalg.lstsq(x, y, rcond=None)[0]


def ahead(x: np.ndarray, y: np.ndarray, week: np.ndarray, least: int = 60) -> np.ndarray:
    """Forecast of each week from earlier weeks only; empty until ``least`` games are known."""
    out = np.full(len(y), np.nan)
    for w in np.unique(week):
        old = week < w
        if old.sum() >= least:
            out[week == w] = x[week == w] @ np.linalg.lstsq(x[old], y[old], rcond=None)[0]
    return out


def compare(g: pd.DataFrame, systems: list[str], base: str = "APEX") -> dict[str, Any]:
    y = g.y.to_numpy(float)
    week = ((g.gd - g.gd.min()).dt.days // 7).to_numpy()
    _, group = np.unique(week, return_inverse=True)
    pick = np.random.default_rng(1047).integers(0, group.max() + 1, (DRAWS, group.max() + 1))
    size = np.bincount(group)[pick].sum(1)

    def of(*names: str) -> tuple[np.ndarray, np.ndarray]:
        x = np.column_stack([*(g[n] for n in names), g.court, g.rest]).astype(float)
        f, w = held_out(x, y, week)
        return (y - f) ** 2, w

    arms = {s: (s,) for s in systems} | {
        f"{s} with {base}": (base, s) for s in systems if s != base
    }
    first, _ = of(base)
    said = {}
    for name, use in arms.items():
        e, w = of(*use)
        many = [np.sqrt(np.bincount(group, v)[pick].sum(1) / size) for v in (e, first)]
        said[name] = {
            "rmse": float(np.sqrt(e.mean())), f"against {base}": float(np.sqrt(e.mean()) - np.sqrt(first.mean())),
            "interval": np.quantile(many[0] - many[1], [0.025, 0.975]).tolist(), "weights": w.round(3).tolist(),
            "spread of the sum": float(g[list(use)].std().iloc[-1]),
        }  # fmt: skip
    # The same with nothing from later weeks, on fewer games
    late = {
        s: ahead(np.column_stack([g[s], g.court, g.rest]).astype(float), y, week) for s in systems
    }
    on = ~np.isnan(late[base])
    root = {s: float(np.sqrt(((y - f)[on] ** 2).mean())) for s, f in late.items()}
    said["from earlier weeks only"] = {"games": int(on.sum())} | {s: root[s] - root[base] for s in systems}  # fmt: skip
    said["correlations of the sums"] = g[systems].corr().round(3).to_dict()
    return said


def forecasts(a: argparse.Namespace, g: pd.DataFrame) -> dict[str, Any]:
    """The published forecasts on the same games, and what of EPM's its ratings explain."""
    names = {"epm_pred_home_margin_exact": "EPM", "apex_v3_pred_home_margin": "APEX", "jalen_v1_pred_home_margin": "JALEN"}  # fmt: skip
    f = pd.read_csv(a.forecasts, usecols=["game_id", *names]).rename(
        columns={"game_id": "game"} | names
    )
    t = g.merge(f, on="game", suffixes=(" sum", "")).dropna(subset=["EPM"])
    said: dict[str, Any] = {"games": len(t)}
    for k in names.values():
        ok = t[k].notna()
        said[k] = float(np.sqrt(((t.y - t[k])[ok] ** 2).mean()))
    for k in ("EPM", "APEX"):
        x = np.column_stack([t[f"{k} sum"], t.court, t.rest]).astype(float)
        w = np.linalg.lstsq(x, t[k], rcond=None)[0]
        left = t[k] - x @ w
        z = np.column_stack([x @ w, left])
        said[f"{k}'s forecast from its ratings"] = {
            "weights": w.round(3).tolist(), "share explained": float(1 - left.var() / t[k].var()),
            "left over, sd": float(left.std()),
            "margin on explained and left over": np.linalg.lstsq(np.column_stack([z, np.ones(len(t))]), t.y, rcond=None)[0].round(3).tolist(),
        }  # fmt: skip
    return said


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--repo-root", type=Path, default=ROOT)
    for name in ("upstream", "jalen", "second", "exports", "forecasts", "out"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    said: dict[str, Any] = {}
    for label, (folder, season) in SEASONS.items():
        g, about = load(a, folder, season)
        said[label] = about | {
            "ratings": compare(g, [s for s in ("EPM", "APEX", "JALEN", "second") if s in g])
        }
        if season == 2027:
            said[label]["published forecasts"] = forecasts(a, g)
    a.out.write_text(json.dumps(said, indent=1))
    print(json.dumps(said, indent=1))


if __name__ == "__main__":
    main()
