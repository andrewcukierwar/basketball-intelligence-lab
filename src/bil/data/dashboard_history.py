"""Dated season dashboards, and one-game hustle and tracking numbers from them (#936, #946).

    python -m bil.data.dashboard_history fetch CLONE --since 2026-09-29
    python -m bil.data.dashboard_history build CLONE OUT --season 2027 --logs player_logs.parquet

``sportsdataverse/hoopR-nba-stats-raw`` (ADR-0090) commits the NBA's season-to-date dashboards every
morning. Its git history is therefore a dated copy of each: hustle, shot dashboard, drives, passing
and so on. Only GitHub is contacted.

**Clock.** ``published_at`` is the commit's time. A forecast may use a snapshot only after that time.

**One game.** The NBA publishes hustle per game only on hosts that agents may not contact. When a
player's game count rises by one between two snapshots, the difference is one game. Which one is
decided by the difference itself: of his games of the last days that have no row yet, exactly one must
have the same minutes and, for the tracking dashboards, the same points, assists and other box score
counts. The delay changes from day to day, so no fixed one is assumed. Everything unclear is dropped
and counted. Only earlier snapshots are used, so later ones never change a row.

The NBA also corrects older games. A change on a day without a new game is dropped. One that arrives
with a new game stays inside it, so a few values are off, some of them below zero.

The shot, catch-and-shoot and pull-up dashboards stay dated totals only: their game counts move before
their shots do.
"""

from __future__ import annotations

import argparse
import json
import subprocess
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, NamedTuple
from zoneinfo import ZoneInfo

import duckdb
import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]

from bil.data import pilot_sources as ps
from bil.data.stats_mirror import ATTRIBUTION, REPO_URL, ROOT, _git, _result_sets

VERSION = "dashboard-history-v1"
FOLDERS = ("leaguehustlestatsplayer", "leaguedashplayerptshot", "leaguedashptstats")
SINGLE = {"leaguehustlestatsplayer": "hustle", "leaguedashplayerptshot": "ptshot"}
EASTERN = ZoneInfo("America/New_York")
MINUTES = 1.0  # the dashboards print whole minutes
DAYS = 4  # how far back a game may lie when its numbers appear
# Box score counts that a dashboard repeats. They must agree exactly.
BOX = ("POINTS", "AST", "OREB", "DREB", "STL", "BLK")


def _touch(kind: str) -> tuple[str, ...]:
    fields = ("FGM", "FGA", "FTM", "FTA", "PTS", "PASSES", "AST", "TOV", "FOULS")
    return (f"{kind}_TOUCHES", *(f"{kind}_TOUCH_{f}" for f in fields))


# The counts that add up over games. Rates and averages are left out by name.
ADDS: dict[str, tuple[str, ...]] = {
    "hustle": (
        "CONTESTED_SHOTS", "CONTESTED_SHOTS_2PT", "CONTESTED_SHOTS_3PT", "DEFLECTIONS",
        "CHARGES_DRAWN", "SCREEN_ASSISTS", "SCREEN_AST_PTS", "OFF_LOOSE_BALLS_RECOVERED",
        "DEF_LOOSE_BALLS_RECOVERED", "LOOSE_BALLS_RECOVERED", "OFF_BOXOUTS", "DEF_BOXOUTS",
        "BOX_OUT_PLAYER_TEAM_REBS", "BOX_OUT_PLAYER_REBS", "BOX_OUTS",
    ),
    "possessions": (
        "POINTS", "TOUCHES", "FRONT_CT_TOUCHES", "TIME_OF_POSS", "ELBOW_TOUCHES", "POST_TOUCHES",
        "PAINT_TOUCHES",
    ),
    "passing": (
        "PASSES_MADE", "PASSES_RECEIVED", "AST", "FT_AST", "SECONDARY_AST", "POTENTIAL_AST",
        "AST_PTS_CREATED",
    ),
    "drives": (
        "DRIVES", "DRIVE_FGM", "DRIVE_FGA", "DRIVE_FTM", "DRIVE_FTA", "DRIVE_PTS", "DRIVE_PASSES",
        "DRIVE_AST", "DRIVE_TOV", "DRIVE_PF",
    ),
    "defense": ("STL", "BLK", "DREB", "DEF_RIM_FGM", "DEF_RIM_FGA"),
    "rebounding": tuple(
        f"{side}{what}" for side in ("OREB", "DREB", "REB")
        for what in ("", "_CONTEST", "_UNCONTEST", "_CHANCES", "_CHANCE_DEFER")
    ),
    "speeddistance": ("DIST_FEET", "DIST_MILES", "DIST_MILES_OFF", "DIST_MILES_DEF"),
    "elbowtouch": _touch("ELBOW"), "posttouch": _touch("POST"), "painttouch": _touch("PAINT"),
}  # fmt: skip


class Played(NamedTuple):
    day: date
    game: str
    minutes: float
    counts: tuple[int, ...]  # as in ``BOX``


Snapshot = tuple[datetime, dict[int, dict[str, Any]]]


def fetch(clone: Path, since: str) -> dict[str, Any]:
    """The commits since a date, with only the dashboards' own files."""
    if not (clone / ".git").exists():
        clone.mkdir(parents=True, exist_ok=True)
        _git(clone, "init", "-q")
        _git(clone, "remote", "add", "origin", REPO_URL)
        _git(clone, "config", "remote.origin.promisor", "true")
        _git(clone, "config", "remote.origin.partialclonefilter", "blob:none")
    head = _git(clone, "ls-remote", "origin", "refs/heads/main").split()[0]
    _git(clone, "fetch", "-q", "--filter=blob:none", f"--shallow-since={since}", "origin", head)
    _git(clone, "update-ref", "refs/heads/pinned", head)
    return {"commit": head, "since": since, "fetched_at": ps.utc_now()}


def commits(clone: Path, season: int) -> list[tuple[str, datetime]]:
    """Commits that changed a dashboard, oldest first."""
    paths = [f"{ROOT}/{f}/{season}" for f in FOLDERS]
    lines = _git(clone, "log", "--format=%H %cI", "pinned", "--", *paths).splitlines()
    found = [(line.split()[0], datetime.fromisoformat(line.split()[1])) for line in lines]
    return sorted(found, key=lambda c: c[1])


def dashboards(clone: Path, season: int, found: Sequence[tuple[str, datetime]]) -> dict[str, dict[str, str]]:  # noqa: E501  # fmt: skip
    """Dashboard name to its blob in each commit."""
    out: dict[str, dict[str, str]] = {}
    for commit, _ in found:
        paths = [f"{ROOT}/{f}/{season}" for f in FOLDERS]
        for line in _git(clone, "ls-tree", "-r", commit, *paths).splitlines():
            meta, path = line.split("\t", 1)
            folder, _, name = path.removeprefix(f"{ROOT}/").split("/")
            if not (name.startswith("regular-season") and name.endswith("_totals.json")):
                continue
            kind = name.removeprefix("regular-season_").removesuffix("_totals.json")
            out.setdefault(SINGLE.get(folder, kind), {})[commit] = meta.split()[2]
    return out


def blobs(clone: Path, wanted: Sequence[str]) -> dict[str, bytes]:
    """Every blob, fetched in one request when it is missing. Git checks each hash."""
    names = "\n".join(sorted(set(wanted))) + "\n"
    git = ["git", "-C", str(clone)]
    subprocess.run(  # noqa: S603 - fixed git subcommands
        [*git, "-c", "fetch.negotiationAlgorithm=noop", "fetch", "-q", "origin", "--no-tags",
         "--no-write-fetch-head", "--filter=blob:none", "--stdin"],
        input=names.encode(), check=True, capture_output=True,
    )  # fmt: skip
    raw = subprocess.run(  # noqa: S603
        [*git, "cat-file", "--batch"], input=names.encode(), check=True, capture_output=True
    ).stdout
    out, at = {}, 0
    while at < len(raw):
        end = raw.index(b"\n", at)
        sha, _, size = raw[at:end].decode().split()
        out[sha] = raw[end + 1 : end + 1 + int(size)]
        at = end + 2 + int(size)
    return out


def games_of(row: Mapping[str, Any]) -> int:
    return int(row["GP"] if "GP" in row else row["G"])


def with_evidence(kind: str, rows: Mapping[int, dict[str, Any]], possessions: Mapping[int, dict[str, Any]], passing: Mapping[int, dict[str, Any]]) -> dict[int, dict[str, Any]]:  # noqa: E501  # fmt: skip
    """A tracking dashboard's rows with the points and assists of the same morning.

    They are added only where the other dashboard covers the same games and minutes.
    """
    out = {}
    for player, row in rows.items():
        more = {}
        for field, other in (("POINTS", possessions), ("AST", passing)):
            held = other.get(player)
            if kind != "hustle" and held and all(held[k] == row[k] for k in ("GP", "MIN")):
                more[field] = held[field]
        out[player] = {**more, **row}
    return out


def one_game(before: Mapping[str, Any], now: Mapping[str, Any], recent: Sequence[Played], minutes_only: bool) -> tuple[Played | None, str]:  # noqa: E501  # fmt: skip
    """The game between two snapshots, or why there is none.

    ``recent`` lists the player's latest games, from the box scores, that have no row yet.
    """
    more = games_of(now) - games_of(before)
    if more != 1:
        return None, "same_games" if more == 0 else "several_games" if more > 1 else "fewer_games"
    # A count proves something only if both snapshots have it, or if this is his first game.
    first = games_of(before) == 0
    known = [
        (i, f)
        for i, f in enumerate(BOX)
        if now.get(f) is not None and (first or before.get(f) is not None)
    ]
    if not known and not minutes_only:
        return None, "no_box_count"
    fits = [
        g
        for g in recent
        if abs(now["MIN"] - (before.get("MIN") or 0) - g.minutes) <= MINUTES
        and all(now[f] - (before.get(f) or 0) == g.counts[i] for i, f in known)
    ]
    if len(fits) != 1:
        return None, "unclear_game" if fits else "no_such_game"
    return fits[0], "game"


def differences(kind: str, snapshots: Sequence[Snapshot], played: Mapping[int, Sequence[Played]], tally: Counter[str]) -> list[dict[str, Any]]:  # noqa: E501  # fmt: skip
    """One row for each player-game that two successive snapshots separate."""
    rows: list[dict[str, Any]] = []
    done: set[tuple[int, str]] = set()
    old: dict[int, dict[str, Any]] = {}
    for at, new in snapshots:
        today = at.astimezone(EASTERN).date()
        for player, now in new.items():
            before = old.get(player, {"G": 0})
            recent = [
                g
                for g in played.get(player, ())
                if today - timedelta(days=DAYS) <= g.day < today and (player, g.game) not in done
            ]
            game, why = one_game(before, now, recent, kind == "hustle")
            moved = {f: (now[f] or 0) - (before.get(f) or 0) for f in ADDS[kind]}
            if why == "same_games" and any(moved.values()):
                why = "corrections"
            tally[why] += 1
            if game is not None:
                done.add((player, game.game))
                rows.append(
                    {
                        "game_id": game.game, "player_id": player, "published_at": at,
                        "minutes": game.minutes, **{f.lower(): v for f, v in moved.items()},
                    }
                )  # fmt: skip
        old = {**old, **new}
    return rows


def build(clone: Path, out: Path, season: int, logs: Path) -> dict[str, Any]:
    out.mkdir(parents=True)
    found = commits(clone, season)
    if not found:
        raise ValueError(f"no dashboard commits for {season}")
    when = dict(found)
    kinds = dashboards(clone, season, found)
    data = blobs(clone, [sha for held in kinds.values() for sha in held.values()])
    played: dict[int, list[Played]] = {}
    for player, day, game, minutes, counts in duckdb.execute(
        "SELECT player_id::BIGINT, game_date::DATE, game_id, min::DOUBLE, "
        "[pts, ast, oreb, dreb, stl, blk] FROM read_parquet(?) "
        "WHERE game_id LIKE '002%' AND min > 0 ORDER BY 2, 3",
        [str(logs)],
    ).fetchall():
        played.setdefault(player, []).append(Played(day, game, minutes, tuple(counts)))
    held_rows: dict[str, dict[str, dict[int, dict[str, Any]]]] = {}
    for kind, held in kinds.items():
        held_rows[kind] = {
            commit: {int(r["PLAYER_ID"]): r for _, r in _result_sets(json.loads(data[sha]))}
            for commit, sha in held.items()
        }
    files, summary = {}, {}
    for kind, by_commit in sorted(held_rows.items()):
        order = [c for c in sorted(by_commit, key=lambda c: when[c]) if by_commit[c]]
        if not order:
            continue
        wide = [
            {"published_at": when[c], **{k.lower(): v for k, v in r.items()}}
            for c in order
            for r in by_commit[c].values()
        ]
        summary[kind] = {
            "snapshots": len(order), "first": when[order[0]].isoformat(),
            "last": when[order[-1]].isoformat(),
        }  # fmt: skip
        tables = {kind: wide}
        if kind in ADDS:
            tally: Counter[str] = Counter()
            points, assists = (held_rows.get(k, {}) for k in ("possessions", "passing"))
            snapshots = [
                (when[c], with_evidence(kind, by_commit[c], points.get(c, {}), assists.get(c, {})))
                for c in order
            ]
            tables[f"{kind}_games"] = differences(kind, snapshots, played, tally)
            summary[kind]["steps"] = dict(sorted(tally.items()))
        for name, table in tables.items():
            if table:
                path = out / f"{name}.parquet"
                pq.write_table(pa.Table.from_pylist(table), path, compression="zstd")
                files[path.name] = ps.sha256_file(path)
    manifest = {
        "version": VERSION, "attribution": ATTRIBUTION, "terms": ps.NBA_TERMS,
        "repository": REPO_URL, "commit": _git(clone, "rev-parse", "pinned"), "season_end": season,
        "logs_sha256": ps.sha256_file(logs), "box_player_games": sum(map(len, played.values())),
        "dashboards": summary, "files": files,
    }  # fmt: skip
    ps.write_json(out / "manifest.json", manifest)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    get = commands.add_parser("fetch")
    get.add_argument("clone", type=Path)
    get.add_argument("--since", required=True)
    make = commands.add_parser("build")
    make.add_argument("clone", type=Path)
    make.add_argument("out", type=Path)
    make.add_argument("--season", type=int, required=True, help="season END year")
    make.add_argument("--logs", type=Path, required=True, help="the season's player game logs")
    args = parser.parse_args()
    if args.command == "fetch":
        print(json.dumps(fetch(args.clone, args.since), indent=2))
    else:
        made = build(args.clone, args.out, args.season, args.logs)
        print(json.dumps({k: made[k] for k in ("box_player_games", "dashboards")}, indent=1))


if __name__ == "__main__":
    main()
