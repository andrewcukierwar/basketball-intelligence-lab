"""Development-only retrospective comparison of #567 rotations and APEX (#1005)."""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from bil.models import m12_rotations as rot
from bil.models.availability_calibration import BASIS_HISTORICAL
from bil.models.sub13_minutes import allocate


def missed_minutes(pred: list[float], actual: list[float]) -> float:
    """Half L1 includes players absent from the pregame pool with forecast zero."""
    if (
        not np.isfinite(pred + actual).all()
        or min(pred + actual) < 0
        or abs(sum(pred) - 240) > 1e-6
        or sum(actual) > 240.000001
    ):
        raise ValueError("invalid allocation")
    return (
        sum(abs(p - y) for p, y in zip(pred, actual, strict=True)) + max(0, 240 - sum(actual))
    ) / 2


def forecast(
    game: str, team: int, inputs: list[tuple[int, float, float, float]], sigma: float, draws: int
) -> list[list[float]]:
    players = [
        rot.PlayerInput(pid, p, min(1, start / p) if p else 0, conditional)
        for pid, p, start, conditional in inputs
    ]
    roster = rot.make_team_game(
        game_id=game, team_id=str(team), players=players, basis=BASIS_HISTORICAL
    )
    cfg = rot.SamplerConfig(
        n_draws=draws,
        seed=int(game) * 10**10 + team,
        fixed_ot_periods=0,
        cond_sigma=sigma,
        store_lineups=False,
    )
    result = rot.sample_rotations(roster, cfg)
    if result.n_succeeded != draws:
        raise rot.InfeasibleRosterError("incomplete draw set")
    return [[draw.minutes[p.player_id] for p in players] for draw in result.draws]


def run(path: Path, draws: int = 64) -> dict[str, Any]:
    with duckdb.connect() as db:
        sigma = db.execute(
            """select stddev_pop(actual_min-cond_min) from read_parquet(?)
          where season_end between 2019 and 2021 and actual_played=1""",
            [str(path)],
        ).fetchone()
        if not sigma or not sigma[0]:
            raise ValueError("missing historical residual scale")
        groups = db.execute(
            """select season_end,game_id,team_id,is_playoffs,max(has_report),
          list([player_id::double,p_play,p_start,cond_min,min_t30,actual_min,st_questionable] order by player_id)
          from read_parquet(?) where season_end between 2022 and 2024
          group by 1,2,3,4 order by 1,2,3""",
            [str(path)],
        ).fetchall()
    if not groups:
        raise ValueError("no development rows")
    totals: dict[str, list[list[float]]] = defaultdict(list)
    if draws < 2:
        raise ValueError("at least two draws required")
    skipped = []
    paired: dict[str, list[list[float]]] = defaultdict(list)
    active_hits = active_n = 0
    for year, game, team, po, reported, rows in groups:
        data = [(int(r[0]), r[1], r[2], r[3]) for r in rows]
        actual = [r[5] for r in rows]
        base = missed_minutes([r[4] for r in rows], actual)
        simple = allocate({pid: p * m for pid, p, _, m in data})
        if not simple:
            raise ValueError("infeasible simple allocation")
        plain = missed_minutes([simple.get(pid, 0) for pid, *_ in data], actual)
        try:
            sim = np.asarray(forecast(str(game), int(team), data, sigma[0], draws))
        except rot.InfeasibleRosterError:
            skipped.append(
                dict(year=year, game=game, team=team, playoffs=bool(po), base=base, plain=plain)
            )
            continue
        sampled = missed_minutes(sim.mean(axis=0).tolist(), actual)
        lo, hi = np.quantile(sim, [0.1, 0.9], axis=0)
        coverage = float(np.mean((lo <= actual) & (actual <= hi)))
        active = np.asarray(actual) > 0
        active_hits += int(((lo <= actual) & (actual <= hi) & active).sum())
        active_n += int(active.sum())
        paired[str(game)].append([plain - base, sampled - base])
        tags = ["all", str(year), "PO" if po else "RS", "reported" if reported else "no_report"]
        if any(r[6] for r in rows):
            tags.append("questionable")
        if sum(actual) < 239.99:
            tags.append("missing_player_minutes")
        for tag in tags:
            totals[tag].append([base, plain, sampled, coverage, max(0, 240 - sum(actual))])
    if not paired or not active_n:
        raise ValueError("no feasible games with active players")
    # Resample both sides together, weighting each retained team-game equally.
    clustered = np.array([[len(values), *np.sum(values, axis=0)] for values in paired.values()])
    rng = np.random.default_rng(1005)
    boot = []
    for _ in range(2000):
        sums = clustered[rng.integers(0, len(clustered), len(clustered))].sum(axis=0)
        boot.append(sums[1:] / sums[0])
    return dict(
        paired_plain_and_sampled_minus_apex_95=np.quantile(boot, [0.025, 0.975], axis=0).tolist(),
        played_candidate_coverage=active_hits / active_n,
        draws=draws,
        sd=sigma[0],
        eligible=len(groups),
        skipped=skipped,
        columns=["APEX", "plain", "sampled", "candidate_80pct_coverage", "omitted_min"],
        means={k: [len(v), np.mean(v, axis=0).tolist()] for k, v in totals.items()},
    )


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1])), indent=2))
