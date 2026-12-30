"""Gap audit against private EPM exports: the live season taken apart, and our own years (#1047)

    python scripts/m15_epm_audit_layer.py UPSTREAM JALEN SKILLS SPM EXPORTS FORECASTS OUT

Four readings. ``published``: margin errors of the published 2026-27 forecasts, early and late.
``layer``: what EPM's forecast holds beyond its ratings times our minutes. ``swaps``: EPM's ratings
put into APEX for one group of players at a time. ``own years``: whether offense and defense, a
crowded offense, height or the first month deserve another weight in 2016-17 to 2020-21, with our
ratings and real margins only. EPM enters the first three as a yardstick (ADR-0148); no weight is
kept. Reads only EPM and own columns of FORECASTS, never a market column (ADR-0084).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import m15_epm_audit_games as games  # noqa: E402
import m15_stage2 as stage2  # noqa: E402

LATER = pd.Timestamp("2026-11-20")
FORECASTS = {"game_id": "game", "date_et": "gd", "actual_home_margin": "y", "epm_pred_home_margin_exact": "EPM",
             "apex_v3_pred_home_margin": "APEX", "jalen_v1_pred_home_margin": "JALEN"}  # fmt: skip
#: Values for players missing from a file: poor ones, as for little-used players
MISSING = {"oepm": -2.0, "depm": -0.5, "ao": -1.0, "ad": 0.0}


def rmse(e: np.ndarray) -> float:
    return float(np.sqrt((np.asarray(e, float) ** 2).mean()))


def gap(z: pd.DataFrame, a: str, b: str, draws: int = 4000) -> dict[str, Any]:
    """RMSE of forecast a less that of b, with an interval from drawing whole weeks."""
    _, group = np.unique(z.week, return_inverse=True)
    pick = np.random.default_rng(1047).integers(0, group.max() + 1, (draws, group.max() + 1))
    size = np.bincount(group)[pick].sum(1)
    many = [np.sqrt(np.bincount(group, (z.y - z[k]) ** 2)[pick].sum(1) / size) for k in (a, b)]
    return {"rmse": rmse(z.y - z[a]) - rmse(z.y - z[b]),
            "interval": np.quantile(many[0] - many[1], [0.025, 0.975]).tolist()}  # fmt: skip


def published(path: Path) -> dict[str, Any]:
    f = pd.read_csv(path, usecols=["season", *FORECASTS]).rename(columns=FORECASTS)
    f = f[f.season == "2026-27"].dropna().assign(gd=lambda z: pd.to_datetime(z.gd))
    # Weeks run from the season's first game in every part, as in the main comparison
    f["week"] = (f.gd - f.gd.min()).dt.days // 7
    f["50/50"] = (f.APEX + f.JALEN) / 2
    parts = {"all": f, "first month": f[f.gd < LATER], "later": f[f.gd >= LATER]}
    return {k: {"games": len(z), "EPM rmse": rmse(z.y - z.EPM), "EPM less APEX": gap(z, "EPM", "APEX"),
                "EPM less 50/50": gap(z, "EPM", "50/50")} for k, z in parts.items()}  # fmt: skip


def live(a: argparse.Namespace) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Games of 2026-27, and the T-30 player rows with EPM's file of the week and APEX's ratings."""
    g, _ = games.load(a, "live-version", 2027)
    db = duckdb.connect()
    files = sorted((a.exports / "live-version").glob("*.csv"))
    e = pd.concat(pd.read_csv(p).assign(date=pd.Timestamp(p.stem[-10:])) for p in files)
    e = e.rename(columns={"nba_id": "player_id"}).drop(columns=["season", "name", "team"])
    dates = np.sort(e.date.unique())
    t = db.execute(f"""SELECT game_id::BIGINT game, game_date::TIMESTAMP gd, team_id, player_id, min_t30 m
        FROM '{a.upstream}/minutes_v2_2027.parquet' WHERE season_end = 2027""").df()
    t = t[t.game.isin(g.game)]
    t["date"] = pd.to_datetime(dates[np.searchsorted(dates, t.gd.to_numpy(), side="right") - 1])
    apex = db.execute(f"""SELECT player_id, game_date::TIMESTAMP date, o_rating ao, d_rating ad
        FROM '{a.upstream}/ratings_apex_daily_2027.parquet' WHERE season_end = 2027""").df()
    t, e, apex = (z.assign(date=z.date.astype("datetime64[us]")) for z in (t, e, apex))
    t = t.merge(e, on=["player_id", "date"], how="left").merge(
        apex, on=["player_id", "date"], how="left"
    )
    home = db.execute(f"SELECT DISTINCT game_id::BIGINT game, team_id, home FROM '{a.upstream}/logs_2027.parquet' WHERE season_end = 2027").df()  # fmt: skip
    t = t.merge(home, on=["game", "team_id"]).fillna(MISSING)
    t["w"] = np.where(t.home, 1, -1) * t.m / 48
    past = db.execute(f"SELECT player_id, season_end, sum(m) m, arg_max(team_id, game_date) team FROM '{a.upstream}/logs_2027.parquet' WHERE season_end < 2027 GROUP BY 1, 2").df()  # fmt: skip
    last = past[past.season_end == 2026].set_index("player_id")
    t["last"] = t.player_id.map(last.m).fillna(0)
    t["ever"] = t.player_id.map(past.groupby("player_id").m.sum()).fillna(0)
    t["moved"] = (t.player_id.map(last.team) != t.team_id) & (t["last"] > 0)
    return g, t


def summed(t: pd.DataFrame, v: Any, index: Any) -> np.ndarray:
    """A player value times minutes, home less away, for each game."""
    return (v * t.w).groupby(t.game).sum().reindex(index).fillna(0).to_numpy(float)


def layer(g: pd.DataFrame, t: pd.DataFrame, path: Path) -> dict[str, Any]:
    f = pd.read_csv(path, usecols=["game_id", "epm_pred_home_margin_exact"])
    f.columns = pd.Index(["game", "P"])
    z = g.merge(f, on="game").dropna(subset=["P"])
    base = np.column_stack([summed(t, t.oepm + t.depm, z.game), z.court, z.rest]).astype(float)
    use = t.p_usg.fillna(0.17)
    more = {"offense apart from defense": t.oepm, "usage of the five": use, "threes taken": t.p_fg3a_100.fillna(6),
            "assists": t.p_ast_100.fillna(3), "turnovers": t.p_tov_100.fillna(2.5), "own offensive rebounds": t.p_orb_100.fillna(2)}  # fmt: skip

    def left(x: np.ndarray, y: np.ndarray) -> np.ndarray:
        return y - x @ np.linalg.lstsq(x, y, rcond=None)[0]

    y, p = z.y.to_numpy(float), z.P.to_numpy(float)
    over = left(base, p)
    said: dict[str, Any] = {"games": len(z), "sd of the forecast": float(p.std()), "sd left": float(over.std())}  # fmt: skip
    week = ((z.gd - z.gd.min()).dt.days // 7).to_numpy()
    said["margin on explained and left"] = weights(np.column_stack([p - over, over]), y, week, 2)
    columns = {k: summed(t, v, z.game) for k, v in more.items()}
    said["sd left with one more"] = {k: float(left(np.column_stack([base, v]), p).std()) for k, v in columns.items()}  # fmt: skip

    def added(v: np.ndarray) -> float:
        """Points of forecast for one standard deviation more of a term."""
        return float(np.linalg.lstsq(np.column_stack([base, v]), p, rcond=None)[0][-1] * v.std())

    said["points per sd of the term"] = {k: added(v) for k, v in columns.items()}
    said["sd left with all"] = float(left(np.column_stack([base, *columns.values()]), p).std())
    return said


def swaps(g: pd.DataFrame, t: pd.DataFrame) -> dict[str, Any]:
    y, week = g.y.to_numpy(float), ((g.gd - g.gd.min()).dt.days // 7).to_numpy()

    def errors(v: Any) -> np.ndarray:
        x = np.column_stack([summed(t, v, g.game), g.court, g.rest]).astype(float)
        return np.asarray(y - games.held_out(x, y, week)[0])

    apex, epm = t.ao + t.ad, t.oepm + t.depm
    apex = apex + np.average(epm - apex, weights=t.m)
    regular = t["last"] >= 800
    groups = {"everybody": t.m >= 0, "no NBA minutes before": t.ever == 0, "under 800 minutes last season": (t.ever > 0) & ~regular,
              "regulars on a new team": regular & t.moved, "regulars who stayed": regular & ~t.moved}  # fmt: skip
    use = {k: apex.where(~on, epm) for k, on in groups.items()} | {
        "offense only": t.oepm + t.ad,
        "defense only": t.ao + t.depm,
    }
    first = (g.gd < LATER).to_numpy()
    base = errors(apex)
    made = {k: errors(v) for k, v in use.items()}
    return {name: {"games": int(on.sum()), "APEX rmse": rmse(base[on])} | {k: rmse(e[on]) - rmse(base[on]) for k, e in made.items()}
            for name, on in (("all", first | True), ("first month", first), ("later", ~first))}  # fmt: skip


def own_years(a: argparse.Namespace) -> dict[str, Any]:
    r = np.load(a.skills / "rows.npz")
    on = np.flatnonzero((r["season"] >= 2017) & (r["season"] <= 2021) & ~np.isnan(r["min_t30"]))
    v = np.load(a.spm / "ratings.npz")["value"][on]
    k = {s: np.load(a.skills / f"skill-{s}.npz")["rate"][on] for s in ("two_rate", "three_rate", "ft_rate", "turnovers")}  # fmt: skip
    t = pd.DataFrame({"player_id": r["player"][on], "game": r["game"][on], "m": r["min_t30"][on],
        "gd": (pd.Timestamp("1990-01-01") + pd.to_timedelta(r["day"][on], "D")).astype("datetime64[us]"), "season": r["season"][on],
        "second o": v[:, 0], "second d": v[:, 1], "height": r["traits"][on, 0],
        "usage": k["two_rate"] + k["three_rate"] + 0.44 * k["ft_rate"] + k["turnovers"]})  # fmt: skip
    apex = duckdb.sql(f"""SELECT player_id, game_date::TIMESTAMP gd, o_rating "APEX o", d_rating "APEX d"
        FROM '{a.upstream}/ratings_apex_daily_2027.parquet' WHERE season_end BETWEEN 2017 AND 2021""").df()
    t = t.merge(apex.assign(gd=apex.gd.astype("datetime64[us]")), how="left")
    # Sides from the T-30 table, which does not know who played for whom
    side = duckdb.sql(f"""SELECT l.game_id::BIGINT game, l.player_id, any_value(h.home) home FROM (
            SELECT * FROM '{a.upstream}/minutes_v2_2027.parquet' WHERE season_end BETWEEN 2017 AND 2021
            QUALIFY row_number() OVER (PARTITION BY game_id, player_id ORDER BY min_t30 DESC, team_id) = 1) l
        JOIN (SELECT DISTINCT game_id, team_id, home FROM '{a.upstream}/logs_2027.parquet') h
            ON h.game_id = l.game_id AND h.team_id = l.team_id GROUP BY 1, 2""").df()
    t = t.merge(side, on=["game", "player_id"])
    t["w"] = np.where(t.home, 1, -1) * t.m / 48
    g = t.groupby("game")[["gd", "season"]].first()
    for c in ("second o", "second d", "APEX o", "APEX d", "height", "usage"):
        g[c] = summed(t, t[c].fillna(0), g.index)
    listed, _ = stage2.listed(a.upstream, a.jalen, a.repo_root, a.spm, 2021)
    y, week, _ = stage2.results(a.upstream, listed, (2017, 2021))
    g = g.join(pd.DataFrame({"game": listed["game"], "y": y, "court": listed["at home"], "rest": listed["rest"], "week": week}).set_index("game"), how="inner")  # fmt: skip
    start = g.groupby("season").gd.transform("min")
    early = (g.gd < start + pd.Timedelta("30D")).to_numpy(float)
    said: dict[str, Any] = {"games": len(g), "of them early": int(early.sum())}
    for s in ("second", "APEX"):
        o, d = g[f"{s} o"].to_numpy(), g[f"{s} d"].to_numpy()
        for name, x in {"one weight": [o + d], "offense, defense": [o, d], "with usage": [o, d, g.usage], "with height": [o, d, g.height],
                        "early, late": [(o + d) * early, (o + d) * (1 - early)]}.items():  # fmt: skip
            said[f"{s}, {name}"] = weights(np.column_stack([*x, g.court, g.rest]).astype(float), g.y.to_numpy(float), g.week.to_numpy(), len(x))  # fmt: skip
    return said


def weights(x: np.ndarray, y: np.ndarray, week: np.ndarray, keep: int) -> dict[str, Any]:
    """Least squares with errors that allow for games of one week moving together."""
    beta = np.linalg.lstsq(x, y, rcond=None)[0]
    e = y - x @ beta
    bread = np.linalg.inv(x.T @ x)
    _, group = np.unique(week, return_inverse=True)
    score = np.column_stack([np.bincount(group, x[:, j] * e) for j in range(x.shape[1])])
    se = np.sqrt(np.diag(bread @ (score.T @ score) @ bread))
    return {"rmse": rmse(e), "weights": beta[:keep].tolist(), "errors": se[:keep].tolist()}


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--repo-root", type=Path, default=ROOT)
    for name in ("upstream", "jalen", "skills", "spm", "exports", "forecasts", "out"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    g, t = live(a)
    said = {"published": published(a.forecasts), "layer": layer(g, t, a.forecasts), "swaps": swaps(g, t), "own years": own_years(a)}  # fmt: skip
    a.out.write_text(json.dumps(said, indent=1))
    print(json.dumps(json.loads(json.dumps(said), parse_float=lambda s: round(float(s), 3)), indent=1))  # fmt: skip


if __name__ == "__main__":
    main()
