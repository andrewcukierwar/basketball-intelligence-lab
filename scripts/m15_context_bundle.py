"""Refits, schedule, coaches, late-season incentives and referees together in the APEX head (#1006).

The plan and its rule were posted before the first fit. Every input starts from a weight of zero and
has a fixed prior width; nothing is tuned. Exposed seasons only, and nothing is adopted here.

``python scripts/m15_context_bundle.py REFRESH_ROOT CREWS PICKS OUT.json [LAST_SEASON|leakage]``

REFRESH_ROOT is an upstream bundle with its replay beside it. CREWS has game_id and official_id from
the league's box summaries. PICKS is ``spring.parquet`` of ``pick-protections-939-v3``.
"""

from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from m15_schedule_features import captured, clocks, interval

from bil.models.apex.head import fit_h2_head_with_states

PRIOR_SD = 0.3
SHRINK = 600.0  # games
NEW_COACH_DAYS = 45
IDLE = 0.01  # points a typical game moves
DECIDING = (2022, 2023, 2024)
LIMITS = {"margin": 0.02, "total": 0.05, "log_loss": 0.001}
CHANNELS = {
    "schedule": ("moved_east", "moved_west", "three_in_four", "four_in_six"),
    "coach": ("new_coach", "interim_coach"),
    "incentive": ("out", "out_with_pick"),
    "referees": ("crew_total", "crew_home"),
}
FINAL = ("schedule", "incentive", "referees")  # what the rule left after 2021-22 to 2023-24


def team_context(context: Path, picks: Path) -> pd.DataFrame:
    """Coach and incentive flags of each team before each game."""
    with duckdb.connect() as db:
        return db.execute(
            f"""SELECT game_id, c.team_id,
                coalesce(midseason_coaching_change AND coach_tenure_days < {NEW_COACH_DAYS}, false)
                    ::DOUBLE AS new_coach,
                coalesce(interim_coach, false)::DOUBLE AS interim_coach,
                (coalesce(eliminated_by_wins_bound, false) AND month(game_date) IN (3, 4))::DOUBLE
                    AS out,
                out * (NOT coalesce(p.traded, false) OR coalesce(p.protected, false))::DOUBLE
                    AS out_with_pick
            FROM read_parquet(?) c LEFT JOIN read_parquet(?) p
              ON p.draft = c.season + 1 AND p.team_id = c.team_id
            WHERE season BETWEEN 2015 AND 2025""",
            [str(context), str(picks)],
        ).fetchdf()


def crew_means(
    games: Any, days: Any, crews: dict[str, list[int]], misses: Any, shrink: float = SHRINK
) -> np.ndarray:
    """The crew's mean past miss before each game, each official's own mean shrunk to zero.

    ``games`` are in order of date. A day's results count from the next day on.
    """
    total: dict[int, float] = {}
    seen: dict[int, int] = {}
    out = np.zeros(len(games))
    waiting: list[tuple[list[int], float]] = []
    today = None
    for i, (game, day) in enumerate(zip(games, days, strict=True)):
        if day != today:
            if today is not None and day < today:
                raise ValueError("games are not in order of date")
            for crew, miss in waiting:
                for official in crew:
                    total[official] = total.get(official, 0.0) + miss
                    seen[official] = seen.get(official, 0) + 1
            waiting, today = [], day
        crew = crews.get(game, [])
        if crew:
            out[i] = np.mean([total.get(o, 0.0) / (seen.get(o, 0) + shrink) for o in crew])
            if np.isfinite(misses[i]):
                waiting.append((crew, float(misses[i])))
    return out


def read_crews(path: Path) -> dict[str, list[int]]:
    with duckdb.connect() as db:
        rows = db.execute(
            """SELECT game_id, list(official_id::BIGINT ORDER BY official_id)
            FROM read_parquet(?) WHERE official_id IS NOT NULL GROUP BY 1""",
            [str(path)],
        ).fetchall()
    return dict(rows)


def columns(
    base: pd.DataFrame, inputs: dict[str, Any], context: Path, crews: Path, picks: Path
) -> dict[str, np.ndarray]:
    """Each new input as (games, 2): its value for the margin and for the total."""
    table = clocks(context).merge(team_context(context, picks), on=["game_id", "team_id"])
    table = table.set_index(["game_id", "team_id"])
    out = {}
    for name in (n for k in ("schedule", "coach", "incentive") for n in CHANNELS[k]):
        home, away = (
            table[name]
            .reindex(pd.MultiIndex.from_arrays([base.game_id_str, base[f"{side}_team_id"]]))
            .to_numpy(float)
            for side in ("home", "away")
        )
        out[name] = np.stack([home - away, home + away], 1)
        if not np.isfinite(out[name]).all():
            raise ValueError(f"{name}: a game has no value")
    # The head's own forecasts of 2017 and later were made from earlier seasons only.
    known = (base.season_end >= 2017).to_numpy()
    who, zero = read_crews(crews), np.zeros(len(base))
    miss = inputs["y"] - base[["h2_margin", "h2_total"]].to_numpy()
    miss = np.where(known[:, None], miss, np.nan)
    days = base.game_date.to_numpy()
    crew = [crew_means(base.game_id_str, days, who, miss[:, k]) for k in (0, 1)]
    # In units of a typical spread between crews, so the prior width means the same as elsewhere.
    past = known & (base.season_end < DECIDING[0]).to_numpy()
    scaled = [c / c[past].std() for c in crew]
    return out | {
        "crew_home": np.stack([scaled[0], zero], 1),
        "crew_total": np.stack([zero, scaled[1]], 1),
    }


def fit(
    inputs: dict[str, Any], extra: dict[str, np.ndarray], names: Any, months: Any = None
) -> tuple[pd.DataFrame, Any]:
    """The head with ``names`` added; with ``months`` it is fitted again before each of them."""
    out, k = inputs.copy(), len(names)
    if k:
        added = np.stack([extra[n] for n in names], axis=2)
        out["x_design"] = np.concatenate([inputs["x_design"], added], axis=2)
        out["names"] = [*inputs["names"], *names]
        out["b0"] = np.concatenate([inputs["b0"], np.zeros((2, k))], axis=1)
        out["prior_sd"] = np.concatenate([inputs["prior_sd"], np.full(k, PRIOR_SD)])
    if months is not None:
        _, code = np.unique(months, return_inverse=True)
        if (np.diff(code) < 0).any():
            raise ValueError("games are not in order of date")
        late = int(inputs["seasons"].max()) - code.max() + code  # stand-ins for seasons
        out |= {"seasons": late, "eval_seasons": np.unique(late).tolist()}
    found, _, states = fit_h2_head_with_states(**out)
    return found, states


def weights(
    states: Any, extra: dict[str, np.ndarray], names: Any, seasons: Any
) -> dict[str, dict[str, Any]]:
    """Points that one typical nonzero value of each input moves, by the season of the fit."""
    said: dict[str, dict[str, Any]] = {}
    for name in names:
        for k, kind in enumerate(("margin", "total")):
            x = extra[name][:, k]
            if not x.any():
                continue
            size = float(np.sqrt(np.mean(x[x != 0] ** 2)))
            c = [float(states[s].coeff[k, states[s].names.index(name)]) * size for s in seasons]
            told = [v for v in c if abs(v) >= IDLE]
            said[f"{name}:{kind}"] = {
                "points": [round(v, 3) for v in c],
                "stable": all(v > 0 for v in told) or all(v < 0 for v in told),
            }
    return said


def errors(found: pd.DataFrame, base: pd.DataFrame, truth: Any, parts: Any) -> dict[str, Any]:
    weeks = pd.to_datetime(base.game_date).dt.strftime("%G-%V").to_numpy()
    won = truth[:, 0] > 0

    def loss(p: Any) -> Any:
        return -np.log(np.where(won, p, 1 - p))

    out: dict[str, Any] = {}
    for part, rows in parts.items():
        out[part] = {
            kind: interval(
                (found[f"h2_{kind}"].to_numpy() - truth[:, k])[rows] ** 2,
                (base[f"h2_{kind}"].to_numpy() - truth[:, k])[rows] ** 2,
                weeks[rows],
            )
            for k, kind in enumerate(("margin", "total"))
        }
        out[part]["log_loss"] = interval(
            loss(found.h2_win_prob.to_numpy())[rows],
            loss(base.h2_win_prob.to_numpy())[rows],
            weeks[rows],
            measure=np.asarray,
        )
    return out


def passes(found: dict[str, Any]) -> bool:
    return all(found["regular"][k][2] < limit for k, limit in LIMITS.items())


def run(root: Path, crews: Path, picks: Path, last: int = 2024) -> dict[str, Any]:
    base, inputs = captured(root, last)
    extra = columns(base, inputs, root / "game_context.parquet", crews, picks)
    day = pd.DatetimeIndex(base.game_date)
    months, seasons = day.year * 12 + day.month, inputs["seasons"]
    judged = DECIDING if last == DECIDING[-1] else tuple(range(DECIDING[-1] + 1, last + 1))
    po = inputs["is_playoffs"]
    parts = {
        "regular": np.isin(seasons, judged) & ~po,
        "playoffs": np.isin(seasons, judged) & po,
        **{f"regular_{s}": (seasons == s) & ~po for s in judged},
    }
    if last > DECIDING[-1]:  # one look at later seasons, for the final bundle only
        names = tuple(n for k in FINAL for n in CHANNELS[k])
        found, _ = fit(inputs, extra, names, months)
        return {
            "seasons": judged,
            "games": {k: int(v.sum()) for k, v in parts.items()},
            "arms": {"final": errors(found, base, inputs["y"], parts)},
        }
    every = tuple(n for names in CHANNELS.values() for n in names)
    arms: dict[str, Any] = {"refits": ((), months), "bundle": (every, months)}
    arms |= {k: (names, None) for k, names in CHANNELS.items()}
    with ThreadPoolExecutor(3) as pool:
        jobs = {k: pool.submit(fit, inputs, extra, n, m) for k, (n, m) in arms.items()}
        yearly = pool.submit(fit, inputs, extra, every)
        fits = {k: j.result()[0] for k, j in jobs.items()}
        signs = weights(yearly.result()[1], extra, every, judged)
    result: dict[str, Any] = {
        "seasons": judged,
        "games": {k: int(v.sum()) for k, v in parts.items()},
        "games_with_the_input": {
            n: round(float((extra[n] != 0).any(1)[parts["regular"]].mean()), 4) for n in every
        },
        "arms": {k: errors(f, base, inputs["y"], parts) for k, f in fits.items()},
        "weights": signs,
    }
    result["passes"] = {"bundle": passes(result["arms"]["bundle"])}
    unstable = {
        n for n in every for k, v in signs.items() if k.startswith(f"{n}:") and not v["stable"]
    }
    left = {k: names for k, names in CHANNELS.items() if not unstable & set(names)}
    result["channels_left"] = sorted(left)
    if len(left) < len(CHANNELS):
        names = tuple(n for k in left.values() for n in k)
        found, _ = fit(inputs, extra, names, months)
        result["arms"]["smaller_bundle"] = errors(found, base, inputs["y"], parts)
        result["passes"]["smaller_bundle"] = passes(result["arms"]["smaller_bundle"])
    return result


def earlier_change(root: Path, crews: Path, picks: Path, day: str) -> dict[str, float]:
    """Noise on every result from ``day`` on: the largest change in forecasts up to it, and after.

    Covers the head and the crews' means. Ratings, minutes and enrichment are held fixed.
    """
    base, inputs = captured(root, DECIDING[-1])
    when = pd.DatetimeIndex(base.game_date)
    late = np.asarray(when >= day)
    noisy = inputs["y"].copy()
    noisy[late] += np.random.default_rng(1).normal(0, 20, noisy[late].shape)
    names = tuple(n for k in FINAL for n in CHANNELS[k])
    said = []
    for y in (inputs["y"], noisy):
        held = inputs | {"y": y}
        extra = columns(base, held, root / "game_context.parquet", crews, picks)
        found, _ = fit(held, extra, names, when.year * 12 + when.month)
        said.append(found[["h2_margin", "h2_total", "h2_win_prob"]].to_numpy())
    change = np.abs(said[0] - said[1]).max(axis=1)
    return {
        "up_to_the_day": float(change[np.asarray(when <= day)].max()),
        "after": float(change[late].max()),
    }


if __name__ == "__main__":
    root, crews, picks, out = (Path(a) for a in sys.argv[1:5])
    said: dict[str, Any]
    if sys.argv[5:6] == ["leakage"]:
        said = {d: earlier_change(root, crews, picks, d) for d in ("2023-01-16", "2024-02-10")}
    else:
        said = run(root, crews, picks, *(int(a) for a in sys.argv[5:6]))
    with out.open("x") as handle:
        handle.write(json.dumps(said, indent=1) + "\n")
    print(json.dumps(said, indent=1))
