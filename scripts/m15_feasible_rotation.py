"""Development-only projection of archived play, start and minutes expectations."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import duckdb
import numpy as np
from scipy.optimize import minimize  # type: ignore[import-untyped]


def project(teams: np.ndarray, players: np.ndarray, forecast: np.ndarray) -> np.ndarray:
    """Project (play, start, minutes/48) with equal squared loss in those units."""
    n = len(players)
    if forecast.shape != (n, 3) or teams.shape != (n,) or not np.isfinite(forecast).all():
        raise ValueError("invalid forecast")
    if len(set(zip(teams, players, strict=True))) != n or len(np.unique(teams)) != 2:
        raise ValueError("expected two unique team rosters")
    if np.any(forecast < 0) or np.any(forecast > 1 + 1e-8):
        raise ValueError("outside unit scale")
    team = (teams == np.unique(teams)[:, None]).astype(float)
    ids, counts = np.unique(players, return_counts=True)
    shared = (players == ids[counts > 1, None]).astype(float)
    p, s, m = np.eye(3 * n).reshape(n, 3, -1).transpose(1, 0, 2)
    equal = np.vstack([team @ s, team @ m])
    ineq = np.vstack([p - s, p - m, -shared @ p])
    rhs = np.r_[np.zeros(2 * n), -np.ones(len(shared))]
    initial = forecast.ravel()
    upper = np.ones_like(forecast)
    upper[forecast[:, 2] == 0, 2] = 0
    result = minimize(
        lambda x: 0.5 * np.sum((x - initial) ** 2),
        initial,
        jac=lambda x: x - initial,
        method="SLSQP",
        bounds=list(zip(np.zeros_like(initial), upper.ravel(), strict=True)),
        constraints=[
            dict(type="eq", fun=lambda x: equal @ x - 5, jac=lambda x: equal),
            dict(type="ineq", fun=lambda x: ineq @ x - rhs, jac=lambda x: ineq),
        ],
        options={"ftol": 1e-10, "maxiter": 100},
    )
    x = np.asarray(result.x)
    if (
        not result.success
        or not np.isfinite(x).all()
        or np.max(abs(equal @ x - 5)) > 1e-7
        or np.min(ineq @ x - rhs) < -1e-7
        or np.min(x) < -1e-7
        or np.max(x - upper.ravel()) > 1e-7
    ):
        raise ValueError(f"infeasible projection: {result.message}")
    return x.reshape(n, 3)


def run(path: Path) -> dict[str, object]:
    with duckdb.connect() as db:
        data = db.execute(
            """with pool as (
          select game_id,team_id,player_id,season_end,is_playoffs,p_play,p_start,min_t30,
                 actual_played,actual_min from read_parquet(?) where season_end between 2022 and 2024),
        starters as (select game_id,team_id,player_id,1 as starter
          from 'data/processed/appearance-670/v2/appearances.parquet'
          where started and season_end between 2022 and 2024)
        select game_id::bigint,team_id::bigint,player_id,season_end,is_playoffs,
               p_play,p_start,min_t30/48,actual_played,coalesce(starter,0),actual_min
        from pool left join starters using(game_id,team_id,player_id)
        order by 1,2,3""",
            [str(path)],
        ).fetchall()
    a = np.asarray(data, dtype=float)
    if a.shape != (174826, 11) or not np.isfinite(a).all() or len(np.unique(a[:, 0])) != 3943:
        raise ValueError("unexpected development sample")
    if (
        a[:, 9].sum() != 39412
        or not np.isin(a[:, 8:10], [0, 1]).all()
        or (a[:, 9] > a[:, 8]).any()
        or (a[:, 10] < 0).any()
    ):
        raise ValueError("unexpected labels or starter coverage")
    pairs = []
    totals: dict[str, np.ndarray] = {}
    now = time.perf_counter()
    for game in np.split(a, np.flatnonzero(np.diff(a[:, 0])) + 1):
        key = f"{int(game[0, 3])}-" + ("PO" if game[0, 4] else "RS")
        before = game[:, 5:8]
        after = project(game[:, 1], game[:, 2], before)
        target = game[:, 8:11]
        missing = 480 - target[:, 2].sum()
        by_side = (game[:, 1] == np.unique(game[:, 1])[:, None]).astype(float)
        if np.max(abs(by_side @ before[:, 2] - 5)) > 1e-7:
            raise ValueError("baseline side does not sum to 240")
        if np.max(by_side @ target[:, 2]) > 240 + 1e-6:
            raise ValueError("invalid actual minutes")
        stats = [len(game), 2]
        for arm in [before, after]:
            stats.extend(((arm[:, :2] - target[:, :2]) ** 2).sum(axis=0))
            stats.append((abs(48 * arm[:, 2] - target[:, 2]).sum() + missing) / 2)
        pairs.append(stats)
        totals.setdefault(key, np.zeros(8))[:] += stats
    out: dict[str, object] = {"seconds": time.perf_counter() - now}
    totals["all"] = np.sum(list(totals.values()), axis=0)
    for key, t in totals.items():
        out[key] = dict(
            candidates=int(t[0]),
            sides=int(t[1]),
            play_brier=(t[[2, 5]] / t[0]).tolist(),
            start_brier=(t[[3, 6]] / t[0]).tolist(),
            half_l1=(t[[4, 7]] / t[1]).tolist(),
        )
    # Ratio estimates. Center the paired difference by the game-specific
    # denominator so the two teams stay together with unequal roster sizes.
    games = np.asarray(pairs)
    denom = games[:, [0, 0, 1]]
    delta = games[:, 5:8] - games[:, 2:5]
    mean = delta.sum(axis=0) / denom.sum(axis=0)
    se = np.std(delta - denom * mean, axis=0, ddof=1) * np.sqrt(len(games)) / denom.sum(axis=0)
    out["paired_delta_95"] = dict(
        zip(
            ["play_brier", "start_brier", "half_l1"],
            np.column_stack((mean - 1.96 * se, mean + 1.96 * se)).tolist(),
            strict=True,
        )
    )
    return out


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1])), indent=2))
