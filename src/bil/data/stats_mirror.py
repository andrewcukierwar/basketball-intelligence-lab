"""Pinned tables from the SportsDataverse capture of the NBA Stats API (#936).

``sportsdataverse/hoopR-nba-stats-raw`` (CC-BY-4.0, admitted in ADR-0090) keeps the publisher's
own captures of ``stats.nba.com`` responses, one JSON file per game or season. Only GitHub is
contacted here; no NBA host is.

``fetch`` checks out chosen folders of one commit. ``build`` parses one endpoint into a parquet
table. Git object names are content hashes, so the folder's tree SHA recorded in the manifest fixes
every byte that was read; ``build`` re-hashes each file against the commit's listing first.

The values are as the publisher last fetched them. They are not point-in-time: a table built here
may be used as of a past date only when its own ``fetched_at`` is before that date.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]

from bil.data import pilot_sources as ps

VERSION = "stats-mirror-936-v1"
REPO_URL = "https://github.com/sportsdataverse/hoopR-nba-stats-raw.git"
ROOT = "nba_stats/json"
ATTRIBUTION = (
    "NBA.com via SportsDataverse hoopR-nba-stats-raw (CC-BY-4.0, "
    "https://github.com/sportsdataverse/hoopR-nba-stats-raw)"
)


class MirrorError(ValueError):
    """A pin or a file does not hold."""


def _git(clone: Path, *args: str) -> str:
    done = subprocess.run(  # noqa: S603 - fixed git subcommands
        ["git", "-C", str(clone), *args],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


def fetch(clone: Path, folders: Sequence[str], commit: str | None = None) -> dict[str, Any]:
    """Check out ``folders`` (below ``nba_stats/json``) of one commit; reuse an existing clone."""
    if not (clone / ".git").exists():
        clone.mkdir(parents=True, exist_ok=True)
        _git(clone, "init", "-q")
        _git(clone, "remote", "add", "origin", REPO_URL)
    if commit is None:
        commit = _git(clone, "ls-remote", "origin", "refs/heads/main").split()[0]
    _git(clone, "fetch", "-q", "--depth", "1", "--filter=blob:none", "origin", commit)
    patterns = [f"/{ROOT}/{folder}/" for folder in folders]
    _git(clone, "sparse-checkout", "set", "--no-cone", *patterns)
    _git(clone, "-c", "advice.detachedHead=false", "checkout", "-q", commit)
    return {"commit": commit, "folders": list(folders), "fetched_at": ps.utc_now()}


def blob_sha1(data: bytes) -> str:
    """The git object name of ``data``."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()


def files(clone: Path, folder: str, seasons: Iterable[int] | None = None) -> Iterator[
    tuple[str, bytes]
]:  # fmt: skip
    """Each file of an endpoint as ``(season/name, bytes)``, checked against the commit."""
    base = f"{ROOT}/{folder}"
    wanted = None if seasons is None else {str(s) for s in seasons}
    listing = {}
    for line in _git(clone, "ls-tree", "-r", f"HEAD:{base}").splitlines():
        meta, path = line.split("\t", 1)
        listing[path] = meta.split()[2]
    for path, sha in sorted(listing.items()):
        if wanted is not None and path.split("/")[0].removesuffix(".json") not in wanted:
            continue
        data = (clone / base / path).read_bytes()
        if blob_sha1(data) != sha:
            raise MirrorError(f"{folder}/{path} differs from the pinned commit")
        yield path, data


# --- endpoints --------------------------------------------------------------

Row = dict[str, Any]


def _result_sets(payload: dict[str, Any]) -> Iterator[tuple[str, Row]]:
    sets = payload.get("resultSets") or []
    for table in sets if isinstance(sets, list) else [sets]:
        for row in table.get("rowSet") or []:
            yield table["name"], dict(zip(table["headers"], row, strict=True))


def _tenths(value: float | None) -> int | None:
    """The feed counts tenths of a second from the tip; the tables here count milliseconds."""
    return None if value is None else round(value * 100)


def rotation_rows(path: str, payload: dict[str, Any]) -> Iterator[Row]:
    """``gamerotation``: one row per player stint, in milliseconds of game time."""
    season, name = path.split("/")
    for side, row in _result_sets(payload):
        yield {
            "game_id": name.removesuffix(".json"),
            "season_end": int(season),
            "side": {"HomeTeam": "home", "AwayTeam": "away"}[side],
            "team_id": int(row["TEAM_ID"]),
            "player_id": int(row["PERSON_ID"]),
            "in_ms": _tenths(row["IN_TIME_REAL"]),
            "out_ms": _tenths(row["OUT_TIME_REAL"]),
            "points": row["PLAYER_PTS"],
            "plus_minus": row["PT_DIFF"],
        }


def _minutes_ms(text: str | None) -> int | None:
    """``"34:15"`` in milliseconds, and 0 for a blank.

    From 1994-95 to 1995-96, and in a few later games, the feed gives whole minutes only
    (``"21"``), so those values are rounded. A malformed one such as ``"0-45"`` is null.
    """
    if not text:
        return 0
    match = re.fullmatch(r"(\d+)(?::(\d{1,2}(?:\.\d+)?))?", text)
    return None if match is None else round((int(match[1]) * 60 + float(match[2] or 0)) * 1000)


def period_start_rows(path: str, payload: dict[str, Any]) -> Iterator[Row]:
    """``boxscoretraditionalv3_period``: who was on court around the start of each period.

    Despite its name the payload covers only the first moment of a period: it lists the previous
    period's closing players together with the new starters. So the five starters are always
    among those listed, and are exactly those listed when a team has only five.
    """
    season, name = path.split("/")
    for period, body in sorted(payload.items(), key=lambda item: str(item[0])):
        box = body.get("boxScoreTraditional") if isinstance(body, dict) else None
        if not box:
            continue
        for side in ("homeTeam", "awayTeam"):
            team = box.get(side) or {}
            for player in team.get("players") or []:
                line = player["statistics"]
                yield {
                    "game_id": name.removesuffix(".json"),
                    "season_end": int(season),
                    "period": int("".join(c for c in str(period) if c.isdigit()) or 0),
                    "team_id": int(team["teamId"]),
                    "player_id": int(player["personId"]),
                    "position": player.get("position") or None,
                    "played_ms": _minutes_ms(line.get("minutes")),
                    "points": line.get("points"),
                    "plus_minus": line.get("plusMinusPoints"),
                }


BOX_FIELDS = {
    "field_goals_made": "fieldGoalsMade",
    "field_goals_attempted": "fieldGoalsAttempted",
    "threes_made": "threePointersMade",
    "threes_attempted": "threePointersAttempted",
    "free_throws_made": "freeThrowsMade",
    "free_throws_attempted": "freeThrowsAttempted",
    "offensive_rebounds": "reboundsOffensive",
    "defensive_rebounds": "reboundsDefensive",
    "assists": "assists",
    "steals": "steals",
    "blocks": "blocks",
    "turnovers": "turnovers",
    "fouls": "foulsPersonal",
    "points": "points",
    "plus_minus": "plusMinusPoints",
}


def _players(path: str, box: Any) -> Iterator[tuple[Row, Row]]:
    """Each listed player's identity fields and raw statistics in a V3 box score."""
    season, name = path.split("/")
    for side in ("homeTeam", "awayTeam"):
        team = (box or {}).get(side) or {}
        for player in team.get("players") or []:
            yield (
                {
                    "game_id": name.removesuffix(".json"),
                    "season_end": int(season),
                    "side": side.removesuffix("Team"),
                    "team_id": int(team["teamId"]),
                    "player_id": int(player["personId"]),
                    "player": f"{player.get('firstName') or ''} {player.get('familyName') or ''}".strip(),
                    "position": player.get("position") or None,
                    "comment": player.get("comment") or None,
                },
                player["statistics"],
            )


def box_rows(path: str, payload: dict[str, Any]) -> Iterator[Row]:
    """``boxscoretraditionalv3``: every listed player, with the reason when he did not play."""
    for row, line in _players(path, payload.get("boxScoreTraditional")):
        yield {
            **row,
            "played_ms": _minutes_ms(line.get("minutes")),
            **{name: line.get(field) for name, field in BOX_FIELDS.items()},
        }


def misc_rows(path: str, payload: dict[str, Any]) -> Iterator[Row]:
    """``boxscoremiscv3``: fouls drawn and blocks against, which play-by-play mirrors lack."""
    for row, line in _players(path, payload.get("boxScoreMisc")):
        yield {
            **row,
            "played_ms": _minutes_ms(line.get("minutes")),
            "fouls_drawn": line.get("foulsDrawn"),
            "fouls": line.get("foulsPersonal"),
            "blocks_against": line.get("blocksAgainst"),
        }


def line_score_rows(path: str, payload: dict[str, Any]) -> Iterator[Row]:
    """``boxscoresummaryv2``: each team's official points by period."""
    season, name = path.split("/")
    home = next((r["HOME_TEAM_ID"] for n, r in _result_sets(payload) if n == "GameSummary"), None)
    for table, row in _result_sets(payload):
        if table != "LineScore":
            continue
        points = [row[f"PTS_QTR{n}"] for n in range(1, 5)]
        points += [row[f"PTS_OT{n}"] for n in range(1, 11)]
        for period, scored in enumerate(points, 1):
            if scored is not None and (period <= 4 or any(points[period - 1 :])):
                yield {
                    "game_id": name.removesuffix(".json"),
                    "season_end": int(season),
                    "team_id": int(row["TEAM_ID"]),
                    "home": None if home is None else row["TEAM_ID"] == home,
                    "period": period,
                    "points": int(scored),
                    "final": row["PTS"],
                }


def game_rows(path: str, payload: dict[str, Any]) -> Iterator[Row]:
    """``boxscoresummaryv2``: each game's date and teams, preseason included."""
    season, name = path.split("/")
    for table, row in _result_sets(payload):
        if table == "GameSummary":
            yield {
                "game_id": name.removesuffix(".json"),
                "season_end": int(season),
                "game_date": row["GAME_DATE_EST"][:10],
                "home_team_id": row["HOME_TEAM_ID"],
                "away_team_id": row["VISITOR_TEAM_ID"],
                "status": row["GAME_STATUS_ID"],
            }
            return


def schedule_rows(path: str, payload: dict[str, Any]) -> Iterator[Row]:
    """``scheduleleaguev2``: every game's date and tip, also where the box score has none."""
    for day in payload["leagueSchedule"]["gameDates"]:
        for game in day["games"]:
            yield {
                "game_id": game["gameId"],
                "season_end": int(path.removesuffix(".json")),
                "game_date": game["gameDateEst"][:10],
                "tip_utc": game["gameDateTimeUTC"],
                "home_team_id": game["homeTeam"]["teamId"],
                "away_team_id": game["awayTeam"]["teamId"],
                "status": game["gameStatus"],
            }


def inactive_rows(path: str, payload: dict[str, Any]) -> Iterator[Row]:
    """``boxscoresummaryv2``: the official Inactive List of each team."""
    season, name = path.split("/")
    for table, row in _result_sets(payload):
        if table == "InactivePlayers":
            yield {
                "game_id": name.removesuffix(".json"),
                "season_end": int(season),
                "team_id": int(row["TEAM_ID"]),
                "player_id": int(row["PLAYER_ID"]),
                "player": f"{row['FIRST_NAME'] or ''} {row['LAST_NAME'] or ''}".strip(),
            }


def _snake(name: str) -> str:
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).lower()


def _statistics(path: str, box: Any, skip: frozenset[str]) -> Iterator[Row]:
    """Every counted statistic of an all-player box score under its own name."""
    for row, line in _players(path, box):
        yield {
            **row,
            **{
                _snake(name): value
                for name, value in line.items()
                if name not in skip and not name.endswith("Percentage")
            },
        }


def tracking_rows(path: str, payload: dict[str, Any]) -> Iterator[Row]:
    """``boxscoreplayertrackv3``: distance, touches, passes and shots defended.

    A game that the NBA has not filled in yet lists its players with zeros, and ``filled`` is false
    for all of them. In a filled game a few players still have touches but no distance.
    """
    rows = list(_statistics(path, payload.get("boxScorePlayerTrack"), frozenset({"minutes"})))
    minutes = {
        (r["team_id"], r["player_id"]): _minutes_ms(line.get("minutes"))
        for r, line in _players(path, payload.get("boxScorePlayerTrack"))
    }
    filled = any(r["distance"] for r in rows)
    for row in rows:
        played = minutes[row["team_id"], row["player_id"]]
        yield {**row, "played_ms": played, "filled": filled}


# The feed's first three games of 2026-27 give one player over 2,000 matchup minutes.
MOST_MATCHUP_MS = 90 * 60_000


def defense_rows(path: str, payload: dict[str, Any]) -> Iterator[Row]:
    """``boxscoredefensivev2``: what the players a defender guarded did, from 2017-18.

    ``plausible`` is false for every row of a game with an impossible matchup time.
    """
    box = payload.get("boxScoreDefensive")
    rows = list(_statistics(path, box, frozenset({"matchupMinutes"})))
    times = [_minutes_ms(line.get("matchupMinutes")) for _, line in _players(path, box)]
    plausible = all(t is not None and t <= MOST_MATCHUP_MS for t in times)
    for row, time in zip(rows, times, strict=True):
        yield {**row, "matchup_ms": time, "plausible": plausible}


MATCHUPS = {
    "switches": "switchesOn",
    "field_goals_made": "matchupFieldGoalsMade",
    "field_goals_attempted": "matchupFieldGoalsAttempted",
    "threes_made": "matchupThreePointersMade",
    "threes_attempted": "matchupThreePointersAttempted",
    "free_throws_attempted": "matchupFreeThrowsAttempted",
    "assists": "matchupAssists",
    "turnovers": "matchupTurnovers",
    "blocks": "matchupBlocks",
    "shooting_fouls": "shootingFouls",
}


def matchup_rows(path: str, payload: dict[str, Any]) -> Iterator[Row]:
    """``boxscorematchupsv3``: what each player did while one opponent guarded him, from 2017-18.

    A missing field raises: this table feeds a daily build, which must not read a new layout as zeros.
    """
    season, name = path.split("/")
    box = payload.get("boxScoreMatchups") or {}
    for side, other in (("homeTeam", "awayTeam"), ("awayTeam", "homeTeam")):
        team = box.get(side) or {}
        for player in team.get("players") or []:
            for guard in player.get("matchups") or []:
                line = guard["statistics"]
                yield {
                    "game_id": name.removesuffix(".json"),
                    "season_end": int(season),
                    "off_team_id": int(team["teamId"]),
                    "def_team_id": int(box[other]["teamId"]),
                    "off_player_id": int(player["personId"]),
                    "def_player_id": int(guard["personId"]),
                    "possessions": float(line["partialPossessions"]),
                    **{key: int(line[field]) for key, field in MATCHUPS.items()},
                }


def season_rows(path: str, payload: dict[str, Any]) -> Iterator[Row]:
    """A season dashboard (hustle, shot dashboard): one row per player and season type, totals."""
    season, name = path.split("/")
    if not name.endswith("_totals.json"):
        return
    for _, row in _result_sets(payload):
        yield {
            "season_end": int(season),
            "season_type": name.removesuffix("_totals.json"),
            **{key.lower(): value for key, value in row.items()},
        }


def hustle_rows(path: str, payload: dict[str, Any]) -> Iterator[Row]:
    """``hustlestatsboxscore``: the hustle box score of one game, as served.

    Some players who played have no row, and what was not recorded yet is 0. The team lines only
    add up the listed players, so they are left out. ``bil.data.hustle_games_946`` sorts this out.
    """
    season, name = path.split("/")
    for table, row in _result_sets(payload):
        if table != "PlayerStats":
            continue
        if row["GAME_ID"] != name.removesuffix(".json"):
            raise MirrorError(f"{path} holds game {row['GAME_ID']}")
        yield {
            "game_id": row["GAME_ID"],
            "season_end": int(season),
            "team_id": int(row["TEAM_ID"]),
            "player_id": int(row["PLAYER_ID"]),
            "played_ms": _minutes_ms(row["MINUTES"]),
            **{key.lower(): None if row[key] is None else int(row[key]) for key in HUSTLE},
        }


HUSTLE = (
    "PTS", "CONTESTED_SHOTS", "CONTESTED_SHOTS_2PT", "CONTESTED_SHOTS_3PT", "DEFLECTIONS", "CHARGES_DRAWN",
    "SCREEN_ASSISTS", "SCREEN_AST_PTS", "OFF_LOOSE_BALLS_RECOVERED", "DEF_LOOSE_BALLS_RECOVERED",
    "LOOSE_BALLS_RECOVERED", "OFF_BOXOUTS", "DEF_BOXOUTS", "BOX_OUT_PLAYER_TEAM_REBS", "BOX_OUT_PLAYER_REBS",
    "BOX_OUTS",
)  # fmt: skip


# Table -> the endpoint folder it is read from, and its parser.
TABLES: dict[str, tuple[str, Callable[[str, dict[str, Any]], Iterator[Row]]]] = {
    "rotation": ("gamerotation", rotation_rows),
    "period_start": ("boxscoretraditionalv3_period", period_start_rows),
    "box": ("boxscoretraditionalv3", box_rows),
    "misc": ("boxscoremiscv3", misc_rows),
    "line_score": ("boxscoresummaryv2", line_score_rows),
    "inactive": ("boxscoresummaryv2", inactive_rows),
    "game": ("boxscoresummaryv2", game_rows),
    "schedule": ("scheduleleaguev2", schedule_rows),
    "tracking": ("boxscoreplayertrackv3", tracking_rows),
    "defense": ("boxscoredefensivev2", defense_rows),
    "matchups": ("boxscorematchupsv3", matchup_rows),
    "hustle": ("hustlestatsboxscore", hustle_rows),
    "hustle_season": ("leaguehustlestatsplayer", season_rows),
    "ptshot_season": ("leaguedashplayerptshot", season_rows),
}


def _season(clone: Path, table: str, season: int) -> tuple[pa.Table | None, Counter[str]]:
    counts: Counter[str] = Counter()
    rows: list[Row] = []
    folder, parse = TABLES[table]
    for path, data in files(clone, folder, [season]):
        counts["files"] += 1
        found = list(parse(path, json.loads(data)))
        if not found:
            counts["empty_files"] += 1
        rows.extend(found)
    return (pa.Table.from_pylist(rows) if rows else None), counts


def build(
    clone: Path, table: str, out: Path, seasons: Iterable[int] | None = None, workers: int = 4
) -> Row:
    """Parse one table into ``out/<table>.parquet`` with a manifest."""
    folder = TABLES[table][0]
    out.mkdir(parents=True, exist_ok=True)
    target = out / f"{table}.parquet"
    if target.exists():
        raise FileExistsError(target)
    names = _git(clone, "ls-tree", "--name-only", f"HEAD:{ROOT}/{folder}").splitlines()
    held = sorted(int(name.removesuffix(".json")) for name in names)
    chosen = held if seasons is None else sorted(set(held) & set(seasons))
    with ProcessPoolExecutor(workers) as pool:
        parts = list(pool.map(_season, *zip(*((clone, table, s) for s in chosen), strict=True)))
    counts = sum((part[1] for part in parts), Counter[str]())
    tables = [part[0] for part in parts if part[0] is not None]
    if not tables:
        raise MirrorError(f"{folder} has no rows")
    joined = pa.concat_tables(tables, promote_options="permissive")
    pq.write_table(joined, target, compression="zstd")
    manifest = {
        "version": VERSION,
        "attribution": ATTRIBUTION,
        "terms": ps.NBA_TERMS,
        "repository": REPO_URL,
        "folder": f"{ROOT}/{folder}",
        "commit": _git(clone, "rev-parse", "HEAD"),
        "tree_sha": _git(clone, "rev-parse", f"HEAD:{ROOT}/{folder}"),
        "built_at": ps.utc_now(),
        "output_sha256": ps.sha256_file(target),
        "rows": joined.num_rows,
        **counts,
    }
    ps.write_json(out / f"{table}.manifest.json", manifest)
    return manifest


def load(out: Path, table: str, db: duckdb.DuckDBPyConnection) -> str:
    """Check a built table against its manifest and open it as a DuckDB view of the same name."""
    target = out / f"{table}.parquet"
    manifest = json.loads((out / f"{table}.manifest.json").read_text())
    if ps.sha256_file(target) != manifest["output_sha256"]:
        raise MirrorError(f"{target.name} differs from its manifest")
    db.read_parquet(str(target)).create_view(table, replace=True)
    return table


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    get = commands.add_parser("fetch")
    get.add_argument("clone", type=Path)
    get.add_argument("folders", nargs="+")
    get.add_argument("--commit")
    make = commands.add_parser("build")
    make.add_argument("clone", type=Path)
    make.add_argument("table", choices=sorted(TABLES))
    make.add_argument("out", type=Path)
    make.add_argument("--seasons", type=int, nargs="+", help="Season END years")
    args = parser.parse_args()
    if args.command == "fetch":
        print(json.dumps(fetch(args.clone, args.folders, args.commit), indent=2))
    else:
        print(json.dumps(build(args.clone, args.table, args.out, args.seasons), indent=2))


if __name__ == "__main__":
    main()
