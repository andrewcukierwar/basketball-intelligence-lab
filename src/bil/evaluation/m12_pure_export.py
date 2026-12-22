"""Export finished games, their real clocks and sealed forecasts for one-way consumers (#785).

Reads the canonical schedule, #684 ratings, v10's T-30 minutes and archived play-by-play. It
reads no market data. Tip-off is the earliest first-period clock in the play-by-play, never the
listed start: listed starts run about eleven minutes ahead of real tips.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import tarfile
from collections import defaultdict, deque
from collections.abc import Iterable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from bil.evaluation import m12_frontier as fr
from bil.evaluation.sub13_baseline import RATINGS
from bil.evaluation.sub13_development import digest, write
from bil.models import m12_direct_margin_v2 as v2

ET = ZoneInfo("America/New_York")
SEASONS = range(2020, 2026)
PRIOR_GAMES = 10
LONGEST = timedelta(hours=8)
SHORTEST = timedelta(minutes=90)
ARMS = ("v10", "frontier", "enhanced", "combined")
CLOCK_FILES = {
    2020: "2020-21/issue-25-evidence-v1/cdnnba_2020.tar.xz",
    2021: "2021-22/issue-25-evidence-v1/cdnnba_2021.tar.xz",
    2022: "2022-23/issue-5-evidence-v1/cdnnba_2022.tar.xz",
    2023: "2023-24/issue-52-evidence-v1/cdnnba_2023.tar.xz",
    2024: "2024-25/issue-52-evidence-v1/cdnnba_2024.tar.xz",
    2025: "2025-26/issue-133-r3-v1/cdnnba_2025.tar.xz",
}


def parse_time(text: str) -> datetime:
    value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if value.utcoffset() is None:
        raise ValueError(f"naive time: {text}")
    return value


def game_clocks(rows: Iterable[Mapping[str, str]]) -> dict[int, tuple[datetime, datetime]]:
    """Each game's tip and finish; a game missing either marker in the feed is left out.

    A game needs a clocked first-period start and a game-end event clocked 1.5 to 8 hours later. Tip is the earliest
    first-period clock, so it is never after the start marker. Finish is the latest clock within
    eight hours: a few events carry a clock from a correction made a day later.
    """
    times: dict[int, list[datetime]] = defaultdict(list)
    tips: dict[int, datetime] = {}
    started: set[int] = set()
    ends: dict[int, list[datetime]] = defaultdict(list)
    for row in rows:
        gid, event = int(row["gameId"]), (row["actionType"], row["subType"])
        if not row["timeActual"]:
            continue
        at = parse_time(row["timeActual"])
        times[gid].append(at)
        if event == ("game", "end"):
            ends[gid].append(at)
        if row["period"] == "1":
            tips[gid] = min(at, tips.get(gid, at))
            if event == ("period", "start"):
                started.add(gid)
    return {
        g: (tip, max(t for t in times[g] if t - tip <= LONGEST))
        for g, tip in tips.items()
        if g in started and any(SHORTEST <= t - tip <= LONGEST for t in ends[g])
    }


def read_clocks(path: Path) -> dict[int, tuple[datetime, datetime]]:
    with tarfile.open(path, "r:xz") as archive:
        members = [m for m in archive.getmembers() if m.isfile()]
        if len(members) != 1 or (stream := archive.extractfile(members[0])) is None:
            raise ValueError(f"expected one file in {path}")
        return game_clocks(csv.DictReader(io.TextIOWrapper(stream, encoding="utf-8")))


def lineup_news(
    games: Sequence[Any],
    minutes: Mapping[tuple[int, str], Mapping[int, float]],
    net_for: Any,
) -> dict[tuple[int, str], tuple[float, float]]:
    """(strength change, new-player share) of each team's T-30 minutes against its last ten games.

    Both sides use the same day's ratings, so a rating change alone is not news. The first game
    of a season has no history and counts as no news.
    """
    past: dict[tuple[int, str], deque[Mapping[int, float]]] = defaultdict(
        lambda: deque(maxlen=PRIOR_GAMES)
    )
    out = {}
    for game in sorted(games, key=lambda g: (g.day, g.game_id)):
        net = net_for(game)
        for team in (game.home_team, game.away_team):
            now, history = minutes[game.game_id, team], past[game.season, team]
            if history:
                usual: dict[int, float] = defaultdict(float)
                for old in history:
                    for pid, value in old.items():
                        usual[pid] += value / len(history)
                change = math.fsum(
                    (now.get(p, 0.0) - usual.get(p, 0.0)) * net.get(p, 0.0)
                    for p in sorted(set(now) | set(usual))
                )
                new = math.fsum(m for p, m in now.items() if usual.get(p, 0.0) <= 0.0)
                out[game.game_id, team] = (change / 48.0, new / 240.0)
            else:
                out[game.game_id, team] = (0.0, 0.0)
            history.append(now)
    return out


def espn_events(data: Path, season: int, games: Sequence[Any]) -> dict[int, tuple[str, datetime]]:
    """ESPN event and listed start for each game by Eastern date and teams, so a postponed event never matches."""
    import duckdb

    raw = data / "raw/m12-sdv"
    with duckdb.connect() as db:
        teams = dict(
            db.execute(
                "SELECT DISTINCT CAST(CAST(nba_home_team_id AS BIGINT) AS VARCHAR), "
                "CAST(home_espn_team_id AS VARCHAR) FROM read_parquet(?) "
                "WHERE nba_home_team_id IS NOT NULL AND home_espn_team_id IS NOT NULL",
                [str(raw / f"crosswalk/nba_schedule_crosswalk_{season + 1}.parquet")],
            ).fetchall()
        )
        events = db.execute(
            "SELECT CAST(id AS VARCHAR), date, CAST(home_id AS VARCHAR), CAST(away_id AS VARCHAR) "
            "FROM read_parquet(?) WHERE status_type_name = 'STATUS_FINAL'",
            [str(raw / f"espn/nba_schedule_{season + 1}.parquet")],
        ).fetchall()
    index: dict[tuple[Any, str, str], set[tuple[str, datetime]]] = defaultdict(set)
    for event, at, home, away in events:
        listed = parse_time(str(at))
        index[listed.astimezone(ET).date(), home, away].add((event, listed))
    out = {}
    for game in games:
        found = index[game.day, teams[str(game.home_team)], teams[str(game.away_team)]]
        if len(found) != 1:
            raise ValueError(f"{game.game_id}: {len(found)} ESPN events")
        out[game.game_id] = next(iter(found))
    return out


def export(cache: Path, data: Path, ratings_csv: Path, arms: Path, output: Path) -> dict[str, Any]:
    shared = fr.load_shared(cache, data, ratings_csv, data)
    ratings = v2.load_ratings_source(ratings_csv, expected_sha256=RATINGS)
    games = [g for g in shared.pool if g.season in SEASONS]
    with ProcessPoolExecutor(max_workers=3) as pool:
        paths = [data / "raw" / CLOCK_FILES[s] for s in SEASONS]
        clocks = {k: v for part in pool.map(read_clocks, paths) for k, v in part.items()}
    events: dict[int, tuple[str, datetime]] = {}
    for season in SEASONS:
        events |= espn_events(data, season, [g for g in games if g.season == season])

    def net_for(game: Any) -> dict[int, float]:
        found = ratings.table_for(game.season, game.day)
        if found is None:
            raise ValueError(f"no ratings for {game.game_id}")
        return {pid: row.net for pid, row in found[0].items()}

    news = lineup_news(games, shared.minutes, net_for)
    sealed = json.loads((arms / "results.json").read_text())
    if digest(arms / "predictions.json") != sealed["predictions_sha256"]:
        raise ValueError("arm predictions digest mismatch")
    predictions = json.loads((arms / "predictions.json").read_text())
    rows = []
    for g in sorted(games, key=lambda g: (g.day, g.game_id)):
        tip, final = clocks[g.game_id]
        event, listed = events[g.game_id]
        early, late = listed - timedelta(minutes=15), listed + timedelta(minutes=60)
        if (
            tip.astimezone(ET).date() != g.day
            or not (early <= tip <= late)
            or final - tip < SHORTEST
        ):
            raise ValueError(f"{g.game_id}: implausible clock")
        (home_change, home_new), (away_change, away_new) = (
            news[g.game_id, g.home_team],
            news[g.game_id, g.away_team],
        )
        rows.append(
            {
                "game_id": str(g.game_id),
                "event_id": event,
                "origin": (listed - timedelta(minutes=30)).isoformat(),
                "season": g.season,
                "game_date": g.day.isoformat(),
                "tip_at": tip.isoformat(),
                "final_at": final.isoformat(),
                "home": str(g.home_team),
                "away": str(g.away_team),
                "margin": float(g.margin),
                "home_court": 0.0 if g.neutral else 1.0,
                "rest": float(g.rest_diff_cap3),
                "back_to_back": float(g.b2b_home) - float(g.b2b_away),
                "travel": float(g.travel_away_log1p_km) / 10.0,
                "altitude": float(g.altitude_flag),
                "news": home_change - away_change,
                "home_new": home_new,
                "away_new": away_new,
                "forecasts": {
                    a: predictions[a][str(g.game_id)]
                    for a in ARMS
                    if str(g.game_id) in predictions[a]
                },
            }
        )
    write(output, {"lineage": "pure", "arms_sha256": digest(arms / "predictions.json"), "games": rows})  # noqa: E501  # fmt: skip
    return {"games": len(rows), "sha256": digest(output)}


COACHES = "processed/game-context-v4-coach-two-column-r3/game_context.parquet"
NEW_COACH_DAYS = 30


def reshuffled(
    games: Sequence[Any], minutes: Mapping[tuple[int, str], Mapping[int, float]]
) -> dict[tuple[int, str], float]:
    """Share of a team's T-30 minutes that moved between players against its last ten games.

    It sees role swaps between regulars, which a new-player share misses.
    """
    past: dict[tuple[int, str], deque[Mapping[int, float]]] = defaultdict(
        lambda: deque(maxlen=PRIOR_GAMES)
    )
    out = {}
    for game in sorted(games, key=lambda g: (g.day, g.game_id)):
        for team in (game.home_team, game.away_team):
            now, old = minutes[game.game_id, team], past[game.season, team]
            moved = 0.0
            if old:
                players = sorted(set(now).union(*old))
                usual = {p: math.fsum(o.get(p, 0.0) for o in old) / len(old) for p in players}
                moved = math.fsum(abs(now.get(p, 0.0) - usual[p]) for p in players) / 480.0
            out[game.game_id, team] = moved
            old.append(now)
    return out


def export_teams(cache: Path, data: Path, ratings_csv: Path, output: Path) -> dict[str, Any]:
    """Each team's lineup change, reshuffled minutes and new-coach flag, game by game (#787)."""
    import duckdb

    shared = fr.load_shared(cache, data, ratings_csv, data)
    ratings = v2.load_ratings_source(ratings_csv, expected_sha256=RATINGS)
    games = [g for g in shared.pool if g.season in SEASONS]

    def net_for(game: Any) -> dict[int, float]:
        found = ratings.table_for(game.season, game.day)
        if found is None:
            raise ValueError(f"no ratings for {game.game_id}")
        return {pid: row.net for pid, row in found[0].items()}

    with duckdb.connect() as db:
        rows = db.execute(
            "SELECT CAST(game_id AS BIGINT), CAST(team_id AS VARCHAR) "
            "FROM read_parquet(?) WHERE season BETWEEN ? AND ? AND game_id LIKE '002%' "
            "AND coach_tenure_days <= ?",
            [str(data / COACHES), SEASONS[0], SEASONS[-1], NEW_COACH_DAYS],
        ).fetchall()
    new_coach = set(rows)
    news, moved = lineup_news(games, shared.minutes, net_for), reshuffled(games, shared.minutes)
    teams = {
        str(g.game_id): {
            str(t): [news[g.game_id, t][0], moved[g.game_id, t], float((g.game_id, str(t)) in new_coach)]  # noqa: E501
            for t in (g.home_team, g.away_team)
        }
        for g in games
    }  # fmt: skip
    write(output, {"lineage": "pure", "coach_source_sha256": digest(data / COACHES), "teams": teams})  # noqa: E501  # fmt: skip
    return {"games": len(teams), "sha256": digest(output)}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arms", type=Path)
    for flag in ("cache", "ratings", "data", "output"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    parser.add_argument("--teams", action="store_true", help="export team context only")
    a = parser.parse_args(argv)
    if a.teams:
        print(json.dumps(export_teams(a.cache, a.data, a.ratings, a.output)))
        return 0
    if a.arms is None:
        parser.error("the game export needs --arms")
    print(json.dumps(export(a.cache, a.data, a.ratings, a.arms, a.output)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
