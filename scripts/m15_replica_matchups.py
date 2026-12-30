"""Matchup skills the ratings did not use yet: threes and points allowed by the man guarded (#1047).

    python scripts/m15_replica_matchups.py TABLE SKILLS

Adds ``skill-guarded_three_pct.npz`` and ``skill-guarded_points.npz`` to SKILLS, the folder of
``m15_replica_skills27.py present``, by the present engine. No EPM value is read.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import duckdb
import numpy as np

from bil.models import skills_1031 as sk

STATS = {"guarded_three_pct": True, "guarded_points": False}
FIRST, LAST = 2018, 2027


def counts(stat: str, table: Path, r: dict[str, np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
    """What a player allowed as a defender in each row's game, and of how many."""
    c = duckdb.sql(
        f"SELECT game_id::BIGINT g, player_id p, n_guarded_three_pct n, d_guarded_three_pct d FROM '{table}' WHERE m > 0"
    ).fetchnumpy()
    key = np.asarray(c["g"]) * 10_000_000 + np.asarray(c["p"])
    order = np.argsort(key)
    want = r["game"] * 10_000_000 + r["player"]
    spot = order[np.minimum(np.searchsorted(key[order], want), len(key) - 1)]
    there = key[spot] == want
    n, d = (np.where(there, np.ma.filled(c[k].astype(float), np.nan)[spot], np.nan) for k in "nd")
    if stat == "guarded_points":
        # Points from the field; free throws are not counted by matchup
        return 2 * r["n_guarded_two_pct"] + 3 * n, r["d_guarded_turnovers"]
    return n, d


def one(job: tuple[str, Path, Path]) -> str:
    stat, table, skills = job
    r = dict(np.load(skills / "rows.npz"))
    n, d = counts(stat, table, r)
    g = sk.Games(*(r[k] for k in ("player", "day", "season", "playoffs", "opponent", "poss", "age", "traits")))  # fmt: skip
    s = sk.Stat(n, d, STATS[stat])
    lg = sk.league(g, s)
    opp = sk.opponent(g, s, lg)
    rate = np.full(len(lg), np.nan)
    for season in range(FIRST + 1, LAST + 1):
        p = sk.prepare(g, s, lg, opp, season)
        at, value, _ = sk.apply(g, s, p, sk.tune(g, s, lg, p, season), season)
        rate[at] = value
    np.savez(skills / f"skill-{stat}.npz", rate=rate, league=lg, opponent=opp)
    return stat


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    for name in ("table", "skills"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    with ProcessPoolExecutor(2) as pool:
        print(list(pool.map(one, [(s, a.table, a.skills) for s in STATS])))


if __name__ == "__main__":
    main()
