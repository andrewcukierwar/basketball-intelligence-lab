"""Walk-forward regressions of v10's next miss on past misses, past gaps and context (#787).

Everything is signed home minus away. A team's miss is margin minus v10; its gap is the closing
line's margin minus v10. Each history gives four features: the last three and ten games, a lasting
average, and how fresh news moved the last game away from it.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from datetime import date, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.market_aware import contract as c
from bil.market_aware import importer
from bil.market_aware.corrections import _calibration, compare, refreshes, shifted, verdict
from bil.market_aware.study import (
    DECIDING,
    GAMES_SHA256,
    LATER,
    PURE_MODEL,
    load_games,
    pure_rows,
    refresh,
    schedule,
)

FloatArray = NDArray[np.float64]
TEAMS_SHA256 = "a703b363b66c22d14c6869ad594f994fc47c311febcc1b9a0cd24d3f18ab765a"  # reviewed export
HALF_LIFE, SHRINK = 10.0, 5.0  # games
MIN_GAMES = 200
PENALTIES = (300.0, 1e3, 3e3, 1e4, 3e4, 1e5)
TREES = tuple((depth, leaf) for depth in (2, 3) for leaf in (100, 300, 1000))
HISTORY = ("last_3", "last_10", "lasting", "fresh")
MISS = tuple(f"miss_{h}" for h in HISTORY)
GAP = tuple(f"gap_{h}" for h in HISTORY)
CONTEXT = {
    "roster": ("new_players", "miss_x_new_players", "gap_x_new_players"),
    "role": ("reshuffled", "miss_x_reshuffled", "gap_x_reshuffled"),
    "coach": ("new_coach", "miss_x_new_coach", "gap_x_new_coach"),
    "lineup_news": ("news", "miss_x_news_size", "gap_x_news_size"),
    "schedule": ("rest", "back_to_back", "travel", "altitude"),
    "volatility": ("volatility", "miss_x_volatility", "gap_x_volatility"),
    "season_stage": ("miss_x_early", "gap_x_early"),
}
EXTRAS = tuple(x for group in CONTEXT.values() for x in group)
FEATURES = ("home_court", *MISS, *GAP, *EXTRAS)
ARMS = {
    "results": ("home_court", *MISS),
    "gaps": ("home_court", *GAP),
    "both": ("home_court", *MISS, *GAP),
    "context": FEATURES,
}
CODE = ("contract.py", "importer.py", "study.py", "corrections.py", "regressions.py")


Side = tuple[float, float, float]  # lineup change in points, reshuffled share, new coach


@dataclass
class Team:
    """One team's past games this season, oldest first. A gap is NaN when the game has no line."""

    miss: list[float] = field(default_factory=list)
    gap: list[float] = field(default_factory=list)


def history(values: Sequence[float]) -> dict[str, float]:
    """Four views of a series, each pulled toward zero while games are few.

    A missing value keeps its place, so windows and ages always count games played.
    """
    v = np.asarray(values, dtype=np.float64)

    def average(x: FloatArray, w: FloatArray) -> float:
        known = np.isfinite(x)
        return float(w[known] @ x[known]) / (float(w[known].sum()) + SHRINK)

    def lasting(x: FloatArray) -> float:
        return average(x, 0.5 ** (np.arange(len(x) - 1, -1, -1) / HALF_LIFE))

    fresh = (float(v[-1]) - lasting(v[:-1])) / (1.0 + SHRINK) if len(v) else 0.0
    return {
        "last_3": average(v[-3:], np.ones(len(v[-3:]))),
        "last_10": average(v[-10:], np.ones(len(v[-10:]))),
        "lasting": lasting(v),
        "fresh": fresh if np.isfinite(fresh) else 0.0,
    }


def features(
    game: Mapping[str, Any], home: Team, away: Team, context: tuple[Side, Side]
) -> FloatArray:
    """Uses only games already learned, plus v10's own T-30 lineup and the schedule."""
    sides = [(history(t.miss), history(t.gap)) for t in (home, away)]
    new = (min(game["home_new"], 1.0), min(game["away_new"], 1.0))
    size, moved, coach = ([side[i] for side in context] for i in range(3))
    size = [abs(s) / 5.0 for s in size]
    # Spread of recent misses against a typical 13 points; zero until ten games are in.
    wild = [float(np.std(t.miss[-10:])) / 13.0 - 1.0 if len(t.miss) >= 10 else 0.0 for t in (home, away)]  # noqa: E501  # fmt: skip
    early = [1.0 if len(t.miss) < 15 else 0.0 for t in (home, away)]

    def diff(values: Sequence[float]) -> float:
        return values[0] - values[1]

    def cross(which: int, flags: Sequence[float]) -> float:
        return diff([f * s[which]["lasting"] for f, s in zip(flags, sides, strict=True)])

    row = {
        "home_court": game["home_court"],
        **{f"miss_{h}": diff([s[0][h] for s in sides]) for h in HISTORY},
        **{f"gap_{h}": diff([s[1][h] for s in sides]) for h in HISTORY},
        "new_players": diff(new),
        "miss_x_new_players": cross(0, new),
        "gap_x_new_players": cross(1, new),
        "reshuffled": diff(moved),
        "miss_x_reshuffled": cross(0, moved),
        "gap_x_reshuffled": cross(1, moved),
        "new_coach": diff(coach),
        "miss_x_new_coach": cross(0, coach),
        "gap_x_new_coach": cross(1, coach),
        "news": game["news"] / 5.0,
        "miss_x_news_size": cross(0, size),
        "gap_x_news_size": cross(1, size),
        "rest": game["rest"],
        "back_to_back": game["back_to_back"],
        "travel": game["travel"],
        "altitude": game["altitude"],
        "volatility": diff(wild),
        "miss_x_volatility": cross(0, wild),
        "gap_x_volatility": cross(1, wild),
        "miss_x_early": cross(0, early),
        "gap_x_early": cross(1, early),
    }
    return np.array([row[name] for name in FEATURES], dtype=np.float64)


def build(
    games: Sequence[Mapping[str, Any]],
    lines: Sequence[c.Line],
    context: Mapping[str, Mapping[str, Side]],
) -> FloatArray:
    """One feature row per game, in the order given."""
    teams: dict[tuple[int, str], Team] = defaultdict(Team)
    rows = {}
    for before, line_margin, today in refreshes(games, lines):
        for g in before:
            v10 = g["forecasts"][PURE_MODEL][0]
            gap = line_margin.get(g["game_id"], np.nan) - v10
            for side, sign in (("home", 1.0), ("away", -1.0)):
                team = teams[g["season"], g[side]]
                team.miss.append(sign * (g["margin"] - v10))
                team.gap.append(sign * gap)
        for g in today:
            home, away = teams[g["season"], g["home"]], teams[g["season"], g["away"]]
            here = context[g["game_id"]]
            rows[g["game_id"]] = features(g, home, away, (here[g["home"]], here[g["away"]]))
    return np.array([rows[g["game_id"]] for g in games])


def _fit_ridge(x: FloatArray, y: FloatArray, new: FloatArray) -> FloatArray:
    """Predictions for each penalty. Inputs stay in natural units, so rare flags shrink hardest."""
    gram, moment, eye = x.T @ x, x.T @ y, np.eye(x.shape[1])
    return np.array([new @ np.linalg.solve(gram + p * eye, moment) for p in PENALTIES])


def _fit_trees(x: FloatArray, y: FloatArray, new: FloatArray) -> FloatArray:
    from sklearn.ensemble import HistGradientBoostingRegressor  # type: ignore[import-untyped]

    return np.array(
        [
            HistGradientBoostingRegressor(
                max_iter=40, learning_rate=0.03, max_depth=depth, min_samples_leaf=leaf,
                early_stopping=False, random_state=535,
            ).fit(x, y).predict(new)
            for depth, leaf in TREES
        ]
    )  # fmt: skip


def walk(
    games: Sequence[Mapping[str, Any]], x: FloatArray, trees: bool = False
) -> tuple[dict[str, tuple[float, float, int]], dict[str, dict[str, float]]]:
    """Weekly refits on earlier weeks only; six settings, chosen on earlier forecasts' errors.

    Returns each game's correction and how far training fit flatters the model.
    """
    fit = _fit_trees if trees else _fit_ridge
    y = np.array([g["margin"] - g["forecasts"][PURE_MODEL][0] for g in games])
    week = np.array([(g["ordinal"] - 1) // 7 for g in games])
    paths = np.zeros((6, len(games)))
    chosen, scored = 5, np.zeros(len(games), dtype=bool)
    out: dict[str, tuple[float, float, int]] = {}
    saved: dict[str, list[float]] = {"deciding": [0.0, 0.0, 0.0], "later": [0.0, 0.0, 0.0]}
    season = np.array([g["season"] for g in games])
    for w in np.unique(week):
        now, past = week == w, week < w
        if past.sum() >= MIN_GAMES:
            if scored.any():
                chosen = int(np.argmin(((paths[:, scored] - y[scored]) ** 2).sum(axis=1)))
            seen = np.concatenate([x[now], x[past]])
            made = fit(x[past], y[past], seen)
            paths[:, now] = made[:, : now.sum()]
            fitted = made[chosen, now.sum() :]
            total = saved["deciding" if season[now][0] in DECIDING else "later"]
            total[0] += float(np.mean(y[past] ** 2 - (y[past] - fitted) ** 2)) * int(now.sum())
            total[1] += float(np.sum(y[now] ** 2 - (y[now] - paths[chosen, now]) ** 2))
            total[2] += int(now.sum())
            scored |= now
        for i in np.flatnonzero(now):
            out[games[int(i)]["game_id"]] = (
                float(paths[chosen, i]),
                0.0,
                chosen if past.sum() >= MIN_GAMES else -1,
            )
    return out, {
        p: {"saved_in_training": a / max(n, 1.0), "saved_on_new_games": b / max(n, 1.0)}
        for p, (a, b, n) in saved.items()
    }


def _job(
    job: tuple[Sequence[Mapping[str, Any]], FloatArray, bool],
) -> tuple[dict[str, tuple[float, float, int]], dict[str, dict[str, float]]]:
    return walk(*job)


def run(
    games: Sequence[Mapping[str, Any]],
    lines: Sequence[c.Line],
    context: Mapping[str, Mapping[str, Side]],
    pure: c.PureSnapshot,
    root: Path,
) -> dict[str, Any]:
    games = [g for g in games if PURE_MODEL in g["forecasts"]]
    if {g["game_id"]: g for g in pure_rows(games)} != {k: dict(v) for k, v in pure.rows.items()}:
        raise c.ContractError("the export and the sealed Pure snapshot disagree")
    ids = {g["game_id"] for g in games}
    lines = [x for x in lines if x.game_id in ids]
    x = build(games, lines, context)
    at = {name: i for i, name in enumerate(FEATURES)}
    jobs = {a: (games, x[:, [at[n] for n in names]], False) for a, names in ARMS.items()}
    jobs["trees"] = (games, x, True)
    for group, names in CONTEXT.items():
        jobs[f"context_without_{group}"] = (games, np.delete(x, [at[n] for n in names], 1), False)
    jobs["context_without_fresh"] = (games, np.delete(x, [at["miss_fresh"], at["gap_fresh"]], 1), False)  # noqa: E501  # fmt: skip
    jobs["fresh_only"] = (games, x[:, [at[n] for n in ("home_court", "miss_fresh", "gap_fresh")]], False)  # noqa: E501  # fmt: skip
    jobs["lasting_only"] = (games, x[:, [at[n] for n in ("home_court", "miss_lasting", "gap_lasting")]], False)  # noqa: E501  # fmt: skip
    with ProcessPoolExecutor(max_workers=4) as pool:
        done = dict(zip(jobs, pool.map(_job, jobs.values()), strict=True))
    moves = {a: m for a, (m, _) in done.items()}
    base = {g["game_id"]: list(g["forecasts"][PURE_MODEL]) for g in games}
    fc = {"v10": base} | {a: shifted(games, m) for a, m in moves.items()}
    main = (*ARMS, "trees")
    pairs = [
        ("both", "results"),
        *((a, "v10") for a in main),
        ("context", "both"),
        ("trees", "context"),
        *(("context", a) for a in moves if a.startswith("context_")),
        ("fresh_only", "v10"),
        ("lasting_only", "v10"),
    ]
    periods = {"deciding": DECIDING, "later": LATER} | {str(s): (s,) for s in (*DECIDING, *LATER)}
    rows = {p: [g for g in games if g["season"] in s] for p, s in periods.items()}
    scores = {p: compare(r, fc, pairs) for p, r in rows.items() if r}
    decide = scores["deciding"]
    end = date.fromisoformat(max(g["game_date"] for g in games)) + timedelta(days=1)
    table = schedule(games)
    whole = c.eligible_lines(
        lines, table, target_day=end, refresh_at=refresh(end), tier="retrospective"
    )
    code = sha256(b"".join((Path(__file__).parent / n).read_bytes() for n in CODE)).hexdigest()
    saved = [{"game_id": i, **{a: [*fc[a][i], moves[a][i][2]] for a in main}} for i in sorted(ids)]
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    _, digest = c.write_output(
        root, "forecasts.json", saved, eligible=whole, pure=pure, games=table, code_sha256=code
    )
    record = {
        "issue": 787,
        "contract": c.VERSION,
        "lineage": c.MARKET,
        "tier": "retrospective",
        "prospective_claim": False,
        "games_sha256": GAMES_SHA256,
        "teams_sha256": TEAMS_SHA256,
        "pure_sha256": pure.sha256,
        "lines_sha256": whole.digest,
        "forecasts_sha256": digest,
        "code_sha256": code,
        "tests": {
            "gaps_add_to_results": verdict(decide, "both", "results"),
            "both_improves_v10": verdict(decide, "both", "v10"),
            "context_adds_to_both": verdict(decide, "context", "both"),
            "trees_add_to_context": verdict(decide, "trees", "context"),
        },
        "scores": scores,
        "calibration": {
            p: {a: {k: v for k, v in _calibration(rows[p], moves[a]).items() if not k.startswith("inside")} for a in main}  # noqa: E501
            for p in ("deciding", "later")
        },
        "overfit": {a: done[a][1] for a in main},
        "weeks_on_setting": {
            a: {str(k): n for k, n in sorted(Counter({(g["ordinal"] - 1) // 7: moves[a][g["game_id"]][2] for g in games}.values()).items())}  # noqa: E501
            for a in main
        },
        "flagged_team_games": {
            "new_coach": sum(context[g["game_id"]][g[s]][2] for g in games for s in ("home", "away")),  # noqa: E501
            "new_players_10_percent": sum(g[f"{s}_new"] >= 0.1 for g in games for s in ("home", "away")),  # noqa: E501
        },
    }  # fmt: skip
    c._write_once(root / "results.json", json.dumps(record, indent=1, sort_keys=True).encode())
    return record


def load_teams(path: Path) -> dict[str, dict[str, Side]]:
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != TEAMS_SHA256:
        raise c.ContractError("team context digest mismatch")
    return {
        game: {team: (v[0], v[1], v[2]) for team, v in sides.items()}
        for game, sides in json.loads(raw)["teams"].items()
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("games", "teams", "pure", "data", "output"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    parser.add_argument("--pure-sha256", required=True)
    a = parser.parse_args(argv)
    games = load_games(a.games)
    pure = c.load_pure(a.pure, a.pure_sha256)
    lines, _ = importer.load_lines(a.data, {g["event_id"]: g["game_id"] for g in games})
    record = run(games, lines, load_teams(a.teams), pure, a.output)
    print(json.dumps(record["tests"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
