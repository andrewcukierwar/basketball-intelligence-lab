"""Do more college and EuroLeague lines help forecast rookies? (#939)

Protocol: docs/research/rookie-lines-939-protocol.md.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from bil.data.college_links_939 import Row
from bil.evaluation.m12_strength import FloatArray

FIRST, SCORED, LAST = 2011, 2017, 2026  # season end years
ENOUGH, FULL = 250.0, 1500.0  # NBA minutes
SHRINK = 300.0
PENALTY = 10.0
RATES = 7


def rookies(box: Path, draft: Mapping[int, int]) -> list[Row]:
    """First regular seasons with their Game Score per 36 minutes."""
    with duckdb.connect() as db:
        found = db.execute(
            """
            WITH s AS (
                SELECT player_id, season_end, sum(played_ms) / 60000 AS mins, any_value(player) AS player,
                       sum(points + 0.4 * field_goals_made - 0.7 * field_goals_attempted
                           - 0.4 * (free_throws_attempted - free_throws_made)
                           + 0.7 * offensive_rebounds + 0.3 * defensive_rebounds + steals
                           + 0.7 * assists + 0.7 * blocks - 0.4 * fouls - turnovers) AS score
                FROM read_parquet(?)
                WHERE game_id LIKE '002%' AND played_ms > 0 AND season_end <= ? GROUP BY 1, 2
            )
            SELECT player_id, season_end, mins, player, 36 * score / mins FROM s
            QUALIFY season_end = min(season_end) OVER (PARTITION BY player_id)
                AND season_end >= ? AND mins >= ? ORDER BY 2, 1
            """,  # noqa: E501
            [str(box), LAST, FIRST, ENOUGH],
        ).fetchall()
    return [
        {"player_id": int(p), "debut": y, "mins": m, "player": n, "value": v, "pick": draft.get(int(p), 61)}  # noqa: E501
        for p, y, m, n, v in found
    ]  # fmt: skip


def before(paths: Sequence[Path], source: str) -> list[Row]:
    """Season lines in one shape: totals by player and season."""
    if source == "college":
        columns = "ncaa_season_end, sum(mins), sum(pts), sum(ast), sum(orb + drb), sum(stl), sum(blk), sum(tov), sum(fga), sum(fta)"  # noqa: E501
        where = "mins > 0"
    else:
        columns = "season_end, sum(mins), sum(points), sum(assists), sum(offensive_rebounds + defensive_rebounds), sum(steals), sum(blocks), sum(turnovers), sum(twos_attempted + threes_attempted), sum(free_throws_attempted)"  # noqa: E501
        where = "before_debut AND mins IS NOT NULL"
    with duckdb.connect() as db:
        found = db.execute(
            f"SELECT player_id, {columns} FROM read_parquet(?) WHERE {where} GROUP BY 1, 2 HAVING sum(mins) > 0",  # noqa: E501,S608
            [[str(p) for p in paths]],
        ).fetchall()
    out = []
    for p, y, m, pts, *rest, fga, fta in found:
        shots = 2 * (fga + 0.44 * fta)
        rates = [40 * v / m for v in (pts, *rest)] + [pts / shots if shots else 0.5]
        out.append({"player_id": int(p), "season": y, "mins": m, "source": source, "rates": rates})
    return out


def latest(players: Sequence[Row], lines: Sequence[Row]) -> list[Row | None]:
    """Each player's last line before his debut season."""
    best: dict[int, Row] = {}
    debut = {r["player_id"]: r["debut"] for r in players}
    for r in lines:
        p = r["player_id"]
        if p in debut and r["season"] < debut[p]:
            if p not in best or (r["season"], r["mins"]) > (best[p]["season"], best[p]["mins"]):
                best[p] = r
    return [best.get(r["player_id"]) for r in players]


def design(players: Sequence[Row], lines: Sequence[Row | None], train: Any) -> FloatArray:
    x = np.zeros((len(players), 3 + RATES))
    pick = np.log([r["pick"] for r in players])
    x[:, 0] = (pick - pick[train].mean()) / pick[train].std()
    for i, source in enumerate(("college", "euroleague")):
        at = np.array([r is not None and r["source"] == source for r in lines])
        if (at & train).sum() < 2:
            continue
        x[at, 1 + i] = 1.0
        rates = np.array([r["rates"] if r and k else [0.0] * RATES for r, k in zip(lines, at, strict=True)])  # noqa: E501  # fmt: skip
        mins = np.array([r["mins"] if r else 0.0 for r in lines])
        mean, sd = rates[at & train].mean(0), rates[at & train].std(0)
        x[at, 3:] = ((rates - mean) / sd * (mins / (mins + SHRINK))[:, None])[at]
    return x


def forecast(players: Sequence[Row], lines: Sequence[Row | None]) -> FloatArray:
    """Each scored debut season from the ones before it."""
    debut = np.array([r["debut"] for r in players])
    real = np.array([r["value"] for r in players])
    weight = np.minimum([r["mins"] for r in players], FULL) / FULL
    out = np.full(real.size, np.nan)
    for y in range(SCORED, LAST + 1):
        train = debut < y
        x = design(players, lines, train)
        a, w = x[train], weight[train]
        level = float(np.average(real[train], weights=w))
        centre = np.average(a, axis=0, weights=w)
        b = a - centre
        beta = np.linalg.solve((b.T * w) @ b + PENALTY * np.eye(b.shape[1]), (b.T * w) @ (real[train] - level))  # noqa: E501  # fmt: skip
        out[debut == y] = level + (x[debut == y] - centre) @ beta
    return out


def gap(new: FloatArray, old: FloatArray, real: FloatArray, weight: FloatArray) -> dict[str, Any]:
    """RMSE change, resampling players."""
    a, b = weight * (new - real) ** 2, weight * (old - real) ** 2
    draw = np.random.default_rng(535).integers(0, real.size, (10_000, real.size))
    total = weight[draw].sum(1)
    moved = np.sqrt(a[draw].sum(1) / total) - np.sqrt(b[draw].sum(1) / total)
    change = np.sqrt(a.sum() / weight.sum()) - np.sqrt(b.sum() / weight.sum())
    return {"players": int(real.size), "delta": float(change), "ci95": np.quantile(moved, [0.025, 0.975]).tolist()}  # noqa: E501  # fmt: skip


def score(a: argparse.Namespace) -> dict[str, Any]:
    with duckdb.connect() as db:
        draft = dict(db.execute(
            "SELECT person_id::BIGINT, min(overall_pick::INT) FROM read_parquet(?, union_by_name=true) "
            "WHERE overall_pick::INT > 0 GROUP BY 1", [str(a.draft / "draft_*.parquet")],
        ).fetchall())  # fmt: skip
    players = rookies(a.box, draft)
    old = before([a.known], "college")
    new = old + before([a.links], "college")
    all_ = new + before([a.euroleague], "euroleague")
    used = {k: latest(players, v) for k, v in {"pick": [], "old": old, "college": new, "euroleague": all_}.items()}  # noqa: E501  # fmt: skip
    made = {k: forecast(players, v) for k, v in used.items()}
    at = np.array([r["debut"] >= SCORED for r in players])
    real = np.array([r["value"] for r in players])
    weight = np.minimum([r["mins"] for r in players], FULL) / FULL
    abroad = at & np.array([r is not None and r["source"] == "euroleague" for r in used["euroleague"]])  # noqa: E501  # fmt: skip
    pairs = (("old", "pick"), ("college", "old"), ("euroleague", "college"), ("euroleague", "old"))
    return {
        "scored": int(at.sum()), "trained_and_scored": len(players),
        "with_line": {k: [sum(r is not None for r in v), int(sum(r is not None and t for r, t in zip(v, at, strict=True)))] for k, v in used.items()},  # noqa: E501
        "rmse": {k: float(np.sqrt(np.average((v - real)[at] ** 2, weights=weight[at]))) for k, v in made.items()},  # noqa: E501
        "all": {f"{n} vs {o}": gap(made[n][at], made[o][at], real[at], weight[at]) for n, o in pairs},  # noqa: E501
        "euroleague_players": {f"{n} vs {o}": gap(made[n][abroad], made[o][abroad], real[abroad], weight[abroad]) for n, o in pairs[2:]},  # noqa: E501
    }  # fmt: skip


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    for flag in ("box", "draft", "known", "links", "euroleague"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    print(json.dumps(score(parser.parse_args()), indent=1))


if __name__ == "__main__":
    main()
