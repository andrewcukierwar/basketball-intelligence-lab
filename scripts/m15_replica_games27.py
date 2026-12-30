"""The replica's game forecasts of 2026-27 beside EPM's published ones (#1047).

    python scripts/m15_replica_games27.py UPSTREAM FIDELITY FORECASTS OUT

Ratings of the morning times T-30 minutes, home less away, with home court and rest. The three weights
are fitted on our margins of 2021-22 to 2023-24 only. EPM's forecasts serve as a yardstick (ADR-0148).
Reads only EPM and own columns of FORECASTS, never a market column (ADR-0084). Margins of 2024-26 are
not read. Prints aggregates only.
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
FITTED, NOW = (2022, 2023, 2024), 2027
LATER = pd.Timestamp("2026-11-20")
PUBLISHED = {"game_id": "game", "epm_pred_home_margin_exact": "EPM", "epm_pred_total": "EPM total",
             "apex_v3_pred_home_margin": "APEX", "jalen_v1_pred_home_margin": "JALEN"}  # fmt: skip


def table(upstream: Path, root: Path, fidelity: Path) -> pd.DataFrame:
    """One row a player and game: side, minutes and ratings."""
    r = np.load(fidelity / "rows.npz")
    parts = []
    for s in (*FITTED, NOW):
        at = r["season"] == s
        v = np.load(fidelity / f"daily-{s}.npy")
        parts.append(pd.DataFrame({"game": r["game"][at], "player_id": r["player"][at], "season": s, "o": v[:, 0], "d": v[:, 1]}))  # fmt: skip
    seasons = ", ".join(map(str, (*FITTED, NOW)))
    lists = duckdb.sql(f"""SELECT l.game_id::BIGINT game, l.player_id, l.team_id, l.min_t30 m, h.home,
            l.game_date::TIMESTAMP gd
        FROM (SELECT * FROM '{upstream}/minutes_v2_2027.parquet' WHERE season_end IN ({seasons}) AND min_t30 > 0
            AND NOT is_playoffs
            QUALIFY row_number() OVER (PARTITION BY game_id, player_id ORDER BY min_t30 DESC, team_id) = 1) l
        JOIN (SELECT DISTINCT game_id, team_id, home FROM '{upstream}/logs_2027.parquet') h
            ON h.game_id = l.game_id AND h.team_id = l.team_id""").df()
    t = lists.merge(pd.concat(parts), on=["game", "player_id"], how="left")
    return t


def about(upstream: Path, root: Path) -> pd.DataFrame:
    """Home court, rest and the margin; the latter never for 2024-26."""
    return duckdb.sql(f"""WITH g AS (SELECT DISTINCT season_end, game_id::BIGINT game, team_id, home, game_date::DATE d
            FROM '{upstream}/logs_2027.parquet'),
        r AS (SELECT *, coalesce(d - lag(d) OVER (PARTITION BY team_id ORDER BY d) = 1, false)::INT b2b FROM g),
        y AS (SELECT game_id::BIGINT game, sum(CASE WHEN home THEN pts ELSE -pts END) y FROM '{upstream}/logs_2027.parquet'
            WHERE season_end NOT IN (2025, 2026) GROUP BY 1)
        SELECT h.game, 1 - coalesce(n.neutral, 0) court, a.b2b - h.b2b rest, y.y
        FROM r h JOIN r a ON a.game = h.game AND NOT a.home AND h.home JOIN y ON y.game = h.game
        LEFT JOIN (SELECT game_id::BIGINT game, max(neutral_site::INT) neutral FROM '{root / CONTEXT}' GROUP BY 1) n
            ON n.game = h.game""").df()  # fmt: skip


def games(t: pd.DataFrame, c: pd.DataFrame) -> pd.DataFrame:
    t = t.copy()
    known = t.o.notna()
    # A player without any rating counts as one of the worst fifth of the lists
    for k in ("o", "d"):
        t[k] = t[k].fillna(t[k][known].quantile(0.2))
    w = np.where(t.home, 1, -1) * t.m / 48
    g = t.assign(o=t.o * w, d=t.d * w).groupby("game").agg(season=("season", "max"), gd=("gd", "first"), o=("o", "sum"), d=("d", "sum"))  # fmt: skip
    return g.reset_index().merge(c, on="game").sort_values(["gd", "game"]).reset_index(drop=True)


def alike(a: pd.Series, b: pd.Series) -> dict[str, float]:
    return {"r": float(np.corrcoef(a, b)[0, 1]), "spread": float(a.std() / b.std()), "mean": float((a - b).mean()), "miss": float((a - b).std())}  # fmt: skip


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--repo-root", type=Path, default=ROOT)
    for name in ("upstream", "fidelity", "forecasts", "out"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    t = table(a.upstream, a.repo_root, a.fidelity)
    g = games(t, about(a.upstream, a.repo_root))
    x = np.column_stack([g.o + g.d, g.court, g.rest]).astype(float)
    old = g.season.isin(FITTED).to_numpy()
    w = np.linalg.lstsq(x[old], g.y[old].to_numpy(float), rcond=None)[0]
    g["replica"] = x @ w
    f = pd.read_csv(a.forecasts, usecols=list(PUBLISHED)).rename(columns=PUBLISHED)
    z = g[g.season == NOW].merge(f, on="game").dropna(subset=["EPM", "APEX", "JALEN"])
    said: dict[str, Any] = {"weights": w.tolist(), "fitted games": int(old.sum()), "games": len(z),
                            "minutes without a rating": float(t.m[t.o.isna()].sum() / t.m.sum())}  # fmt: skip
    for name, on in {"all": z.gd == z.gd, "before November 20": z.gd < LATER, "after": z.gd >= LATER}.items():  # fmt: skip
        q = z[on]
        said[name] = {"games": len(q)} | {f"{k} against EPM": alike(q[k], q.EPM) for k in ("replica", "APEX", "JALEN")}  # fmt: skip
        said[name]["margin rmse"] = {k: float(np.sqrt(((q.y - q[k]) ** 2).mean())) for k in ("EPM", "replica", "APEX", "JALEN")}  # fmt: skip
    z[["game", "gd", "replica"]].to_parquet(a.out.with_suffix(".parquet"))
    a.out.write_text(json.dumps(said, indent=1))
    for k, v in said.items():
        print(k, json.dumps(json.loads(json.dumps(v), parse_float=lambda s: round(float(s), 3))))


if __name__ == "__main__":
    main()
