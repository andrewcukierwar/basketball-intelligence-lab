"""The shot clock at each shot, worked out from play-by-play (#946).

    python -m bil.data.shot_clock_946 CLONE OUT --seasons 2014 2015 ...
    python -m bil.data.shot_clock_946 --check REPORT OUT

``CLONE`` holds the ``playbyplayv3`` files of ``bil.data.stats_mirror``. ``OUT/shots.parquet`` has one row per
field goal attempt and ``OUT/player_season.parquet`` attempts and makes per player in the NBA's own ranges.

**How.** The clock starts at what gave the team the ball, less the usual time until it runs. An offensive
rebound gives 14 seconds (24 before 2018-19), and a defensive foul at least 14. This is an estimate: the NBA's
true shot clock is public only in the shot report of 2026-27, which ``--check`` compares with.
"""

from __future__ import annotations

import argparse
import json
import re
from collections.abc import Iterator, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]

from bil.data import stats_mirror as sm
from bil.data.pilot_sources import sha256_file, utc_now, write_json

VERSION = "shot-clock-946-v1"
FOLDER = "playbyplayv3"
FULL, SHORT, SHORT_SINCE = 24.0, 14.0, 2019  # seconds; season end of the first year with 14
#: Seconds from the listed event, for rebounds the miss, until the shot clock runs:
#: rounded medians of the difference to the true clock in the even-numbered games of 2026-27
DELAY = {"period": 2, "made": 3, "free_throw": 1, "turnover": 1, "defensive_rebound": 2,
         "offensive_rebound": 3, "foul": 1}  # fmt: skip
RANGES = (
    (22.0, "24-22"),
    (18.0, "22-18"),
    (15.0, "18-15"),
    (7.0, "15-7"),
    (4.0, "7-4"),
    (0.0, "4-0"),
)
SHOTS = {"Made Shot": True, "Missed Shot": False}
KEEPS = {"Personal", "Personal Block", "Personal Take", "Loose Ball", "Defense 3 Second", "Away From Play", "Inbound"}  # noqa: E501  # fmt: skip
#: After these free throws the team that shot them keeps the ball, or has it as before
RETAINED = re.compile(r"technical|flagrant|clear path|transition take", re.IGNORECASE)
LAST_THROW = re.compile(r"(\d) of (\d)")


def seconds(clock: str) -> float:
    found = re.fullmatch(r"PT(\d+)M([\d.]+)S", clock)
    if not found:
        raise sm.MirrorError(f"unknown clock {clock!r}")
    return int(found[1]) * 60 + float(found[2])


def label(clock: float | None, left: float) -> str:
    """The NBA's range. With less time left in the period than on the shot clock, that is off."""
    if clock is None:
        return "unknown"
    if left < clock:
        return "off"
    return next(name for low, name in RANGES if clock >= low)


class Possession:
    """Who has the ball, and what the shot clock showed at some moment."""

    def __init__(self, season: int) -> None:
        self.again = SHORT if season >= SHORT_SINCE else FULL
        self.team: int | None = None  # negative: the opponent of this team
        self.lose("period")

    def lose(self, why: str) -> None:
        self.at: float | None = None
        self.start, self.why = 0.0, why

    def give(self, team: int | None, at: float, start: float, why: str) -> None:
        self.team, self.at, self.start, self.why = team, at, start, why

    def has(self, team: int) -> bool:
        return self.team is None or self.team == team or (self.team < 0 and self.team != -team)

    def shows(self, now: float) -> float | None:
        if self.at is None:
            return None
        return max(self.start - max(self.at - now - DELAY[self.why], 0.0), 0.0)


def shots(game: Mapping[str, Any], season: int) -> Iterator[dict[str, Any]]:
    """Each field goal attempt of a game with its estimated shot clock."""
    ball, shooter, period, missed = Possession(season), 0, 0, 0.0
    for x in game["actions"]:
        now, kind, sub = seconds(x["clock"]), x["actionType"], x["subType"]
        # Team rebounds carry the team as their player
        team = x["teamId"] or (x["personId"] if x["personId"] > 1_610_000_000 else 0)
        if x["period"] != period:
            period = x["period"]
            ball.give(None, now, FULL, "period")
        if kind in SHOTS or kind == "Heave":
            clock = ball.shows(now) if ball.has(team) else None
            if kind in SHOTS:
                yield {
                    "game_id": game["gameId"], "season_end": season, "period": period, "clock_s": now,
                    "action": x["actionNumber"], "player_id": x["personId"], "team_id": team,
                    "three": x["shotValue"] == 3, "made": SHOTS[kind], "start": ball.why if clock is not None else None,
                    "shot_clock": clock, "clock_range": label(clock, now),
                }  # fmt: skip
            if clock is None:
                ball.lose(ball.why)
            shooter, missed = team, now
            ball.team = team
            if kind == "Made Shot":
                ball.give(-team, now, FULL, "made")
        elif kind == "Rebound" and team:
            # Counted from the miss: until 2025-26 the rebound is listed 2 or 3 seconds later, now at once
            if team == shooter:
                ball.give(team, missed, ball.again, "offensive_rebound")
            else:
                ball.give(team, missed, FULL, "defensive_rebound")
        elif kind == "Turnover" and team:
            ball.give(-team, now, FULL, "turnover")
        elif kind == "Free Throw":
            if RETAINED.search(x["description"]):
                if not re.search("technical", x["description"], re.IGNORECASE):
                    ball.team = team
                    ball.lose(ball.why)
                continue
            missed = now
            shooter, count = team, LAST_THROW.search(x["description"])
            if count and count[1] == count[2] and "MISS" not in x["description"]:
                ball.give(-team, now, FULL, "free_throw")
        elif (kind == "Foul" and sub in KEEPS) or (kind == "Violation" and sub == "Kicked Ball"):
            shown = ball.shows(now)
            if shown is not None and ball.team is not None and not ball.has(team):
                ball.give(ball.team, now, max(shown, SHORT), "foul")
        elif kind == "Jump Ball" and now < 720:
            ball.team = None
            ball.lose(ball.why)


def _season(clone: Path, season: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for path, data in sm.files(clone, FOLDER, [season]):
        if path.split("/")[1][:3] in ("002", "004", "005", "006"):
            rows += shots(json.loads(data)["game"], season)
    return rows


def build(clone: Path, out: Path, seasons: Sequence[int], workers: int = 4) -> dict[str, Any]:
    out.mkdir(parents=True)
    with ProcessPoolExecutor(workers) as pool:
        parts = list(pool.map(_season, [clone] * len(seasons), seasons))
    pq.write_table(pa.concat_tables([pa.Table.from_pylist(p) for p in parts]), out / "shots.parquet", compression="zstd")  # noqa: E501  # fmt: skip
    with duckdb.connect() as db:
        db.read_parquet(str(out / "shots.parquet")).create_view("shots")
        db.execute(f"""COPY (
            SELECT season_end, CASE substr(game_id, 1, 3) WHEN '002' THEN 'regular-season' WHEN '004' THEN 'playoffs'
                WHEN '005' THEN 'play-in' ELSE 'cup-final' END AS season_type, player_id, clock_range,
                count(*) AS fga, sum(made::INT) AS fgm, sum(three::INT) AS fg3a, sum((three AND made)::INT) AS fg3m
            FROM shots GROUP BY ALL ORDER BY ALL) TO '{out / "player_season.parquet"}' (COMPRESSION zstd)""")  # noqa: E501, S608
        by_season = db.execute(
            "SELECT season_end, count(DISTINCT game_id), count(*), round(avg((clock_range = 'unknown')::INT), 4)"
            " FROM shots GROUP BY 1 ORDER BY 1"
        ).fetchall()
    made = {
        "version": VERSION, "attribution": sm.ATTRIBUTION, "commit": sm._git(clone, "rev-parse", "HEAD"),
        "built_at": utc_now(), "delay": DELAY,
        "season_games_shots_unknown": [list(r) for r in by_season],
        "outputs": {n: sha256_file(out / n) for n in ("shots.parquet", "player_season.parquet")},
    }  # fmt: skip
    write_json(out / "manifest.json", made)
    return made


def check(report: Path, out: Path) -> dict[str, Any]:
    """The estimate against the true clock of 2026-27, in games of odd number; even ones gave ``DELAY``."""
    with duckdb.connect() as db:
        db.execute(
            """CREATE TABLE pairs AS SELECT s.*, r.shot_clock AS true_clock,
                CASE WHEN r.shot_clock >= 22 THEN '24-22' WHEN r.shot_clock >= 18 THEN '22-18'
                    WHEN r.shot_clock >= 15 THEN '18-15' WHEN r.shot_clock >= 7 THEN '15-7'
                    WHEN r.shot_clock >= 4 THEN '7-4' ELSE '4-0' END AS true_range,
                right(s.game_id, 1)::INT % 2 = 0 AS even
            FROM read_parquet(?) s JOIN read_parquet(?) r ON s.game_id = r.game_id AND s.period = r.period
                AND s.player_id = r.shooter_player_id
                AND abs(s.clock_s - split_part(r.game_clock, ':', 1)::INT * 60
                    - split_part(r.game_clock, ':', 2)::DOUBLE) <= 1
            WHERE s.season_end = 2027
            QUALIFY row_number() OVER (PARTITION BY s.game_id, s.action ORDER BY abs(s.clock_s
                - split_part(r.game_clock, ':', 1)::INT * 60 - split_part(r.game_clock, ':', 2)::DOUBLE)) = 1""",
            [str(out / "shots.parquet"), str(report)],
        )
        # 0 is what the report says when the clock is off, and 24 what it often says after an offensive rebound
        fair = "true_clock > 0 AND true_clock < 24 AND clock_range NOT IN ('off', 'unknown')"
        lag = db.execute(f"SELECT start, count(*), median(shot_clock - true_clock) FROM pairs WHERE even AND {fair} GROUP BY 1").fetchall()  # noqa: E501, S608  # fmt: skip
        ranges = [name for _, name in RANGES]
        told = db.execute(f"""SELECT count(*), avg((clock_range = true_range)::INT), avg(shot_clock - true_clock),
            quantile_cont(abs(shot_clock - true_clock), [0.5, 0.9]), corr(shot_clock, true_clock)
            FROM pairs WHERE NOT even AND {fair}""").fetchone()  # noqa: S608
        shares = db.execute(f"""SELECT {", ".join(f"[round(avg((true_range = '{r}')::INT), 3), round(avg((clock_range = '{r}')::INT), 3)]" for r in ranges)}
            FROM pairs WHERE NOT even AND {fair}""").fetchone()  # noqa: E501, S608  # fmt: skip
        players = db.execute(f"""SELECT count(*), {", ".join(f"corr(t{i}, e{i})" for i in range(len(ranges)))} FROM (
            SELECT player_id, {", ".join(f"avg((true_range = '{r}')::INT) AS t{i}, avg((clock_range = '{r}')::INT) AS e{i}" for i, r in enumerate(ranges))}
            FROM pairs WHERE NOT even AND {fair} GROUP BY 1 HAVING count(*) >= 100)""").fetchone()  # noqa: E501, S608  # fmt: skip
        used = db.execute(f"SELECT count(*), sum(({fair})::INT) FROM pairs WHERE NOT even").fetchone()  # noqa: S608  # fmt: skip
        shot = db.execute("SELECT count(*) FROM read_parquet(?) WHERE season_end = 2027 AND game_id IN (SELECT game_id FROM read_parquet(?)) AND right(game_id, 1)::INT % 2 = 1", [str(out / "shots.parquet"), str(report)]).fetchone()  # noqa: E501  # fmt: skip
    assert told and shares and players and used and shot
    return {
        "left_over_delay_in_even_games": {k: [n, round(v, 2)] for k, n, v in lag},
        "odd_games": {
            "shots": shot[0], "matched": used[0], "comparable": used[1], "same_range": round(told[1], 3),
            "mean_error": round(told[2], 2), "median_and_p90_abs_error": [round(v, 1) for v in told[3]],
            "correlation": round(told[4], 3),
        },
        "true_and_estimated_share": dict(zip(ranges, shares, strict=True)),
        "players_with_100": players[0],
        "correlation_of_player_shares": dict(zip(ranges, (None if v is None else round(v, 3) for v in players[1:]), strict=True)),
    }  # fmt: skip


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("clone", type=Path, nargs="?")
    parser.add_argument("out", type=Path)
    parser.add_argument("--seasons", type=int, nargs="+", default=[])
    parser.add_argument("--check", type=Path)
    a = parser.parse_args()
    if a.clone:
        print(json.dumps(build(a.clone, a.out, a.seasons), indent=1))
    if a.check:
        print(json.dumps(check(a.check, a.out), indent=1))


if __name__ == "__main__":
    main()
