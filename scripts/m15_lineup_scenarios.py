"""A learned ratio for benched regulars, and draws over who plays, scored by APEX H2 (#1005).

Uses the games, sources and measures of ``m15_late_lineups``. Exposed seasons only, no refit.
Run: ``python scripts/m15_lineup_scenarios.py REFRESH_ROOT OUT.json [LAST_SEASON [SEED]]``. It scores the
three seasons up to LAST_SEASON (2024).
"""

from __future__ import annotations

import json
import sys
import zlib
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from m15_late_lineups import FIELDS, Minutes, compare, half_l1, lineups, measured

from bil.models.apex import runner
from bil.models.apex.tipoff import score_h2_game_from_state
from bil.models.starting_fives import FLOOR, UNLISTED, Fives

DRAWS = 40
FEWEST = 8
ARMS = ("t30", "live", "ratio", "draws_t30", "draws_tip")
PRIOR_MINUTES = 1000.0


def ratio_rule(
    model: Fives, ratio: float, team: str, projected: Minutes, five: set[int], out: set[int]
) -> Minutes:
    """The live rule with one change: a benched, active regular keeps ``ratio`` of his minutes."""
    made = {}
    for player, amount in projected.items():
        if player in five:
            made[player] = max(amount, FLOOR)
        elif player not in out:
            made[player] = amount * (ratio if model.regular(team, player) else 1.0)
    for player in five:
        made.setdefault(player, UNLISTED)
    total = sum(made.values())
    return {p: m * 240.0 / total for p, m in made.items()}


def add_ratio(games: dict[tuple[str, int], dict[str, Any]]) -> float:
    """Adds the ratio arm, learning from earlier regular-season days only. Returns the last ratio."""
    days: defaultdict[str, list[tuple[str, int]]] = defaultdict(list)
    for key, held in games.items():
        days[held["day"]].append(key)
    model = Fives()
    actual = projected = PRIOR_MINUTES
    for day in sorted(days):
        for key in days[day]:
            g = games[key]
            g["arms"]["ratio"] = ratio_rule(
                model, actual / projected, str(key[1]), g["t30"], g["five"], g["out"]
            )
        for key in days[day]:
            g, team = games[key], str(key[1])
            if not g["regular"]:
                continue
            for p, m in g["t30"].items():
                if p not in g["five"] and p not in g["out"] and model.regular(team, p):
                    projected += m
                    actual += g["arms"]["actual"].get(p, 0.0)
            model.learn(team, g["t30"], g["five"], set(g["played"]))
    return actual / projected


def draw(rng: Any, chance: dict[int, float], minutes: dict[int, float]) -> list[Minutes]:
    """Who plays, drawn ``DRAWS`` times. Those who play share the 240 minutes."""
    ids = sorted(p for p in chance if minutes.get(p, 0.0) > 0 and chance[p] > 0)
    p = np.array([chance[i] for i in ids])
    m = np.array([minutes[i] for i in ids])
    plays = rng.random((DRAWS, len(ids))) < p
    likely = np.argsort(-p, kind="stable")
    for row in plays:
        for i in likely:
            if row.sum() >= FEWEST:
                break
            row[i] = True
    return [
        dict(
            zip(np.array(ids)[row].tolist(), (m[row] * 240.0 / m[row].sum()).tolist(), strict=True)
        )
        for row in plays
    ]


def score(job: Any) -> dict[str, Any]:
    frame, state, minutes, chances, lookup, seed = job
    out: dict[str, Any] = {}
    for arm in ("t30", "live", "ratio"):
        r = score_h2_game_from_state(
            frame, state, None if arm == "t30" else minutes[arm], player_lookup=lookup
        )
        out[arm] = (r.h2_margin, r.h2_total, r.h2_win_prob)
    for arm in ("draws_t30", "draws_tip"):
        rng = np.random.default_rng([seed, zlib.crc32(frame.game_id.encode())])
        by_team = {t: draw(rng, *chances[arm][t]) for t in chances[arm]}
        found = []
        for i in range(DRAWS):
            r = score_h2_game_from_state(
                frame, state, {t: d[i] for t, d in by_team.items()}, player_lookup=lookup
            )
            found.append((r.h2_margin, r.h2_total, r.h2_win_prob))
        out[arm] = tuple(np.mean(found, axis=0).tolist())
        out[f"{arm}:spread"] = float(np.std([f[0] for f in found]))
        out[f"{arm}:minutes"] = {
            t: {p: sum(x.get(p, 0.0) for x in d) / DRAWS for p in {p for x in d for p in x}}
            for t, d in by_team.items()
        }
    return out


def chances(root: Path) -> dict[tuple[str, int], tuple[dict[int, float], dict[int, float]]]:
    with duckdb.connect() as db:
        rows = db.execute(
            """SELECT game_id, team_id::BIGINT, player_id::BIGINT, p_play, cond_min
            FROM read_parquet(?) WHERE season_end BETWEEN 2017 AND 2024 AND min_t30 > 0""",
            [str(root / "minutes_v2_2027.parquet")],
        ).fetchall()
    out: dict[tuple[str, int], tuple[dict[int, float], dict[int, float]]] = {}
    for game, team, player, p, m in rows:
        held = out.setdefault((game, team), ({}, {}))
        held[0][player], held[1][player] = p, m
    return out


def at_tip(
    chance: dict[int, float], minutes: dict[int, float], five: set[int], out: set[int]
) -> tuple[dict[int, float], dict[int, float]]:
    p = {i: v for i, v in chance.items() if i not in out or i in five} | dict.fromkeys(five, 1.0)
    m = minutes | {i: max(minutes.get(i, UNLISTED), FLOOR) for i in five}
    return p, m


def table(root: Path, seasons: tuple[int, ...], seed: int) -> tuple[pd.DataFrame, float]:
    archive = Path(str(root) + "-replay")
    with duckdb.connect() as db:
        cal = db.execute(
            "SELECT * FROM read_parquet(?) WHERE s BETWEEN 2014 AND 2024 ORDER BY d, g, hm DESC",
            [str(archive / "apex_v3_calendar_2027.parquet")],
        ).fetchdf()
    wanted = {str(d.date()) for d, s in zip(cal.d, cal.s, strict=True) if s in seasons}
    paths = runner.RunnerPaths(Path.cwd(), root, archive)
    found, _, states, frames = runner.run_h2_with_frames(
        paths, cal, max_season_end=2024, frame_dates=wanted
    )
    found = found[found.season_end.isin(seasons)].set_index("game_id_str")
    games, _ = lineups(root)
    ratio = add_ratio(games)
    each = chances(root)
    jobs = []
    lookups: dict[str, Any] = {}
    for game, row in found.iterrows():
        teams = int(row.home_team_id), int(row.away_team_id)
        frame, sides = frames[str(game)], {t: games[str(game), t] for t in teams}
        minutes = {
            "live": {t: s["arms"]["both"] for t, s in sides.items()},
            "ratio": {t: s["arms"]["ratio"] for t, s in sides.items()},
        }
        by_arm = {
            "draws_t30": {t: each[str(game), t] for t in teams},
            "draws_tip": {
                t: at_tip(*each[str(game), t], s["five"], s["out"]) for t, s in sides.items()
            },
        }
        listed = frame.players_df.groupby("team_id").player_id.agg(set)
        lookup = {}
        if any(s["five"] - listed.get(t, set()) for t, s in sides.items()):
            if frame.game_date not in lookups:
                lookups[frame.game_date] = runner.load_day_player_lookup(
                    paths, frame.season_end, frame.game_date
                )
            lookup = {
                p: v
                for p, v in lookups[frame.game_date].items()
                if any(p in s["five"] for s in sides.values())
            }
        jobs.append((frame, states[frame.season_end], minutes, by_arm, lookup, seed))
    with ProcessPoolExecutor(8) as pool:
        scored = list(pool.map(score, jobs, chunksize=20))
    rows = []
    for (game, row), r in zip(found.iterrows(), scored, strict=True):
        if abs(r["t30"][0] - row.h2_margin) > 1e-6 or abs(r["t30"][1] - row.h2_total) > 1e-6:
            raise ValueError(f"{game}: the T-30 arm is not the archived forecast")
        sides = {t: games[str(game), t] for t in (int(row.home_team_id), int(row.away_team_id))}
        out: dict[str, Any] = {
            "season": int(row.season_end),
            "playoffs": bool(row.is_playoffs),
            "week": pd.Timestamp(row.game_date).strftime("%G-%V"),
            "benched": any(s["benched"] for s in sides.values()),
            "spread": r["draws_t30:spread"],
        }
        won = row.actual_margin > 0
        for arm in ARMS:
            margin, total, chance = r[arm]
            out[f"margin:{arm}"] = (margin - row.actual_margin) ** 2
            out[f"total:{arm}"] = (total - row.actual_total) ** 2
            out[f"log_loss:{arm}"] = -float(np.log(chance if won else 1 - chance))
            made = (
                r[f"{arm}:minutes"]
                if arm.startswith("draws")
                else {t: s["arms"]["both" if arm == "live" else arm] for t, s in sides.items()}
            )
            out[f"minutes:{arm}"] = float(
                np.mean([half_l1(made[t], s["arms"]["actual"]) for t, s in sides.items()])
            )
        rows.append(out)
    return pd.DataFrame(rows), ratio


PAIRS = [
    ("ratio", "t30"),
    ("ratio", "live"),
    ("draws_t30", "t30"),
    ("draws_tip", "t30"),
    ("draws_tip", "live"),
]


def report(df: pd.DataFrame, seasons: tuple[int, ...]) -> dict[str, Any]:
    regular = df[~df.playoffs]
    parts = {"regular": regular, "playoffs": df[df.playoffs], "benched": regular[regular.benched]}
    parts |= {f"regular_{s}": regular[regular.season == s] for s in seasons}
    third = pd.qcut(regular.spread, 3, labels=["low", "middle", "high"])
    return {
        name: {
            "games": len(part),
            "levels": {
                a: {n: round(float(measured(n, part[f"{n}:{a}"].mean())), 4) for n in FIELDS}
                for a in ARMS
            },
            "differences": {f"{a} - {b}": compare(part, a, b) for a, b in PAIRS},
        }
        for name, part in parts.items()
    } | {
        "by_spread_of_draws": {
            str(k): {
                "games": len(part),
                "mean_spread": round(float(part.spread.mean()), 3),
                "margin_rmse": round(float(np.sqrt(part["margin:t30"].mean())), 3),
            }
            for k, part in regular.groupby(third, observed=True)
        }
    }


if __name__ == "__main__":
    last, seed_ = (int(v) for v in (*sys.argv[3:], *("2024", "0")[len(sys.argv) - 3 :]))
    years = (last - 2, last - 1, last)
    frame_, ratio_ = table(Path(sys.argv[1]), years, seed_)
    text = json.dumps({"ratio_at_the_end": ratio_} | report(frame_, years), indent=1)
    Path(sys.argv[2]).write_text(text + "\n")
    print(text)
