"""The shot clock at each shot, worked out from play-by-play (#946).

    python -m bil.data.shot_clock_946 CLONE OUT --seasons 2014 2015 ...
    python -m bil.data.shot_clock_946 --check REPORT OUT

``CLONE`` holds the ``playbyplayv3`` files of ``bil.data.stats_mirror``. ``OUT/shots.parquet`` has one row per
field goal attempt and ``OUT/player_season.parquet`` attempts and makes per player in the NBA's own ranges.

**How.** The clock starts at what gave the team the ball, less the usual time until it runs. An offensive
rebound gives 14 seconds (24 before 2018-19) unless the shot was blocked, and a defensive foul at least 14. This is an estimate: the NBA's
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
DELAY = {"period": 2, "made": 4, "made_late": 1, "free_throw": 1, "turnover": 1, "defensive_rebound": 2,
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

    def scored(self, team: int, at: float, period: int, why: str) -> None:
        # Late in a period the game clock stops until the ball is in play again
        late = why == "made" and at <= (60 if period <= 3 else 120)
        self.give(-team, at, FULL, "made_late" if late else why)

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
    ball, shooter, period, missed, blocked = Possession(season), 0, 0, 0.0, False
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
            shooter, missed, blocked = team, now, False
            ball.team = team
            if kind == "Made Shot":
                ball.scored(team, now, period, "made")
        elif not kind and "BLOCK" in x["description"]:
            blocked = True
        elif kind == "Rebound" and team:
            # Counted from the miss: until 2025-26 the rebound is listed 2 or 3 seconds later, now at once
            if team == shooter and blocked:
                pass  # without touching the rim, so the clock runs on
            elif team == shooter:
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
            missed, blocked = now, False
            shooter, count = team, LAST_THROW.search(x["description"])
            if count and count[1] == count[2] and "MISS" not in x["description"]:
                ball.scored(team, now, period, "free_throw")
        elif (kind == "Foul" and sub in KEEPS) or (kind == "Violation" and sub == "Kicked Ball"):
            shown = ball.shows(now)
            # The first foul of a period, with nobody known to have the ball, is taken for the defense's
            if shown is not None and (ball.team is None or not ball.has(team)):
                ball.give(ball.team or -team, now, max(shown, SHORT), "foul")
        elif kind == "Jump Ball" and not (ball.why == "period" and ball.at == now):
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
        db.execute("CREATE TABLE shots AS FROM read_parquet(?) WHERE season_end = 2027", [str(out / "shots.parquet")])  # noqa: E501  # fmt: skip
        db.execute(
            """CREATE TABLE report AS SELECT game_id, ngss_event_id AS action, shooter_player_id AS player_id,
                period, any_value(shot_clock) AS true_clock
            FROM read_parquet(?) GROUP BY ALL HAVING count(DISTINCT shot_clock) = 1""",
            [str(report)],
        )
        db.execute(
            f"""CREATE TABLE pairs AS SELECT *, right(game_id, 1)::INT % 2 = 0 AS even,
                -- 0 is what the report says when the clock is off, and 24 often after an offensive rebound
                true_clock > 0 AND true_clock < 24 AS running,
                running AND shot_clock IS NOT NULL AND clock_range <> 'off' AS fair,
                CASE {" ".join(f"WHEN true_clock >= {low} THEN '{name}'" for low, name in RANGES)} END AS true_range
            FROM shots LEFT JOIN report USING (game_id, action, player_id, period)
            WHERE game_id IN (SELECT game_id FROM report)"""  # noqa: S608
        )
        names = [name for _, name in RANGES]

        def one(query: str) -> tuple[Any, ...]:
            return db.execute(query).fetchone() or ()

        def errors(where: str) -> dict[str, Any]:
            n, same, mean, spread = one(
                "SELECT count(*), avg((clock_range = true_range)::INT), avg(shot_clock - true_clock),"
                f" quantile_cont(abs(shot_clock - true_clock), [0.5, 0.9]) FROM pairs WHERE {where}"  # noqa: S608
            )
            if not n:
                return {"shots": 0}
            return {"shots": n, "same_range": round(same, 3), "mean_error": round(mean, 2),
                    "median_and_p90_abs_error": [round(v, 1) for v in spread]}  # fmt: skip

        delay = db.execute("SELECT start, count(*), median(shot_clock - true_clock), avg(shot_clock - true_clock) FROM pairs WHERE even AND fair GROUP BY 1 ORDER BY 1").fetchall()  # noqa: E501  # fmt: skip
        funnel = one("SELECT count(*), count(true_clock), sum(running::INT), sum((running AND NOT fair)::INT), sum(fair::INT) FROM pairs WHERE NOT even")  # noqa: E501  # fmt: skip
        strict = one(
            "SELECT avg((clock_range = true_range)::INT) FROM pairs WHERE NOT even AND running"
        )  # noqa: E501
        off = one("SELECT count(*), sum((true_clock = 0)::INT) FROM pairs WHERE NOT even AND clock_range = 'off' AND true_clock IS NOT NULL")  # noqa: E501  # fmt: skip
        corr = one("SELECT corr(shot_clock, true_clock) FROM pairs WHERE NOT even AND fair")
        shares = {
            n: [round(v or 0, 3) for v in one(f"SELECT avg((true_range = '{n}')::INT), avg((clock_range = '{n}')::INT) FROM pairs WHERE NOT even AND fair")]  # noqa: E501, S608
            for n in names
        }  # fmt: skip
        players = {}
        for n in names:
            enough, value = one(
                "SELECT count(*), corr(t, e) FROM (SELECT player_id, "  # noqa: S608
                f"avg((true_range = '{n}')::INT) AS t, avg((clock_range = '{n}')::INT) AS e"
                " FROM pairs WHERE NOT even AND fair GROUP BY 1 HAVING count(*) >= 100)"
            )
            players[n] = None if value is None else round(value, 3)
        starts = [r[0] for r in delay]
        by_start = {n: errors(f"NOT even AND fair AND start = '{n}'") for n in starts}
        late = errors("NOT even AND fair AND clock_s <= CASE WHEN period <= 3 THEN 60 ELSE 120 END")
        overall = errors("NOT even AND fair")
    return {
        "left_over_delay_in_even_games": {k: [n, round(v, 2), round(m, 2)] for k, n, v, m in delay},
        "odd_games": {
            **dict(zip(("attempts", "in_report", "clock_running", "estimated_off_or_unknown", "comparable"), funnel, strict=True)),
            **overall, "correlation": None if corr[0] is None else round(corr[0], 3),
            "same_range_of_all_running": round(strict[0], 3), "estimated_off_and_true": list(off),
        },
        "last_minute_or_two": late, "by_start": by_start, "true_and_estimated_share": shares,
        "players_with_100": enough, "correlation_of_player_shares": players,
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
