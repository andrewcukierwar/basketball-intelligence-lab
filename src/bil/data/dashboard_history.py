"""Dated season dashboards, and one-game hustle and tracking numbers from them (#936, #946).

    python -m bil.data.dashboard_history fetch CLONE --since 2026-09-29
    python -m bil.data.dashboard_history build CLONE OUT --season 2027 --logs player_logs.parquet

``sportsdataverse/hoopR-nba-stats-raw`` (ADR-0090) commits the NBA's season-to-date dashboards every
morning. Its git history is therefore a dated copy of each: hustle, shot dashboard, drives, passing
and so on. Only GitHub is contacted.

**Clock.** ``published_at`` is the commit's time. A forecast may use a snapshot only after that time.

**One game.** The NBA publishes hustle per game only on hosts that agents may not contact. When a
player's game count rises by one between two snapshots, the difference is that game. It is kept only if
he played exactly one game on the days between them and the minutes agree with the box score. The NBA
also corrects older games. A change on a day without a new game is dropped and counted, because adding
it to the latest game matched the NBA's per-game passes and touches less often. A correction that
arrives together with a new game stays inside it, so a few values are off, some of them below zero.
The shot dashboard has no games here: without its splits it only repeats the box score.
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
LAGS = (0, 1, 2)
EASTERN = ZoneInfo("America/New_York")
TOLERANCE = 1.0  # the dashboards print whole minutes
NO_GAMES = {"ptshot"}
LABELS = {"PLAYER_ID", "PLAYER_NAME", "TEAM_ID", "TEAM_ABBREVIATION", "PLAYER_LAST_TEAM_ID",
          "PLAYER_LAST_TEAM_ABBREVIATION", "AGE", "G", "GP", "W", "L", "MIN"}  # fmt: skip
NOT_COUNTS = ("PCT", "FREQUENCY", "AVG")


class Played(NamedTuple):
    day: date
    game: str
    minutes: float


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


def counted(row: Mapping[str, Any]) -> dict[str, float]:
    return {
        k: v
        for k, v in row.items()
        if k not in LABELS and not any(w in k for w in NOT_COUNTS) and isinstance(v, (int, float))
    }


def games_of(rows: Mapping[str, Any]) -> int:
    return int(rows["GP"] if "GP" in rows else rows["G"])


def one_game(
    before: Mapping[str, Any], now: Mapping[str, Any], played: Sequence[Played]
) -> tuple[Played | None, str]:
    """The game that separates two snapshots, or why there is none.

    ``played`` lists the player's games on the days between them, from the box scores.
    """
    more = games_of(now) - games_of(before)
    if more != 1:
        return None, "same_games" if more == 0 else "several_games"
    if len(played) != 1:
        return None, "no_single_game"
    if abs(now["MIN"] - before["MIN"] - played[0].minutes) > TOLERANCE:
        return None, "box_score_differs"
    return played[0], "game"


def differences(
    snapshots: Sequence[Snapshot],
    played: Mapping[int, Sequence[Played]],
    tally: Counter[str],
    lag: int = 0,
) -> list[dict[str, Any]]:
    """One row for each player-game that two successive snapshots separate.

    A dashboard with ``lag`` shows a game that many mornings late.
    """
    rows: list[dict[str, Any]] = []
    late = timedelta(days=lag)
    before_all: Snapshot = (snapshots[0][0] - timedelta(days=30), {})
    for (start, old), (end, new) in zip([before_all, *snapshots[:-1]], snapshots, strict=True):
        first, last = (t.astimezone(EASTERN).date() - late for t in (start, end))
        for player, now in new.items():
            before = old.get(player) or dict.fromkeys(now, 0)
            a, b = counted(before), counted(now)
            moved = {k.lower(): b[k] - a.get(k, 0) for k in b}
            between = [g for g in played.get(player, ()) if first <= g.day < last]
            game, why = one_game(before, now, between)
            if why == "same_games" and any(moved.values()):
                why = "corrections"
            elif game is not None:
                rows.append(
                    {
                        "game_id": game.game, "player_id": player, "published_at": end,
                        "minutes": game.minutes, **moved,
                    }
                )  # fmt: skip
            tally[why] += 1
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
    for player, *game in duckdb.execute(
        "SELECT player_id::BIGINT, game_date::DATE, game_id, min::DOUBLE FROM read_parquet(?) "
        "WHERE game_id LIKE '002%' AND min > 0 ORDER BY 2, 3",
        [str(logs)],
    ).fetchall():
        played.setdefault(player, []).append(Played(*game))
    files, counts = {}, {}
    for kind, held in sorted(kinds.items()):
        snapshots: list[Snapshot] = []
        for commit, sha in sorted(held.items(), key=lambda c: when[c[0]]):
            rows = {int(r["PLAYER_ID"]): r for _, r in _result_sets(json.loads(data[sha]))}
            if rows:
                snapshots.append((when[commit], rows))
        if not snapshots:
            continue
        wide = [
            {"published_at": at, **{k.lower(): v for k, v in r.items()}}
            for at, rows in snapshots
            for r in rows.values()
        ]
        tries: list[tuple[list[dict[str, Any]], int, Counter[str]]] = [([], 0, Counter())]
        for lag in () if kind in NO_GAMES else LAGS:
            tally: Counter[str] = Counter()
            tries.append((differences(snapshots, played, tally, lag), lag, tally))
        games, lag, tally = max(tries, key=lambda t: (len(t[0]), -t[1]))
        counts[kind] = {
            "snapshots": len(snapshots), "player_games": len(games), "days_late": lag,
            "steps": dict(sorted(tally.items())),
            "first": snapshots[0][0].isoformat(), "last": snapshots[-1][0].isoformat(),
        }  # fmt: skip
        for name, table in ((kind, wide), (f"{kind}_games", games)):
            if table:
                path = out / f"{name}.parquet"
                pq.write_table(pa.Table.from_pylist(table), path, compression="zstd")
                files[path.name] = ps.sha256_file(path)
    manifest = {
        "version": VERSION, "attribution": ATTRIBUTION, "terms": ps.NBA_TERMS,
        "repository": REPO_URL, "commit": _git(clone, "rev-parse", "pinned"), "season_end": season,
        "logs_sha256": ps.sha256_file(logs), "box_player_games": sum(map(len, played.values())),
        "dashboards": counts, "files": files,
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
