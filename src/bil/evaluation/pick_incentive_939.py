"""Do teams that own their pick lose more in the spring? (#939)

Protocol: docs/research/pick-incentive-939-protocol.md.
"""

from __future__ import annotations

import argparse
import json
import pickle
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from bil.data.game_context import conference
from bil.evaluation import m12_frontier as fr
from bil.evaluation.m12_strength import FloatArray

TUNE, OLD = range(1997, 2005), range(2005, 2019)  # season end years
CHOOSE, LATER = range(2019, 2024), range(2024, 2027)
PLAY_IN = 2021
SPRING = (3, 4)  # March and April
#: Games each team was to play, as known in March. Seasons that ended early count in full
PLANNED = {1999: 50, 2012: 66, 2021: 72}
LENGTH = 82


@dataclass(frozen=True)
class Game:
    id: int
    season: int
    day: date
    home: int
    away: int
    margin: int


def games(box: Path, schedule: Path) -> list[Game]:
    """Every regular-season game with its result, in order of date."""
    with duckdb.connect() as db:
        rows = db.execute(
            """
            SELECT s.game_id::BIGINT, s.season_end, s.game_date::DATE, home_team_id, away_team_id,
                   sum(b.points) FILTER (WHERE b.team_id = home_team_id)
                 - sum(b.points) FILTER (WHERE b.team_id = away_team_id)
            FROM read_parquet(?) s JOIN read_parquet(?) b USING (game_id)
            WHERE s.game_id LIKE '002%' AND s.season_end <= ? AND s.status = 3
            GROUP BY ALL ORDER BY 3, 1
            """,
            [str(schedule), str(box), max(LATER)],
        ).fetchall()
    return [Game(int(i), y, d, h, a, int(m)) for i, y, d, h, a, m in rows if m]


def elo(played: Sequence[Game], step: float, home: float, keep: float) -> FloatArray:
    """The margin expected before each game, in points."""
    rating: dict[int, float] = defaultdict(float)
    out, season = [], 0
    for g in played:
        if g.season != season:
            season = g.season
            for t in rating:
                rating[t] *= keep
        expected = rating[g.home] - rating[g.away] + home
        out.append(expected)
        moved = step * (g.margin - expected)
        rating[g.home] += moved
        rating[g.away] -= moved
    return np.array(out)


def tuned(played: Sequence[Game]) -> tuple[float, float, float]:
    """The best Elo of a small grid on the tuning seasons after their first."""
    early = [g for g in played if g.season in TUNE]
    real = np.array([g.margin for g in early])
    at = np.array([g.season > min(TUNE) for g in early])
    grid = [(s, h, k) for s in (0.04, 0.05, 0.06, 0.07, 0.08) for h in (3.0, 3.5, 4.0, 4.5) for k in (0.5, 0.65, 0.8)]  # noqa: E501  # fmt: skip
    return min(grid, key=lambda p: float(np.mean((real - elo(early, *p))[at] ** 2)))


def standings(played: Sequence[Game]) -> dict[tuple[int, int], str]:
    """(game, team) for games in March and April: ``out``, ``settled`` or ``open``, that morning."""
    found: dict[tuple[int, int], str] = {}
    by_season: dict[int, list[Game]] = defaultdict(list)
    for g in played:
        by_season[g.season].append(g)
    for season, mine in by_season.items():
        length = dict.fromkeys(
            (t for g in mine for t in (g.home, g.away)), PLANNED.get(season, LENGTH)
        )
        place = (10 if season >= PLAY_IN else 8) - 1
        side = {t: conference(t, season - 1) for t in length}
        won: Counter[int] = Counter()
        lost: Counter[int] = Counter()
        at = 0
        for g in mine:
            while mine[at].day < g.day:
                p = mine[at]
                won[p.home if p.margin > 0 else p.away] += 1
                lost[p.away if p.margin > 0 else p.home] += 1
                at += 1
            if g.day.month not in SPRING:
                continue
            for team in (g.home, g.away):
                half = [t for t in length if side[t] == side[team]]
                left = {t: length[t] - won[t] - lost[t] for t in half}
                last = sorted(half, key=lambda t: (lost[t] - won[t], t))[place]
                behind = ((won[last] - won[team]) + (lost[team] - lost[last])) / 2
                if behind >= max(3.0, left[team] / 3):
                    found[g.id, team] = "out"
                elif all(
                    won[t] > won[team] + left[team] or won[t] + left[t] < won[team]
                    for t in half
                    if t != team
                ):
                    found[g.id, team] = "settled"
                else:
                    found[g.id, team] = "open"
    return found


def gone(picks: Path) -> set[tuple[int, int]]:
    """(season end, team) whose own pick had left before March 1."""
    with duckdb.connect() as db:
        return set(
            db.execute(
                "SELECT draft, own_team_id FROM read_parquet(?) WHERE traded AND "
                "holder_team_id <> own_team_id AND NOT on_draft_day AND "
                "coalesce(first_trade::DATE < make_date(draft, 3, 1), true)",
                [str(picks)],
            ).fetchall()
        )


def protected(spring: Path) -> set[tuple[int, int]]:
    """(season end, team) whose own pick was traded with a protection on March 1."""
    with duckdb.connect() as db:
        return set(db.execute("SELECT draft, team_id FROM read_parquet(?) WHERE protected", [str(spring)]).fetchall())  # noqa: E501  # fmt: skip


def features(played: Sequence[Game], state: Mapping[tuple[int, int], str], left: set[tuple[int, int]]) -> FloatArray:  # noqa: E501  # fmt: skip
    """Home minus away: out and owning the pick, out without it, seed settled."""
    rows = []
    for g in played:
        row = [0.0, 0.0, 0.0]
        for team, sign in ((g.home, 1.0), (g.away, -1.0)):
            now = state.get((g.id, team))
            if now == "out":
                row[int((g.season, team) in left)] += sign
            elif now == "settled":
                row[2] += sign
        rows.append(row)
    return np.array(rows)


def team_games(played: Sequence[Game], state: Mapping[tuple[int, int], str], left: set[tuple[int, int]], at: Any) -> list[int]:  # noqa: E501  # fmt: skip
    """Teams out and owning their pick, out without it, and settled, both teams of a game counted."""
    n = Counter(
        (state.get((g.id, t)), (g.season, t) in left)
        for g, keep in zip(played, at, strict=True)
        if keep
        for t in (g.home, g.away)
    )
    return [n["out", False], n["out", True], n["settled", False] + n["settled", True]]


def solve(x: FloatArray, y: FloatArray) -> tuple[FloatArray, FloatArray]:
    """Least squares and its standard errors."""
    inverse = np.linalg.inv(x.T @ x)
    beta = inverse @ x.T @ y
    noise = float(np.sum((y - x @ beta) ** 2)) / (y.size - x.shape[1])
    return beta, np.sqrt(np.diag(inverse) * noise)


def compare(new: FloatArray, old: FloatArray, group: Any) -> dict[str, Any]:
    """RMSE change, resampling groups of games."""
    _, at = np.unique(group, return_inverse=True)
    n, a, b = (np.bincount(at, w) for w in (np.ones(new.size), new**2, old**2))
    draw = np.random.default_rng(535).integers(0, n.size, (10_000, n.size))
    moved = np.sqrt(a[draw].sum(1) / n[draw].sum(1)) - np.sqrt(b[draw].sum(1) / n[draw].sum(1))
    low, high, top = np.quantile(moved, [0.025, 0.975, 0.995])
    return {"rmse": float(np.sqrt(np.mean(new**2))), "delta": float(np.sqrt(np.mean(new**2)) - np.sqrt(np.mean(old**2))),
            "ci95": [float(low), float(high)], "upper99": float(top)}  # fmt: skip


def score(a: argparse.Namespace) -> dict[str, Any]:
    played = games(a.box, a.schedule)
    settings = tuned(played)
    expected = elo(played, *settings)
    state, left = standings(played), gone(a.picks)
    x3 = features(played, state, left)
    x, rest = x3[:, :2], x3[:, 2:]
    season = np.array([g.season for g in played])
    spring = np.array([g.day.month in SPRING for g in played])
    week = np.array([g.season * 100 + g.day.isocalendar().week for g in played])
    # The protocol's unit: a pair of teams in one week. Whole weeks are shown too, as elsewhere
    pair = np.array(
        [
            f"{w} {min(g.home, g.away)} {max(g.home, g.away)}"
            for w, g in zip(week, played, strict=True)
        ]
    )  # noqa: E501
    real = np.array([g.margin for g in played], dtype=float)
    pool = fr.load_shared(a.shared, a.shared, a.shared, a.shared).pool
    with a.known.open("rb") as stream:
        v10 = pickle.load(stream)["margins"]["base"]  # noqa: S301 - #937's own output
    by_id = {g.game_id: (m, g.margin) for g, m in zip(pool, v10, strict=True)}
    if any(g.id in by_id and by_id[g.id][1] != g.margin for g in played):
        raise ValueError("a result differs from the harness")
    theirs = np.array([by_id[g.id][0] if g.id in by_id else np.nan for g in played])
    error = np.where(np.isin(season, OLD), real - expected, real - theirs)
    good = spring & np.isfinite(error)
    old = good & np.isin(season, OLD)
    both, both_se = solve(x[old].sum(1, keepdims=True), error[old])
    beta, se = solve(x[old], error[old])
    settled, settled_se = solve(rest[old], error[old])
    safe = protected(a.protections)
    still = left - safe  # a protected pick rewards losing, whoever has it in the end
    x4 = features(played, state, still)
    guarded, guarded_se = solve(x4[old][:, :2], error[old])
    refit = np.full(real.size, np.nan)
    for y in (*CHOOSE, *LATER):
        now, past = good & (season == y), good & np.isin(season, range(min(OLD), y))
        refit[now] = x[now] @ solve(x[past], error[past])[0]
    arms = {
        "out": x.sum(1) * both[0],
        "ledger": x @ beta,
        "refit": refit,
        "settled": rest @ settled,
        "protections": x4[:, :2] @ guarded,
    }
    made: dict[str, Any] = {
        "elo": settings, "old_games": int(old.sum()), "team_games": team_games(played, state, left, old),
        "both": [float(both[0]), float(both_se[0])], "own": [float(beta[0]), float(se[0])],
        "gone": [float(beta[1]), float(se[1])],
        "settled": [float(settled[0]), float(settled_se[0])],
        "protections": [guarded.tolist(), guarded_se.tolist()],
    }  # fmt: skip
    for name, years in (("choose", CHOOSE), ("later", LATER)):
        at = good & np.isin(season, years)
        own, own_se = solve(x3[at], error[at])
        guard, guard_se = solve(x4[at], error[at])
        made[name] = {
            "games": int(at.sum()), "team_games": team_games(played, state, left, at),
            "v10_rmse": float(np.sqrt(np.mean(error[at] ** 2))),
            "v10_error_own_gone_settled": [own.tolist(), own_se.tolist()],
            "v10_error_with_protections": [guard.tolist(), guard_se.tolist()],
            "team_games_with_protections": team_games(played, state, still, at),
            "protections_against_ledger": compare((error - arms["protections"])[at], (error - arms["ledger"])[at], pair[at]),
            "arms": {k: compare((error - v)[at], error[at], pair[at]) for k, v in arms.items()},
            "arms_by_week": {k: compare((error - v)[at], error[at], week[at])["ci95"] for k, v in arms.items()},  # noqa: E501
        }  # fmt: skip
    return made


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    for flag in ("box", "schedule", "picks", "protections", "known", "shared"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    print(json.dumps(score(parser.parse_args()), indent=1))


if __name__ == "__main__":
    main()
