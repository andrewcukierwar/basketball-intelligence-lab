"""Inputs, development fit and held-out test of the anchored simulator (#795).

Rules: docs/research/m12-anchored-sim-protocol.md. Constants come from development seasons only.
No market input.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import time
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.evaluation.m12_totals import mean_difference
from bil.evaluation.sub13_baseline import DEV, STRESS
from bil.evaluation.sub13_development import digest, write
from bil.models import m12_anchored_sim as sim
from bil.models.m12_anchored_sim import KNOTS, PF, PTS, STATS, Constants, Side

FloatArray = NDArray[np.float64]
Table = dict[str, NDArray[Any]]

DRAWS = 1000
WORKERS = 4
ROUNDS, FIT_DRAWS = 12, 400
TOP = 5
COMBOS = {"pra": (0, 1, 2), "pr": (0, 1), "pa": (0, 2), "ra": (1, 2), "stocks": (4, 5)}
RANGE = (0.10, 0.90)
PACE_POINTS, SHOT_POINTS = 113.0, 95.0  # team points moved by a unit change in each


# --- inputs -----------------------------------------------------------------------------------


def build(cache: Path, data: Path, panel: Path, darko_run: Path, rows: Path, lines: Path, totals: Path, output: Path) -> None:  # noqa: E501  # fmt: skip
    """One row per projected player, joined to the two heads and pregame skills."""
    from bil.evaluation import m12_frontier as fr
    from bil.evaluation import m12_lines_rows as lr
    from bil.evaluation.m12_totals import box_scores
    from bil.models import m12_direct_margin_v2 as v2
    from bil.models.plus2 import darko
    from bil.models.plus2.data import Players, load_possessions

    if output.exists():
        raise FileExistsError(output)
    with np.load(rows, allow_pickle=False) as saved:
        keep = np.isin(saved["season"], (*DEV, *STRESS))
        r = {n: saved[n][keep] for n in ("game_id", "season", "day", "week", "home", "player_id",
                                         "minutes", "uncertain", "played", "actual",
                                         "actual_minutes")}  # fmt: skip
    record = json.loads((lines / "results.json").read_text())
    if digest(lines / "lines.csv") != record["lines_sha256"] or digest(rows) != record["rows_sha256"]:  # noqa: E501  # fmt: skip
        raise ValueError("stat lines do not match their record")
    with (lines / "lines.csv").open(newline="") as stream:
        saved_lines = list(csv.DictReader(stream))
    ids = [(int(x["game_id"]), int(x["player_id"])) for x in saved_lines]
    if ids != list(zip(r["game_id"].tolist(), r["player_id"].tolist(), strict=True)):
        raise ValueError("stat lines are not in row order")
    r["lines"] = np.array([[float(x[f"{s}_mean"]) for s in STATS] for x in saved_lines])

    shared = fr.load_shared(cache, cache, cache, cache)
    players = Players(data, load_possessions(panel))
    dynamics = json.loads((darko_run / "results.json").read_text())
    if any(dynamics["audit"]["input_hashes"].get(k) != v for k, v in players.hashes.items()):
        raise ValueError("player inputs differ from the DARKO+ run")
    seen = darko.observations(players)
    state = darko.Filter(
        seen, lr.saved_dynamics(dynamics), darko.starting_state(players, seen), players.birth,
        darko.ageing_curves(seen, players.birth), 0,
    )  # fmt: skip
    level = lr.league_levels(players)
    skills = np.zeros((keep.sum(), len(lr.SKILLS)))
    for day in np.unique(r["day"]):
        at = np.flatnonzero(r["day"] == day)
        mean, _ = state.skills(int(day))
        who = [players.index[int(p)] for p in r["player_id"][at]]
        skills[at] = mean[who] + level[int(r["season"][at[0]])]
    r["skills"] = skills

    wanted = set(r["game_id"].tolist())
    games = [g for g in shared.pool if g.game_id in wanted]
    _, logs, _ = v2.load_extended_games_and_logs(data, [*DEV, *STRESS])
    names = {g.game_id_str for g in games}
    boxes = box_scores(games, [b for season in logs.values() for b in season if b.game_id in names])
    with (totals / "forecasts.csv").open(newline="") as stream:
        env = {int(x["game_id"]): x for x in csv.DictReader(stream)}
    order = sorted(wanted)
    r["g_id"] = np.array(order)
    r["g_anchor"] = np.array([[float(env[i][c]) for c in ("home_points", "away_points", "pace")] for i in order])  # noqa: E501  # fmt: skip
    r["g_actual"] = np.array(
        [[*boxes[i].points, boxes[i].pace, round((48 / boxes[i].scale - 48) / 5)] for i in order]
    )
    r["hashes"] = np.array([digest(p) for p in (rows, lines / "lines.csv", totals / "forecasts.csv")])  # noqa: E501  # fmt: skip
    output.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(output, **r)
    print({k: v.shape for k, v in r.items()})


@dataclass(frozen=True)
class Game:
    """Pregame inputs plus where the game's rows are."""

    game_id: int
    pace: float
    sides: tuple[Side, Side]
    rows: tuple[NDArray[np.int64], NDArray[np.int64]]


def load(path: Path) -> Table:
    with np.load(path, allow_pickle=False) as saved:
        return {k: saved[k] for k in saved.files}


def games_of(t: Table, seasons: Sequence[int]) -> list[Game]:
    from bil.evaluation.m12_lines_rows import SKILLS

    s = {n: t["skills"][:, i] for i, n in enumerate(SKILLS)}
    share3 = np.clip(s["fg3_share"], 0.02, 0.98)
    free = np.maximum(s["fta"], 0.05) * np.clip(s["ft_pct"], 0.3, 0.98)
    two = 2 * np.maximum(s["fga"], 0.5) * (1 - share3) * np.clip(s["fg2_pct"], 0.2, 0.8)
    own, other = np.maximum(s["oreb"], 0.05), np.maximum(s["dreb"], 0.05)
    anchor = dict(zip(t["g_id"].tolist(), t["g_anchor"], strict=True))
    picked = np.flatnonzero(np.isin(t["season"], seasons))
    cuts = np.flatnonzero(np.diff(t["game_id"][picked])) + 1
    out = []
    for at in np.split(picked, cuts):
        gid = int(t["game_id"][at[0]])
        rows = (at[t["home"][at]], at[~t["home"][at]])
        sides = [
            Side(
                float(anchor[gid][i]), t["minutes"][w], t["uncertain"][w], t["lines"][w],
                np.clip(s["fg2_pct"][w], 0.3, 0.75), np.clip(s["fg3_pct"][w], 0.2, 0.5),
                np.clip(s["ft_pct"][w], 0.4, 0.95), (free / (free + two))[w],
                (own / (own + other))[w],
            )
            for i, w in enumerate(rows)
        ]  # fmt: skip
        out.append(Game(gid, float(anchor[gid][2]), (sides[0], sides[1]), rows))
    return out


# --- moments shared by the real games and the simulated ones ------------------------------------


def pair_sums(x: FloatArray, a: NDArray[np.bool_], b: NDArray[np.bool_] | None = None) -> FloatArray:  # noqa: E501  # fmt: skip
    """Over pairs of different players: sum of products, pairs, and each side's sum."""
    xa, n = (x * a).sum(1), a.sum(1)
    if b is None:
        first = float((xa * (n - 1)).sum())
        return np.array([(xa**2 - (x**2 * a).sum(1)).sum(), (n * (n - 1)).sum(), first, first])
    xb, m = (x * b).sum(1), b.sum(1)
    return np.array([(xa * xb).sum(), (n * m).sum(), (xa * m).sum(), (xb * n).sum()])


def covariance(total: FloatArray) -> FloatArray:
    """Covariance from summed ``pair_sums`` (last axis)."""
    n = np.maximum(total[..., 1], 1e-9)
    return np.asarray(total[..., 0] / n - (total[..., 2] / n) * (total[..., 3] / n))


def side_moments(lines: FloatArray, projected: FloatArray, active: NDArray[np.bool_], minutes: FloatArray, stats: FloatArray) -> dict[str, FloatArray]:  # noqa: E501  # fmt: skip
    """Sums and counts of errors against the pregame forecasts, for one team-game."""
    top = np.zeros(projected.size, dtype=bool)
    top[np.argsort(-projected, kind="stable")[:TOP]] = True
    first, rest = active & top, active & ~top
    err = (stats - lines) * active[..., None]
    late = (minutes - projected) * active
    out = {
        "square": np.array([(err**2).sum((0, 1)), np.full(len(STATS), active.sum())]),
        "square_minutes": np.array([[(late**2 * g).sum() for g in (first, rest)],
                                    [g.sum() for g in (first, rest)]]),
        "mean_minutes": np.array([[(late * g).sum() for g in (first, rest)],
                                  [g.sum() for g in (first, rest)]]),
        "minutes_first": pair_sums(late, first),
        "minutes_cross": pair_sums(late, first, rest),
    }  # fmt: skip
    for i, s in enumerate(STATS):
        out[f"{s}_first"] = pair_sums(err[..., i], first)
        out[f"{s}_cross"] = pair_sums(err[..., i], first, rest)
    return out


def ratio(parts: Sequence[Mapping[str, FloatArray]], name: str) -> FloatArray:
    total = np.sum([p[name] for p in parts], axis=0)
    return np.asarray(total[0] / np.maximum(total[1], 1e-9))


def linked(parts: Sequence[Mapping[str, FloatArray]], name: str) -> float:
    return float(covariance(np.sum([p[name] for p in parts], axis=0)))


def correlation(cov: FloatArray) -> float:
    return float(cov[0, 1] / np.sqrt(cov[0, 0] * cov[1, 1]))


# --- one game -----------------------------------------------------------------------------------


def crps(sample: FloatArray, y: float) -> float:
    x = np.sort(sample)
    n = x.size
    spread = float(((2 * np.arange(1, n + 1) - n - 1) * x).sum()) / n**2
    return float(np.abs(x - y).mean()) - spread


def coverage(sample: FloatArray, y: float) -> tuple[float, float]:
    """Whether the 80% range holds ``y`` and the chance the draws themselves give the range."""
    low, high = np.quantile(sample, RANGE, method="inverted_cdf")
    return float(low <= y <= high), float(((sample >= low) & (sample <= high)).mean())


def one_game(g: Game, k: Constants, draws: int, detail: Mapping[str, NDArray[Any]] | None = None) -> dict[str, Any]:  # noqa: E501  # fmt: skip
    d = sim.simulate(g.sides[0], g.sides[1], g.pace, k, draws, (795, g.game_id))
    pts = d.points.astype(np.float64)
    out: dict[str, Any] = {
        "game_id": g.game_id, "mean": pts.mean(0), "cov": np.cov(pts.T),
        "win": float((pts[:, 0] > pts[:, 1]).mean()), "overtime": float((d.overtimes > 0).mean()),
        "blowout": float((np.abs(pts[:, 0] - pts[:, 1]) >= 20).mean()),
        "foul_cov": float(np.cov(d.team[0]["pf"], d.team[1]["pf"])[0, 1]),
        "sides": [
            side_moments(s.lines, s.minutes, d.active[i], d.minutes[i], d.players[i].astype(np.float64))
            for i, s in enumerate(g.sides)
        ],
    }  # fmt: skip
    player_mean = []
    for i in (0, 1):
        n = np.maximum(d.active[i].sum(0), 1)
        player_mean.append(
            np.column_stack([d.minutes[i].sum(0) / draws, d.active[i].mean(0),
                             d.players[i].sum(0) / n[:, None]])
        )  # fmt: skip
    out["player_mean"] = player_mean
    if detail is None:
        return out
    # Everything below compares draws with results, and is used for scoring only.
    actual, total = detail["points"], pts.sum(1)
    margin = pts[:, 0] - pts[:, 1]
    out["score"] = [
        *coverage(total, float(actual.sum())), *coverage(margin, float(actual[0] - actual[1])),
        crps(total, float(actual.sum())), crps(margin, float(actual[0] - actual[1])),
    ]  # fmt: skip
    rng = np.random.default_rng((7950, g.game_id))
    combos, duos = [], []
    for i, rows in enumerate(g.rows):
        for j, row in enumerate(rows):
            if not detail["played"][row]:
                continue
            x = d.players[i][d.active[i][:, j], j].astype(np.float64)
            loose = np.column_stack([rng.permutation(x[:, s]) for s in range(len(STATS))])
            y = detail["actual"][row]
            line = [float(row)]
            for cols in COMBOS.values():
                sample, truth = x[:, cols].sum(1), float(y[list(cols)].sum())
                other = loose[:, cols].sum(1)
                line += [crps(sample, truth), crps(other, truth), *coverage(sample, truth),
                         *coverage(other, truth)]  # fmt: skip
            combos.append(line)
        # The two leading scorers' joint points, when both played.
        a, b = np.argsort(-g.sides[i].lines[:, PTS], kind="stable")[:2]
        if detail["played"][rows[a]] and detail["played"][rows[b]]:
            both = d.active[i][:, a] & d.active[i][:, b]
            x, z = (d.players[i][both, c, PTS].astype(np.float64) for c in (a, b))
            truth = float(detail["actual"][rows[[a, b]], PTS].sum())
            other = x + rng.permutation(z)
            duos.append([crps(x + z, truth), crps(other, truth), *coverage(x + z, truth),
                         *coverage(other, truth)])  # fmt: skip
    out["combos"], out["duos"] = combos, duos
    return out


_STATE: dict[str, Any] = {}


def _start(path: Path, seasons: Sequence[int]) -> None:
    t = load(path)
    _STATE["games"] = games_of(t, seasons)
    _STATE["detail"] = {n: t[n] for n in ("played", "actual")}
    _STATE["points"] = dict(zip(t["g_id"].tolist(), t["g_actual"][:, :2], strict=True))


def _work(job: tuple[NDArray[np.int64], Constants, int, bool]) -> list[dict[str, Any]]:
    at, k, draws, full = job
    out = []
    for i in at:
        g = _STATE["games"][i]
        detail = {**_STATE["detail"], "points": _STATE["points"][g.game_id]} if full else None
        out.append(one_game(g, k, draws, detail))
    return out


def play(pool: ProcessPoolExecutor, at: NDArray[np.int64], k: Constants, draws: int, full: bool = False) -> list[dict[str, Any]]:  # noqa: E501  # fmt: skip
    jobs = [(part, k, draws, full) for part in np.array_split(at, WORKERS * 8) if part.size]
    return [g for part in pool.map(_work, jobs) for g in part]


# --- the real games -----------------------------------------------------------------------------


@dataclass(frozen=True)
class Real:
    """What happened, measured against the same forecasts."""

    season: NDArray[np.int64]
    week: NDArray[np.int64]
    points: FloatArray
    anchor: FloatArray
    pace: FloatArray
    overtimes: NDArray[np.int64]
    sides: list[list[dict[str, FloatArray]]]
    foul_cov: float


def real(t: Table, games: Sequence[Game]) -> Real:
    place = {int(i): j for j, i in enumerate(t["g_id"])}
    at = np.array([place[g.game_id] for g in games])
    first = [g.rows[0][0] for g in games]
    sides = [
        [side_moments(s.lines, s.minutes, t["played"][w][None], t["actual_minutes"][w][None],
                      t["actual"][w][None])
         for s, w in zip(g.sides, g.rows, strict=True)]
        for g in games
    ]  # fmt: skip
    fouls = np.array([[((t["actual"][w, PF] - s.lines[:, PF]) * t["played"][w]).sum()
                       for s, w in zip(g.sides, g.rows, strict=True)] for g in games])  # fmt: skip
    return Real(
        t["season"][first], t["week"][first], t["g_actual"][at, :2], t["g_anchor"][at, :2],
        t["g_actual"][at, 2] / t["g_anchor"][at, 2], t["g_actual"][at, 3].astype(np.int64),
        sides, float(np.cov(fouls.T)[0, 1]),
    )  # fmt: skip


def flat(sides: Sequence[Sequence[dict[str, FloatArray]]]) -> list[dict[str, FloatArray]]:
    return [s for pair in sides for s in pair]


# --- development fit ----------------------------------------------------------------------------


def hat(x: FloatArray) -> FloatArray:
    """Piecewise-linear weights of ``x`` on ``KNOTS``."""
    return np.stack([np.interp(x, KNOTS, row) for row in np.eye(KNOTS.size)], axis=1)


def smooth_fit(x: FloatArray, y: FloatArray, penalty: float, scale: FloatArray | None = None) -> FloatArray:  # noqa: E501  # fmt: skip
    """Least squares on the knots with a second-difference penalty."""
    z = hat(x) if scale is None else hat(x) * scale[:, None]
    bend = np.diff(np.eye(KNOTS.size), 2, axis=0)
    return np.asarray(np.linalg.solve(z.T @ z + penalty * bend.T @ bend + 1e-3 * np.eye(KNOTS.size), z.T @ y))  # noqa: E501  # fmt: skip


def first_constants(t: Table, games: Sequence[Game], r: Real) -> Constants:
    """Directly measured pieces: chance of playing, minutes against the margin, pace."""
    rows = np.concatenate([w for g in games for w in g.rows])
    gap = np.abs(r.points[:, 0] - r.points[:, 1])
    swing = np.concatenate(
        [
            np.full(sum(w.size for w in g.rows), v)
            for g, v in zip(games, gap - gap.mean(), strict=True)
        ]  # noqa: E501  # fmt: skip
    )
    extra = np.concatenate(
        [np.full(sum(w.size for w in g.rows), v) for g, v in zip(games, r.overtimes, strict=True)]
    )
    m, played = t["minutes"][rows], t["played"][rows]
    sure = ~t["uncertain"][rows]
    y = played.astype(np.float64)
    chance = np.clip(smooth_fit(m[sure], y[sure], 50.0), 0.02, 1.0)
    listed = np.clip(smooth_fit(m[~sure], y[~sure], 50.0), 0.02, 1.0)
    base = np.where(sure, np.interp(m, KNOTS, chance), np.interp(m, KNOTS, listed))
    play_slope = smooth_fit(m, y - base, 50.0 * float((swing**2).mean()), swing)
    even = played & (extra == 0)
    expected = np.minimum(m / base, 44.0)
    late = t["actual_minutes"][rows] - expected
    # Slope of minutes on the margin, after removing the average miss at each level.
    late = late - hat(expected) @ smooth_fit(expected[even], late[even], 50.0)
    slope = smooth_fit(expected[even], late[even], 50.0 * float((swing**2).mean()), swing[even])
    return Constants(
        pace_sd=float(r.pace.std()), play=chance, play_uncertain=listed, play_margin=play_slope,
        minutes_margin=slope,
    )  # fmt: skip


def targets(r: Real) -> dict[str, Any]:
    err = r.points - r.anchor
    cov = np.cov(err.T)
    sides = flat(r.sides)
    return {
        "team_variance": float((cov[0, 0] + cov[1, 1]) / 2), "team_covariance": float(cov[0, 1]),
        "overtime": float((r.overtimes > 0).mean()), "foul_covariance": r.foul_cov,
        "square": ratio(sides, "square"), "square_minutes": ratio(sides, "square_minutes"),
        "regulars": linked(sides, "minutes_first"),
    }  # fmt: skip


def simulated(found: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    cov = np.mean([g["cov"] for g in found], axis=0)
    sides = flat([g["sides"] for g in found])
    return {
        "team_variance": float((cov[0, 0] + cov[1, 1]) / 2), "team_covariance": float(cov[0, 1]),
        "overtime": float(np.mean([g["overtime"] for g in found])),
        "foul_covariance": float(np.mean([g["foul_cov"] for g in found])),
        "square": ratio(sides, "square"), "square_minutes": ratio(sides, "square_minutes"),
        "regulars": linked(sides, "minutes_first"),
    }  # fmt: skip


def update(k: Constants, want: Mapping[str, Any], have: Mapping[str, Any], total: float, mean_square: FloatArray, shared_terms: bool) -> Constants:  # noqa: E501  # fmt: skip
    """One damped moment-matching step."""

    def nudge(sd: float, gap: float) -> float:
        return float(np.sqrt(max(sd**2 + 0.8 * gap, 1e-8)))

    # Pace moves both teams' points; its drag on shooting sets how far.
    push = PACE_POINTS - SHOT_POINTS * k.pace_drag
    gap = 0.8 * (want["team_covariance"] - have["team_covariance"]) / max(k.pace_sd, 1e-3) ** 2
    pull = (PACE_POINTS - np.sqrt(max(push**2 + gap, 100.0))) / SHOT_POINTS
    # Reverting leads lowers the variance of the margin and leaves the total alone.
    margin = [2 * (v["team_variance"] - v["team_covariance"]) for v in (want, have)]
    revert = k.revert + 0.8 * (margin[1] - margin[0]) / (4 * margin[0])
    if not shared_terms:  # match the team variance instead, with no shared terms
        pull = 0.0
        revert = k.revert + 0.8 * (have["team_variance"] / want["team_variance"] - 1) / 2
    fouls = (want["foul_covariance"] - have["foul_covariance"]) / 15.0**2
    late = k.late_tie * np.clip(want["overtime"] / max(have["overtime"], 1e-3), 0.5, 2.0)
    form = np.maximum(k.form + 0.8 * (want["square"] - have["square"]) / mean_square, 0.0)
    wide = np.sqrt(want["square_minutes"] / have["square_minutes"])
    turn = nudge(k.rotation_sd, 2 * float(want["regulars"] - have["regulars"]))
    # Regulars and the rest are matched separately, joined between 20 and 26 minutes.
    share = np.interp(KNOTS, sim.REGULAR, [0.0, 1.0])
    return replace(
        k, pace_drag=float(pull), revert=float(np.clip(revert, 0.0, 0.9)),
        whistle_sd=nudge(k.whistle_sd, fouls) if shared_terms else 0.0, late_tie=float(min(late, 0.9)), form=form,
        minutes_sd=np.clip(k.minutes_sd * (share * wide[0] + (1 - share) * wide[1]), 0.5, 15.0),
        level=k.level / total, rotation_sd=turn,
    )  # fmt: skip


def fit(path: Path, output: Path, seasons: Sequence[int] = DEV) -> None:
    if output.exists():
        raise FileExistsError(output)
    t = load(path)
    games = games_of(t, seasons)
    r = real(t, games)
    start, want = first_constants(t, games, r), targets(r)
    rows = np.concatenate([w for g in games for w in g.rows])
    square = (t["lines"][rows][t["played"][rows]] ** 2).mean(0)
    order = np.random.default_rng(795).permutation(len(games))
    fitted: dict[str, Constants] = {}
    history: dict[str, Any] = {}
    with ProcessPoolExecutor(WORKERS, initializer=_start, initargs=(path, seasons)) as pool:
        for name in ("anchored", "no_shared"):
            both = name == "anchored"
            k = (
                start
                if both
                else replace(fitted["anchored"], pace_sd=0.0, pace_drag=0.0, whistle_sd=0.0)
            )
            steps = []
            for step in range(ROUNDS):
                at = np.sort(order[: 800 if step < ROUNDS - 3 else len(games)])
                found = play(pool, at, k, FIT_DRAWS)
                have = simulated(found)
                bias = float(np.mean([g["mean"].sum() for g in found]) / r.anchor[at].sum(1).mean())
                steps.append(
                    {**{n: np.asarray(v).tolist() for n, v in have.items()}, "level": bias}
                )
                k = update(k, want, have, bias, square, both)
            fitted[name], history[name] = k, steps
            print(
                name,
                {n: np.round(v, 3).tolist() for n, v in have.items()},
                round(bias, 5),
                flush=True,
            )
    output.parent.mkdir(parents=True, exist_ok=True)
    write(output, {
        "issue": 795, "seasons": list(seasons), "inputs_sha256": digest(path),
        "constants": {n: v.record() for n, v in fitted.items()},
        "targets": {n: np.asarray(v).tolist() for n, v in want.items()}, "history": history,
    })  # fmt: skip


# --- held-out test ------------------------------------------------------------------------------


def rmse(e: FloatArray) -> float:
    return float(np.sqrt(np.mean(e**2)))


def covariance_interval(sides: Sequence[Sequence[Mapping[str, FloatArray]]], name: str, week: NDArray[np.int64]) -> list[float]:  # noqa: E501  # fmt: skip
    _, at = np.unique(week, return_inverse=True)
    per = np.array([np.sum([s[name] for s in pair], axis=0) for pair in sides])
    weekly = np.stack([np.bincount(at, column) for column in per.T], axis=1)
    pick = np.random.default_rng(535).integers(0, len(weekly), (10000, len(weekly)))
    draws = covariance(weekly[pick].sum(1))
    return [float(v) for v in np.quantile(draws, [0.025, 0.975])]


def summary(t: Table, games: Sequence[Game], r: Real, found: Sequence[Mapping[str, Any]], at: NDArray[np.bool_]) -> dict[str, Any]:  # noqa: E501  # fmt: skip
    """Compare one arm's draws with the real games picked by ``at``."""
    pick = np.flatnonzero(at).tolist()
    runs, week = [found[i] for i in pick], r.week[pick]
    truth, anchor = r.points[pick], r.anchor[pick]
    mean = np.array([g["mean"] for g in runs])
    score = np.array([g["score"] for g in runs])
    sums = np.array([[1.0, 1.0], [1.0, -1.0]])
    err, base = (truth - mean) @ sums.T, (truth - anchor) @ sums.T
    have, sides, want_sides = simulated(runs), flat([g["sides"] for g in runs]), [r.sides[i] for i in pick]  # noqa: E501  # fmt: skip
    want = flat(want_sides)
    cov = np.cov((truth - anchor).T)
    won = (truth[:, 0] > truth[:, 1]).astype(np.float64)
    win = np.clip([g["win"] for g in runs], 0.5 / DRAWS, 1 - 0.5 / DRAWS)
    out: dict[str, Any] = {
        "games": len(pick),
        "game": {
            n: {
                "rmse": rmse(err[:, i]), "anchor_rmse": rmse(base[:, i]),
                "simulated_minus_anchor": float(((mean - anchor) @ sums.T)[:, i].mean()),
                "coverage_80": float(score[:, 2 * i].mean()), "nominal_80": float(score[:, 2 * i + 1].mean()),  # noqa: E501
                "crps": float(score[:, 4 + i].mean()),
            }
            for i, n in enumerate(("total", "margin"))
        },
        "win": {"log_loss": float(-np.mean(won * np.log(win) + (1 - won) * np.log(1 - win))),
                "brier": float(np.mean((win - won) ** 2))},
        "overtime": {"real": float((r.overtimes[pick] > 0).mean()), "simulated": have["overtime"]},
        "blowout_20": {"real": float((np.abs(truth[:, 0] - truth[:, 1]) >= 20).mean()),
                       "simulated": float(np.mean([g["blowout"] for g in runs]))},
        "team_sd": {"real": float(np.sqrt((cov[0, 0] + cov[1, 1]) / 2)),
                    "simulated": float(np.sqrt(have["team_variance"]))},
        "home_away_correlation": {
            "real": correlation(cov),
            "simulated": correlation(np.mean([g["cov"] for g in runs], axis=0)),
        },
        "pairs": {
            n: {"real": linked(want, n), "simulated": linked(sides, n),
                "real_ci95": covariance_interval(want_sides, n, week)}
            for n in ("minutes_first", "minutes_cross",
                      *(f"{s}_{c}" for s in STATS for c in ("first", "cross")))
        },
        "player_error_square": {"real": ratio(want, "square").tolist(), "simulated": ratio(sides, "square").tolist()},  # noqa: E501
        "minutes_error_square": {"real": ratio(want, "square_minutes").tolist(), "simulated": ratio(sides, "square_minutes").tolist()},  # noqa: E501
    }  # fmt: skip

    rows = np.concatenate([w for i in pick for w in games[i].rows])
    means = np.concatenate([m for g in runs for m in g["player_mean"]])
    ok = t["played"][rows]
    y, line = t["actual"][rows][ok], t["lines"][rows][ok]
    out["players"] = {
        s: {"rmse": rmse(y[:, i] - means[ok, 2 + i]), "line_rmse": rmse(y[:, i] - line[:, i]),
            "bias": float((means[ok, 2 + i] - y[:, i]).mean()),
            "line_bias": float((line[:, i] - y[:, i]).mean())}
        for i, s in enumerate(STATS)
    }  # fmt: skip
    out["minutes"] = {
        "simulated_minus_projected": float((means[:, 0] - t["minutes"][rows]).mean()),
        "mean_absolute_gap": float(np.abs(means[:, 0] - t["minutes"][rows]).mean()),
        "play_rate": {"real": float(ok.mean()), "simulated": float(means[:, 1].mean())},
    }

    def joint(x: FloatArray, w: NDArray[np.int64]) -> dict[str, Any]:
        return {
            "crps": float(x[:, 0].mean()), "crps_independent": float(x[:, 1].mean()),
            "difference": mean_difference(x[:, 0] - x[:, 1], w),
            "coverage_80": float(x[:, 2].mean()), "nominal_80": float(x[:, 3].mean()),
            "coverage_80_independent": float(x[:, 4].mean()), "nominal_80_independent": float(x[:, 5].mean()),  # noqa: E501
        }  # fmt: skip

    combos = np.array([c for g in runs for c in g["combos"]])
    weeks = t["week"][combos[:, 0].astype(np.int64)]
    out["combined"] = {n: joint(combos[:, 1 + 6 * i : 7 + 6 * i], weeks) for i, n in enumerate(COMBOS)}  # noqa: E501  # fmt: skip
    duo = np.array([c for g in runs for c in g["duos"]])
    out["combined"]["top_two_points"] = joint(duo, np.repeat(week, [len(g["duos"]) for g in runs]))
    return out


def checks(s: Mapping[str, Any], rate: float) -> dict[str, bool]:
    corr, first = s["home_away_correlation"], s["pairs"]["pts_first"]
    return {
        "accounting": True,  # any broken identity raises
        "anchors": all(abs(g["simulated_minus_anchor"]) <= 0.25 and g["rmse"] <= g["anchor_rmse"] + 0.05 for g in s["game"].values()),  # noqa: E501
        "home_away_correlation": abs(corr["real"] - corr["simulated"]) <= 0.05,
        "top_five_covariance": first["real"] * first["simulated"] > 0 and abs(first["real"] - first["simulated"]) <= 1.5,  # noqa: E501
        "ranges": all(0.77 <= g["coverage_80"] <= 0.83 for g in s["game"].values()),
        "player_means": all(p["rmse"] <= 1.01 * p["line_rmse"] for p in s["players"].values()),
        "combined_stats": s["combined"]["pra"]["difference"]["ci95"][1] < 0,
        "speed": 1230 * 1000 / rate <= 300,
    }  # fmt: skip


def speed(games: Sequence[Game], k: Constants) -> float:
    """Draws a second on one core, on evenly spaced games."""
    some = games[:: max(1, len(games) // 200)]
    start = time.perf_counter()
    for g in some:
        sim.simulate(g.sides[0], g.sides[1], g.pace, k, DRAWS, (795, g.game_id))
    return len(some) * DRAWS / (time.perf_counter() - start)


def arms(saved: Mapping[str, Mapping[str, Any]]) -> dict[str, Constants]:
    k = Constants.load(saved["anchored"])
    return {
        "anchored": k,
        "no_shared": Constants.load(saved["no_shared"]),
        "no_script": k.without_script(),
    }


def score(path: Path, constants: Path, output: Path, seasons: Sequence[int]) -> None:
    if output.exists():
        raise FileExistsError(output)
    saved = json.loads(constants.read_text())
    if saved["inputs_sha256"] != digest(path):
        raise ValueError("constants were fitted on other inputs")
    compared = arms(saved["constants"])
    t = load(path)
    games = games_of(t, seasons)
    r = real(t, games)
    rate = speed(games, compared["anchored"])
    every = np.arange(len(games))
    periods = {"all": np.ones(len(games), dtype=bool), **{str(s): r.season == s for s in seasons}}
    result: dict[str, Any] = {}
    output.mkdir(parents=True)
    with ProcessPoolExecutor(WORKERS, initializer=_start, initargs=(path, seasons)) as pool:
        for name, constant in compared.items():
            found = play(pool, every, constant, DRAWS, full=True)
            result[name] = {p: summary(t, games, r, found, at) for p, at in periods.items() if p == "all" or name == "anchored"}  # noqa: E501  # fmt: skip
            if name == "anchored":
                export(output / "players.csv", t, games, found)
    record = {
        "issue": 795, "tier": "retrospective_exposed", "prospective_claim": False,
        "promoted": False, "market_input": False, "seasons": list(seasons), "draws": DRAWS,
        "inputs_sha256": digest(path), "constants_sha256": digest(constants),
        "players_sha256": digest(output / "players.csv"), "draws_per_second_one_core": rate,
        "cores": os.cpu_count(), "checks": checks(result["anchored"]["all"], rate), "arms": result,
    }  # fmt: skip
    write(output / "results.json", record)
    print(json.dumps({"checks": record["checks"], "speed": rate}, indent=1))


def export(path: Path, t: Table, games: Sequence[Game], found: Sequence[Mapping[str, Any]]) -> None:
    """Simulated player means. Holds no result."""
    with path.open("x", newline="") as stream:
        out = csv.writer(stream)
        out.writerow(["game_id", "player_id", "minutes", "chance_to_play", *(f"{s}_mean" for s in STATS)])  # noqa: E501  # fmt: skip
        for g, f in zip(games, found, strict=True):
            for w, m in zip(g.rows, f["player_mean"], strict=True):
                for row, v in zip(w, m, strict=True):
                    out.writerow([f"{g.game_id:010d}", t["player_id"][row], *(f"{x:.4g}" for x in v)])  # noqa: E501  # fmt: skip


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="step", required=True)
    b = sub.add_parser("inputs")
    for flag in ("cache", "data", "panel", "darko", "rows", "lines", "totals", "output"):
        b.add_argument(f"--{flag}", type=Path, required=True)
    f = sub.add_parser("fit")
    s = sub.add_parser("score")
    for p in (f, s):
        p.add_argument("--inputs", type=Path, required=True)
        p.add_argument("--output", type=Path, required=True)
    s.add_argument("--constants", type=Path, required=True)
    s.add_argument("--period", choices=("dev", "stress"), required=True)
    a = parser.parse_args(argv)
    if a.step == "inputs":
        build(a.cache, a.data, a.panel, a.darko, a.rows, a.lines, a.totals, a.output)
    elif a.step == "fit":
        fit(a.inputs, a.output)
    else:
        score(a.inputs, a.constants, a.output, DEV if a.period == "dev" else STRESS)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
