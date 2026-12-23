"""Totals, player lines and the simulator for one day's games (#865).

Each head is its own issue's selected version, run by that issue's own functions: totals #791 and
#843, lines #792 with #837's minutes and #845's inputs, simulator #795 with #839's constants.
This module only joins them and keeps the day's rows. Nothing is tuned here.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import date
from multiprocessing import get_context
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.evaluation import m12_anchored as anchored
from bil.evaluation import m12_expected_minutes as em
from bil.evaluation import m12_frontier as fr
from bil.evaluation import m12_line_context as lc
from bil.evaluation import m12_line_minutes as lm
from bil.evaluation import m12_lines as ml
from bil.evaluation import m12_lines_rows as lr
from bil.evaluation import m12_totals as tot
from bil.evaluation.sub13_baseline import DEV
from bil.models import m12_anchored_sim as sim
from bil.models import m12_direct_margin_v2 as v2
from bil.models.plus2 import darko
from bil.models.plus2.data import Players, load_possessions
from bil.site import props

FloatArray = NDArray[np.float64]
LINE_ARM = "all"  # #845's choice
Minutes = Mapping[em.Key, Mapping[int, float]]


# --- totals -------------------------------------------------------------------


@dataclass(frozen=True)
class Environment:
    """Totals for every game from 2018-19 on, in game order; NaN where a head has no forecast."""

    games: Sequence[Any]
    pace: FloatArray
    total: FloatArray
    margin: FloatArray
    feeds: FloatArray  # home and away points for the player lines, chosen on earlier games
    spreads: Mapping[str, tot.Spread]  # total, margin, home and away

    def for_lines(self) -> dict[int, list[float]]:
        """#792's four game inputs, rounded as its files round them."""
        blow = self.spreads["margin"].tail
        return {
            g.game_id: [round(float(v), 5) for v in (self.pace[i], *self.feeds[i], blow[i])]
            for i, g in enumerate(self.games)
            if g.season >= DEV[0]
        }


def environment(
    shared: fr.Shared, weeks: Sequence[Any], data: Path, margins: Mapping[int, float],
    totals: Mapping[int, float] | None = None,
) -> Environment:  # fmt: skip
    """#791's head with ``margins`` for the split into teams. ``totals`` replaces its total."""
    states = sorted(
        (g for g in shared.pool if g.season >= tot.FIRST_STATE), key=lambda g: (g.day, g.game_id)
    )
    last = max(g.season for g in states)
    _, logs, _ = v2.load_extended_games_and_logs(data, list(range(tot.FIRST_STATE, last + 1)))
    ids = {g.game_id_str for g in states}
    lines = [r for season in logs.values() for r in season if r.game_id in ids]
    boxes = tot.box_scores(states, lines)
    pace, _ = tot.tuned_states(states, {k: (b.pace, b.pace) for k, b in boxes.items()})
    score, _ = tot.tuned_states(states, {k: b.per100 for k, b in boxes.items()})
    whistle, _ = tot.tuned_states(states, {k: b.fta100 for k, b in boxes.items()})
    rolling = tot.rolling_points(states, boxes)
    games = [g for g in states if g.season >= tot.FIRST_TRAIN]
    base, columns, speed, stand_in = tot.build_columns(
        games, pace=pace, score=score, whistle=whistle, rolling=rolling,
        players=tot.player_sums(games, shared.minutes, weeks),
        missing=tot.missing_minutes(states, lines, shared.minutes),
    )  # fmt: skip
    points = np.array([boxes[g.game_id].points for g in games])
    y = points.sum(1)
    fits = {
        n: tot.head(games, y, base, np.column_stack([columns[c] for c in tot.ARMS[n]]))
        for n in ("rolling", *tot.CANDIDATES)
    }
    scored = np.array([g.season >= DEV[0] for g in games])
    margin = stand_in.copy()
    margin[scored] = [margins[g.game_id] for g in games if g.season >= DEV[0]]
    weekly = tot.weekly_choice(games, y, fits)
    both = np.array([fits[arm][i] for i, arm in enumerate(weekly)])
    total = fits["full"]
    if totals is not None:
        total = np.array([totals.get(g.game_id, np.nan) for g in games])
    every = np.ones(len(games), dtype=bool)
    gap = points[:, 0] - points[:, 1]
    return Environment(
        games, speed, total, margin,
        np.column_stack([(both + margin) / 2, (both - margin) / 2]),
        {
            "total": tot.spread(games, y, total, scored, every),
            "margin": tot.spread(games, gap, margin, scored, scored),
            "home": tot.spread(games, points[:, 0], (total + margin) / 2, scored, scored),
            "away": tot.spread(games, points[:, 1], (total - margin) / 2, scored, scored),
        },
    )  # fmt: skip


# --- player lines ---------------------------------------------------------------


def played_minutes(
    shared: fr.Shared, reports: Any, index: Any
) -> dict[tuple[int, str, int], float]:
    """#837: expected minutes if the player appears."""
    r = em.rows(shared, reports, index)
    guess = lm.if_played(r)
    return {
        (*r.keys[t], int(p)): float(v)
        for t, p, v in zip(r.team, r.player, guess, strict=True)
        if np.isfinite(v)
    }


def _one(rows: ml.Rows, stat: int, mean: str, shape: str, at: NDArray[np.int64]) -> dict[str, Any]:
    basic = ml.adjustment_inputs(rows, stat)[mean]
    rate = rows["recent" if mean == "recent" else "kalman"][:, stat]
    more = lc.extras(rows, stat, lc.allowed(rows))[LINE_ARM]
    mu = ml.adjusted(rows, stat, rate, np.column_stack([basic, more]))
    s = ml.score_shape(rows, stat, mu, (shape,))[shape]
    return {"mean": mu[at], "quantiles": s["quantiles"][at], "cdf": s["cdf"][at]}


def lines(
    rows: ml.Rows, picks: Mapping[str, Mapping[str, Any]], at: NDArray[np.int64], workers: int = 4
) -> list[dict[str, Any]]:
    """Mean, five percentiles and the whole distribution of each stat, for the rows ``at``.

    ``rows`` holds #837's minutes and the day's game inputs; ``picks`` is #792's choice per stat.
    """
    n = len(ml.STATS)
    chosen = [picks[s] for s in ml.STATS]
    with ProcessPoolExecutor(workers, mp_context=get_context("spawn")) as pool:
        return list(pool.map(
            _one, [rows] * n, range(n), [str(p["mean"]) for p in chosen],
            [str(p["shape"]) for p in chosen], [at] * n,
        ))  # fmt: skip


def usage(
    rows: ml.Rows, picks: Mapping[str, Mapping[str, Any]], at: NDArray[np.int64],
    found: Sequence[Mapping[str, Any]],
) -> dict[str, FloatArray]:  # fmt: skip
    """How much of each line comes from the shots and passes of teammates listed out (#799).

    The same head runs again as if nobody were out. Only the day's rows change, so every fit stays
    the same. #792 confirmed this effect on later seasons for points and assists only.
    """
    gone = rows["vacated"].copy()
    gone[at] = 0.0
    without: ml.Rows = {**rows, "vacated": gone}
    out = {}
    for name in ("pts", "ast"):
        stat = ml.STATS.index(name)
        if picks[name]["mean"] != "redistribution":
            raise ValueError(f"the {name} line does not use teammates' absences")
        x = [ml.adjustment_inputs(without, stat)["redistribution"],
             lc.extras(without, stat, lc.allowed(without))[LINE_ARM]]  # fmt: skip
        mean = ml.adjusted(without, stat, without["kalman"][:, stat], np.column_stack(x))
        out[name] = np.asarray(found[stat]["mean"] - mean[at])
    return out


# --- simulator --------------------------------------------------------------------


def day_skills(data: Path, panel: Path, darko_run: Path, day: date, season: int, who: Sequence[int]) -> FloatArray:  # noqa: E501  # fmt: skip
    """#792's thirteen per-36 skills before ``day``."""
    record = json.loads((darko_run / "results.json").read_text())
    players = Players(data, load_possessions(panel))
    if any(record["audit"]["input_hashes"].get(k) != v for k, v in players.hashes.items()):
        raise ValueError("player inputs differ from the DARKO+ run")
    seen = darko.observations(players)
    state = darko.Filter(
        seen, lr.saved_dynamics(record), darko.starting_state(players, seen), players.birth,
        darko.ageing_curves(seen, players.birth), 0,
    )  # fmt: skip
    mean, _ = state.skills(day.toordinal())
    return np.asarray(mean[[players.index[p] for p in who]] + lr.league_levels(players)[season])


def simulator_inputs(
    rows: ml.Rows, at: NDArray[np.int64], trees: FloatArray, means: FloatArray, skills: FloatArray,
    anchors: Mapping[int, Sequence[float]],
) -> list[anchored.Game]:  # fmt: skip
    """#839's inputs: minutes that allow for absences, and the exported lines as player means."""
    table: anchored.Table = {n: rows[n][at] for n in ("game_id", "season", "home", "uncertain")}
    order = sorted({int(g) for g in table["game_id"]})
    table |= {
        "minutes": trees[at], "lines": means, "skills": skills, "g_id": np.array(order),
        "g_anchor": np.array([anchors[i] for i in order]),
    }  # fmt: skip
    return anchored.games_of(table, [int(s) for s in np.unique(table["season"])])


def simulate(g: anchored.Game, k: sim.Constants, draws: int = anchored.DRAWS) -> sim.Draws:
    """The same draws as #795 and #839: one fixed seed per game."""
    return sim.simulate(g.sides[0], g.sides[1], g.pace, k, draws, (795, g.game_id))


#: Corrected chances of reaching a number: start and slope on the log-odds scale. Only blocks and
#: fouls missed ``m13_props.GATES`` on 2021-22 and 2022-23, where these were fitted.
MEND = {"blk": (-0.0458, 0.9483), "pf": (0.0866, 1.0976)}


def mended(stat: NDArray[np.int64], active: NDArray[np.bool_], start: float, slope: float,
           rng: np.random.Generator) -> NDArray[np.int64]:  # fmt: skip
    """``stat`` (draws x players) with corrected chances. Each player's draws keep their order."""
    out = stat.copy()
    for p in range(stat.shape[1]):
        at = np.flatnonzero(active[:, p])
        if not at.size:
            continue
        reach = np.array([(stat[at, p] >= k).mean() for k in range(1, int(stat[at, p].max()) + 1)])
        fair = 1 / (1 + np.exp(-(start + slope * np.log(reach / np.maximum(1 - reach, 1e-9)))))
        order = np.lexsort((rng.random(at.size), stat[at, p]))
        above = 1 - (np.arange(at.size) + 0.5) / at.size  # the share of draws higher than this one
        out[at[order], p] = (fair[None, :] > above[:, None]).sum(1)
    return out


def packed(d: sim.Draws, game: int) -> bytes:
    """The draws as ``bil.site.props`` reads them, without a numeric library."""
    highest = np.concatenate([np.asarray(x, dtype=np.int64).ravel() for x in d.players])
    if int(np.max(d.points)) >= 256 or int(np.max(highest)) >= props.OUT:
        raise ValueError("a draw does not fit in a byte")
    parts = [d.points.T]
    rng = np.random.default_rng((800, game))
    for there, stats in zip(d.active, d.players, strict=True):
        fixed = stats.copy()
        for name, (start, slope) in MEND.items():
            s = sim.STATS.index(name)
            fixed[:, :, s] = mended(stats[:, :, s], there, start, slope, rng)
        wide = np.where(there[:, :, None], fixed, props.OUT)
        parts.append(wide.transpose(1, 2, 0).reshape(-1, len(d.points)))
    return bytes(np.concatenate(parts).astype(np.uint8).tobytes())
