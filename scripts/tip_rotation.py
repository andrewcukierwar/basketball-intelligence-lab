"""Rotation forecasts from previous box scores and possession-based player priors."""

from __future__ import annotations

import argparse
import hashlib
from collections import defaultdict
from itertools import groupby
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from scipy.linalg import solve  # type: ignore[import-untyped]
from scipy.sparse import csr_matrix  # type: ignore[import-untyped]
from sklearn.ensemble import HistGradientBoostingRegressor  # type: ignore[import-untyped]
from tip_margin_replay import calendar


def rapm(build: Path, first: int, end: int) -> pd.DataFrame:
    # Weighted prior seasons + earlier calendar months only. Net effect in pts/100.
    rows = []
    gram: dict[int, Any] = {}
    for s in range(first - 3, end + 1):
        with np.load(build / f"panels/{s - 1}.npz") as z:
            reg = z["reg"]
            off = z["off"]
            deff = z["defn"]
            seg = z["idx"]
            ft = z["ft"]
            day = z["day"][reg] - 719163
            ctx = z["ctx"][reg]
            Y = z["Y"][reg, :2].astype(float)
        pids, cols = np.unique(np.column_stack((off, deff)), return_inverse=True)
        cols = cols.reshape((-1, 10))
        # Positive offense and negative defense produce a common half-net coefficient.
        vals = np.tile([1.0] * 5 + [-1.0] * 5, len(cols))
        idx = np.arange(0, len(vals) + 1, 10)
        design = csr_matrix((vals, cols.ravel(), idx), shape=(len(cols), len(pids)))
        seg_design = csr_matrix((ft, (seg, np.arange(len(seg)))), shape=(len(reg), len(seg)))
        if not np.allclose(np.bincount(seg, weights=ft), 1):
            raise ValueError("incomplete segment weights")
        design = seg_design[reg] @ design
        weights = 1 / (
            1 + (np.maximum(0, np.abs(ctx[:, 1]) - 18 + (ctx[:, 4] + ctx[:, 5]) * 10) / 10) ** 2
        )
        wdesign = design.multiply(weights[:, None]).tocsr()
        month = day.astype("datetime64[D]").astype("datetime64[M]").astype(int)
        y = Y - 108.0 - 1.4 * ctx[:, 0, None]
        # Only already observed identities included in each month's fit. Sufficient statistics
        # are mapped into the active player universe at prediction time.
        for m in np.unique(month):
            if s >= first:
                all_ids = np.unique(np.concatenate([v[0] for v in gram.values()]))
                h = np.eye(len(all_ids)) * 3500
                rhs = np.zeros((len(all_ids), 2))
                for when, (ids, g, v) in gram.items():
                    ids2 = np.searchsorted(all_ids, ids)
                    wt = 0.5 ** ((m - when) / 14)
                    h[np.ix_(ids2, ids2)] += wt * g
                    rhs[ids2] += wt * v
                beta = solve(h, rhs, assume_a="pos", check_finite=False) * 2
                rows.append(
                    pd.DataFrame(dict(month=m, player_id=all_ids, raw=beta[:, 0], luck=beta[:, 1]))
                )
            sel = month == m
            X = design[sel]
            Xw = wdesign[sel]
            ids = np.unique(X.indices)
            gram[m] = (pids[ids], (Xw.T @ X).toarray()[np.ix_(ids, ids)], (Xw.T @ y[sel])[ids])
            gram = {t: v for t, v in gram.items() if t >= m - 35}
    return pd.concat(rows, ignore_index=True)


def rotation(build: Path, data: Path, end: int, *, preseason: bool) -> pd.DataFrame:
    db = duckdb.connect(config={"threads": 2})
    history = db.execute(
        """select game_id,game_date::date,team_id,player_id,m,season_end from read_parquet(?) where season_end between 2012 and ? and not is_playoffs and m>0 order by game_date,game_id,team_id,player_id""",
        [str(build / "logs_2027.parquet"), end],
    ).fetchall()
    pre = warmups(db, data.parent / "raw", end) if preseason else []
    db.close()
    frame = past_minutes(history, pre)
    if preseason:
        verify_warmups(frame, end)
    return frame


def warmups(db: duckdb.DuckDBPyConnection, raw: Path, end: int) -> list[tuple[Any, ...]]:
    """Licensed historical mirror (#938), not the supplemental gap archive."""
    return db.execute(
        """WITH dates AS (
           SELECT game_id, game_date FROM read_parquet(?) WHERE game_id LIKE '001%'
           UNION SELECT game_id, game_date FROM read_parquet(?) WHERE game_id LIKE '001%'
        ), boxes AS (
           SELECT game_id, team_id, player_id, played_ms/60000. AS minutes, season_end
           FROM read_parquet(?) WHERE game_id LIKE '001%' AND played_ms > 0
           AND season_end BETWEEN 2013 AND ? AND team_id BETWEEN 1610612737 AND 1610612766
           QUALIFY sum(played_ms) OVER (PARTITION BY game_id,team_id) >= 235*60000
        )
        SELECT game_id,game_date::date,team_id,player_id,minutes,season_end
        FROM boxes JOIN dates USING(game_id) WHERE game_date IS NOT NULL
        ORDER BY game_date,game_id,team_id,player_id""",
        [str(raw / "stats-mirror-936-v3" / f"{name}.parquet") for name in ("game", "schedule")]
        + [str(raw / "stats-mirror-936-v2/box.parquet"), end],
    ).fetchall()


def verify_warmups(rows: pd.DataFrame, end: int) -> None:
    """Check usable history in actual opening-game features, not just raw files."""
    openers = rows[(rows.n == 0) & (rows.warmn > 0)]
    if openers.groupby("year").team.nunique().to_dict() != {y: 30 for y in range(2013, end + 1)}:
        raise ValueError("missing preseason minutes at team opener")


def past_minutes(history: list[tuple[Any, ...]], pre: list[tuple[Any, ...]]) -> pd.DataFrame:
    """Candidate identity is based on appearances strictly before the date of play."""
    warm: Any = defaultdict(lambda: defaultdict(list))
    played: Any = defaultdict(lambda: defaultdict(dict))
    for g, d, t, p, m, s in pre:
        warm[s][t, p].append((d, m))
    for g, d, t, p, m, s in history:
        played[s][d, g, t][p] = m
    rows = []
    old: dict[int, list[float]] = {}
    oldteam: dict[int, int] = {}
    for s, season in sorted(played.items()):
        cur: Any = defaultdict(list)
        count: Any = defaultdict(int)
        team: dict[int, int] = {}
        debut = min(key[0] for key in season)
        preseason = {k: [m for d, m in logs if d < debut] for k, logs in warm[s].items()}
        # For transfers, assign the latest preseason club seen before opening night.
        preteam = {
            p: t
            for _, t, p in sorted(
                (day, t, p) for (t, p), logs in warm[s].items() for day, _ in logs if day < debut
            )
        }
        for d, items in groupby(sorted(season.items()), key=lambda z: z[0][0]):
            slate = list(items)
            for (_, g, t), actual in slate:
                n = count[t]
                count[t] += 1
                if s >= 2013:
                    pool = {p for p, tm in team.items() if tm == t}
                    if n <= 10:
                        pool |= {p for p, tm in preteam.items() if tm == t and p not in team}
                        pool |= {
                            p
                            for p, tm in oldteam.items()
                            if tm == t and p not in team and p not in preteam
                        }
                    for p in sorted(pool):
                        prior = old.get(p, [])
                        warmup = preseason.get((t, p), [])
                        logs = cur[t, p]
                        indices = [j for j, v in logs]
                        v = [v for j, v in logs]
                        gap = (n - 1 - indices[-1]) if v else n
                        if gap > 14:
                            continue
                        recent = sum(m for j, m in logs if j >= n - 5) / max(1, min(n, 5))
                        role = sum(v[-10:]) / max(1, len(v[-10:]))
                        ob = sum(prior) / max(1, len(prior))
                        x = (
                            len(prior),
                            ob,
                            oldteam.get(p) == t,
                            len(warmup),
                            sum(warmup) / max(1, len(warmup)),
                            warmup[-1] if warmup else 0,
                            n,
                            len(v),
                            gap,
                            recent,
                            role,
                            v[-1] if v else 0,
                            len(v) / max(n, 1),
                        )
                        rows.append((s, d, g, t, p, *x, actual.get(p, 0.0)))
            for (_, g, t), actual in slate:
                for p, m in actual.items():
                    cur[t, p].append((count[t] - 1, m))
                    team[p] = t
        oldteam = team
        old = {p: [m for j, m in cur[t, p]] for p, t in team.items()}
    columns = "year day gid team player_id oldn oldrole same warmn preseason finale n games gap recent role prev freq actual".split()
    return pd.DataFrame(rows, columns=columns)


STATE = "f20465ca50a1eec3e7e3879a82bdc5b8e7fa223c6861d2c099e04bbf2c9e96b1"


def projections(rows: pd.DataFrame, ratings: pd.DataFrame) -> pd.DataFrame:
    """Learn minutes using the four previous seasons (two initially)."""
    rows = rows.copy()
    rows["month"] = pd.to_datetime(rows.day).values.astype("datetime64[M]").astype(int)
    t = rows.merge(ratings, on=["month", "player_id"], how="left", validate="m:1")
    t[["raw", "luck"]] = t[["raw", "luck"]].fillna(-2.5)
    cols = "oldn oldrole same warmn preseason finale n games gap recent role prev freq".split()
    for y in range(2015, 2019):
        train = t.year.between(y - 4, y - 1)
        test = t.year == y
        model = HistGradientBoostingRegressor(
            max_iter=48,
            max_leaf_nodes=10,
            learning_rate=0.09,
            min_samples_leaf=90,
            random_state=1029,
            early_stopping=False,
        )
        model.fit(t.loc[train, cols], t.actual[train])
        t.loc[test, "guess"] = np.maximum(0, model.predict(t.loc[test, cols]))
    t = t[t.year >= 2015].copy()
    t["impact"] = (0.8 * t.raw + 0.2 * t.luck) * t.guess
    total = t.groupby(["gid", "team"], as_index=False)[["guess", "impact"]].sum()
    # Relative rotation weights; score a five-player team. Shrink the blend when
    # the pool is thin, rather than assigning large weights to missing players.
    total["impact"] *= 5 / total.guess
    if not np.isfinite(total.impact).all():
        raise ValueError("empty rotation")
    return total


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("build", "data", "ledger", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument(
        "--preseason",
        action="store_true",
        help="Use dated preseason minutes (round 4); default reproduces round 3 without them.",
    )
    parser.add_argument(
        "--split",
        action="store_true",
        help="Use split offensive and defensive effects (round 5, regular history only).",
    )
    args = parser.parse_args()
    if args.split and args.preseason:
        parser.error("choose one historical arm")
    if hashlib.sha256(args.ledger.read_bytes()).hexdigest() != STATE:
        raise ValueError("not the pinned round two forecasts")
    f = pd.read_csv(args.ledger, dtype={"game_id": str}, parse_dates=["day"])
    with duckdb.connect() as db:
        games = calendar(db, args.build, 2018)
    early = games[games.year >= 2015].copy()
    early["gid"] = early.game_id.astype(int)
    if args.split:
        from bil.models.tip_split import split_ratings

        ratings = split_ratings(args.build, 2018)
        if set(early.day.values.astype("datetime64[M]").astype(int)) != set(ratings.month):
            raise ValueError("incomplete prior months")
    else:
        ratings = rapm(args.build, 2013, 2018)
    teams = projections(
        rotation(args.build, args.data, 2018, preseason=args.preseason),
        ratings,
    )
    for side in ["home", "away"]:
        early = early.merge(
            teams.rename(
                columns={"team": side, "guess": side + "_depth", "impact": side + "_rating"}
            ),
            on=["gid", side],
            how="left",
            validate="1:1",
        )
    early["rotation"] = early.home_rating - early.away_rating + early.schedule
    early["weight"] = 0.4 * (early[["home_depth", "away_depth"]].min(axis=1) / 200).clip(upper=1)
    keys = ["game_id", "day", "year", "margin"]
    result = f.merge(early[[*keys, "rotation", "weight"]], on=keys, how="left", validate="1:1")
    if not result.rotation.notna().equals(result.year.lt(2019)):
        raise ValueError("incomplete projection coverage")
    result["anchor"] = result.candidate
    result["rotation"] = result.rotation.fillna(result.anchor)
    result["candidate"] += result.weight.fillna(0) * (result.rotation - result.anchor)
    result[[*keys, "anchor", "rotation", "candidate"]].to_csv(
        args.output, mode="x", index=False, float_format="%.9f"
    )


if __name__ == "__main__":
    main()
