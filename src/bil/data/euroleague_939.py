"""EuroLeague box scores before players came to the NBA, from a licensed copy (#939).

    python -m bil.data.euroleague_939 fetch RAW
    python -m bil.data.euroleague_939 build RAW --mirror CLONE --box NBA_BOX --schedule NBA_GAMES
        --college LINES [LINES ...] --out OUT

``fetch`` downloads the plays and schedules of 2007-08 to 2025-26 from an MIT-licensed GitHub
repository at a fixed commit. No league site is asked. ``build`` counts each player's plays into one
row per game. The plays carry the league's running points of the shooter and the running score, and a
game counts only if both agree with the count.

A player is linked to the NBA by his full name, if one player on each side has it. A link is dropped
when he would have played in the NBA within three days or during one of his college seasons.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import urllib.request
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import date, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]

from bil.data.college_links_939 import Row, debut, full_name, key, table
from bil.data.pilot_sources import sha256_file, utc_now, write_json

VERSION = "euroleague-939-v1"
REPOSITORY = "KonstantinosLaloudakis/euroleague-analytics"
COMMIT = "622f4472128faf7e56db30fd2b76118e8545e0cd"
SEASONS = range(2007, 2026)  # start years
SHOTS = {
    "2FGM": (2, True), "LAYUPMD": (2, True), "DUNK": (2, True), "3FGM": (3, True), "FTM": (1, True),
    "2FGA": (2, False), "2FGAB": (2, False), "LAYUPATT": (2, False), "3FGA": (3, False),
    "3FGAB": (3, False), "FTA": (1, False),
}  # fmt: skip
OTHER = {
    "O": "offensive_rebounds", "D": "defensive_rebounds", "AS": "assists", "ST": "steals",
    "FV": "blocks", "TO": "turnovers", "CM": "fouls", "OF": "fouls", "CMU": "fouls",
    "CMT": "fouls", "CMD": "fouls", "CMTI": "fouls", "F": "fouls",
}  # fmt: skip
COUNTS = (
    "points", "twos_made", "twos_attempted", "threes_made", "threes_attempted", "free_throws_made",
    "free_throws_attempted", *dict.fromkeys(OTHER.values()),
)  # fmt: skip
SHOT_COLUMNS = {1: "free_throws", 2: "twos", 3: "threes"}
SAID = re.compile(r"-\s*(\d+) pt")
APART = timedelta(days=3)
WAIT = 10  # seasons from the last EuroLeague game to the debut
QUARTER, OVERTIME = 10.0, 5.0


def fetch(raw: Path) -> None:
    raw.mkdir(parents=True)
    names = [f"{kind}_{y}.{end}" for y in SEASONS for kind, end in (("pbp", "csv"), ("schedule", "json"))]  # noqa: E501  # fmt: skip

    def one(name: str) -> tuple[str, str]:
        url = f"https://raw.githubusercontent.com/{REPOSITORY}/{COMMIT}/data_cache/{name}"
        with urllib.request.urlopen(url, timeout=120) as answer:  # noqa: S310 - fixed https host
            (raw / name).write_bytes(answer.read())
        return name, sha256_file(raw / name)

    with ThreadPoolExecutor(6) as pool:
        files = dict(pool.map(one, names))
    write_json(raw / "manifest.json", {"repository": REPOSITORY, "commit": COMMIT, "license": "MIT", "fetched_at": utc_now(), "files": files})  # noqa: E501  # fmt: skip


def elapsed(period: int, minute: int, clock: str) -> float | None:
    """Minutes played. Every overtime is period 5, so there the running minute has to help."""
    found = re.fullmatch(r"(\d+):(\d\d)", clock.strip())
    if period <= 4:
        if not found:
            return None
        return period * QUARTER - int(found[1]) - int(found[2]) / 60
    seconds = int(found[2]) if found else 0
    return minute - seconds / 60 if seconds else float(minute - 1)


def full_time(plays: Sequence[Row]) -> float:
    """The game's length. Some games keep records after the end, in an overtime without a clock."""
    ended = [i for i, p in enumerate(plays) if p["PLAYTYPE"] == "EG"]
    played = plays[: ended[0]] if ended else plays
    last = max((int(p["MINUTE"] or 0) for p in played if p["PLAYER_ID"]), default=0) - 4 * QUARTER
    return 4 * QUARTER + OVERTIME * -(-max(last, 0) // OVERTIME)


def minutes(plays: Sequence[Row], length: float) -> dict[str, float] | None:
    """One team's minutes, if they add up to five players all game."""
    since: dict[str, float] = {}
    total: dict[str, float] = defaultdict(float)
    seen: set[str] = set()
    now = 0.0
    for p in plays:
        who, what = p["PLAYER_ID"], p["PLAYTYPE"]
        if not who or what in ("C", "B", "CCH", "BF"):
            continue
        now = max(now, elapsed(int(p["PERIOD"]), int(p["MINUTE"] or 0), p["MARKERTIME"]) or now)
        if now >= length:
            break
        if what == "IN":
            since[who] = now
        elif what == "OUT":
            total[who] += now - since.pop(who, 0.0 if who not in seen else now)
        elif who not in seen:
            since.setdefault(who, 0.0)  # started, since nothing said that he came in
        seen.add(who)
    for who, start in since.items():
        total[who] += length - start
    fits = abs(sum(total.values()) - 5 * length) <= 2 and max(total.values(), default=0) <= length
    return dict(total) if fits else None


def lines(plays: Sequence[Row]) -> tuple[list[Row], str | None]:
    """The players' lines of one game, and what is wrong with it."""
    made: dict[tuple[str, str], Row] = {}
    said: dict[tuple[str, str], int] = {}
    score: list[int] = [0, 0]
    for p in plays:
        for i, side in enumerate(("POINTS_A", "POINTS_B")):
            if p[side]:
                score[i] = max(score[i], int(float(p[side])))
        who, team, what = p["PLAYER_ID"], p["CODETEAM"], p["PLAYTYPE"]
        if not who or not team or what in ("C", "B", "CCH", "BF"):
            continue
        r = made.setdefault((team, who), {"team": team, "euroleague_id": who, "name": p["PLAYER"], **dict.fromkeys(COUNTS, 0)})  # noqa: E501  # fmt: skip
        if what in SHOTS:
            worth, good = SHOTS[what]
            r[f"{SHOT_COLUMNS[worth]}_attempted"] += 1
            r[f"{SHOT_COLUMNS[worth]}_made"] += good
            r["points"] += worth * good
            if found := SAID.search(p["PLAYINFO"] or ""):
                said[team, who] = max(said.get((team, who), 0), int(found[1]))
        elif what in OTHER:
            r[OTHER[what]] += 1
    teams: Counter[str] = Counter()
    for r in made.values():
        teams[r["team"]] += r["points"]
    if len(teams) != 2:
        return [], "teams"
    if sorted(teams.values()) != sorted(score):
        return [], "score"
    if any(made[k]["points"] != n for k, n in said.items()):
        return [], "player points"
    length = full_time(plays)
    time = {t: minutes([p for p in plays if p["CODETEAM"] == t], length) for t in teams}
    whole = all(time.values())  # both teams or neither
    for (team, who), r in made.items():
        r["mins"] = (time[team] or {}).get(who, 0.0) if whole else None
    return list(made.values()), None


def season(raw: Path, year: int) -> tuple[list[Row], Counter[str]]:
    days = {}
    for g in json.loads((raw / f"schedule_{year}.json").read_text()):
        days[int(g["gamecode"].split("_")[1])] = datetime.strptime(g["date"], "%b %d, %Y").date()
    games: dict[int, list[Row]] = defaultdict(list)
    with (raw / f"pbp_{year}.csv").open(newline="", encoding="utf-8") as handle:
        for p in csv.DictReader(handle):
            for name in ("PLAYER_ID", "CODETEAM", "PLAYTYPE", "PLAYER"):
                p[name] = (p[name] or "").strip()
            games[int(p["Gamecode"])].append(p)
    out: list[Row] = []
    count: Counter[str] = Counter()
    for game, plays in sorted(games.items()):
        found, wrong = lines(plays)
        day = days.get(game)
        if wrong or day is None:
            count[f"refused: {wrong or 'no date'}"] += 1
            continue
        count["games"] += 1
        count["games_with_minutes"] += all(r["mins"] is not None for r in found)
        out += [{"season_end": year + 1, "game": game, "game_date": day, **r} for r in found]
    return out, count


def named(text: str) -> str:
    """``LAST, FIRST`` as the other sources write it."""
    last, _, first = text.partition(",")
    return key(f"{first} {last}")


def link(found: Iterable[Row], players: Mapping[int, Row], days: Mapping[int, Sequence[date]], college: Mapping[int, Sequence[tuple[date, date]]]) -> tuple[dict[str, int], Counter[str]]:  # noqa: E501  # fmt: skip
    """EuroLeague ids of NBA players who played there before their debut."""
    names: dict[str, set[str]] = defaultdict(set)
    played: dict[str, set[date]] = defaultdict(set)
    first: dict[str, int] = {}
    for r in found:
        names[named(r["name"])].add(r["euroleague_id"])
        played[r["euroleague_id"]].add(r["game_date"])
        first[r["euroleague_id"]] = min(first.get(r["euroleague_id"], 9999), r["season_end"])
    theirs: dict[str, list[int]] = defaultdict(list)
    for p, player in players.items():
        if debut(player) > min(SEASONS):
            theirs[key(full_name(player))].append(p)
    out: dict[str, int] = {}
    count: Counter[str] = Counter()
    for name, ids in sorted(names.items()):
        before = [i for i in ids if any(0 < debut(players[p]) - first[i] <= WAIT for p in theirs.get(name, []))]  # noqa: E501  # fmt: skip
        if not before:
            continue
        if len(ids) > 1 or len(theirs[name]) > 1:
            count["several players"] += 1
            continue
        [i], [p] = ids, theirs[name]
        if any(abs(a - b) <= APART for a in played[i] for b in days.get(p, ())):
            count["in both leagues at once"] += 1
            continue
        if any(a <= day <= b for day in played[i] for a, b in college.get(p, ())):
            count["in college at the time"] += 1
            continue
        out[i] = p
        count["linked"] += 1
    return out, count


def nba_days(box: Path, schedule: Path) -> dict[int, list[date]]:
    with duckdb.connect() as db:
        found = db.execute(
            "SELECT player_id, list(DISTINCT game_date::DATE) FROM read_parquet(?) b "
            "JOIN read_parquet(?) s USING (game_id) WHERE b.played_ms > 0 GROUP BY 1",
            [str(box), str(schedule)],
        ).fetchall()
    return {int(p): d for p, d in found}


def college_seasons(paths: Sequence[Path]) -> dict[int, list[tuple[date, date]]]:
    """First and last game of each player's college seasons."""
    out: dict[int, list[tuple[date, date]]] = defaultdict(list)
    for path in paths:
        for r in pq.read_table(
            path, columns=["player_id", "first_game_date", "last_game_date"]
        ).to_pylist():
            out[r["player_id"]].append((r["first_game_date"], r["last_game_date"]))
    return out


def build(
    raw: Path, mirror: Path, box: Path, schedule: Path, college: Sequence[Path], out: Path
) -> Row:
    manifest = json.loads((raw / "manifest.json").read_text())
    for name, digest in manifest["files"].items():
        if sha256_file(raw / name) != digest:
            raise ValueError(f"{name} changed")
    rows: list[Row] = []
    count: dict[str, Any] = {}
    with ProcessPoolExecutor(6) as pool:
        for year, (found, n) in zip(SEASONS, pool.map(partial(season, raw), SEASONS), strict=True):
            rows += found
            count[str(year + 1)] = dict(n)
    pinned: dict[str, str] = {}
    players = {int(p["PERSON_ID"]): p for p in table(mirror, "playerindex/2027", pinned)}
    linked, links = link(rows, players, nba_days(box, schedule), college_seasons(college))
    for r in rows:
        r["player_id"] = linked.get(r["euroleague_id"])
        r["before_debut"] = r["player_id"] is not None and r["season_end"] < debut(players[r["player_id"]])  # noqa: E501  # fmt: skip
    out.mkdir(parents=True)
    pq.write_table(pa.Table.from_pylist(rows), out / "player_game.parquet")
    made: Row = {
        "version": VERSION, "repository": REPOSITORY, "commit": COMMIT, "license": "MIT",
        "raw": sha256_file(raw / "manifest.json"), "mirror": pinned, "seasons": count,
        "nba": {p.name: sha256_file(p) for p in (box, schedule)},
        "college": [sha256_file(p) for p in college],
        "links": dict(links), "rows": len(rows),
        "rows_before_debut": sum(r["before_debut"] for r in rows),
        "sha256": sha256_file(out / "player_game.parquet"),
    }  # fmt: skip
    write_json(out / "manifest.json", made)
    return made


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    f, b = commands.add_parser("fetch"), commands.add_parser("build")
    f.add_argument("raw", type=Path)
    b.add_argument("raw", type=Path)
    for flag in ("mirror", "box", "schedule"):
        b.add_argument(f"--{flag}", type=Path, required=True)
    b.add_argument("--college", type=Path, nargs="+", required=True)
    b.add_argument("--out", type=Path, required=True)
    a = parser.parse_args()
    if a.command == "fetch":
        fetch(a.raw)
    else:
        print(json.dumps(build(a.raw, a.mirror, a.box, a.schedule, a.college, a.out), indent=1))


if __name__ == "__main__":
    main()
