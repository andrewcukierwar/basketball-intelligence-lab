"""Does assignment difficulty add to v10 on held-out games? (#936)

Protocol: docs/research/assignment-difficulty-936-protocol.md.
"""

from __future__ import annotations

import argparse
import json
import pickle
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from bil.evaluation import m12_frontier as fr
from bil.evaluation import m12_strength as st
from bil.evaluation import m12_strength_run as run
from bil.evaluation.m12_strength import FloatArray

MATCHUPS = "processed/matchups-v2-reviewed"
HALF_LIFE, PAD = 250.0, 200.0
KINDS = ("rating", "usage")
ARMS = {"rating": [0], "usage": [1], "both": [0, 1]}
FIRST, DESIGN, HELD_OUT = 2018, tuple(range(2019, 2025)), (2025,)


def difficulty(player: Any, day: Any, top: FloatArray, under: FloatArray, asked: Sequence[tuple[int, int]]) -> dict[tuple[int, int], FloatArray]:  # noqa: E501  # fmt: skip
    """(player, day) to his decayed, padded average over earlier days, less the league's.

    ``top`` and ``under`` hold one row per player-game and one column per kind.
    """
    order = np.argsort(day, kind="stable")
    player, day, top, under = player[order], day[order], top[order], under[order]
    sums: dict[int, tuple[int, FloatArray, FloatArray]] = {}
    kinds = top.shape[1]
    league: tuple[FloatArray, FloatArray] = (np.zeros(kinds), np.zeros(kinds))
    clock, i, found = 0, 0, {}
    for p, d in sorted(asked, key=lambda a: a[1]):
        while i < len(day) and day[i] < d:
            who, at = int(player[i]), int(day[i])
            fade = 0.5 ** ((at - clock) / HALF_LIFE) if clock else 1.0
            league = (league[0] * fade + top[i], league[1] * fade + under[i])
            clock = at
            last, a, b = sums.get(who, (at, np.zeros(kinds), np.zeros(kinds)))
            fade = 0.5 ** ((at - last) / HALF_LIFE)
            sums[who] = (at, a * fade + top[i], b * fade + under[i])
            i += 1
        if not clock:
            found[p, d] = np.zeros(kinds)
            continue
        mean = league[0] / np.maximum(league[1], 1e-9)
        last, a, b = sums.get(p, (d, np.zeros(kinds), np.zeros(kinds)))
        fade = 0.5 ** ((d - last) / HALF_LIFE)
        found[p, d] = (a * fade + PAD * mean) / (b * fade + PAD) - mean
    return found


def load(data: Path) -> tuple[Any, Any, FloatArray, FloatArray]:
    rows = duckdb.execute(
        "SELECT player_id, date_diff('day', DATE '0001-01-01', game_date) + 1, "
        "coalesce(rating_weighted, 0), coalesce(usage_weighted, 0), "
        "coalesce(rating_pp, 0), coalesce(usage_pp, 0) "
        "FROM read_parquet(?) WHERE partial_possessions > 0 ORDER BY game_date, game_id, player_id",
        [str(data / MATCHUPS / "*.parquet")],
    ).fetchall()
    table = np.array(rows, dtype=np.float64)
    return table[:, 0].astype(int), table[:, 1].astype(int), table[:, 2:4], table[:, 4:6]


def game_terms(pool: Sequence[Any], minutes: Mapping[tuple[int, str], Mapping[int, float]], value: Mapping[tuple[int, int], FloatArray]) -> FloatArray:  # noqa: E501  # fmt: skip
    out = np.zeros((len(pool), len(KINDS)))
    for row, g in enumerate(pool):
        day = g.day.toordinal()
        for team, sign in ((g.home_team, 1), (g.away_team, -1)):
            for p, m in minutes.get((g.game_id, team), {}).items():
                out[row] += sign * m / 48 * value[p, day]
    return out


def add(x: FloatArray, miss: FloatArray, season: Any, scored: Sequence[int]) -> tuple[FloatArray, dict[int, list[list[float]]]]:  # noqa: E501  # fmt: skip
    """The fitted term for each scored season, from earlier seasons, with its coefficients."""
    term, fits = np.zeros(miss.size), {}
    for s in scored:
        old, now = (season >= FIRST) & (season < s), season == s
        gram = np.linalg.inv(x[old].T @ x[old])
        beta = gram @ (x[old].T @ miss[old])
        spread = np.sqrt(np.diag(gram) * np.mean((miss[old] - x[old] @ beta) ** 2))
        term[now] = x[now] @ beta
        fits[int(s)] = [[float(b), float(e)] for b, e in zip(beta, spread, strict=True)]
    return term, fits


def score(args: argparse.Namespace) -> dict[str, Any]:
    shared = fr.load_shared(args.shared, args.shared, args.shared, args.shared)
    with (args.known / "lead-30.pkl").open("rb") as stream:
        base = pickle.load(stream)["margins"]["base"]  # noqa: S301 - #835's own output
    pool = shared.pool
    asked = {(p, g.day.toordinal()) for g in pool for t in (g.home_team, g.away_team) for p in shared.minutes.get((g.game_id, t), {})}  # noqa: E501  # fmt: skip
    x = game_terms(pool, shared.minutes, difficulty(*load(args.data), sorted(asked)))
    n = len(pool)
    season = np.array([g.season for g in pool])
    d = st.Design(np.zeros((n, 1)), np.zeros((n, 1)), np.zeros(1), np.zeros(n),
                  np.array([g.margin for g in pool], dtype=np.float64), np.array([g.known_ord for g in pool]),
                  np.array([g.day.toordinal() for g in pool]), season, np.array([g.week_monday_ord for g in pool]))  # noqa: E501  # fmt: skip
    x /= x[season >= FIRST].std(0)
    miss, out = d.margin - base, {}
    for arm, columns in ARMS.items():
        term, fits = add(x[:, columns], miss, season, (*DESIGN, *HELD_OUT))
        whole = season >= FIRST
        _, last = add(x[:, columns], miss, np.where(whole, FIRST, 0), (FIRST + 1,))
        out[arm] = {
            "design": run.gap(d, base + term, base, DESIGN),
            "held_out": run.gap(d, base + term, base, HELD_OUT),
            "by_season": {s: run.gap(d, base + term, base, (s,))["delta"] for s in (*DESIGN, *HELD_OUT)},  # noqa: E501  # fmt: skip
            "points_per_sd": fits,
            "all_seasons": last[FIRST + 1],
        }  # fmt: skip
    out["base"] = {"design": run.rmse(d, base, DESIGN), "held_out": run.rmse(d, base, HELD_OUT)}
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    for flag in ("data", "shared", "known", "output"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    args = parser.parse_args(argv)
    result = score(args)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=1)
    print(json.dumps(result, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
