"""What confirmed fives and inactive lists are worth to APEX H2, on exposed seasons (#1005, #932).

The head is fitted once on the archived T-30 minutes. Each arm only changes the minutes it scores.
Starters and inactives are read from postgame records, so any live gain is Inferred.
Run: ``python scripts/m15_late_lineups.py REFRESH_ROOT [OUT.json]``.
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]

from bil.models.apex import runner
from bil.models.apex.head import H2SeasonState
from bil.models.apex.tipoff import GameFeatureFrame, score_h2_game_from_state
from bil.models.starting_fives import Fives

ARMS = ("t30", "fives", "inactives", "both", "both_clean_odds", "actual")
SEASONS = (2022, 2023, 2024)
APPEARANCES = Path("data/processed/appearance-670/v2/appearances.parquet")
FIELDS = ["margin", "total", "log_loss", "minutes"]
DRAWS = 2000
Minutes = dict[int, float]


def without(projected: Minutes, inactive: set[int]) -> Minutes:
    """Only the inactive list: zero for those players, the others scaled up to 240."""
    kept = {p: m for p, m in projected.items() if p not in inactive}
    total = sum(kept.values())
    return {p: m * 240.0 / total for p, m in kept.items()} if total else dict(projected)


def half_l1(forecast: Minutes, actual: Minutes) -> float:
    players = set(forecast) | set(actual)
    return 0.5 * sum(abs(forecast.get(p, 0.0) - actual.get(p, 0.0)) for p in players)


def arms_for_day(
    models: tuple[Fives, Fives], team: str, projected: Minutes, five: set[int], out: set[int]
) -> dict[str, Minutes]:
    live, clean = models
    return {
        "t30": projected,
        "fives": live.minutes(team, projected, five),
        "inactives": without(projected, out),
        "both": live.minutes(team, projected, five, out),
        "both_clean_odds": clean.minutes(team, projected, five, out),
    }


def learn(
    models: tuple[Fives, Fives],
    team: str,
    projected: Minutes,
    five: set[int],
    out: set[int],
    played: set[int],
) -> None:
    """The second model never counts an officially inactive regular as one who was left off."""
    live, clean = models
    live.learn(team, projected, five, played)
    clean.learn(team, [p for p in projected if p not in out], five, played)


def lineups(root: Path) -> tuple[dict[tuple[str, int], dict[str, Any]], dict[str, float]]:
    """Each team-game's minutes under every arm, from start history of earlier days only."""
    with duckdb.connect() as db:
        projected = db.execute(
            """SELECT game_id, game_date::DATE::VARCHAR AS day, team_id, player_id, min_t30
            FROM read_parquet(?) WHERE season_end BETWEEN 2017 AND 2024 AND min_t30 > 0""",
            [str(root / "minutes_v2_2027.parquet")],
        ).fetchall()
        seen = db.execute(
            """SELECT game_id, game_date::VARCHAR, team_id, player_id, season_type, started,
                canonical_played, coalesce(minutes, 0), listing = 'inactive_list'
            FROM read_parquet(?) WHERE season_end BETWEEN 2017 AND 2024
            AND (canonical_played OR listing = 'inactive_list')""",
            [str(APPEARANCES)],
        ).fetchall()
    games: dict[tuple[str, int], dict[str, Any]] = {}
    for game, day, team, player, minutes in projected:
        held = games.setdefault(
            (game, int(team)),
            {"day": day, "t30": {}, "five": set(), "out": set(), "played": {}, "regular": False},
        )
        held["t30"][int(player)] = float(minutes)
    for game, _day, team, player, kind, started, played, minutes, inactive in seen:
        if (game, int(team)) not in games:
            continue
        held = games[game, int(team)]
        held["regular"] = kind == "regular"
        if inactive:
            held["out"].add(int(player))
        if played:
            held["played"][int(player)] = float(minutes)
        if started:
            held["five"].add(int(player))
    days: defaultdict[str, list[tuple[str, int]]] = defaultdict(list)
    for key, held in games.items():
        total = sum(held["t30"].values())
        held["t30"] = {p: m * 240.0 / total for p, m in held["t30"].items()}
        days[held["day"]].append(key)
    models = Fives(), Fives()
    for day in sorted(days):
        for key in days[day]:
            held, team = games[key], str(key[1])
            held["arms"] = arms_for_day(models, team, held["t30"], held["five"], held["out"])
            total = sum(held["played"].values())
            held["arms"]["actual"] = {p: m * 240.0 / total for p, m in held["played"].items()}
            held["benched"] = any(
                p not in held["five"] and p not in held["out"] and models[0].regular(team, p)
                for p in held["t30"]
            )
        for key in days[day]:
            held = games[key]
            if held["regular"]:
                learn(
                    models, str(key[1]), held["t30"], held["five"], held["out"], set(held["played"])
                )
    return games, {"live": models[0].odds, "without_inactives": models[1].odds}


def score(
    job: tuple[GameFeatureFrame, H2SeasonState, dict[str, dict[int, Minutes]], dict[int, Any]],
) -> dict[str, tuple[float, float, float]]:
    frame, state, minutes, lookup = job
    out = {}
    for arm in ARMS:
        r = score_h2_game_from_state(
            frame, state, None if arm == "t30" else minutes[arm], player_lookup=lookup
        )
        out[arm] = (r.h2_margin, r.h2_total, r.h2_win_prob)
    return out


def table(root: Path) -> tuple[pd.DataFrame, dict[str, Any]]:
    archive = Path(str(root) + "-replay")
    with duckdb.connect() as db:
        cal = db.execute(
            "SELECT * FROM read_parquet(?) WHERE s BETWEEN 2014 AND 2024 ORDER BY d, g, hm DESC",
            [str(archive / "apex_v3_calendar_2027.parquet")],
        ).fetchdf()
    wanted = {str(d.date()) for d, s in zip(cal.d, cal.s, strict=True) if s in SEASONS}
    paths = runner.RunnerPaths(Path.cwd(), root, archive)
    found, _, states, frames = runner.run_h2_with_frames(
        paths, cal, max_season_end=2024, frame_dates=wanted
    )
    found = found[found.season_end.isin(SEASONS)].set_index("game_id_str")
    games, odds = lineups(root)

    jobs, kept, skipped = [], [], []
    lookups: dict[str, dict[int, Any]] = {}
    for game, row in found.iterrows():
        teams = int(row.home_team_id), int(row.away_team_id)
        sides = [games.get((str(game), t)) for t in teams]
        if any(s is None or len(s["five"]) != 5 or not s["played"] for s in sides):
            skipped.append(str(game))
            continue
        frame = frames[str(game)]
        minutes = {a: {t: games[str(game), t]["arms"][a] for t in teams} for a in ARMS}
        listed = frame.players_df.groupby("team_id").player_id.agg(set)
        lookup: dict[int, Any] = {}
        if any(set(m) - listed.get(t, set()) for arm in minutes.values() for t, m in arm.items()):
            if frame.game_date not in lookups:
                lookups[frame.game_date] = runner.load_day_player_lookup(
                    paths, frame.season_end, frame.game_date
                )
            lookup = lookups[frame.game_date]
        jobs.append((frame, states[frame.season_end], minutes, lookup))
        kept.append(str(game))
    with ProcessPoolExecutor(6) as pool:
        scored = list(pool.map(score, jobs, chunksize=50))

    rows = []
    for game, results in zip(kept, scored, strict=True):
        row = found.loc[game]
        teams = int(row.home_team_id), int(row.away_team_id)
        if abs(results["t30"][0] - row.h2_margin) > 1e-6:
            raise ValueError(f"{game}: the T-30 arm is not the archived forecast")
        sides = [games[game, t] for t in teams]
        shift = max(half_l1(s["arms"]["both"], s["t30"]) for s in sides)
        out: dict[str, Any] = {
            "game_id": game,
            "season": int(row.season_end),
            "playoffs": bool(row.is_playoffs),
            "week": pd.Timestamp(row.game_date).strftime("%G-%V"),
            "change": "under_5" if shift < 5 else "5_to_15" if shift <= 15 else "over_15",
            "ruled_out": any(s["t30"].get(p, 0.0) >= 30 for s in sides for p in s["out"]),
            "benched": any(s["benched"] for s in sides),
        }
        won = row.actual_margin > 0
        for arm, (margin, total, chance) in results.items():
            out[f"margin:{arm}"] = (margin - row.actual_margin) ** 2
            out[f"total:{arm}"] = (total - row.actual_total) ** 2
            out[f"log_loss:{arm}"] = -float(np.log(chance if won else 1 - chance))
            actual = [s["arms"]["actual"] for s in sides]
            out[f"minutes:{arm}"] = float(
                np.mean([half_l1(s["arms"][arm], a) for s, a in zip(sides, actual, strict=True)])
            )
        rows.append(out)
    return pd.DataFrame(rows), {"odds_at_the_end": odds, "games_left_out": skipped}


def measured(name: str, values: Any) -> Any:
    return np.sqrt(values) if name in ("margin", "total") else values


def compare(df: pd.DataFrame, new: str, old: str, seed: int = 1005) -> dict[str, Any]:
    """The new arm less the old one; negative is better. Weeks are drawn whole."""
    weeks = df.groupby("week")
    count = weeks.size().to_numpy(float)
    draws = np.random.default_rng(seed).integers(0, len(count), (DRAWS, len(count)))
    out = {}
    for name in FIELDS:
        a, b = f"{name}:{new}", f"{name}:{old}"
        sums = weeks[[a, b]].sum().to_numpy()
        n = count[draws].sum(axis=1)
        spread = measured(name, sums[draws, 0].sum(axis=1) / n) - measured(
            name, sums[draws, 1].sum(axis=1) / n
        )
        point = measured(name, df[a].mean()) - measured(name, df[b].mean())
        out[name] = [round(float(v), 5) for v in (point, *np.percentile(spread, [2.5, 97.5]))]
    return out


PAIRS = [
    ("fives", "t30"),
    ("inactives", "t30"),
    ("both", "t30"),
    ("both", "fives"),
    ("both", "inactives"),
    ("both_clean_odds", "both"),
    ("actual", "both"),
]


def summary(df: pd.DataFrame) -> dict[str, Any]:
    return {
        "games": len(df),
        "levels": {
            arm: {n: round(float(measured(n, df[f"{n}:{arm}"].mean())), 4) for n in FIELDS}
            for arm in ARMS
        },
        "differences": {f"{a} - {b}": compare(df, a, b) for a, b in PAIRS},
    }


def report(df: pd.DataFrame) -> dict[str, Any]:
    regular = df[~df.playoffs]
    parts = {"regular": regular, "playoffs": df[df.playoffs]}
    parts |= {f"regular_{s}": regular[regular.season == s] for s in SEASONS}
    parts |= {
        f"change_{k}": regular[regular.change == k] for k in ("under_5", "5_to_15", "over_15")
    }
    parts |= {"ruled_out": regular[regular.ruled_out], "benched": regular[regular.benched]}
    return {name: summary(part) for name, part in parts.items()}


def main() -> None:
    df, notes = table(Path(sys.argv[1]))
    text = json.dumps(notes | report(df), indent=1)
    if len(sys.argv) > 2:
        Path(sys.argv[2]).write_text(text + "\n")
    print(text)


if __name__ == "__main__":
    main()
