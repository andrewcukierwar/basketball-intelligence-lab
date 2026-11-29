"""Derive a revision-4 qualification cohort mechanically (#191, ADR-0047).

The cohort is chosen from inventory alone, before any event value is read. The inputs are the
pinned team box log in a snapshot and the ``gameId`` field of the stage's pinned V3 archive. The
script reads no other field.

- **Cutoff.** ``C`` is the latest box-log date of any game the archive contains. For the regular
  season it is one day earlier, so that an archive cut part-way through a game day loses no
  games from the cohort.
- **Cohort.** Every box-log game of the stage's season type dated on or before ``C``. A cohort
  game missing from the archive stays in the cohort: the build quarantines it, and it counts
  against coverage.
- **Minimum.** A regular-season cohort smaller than ``MIN_GAMES['regular']`` games is refused
  (exit 2). The stage then waits for a later archive commit.
- **Playoffs.** A playoff cohort must contain every playoff game in the box log, so its stage
  runs only once the playoffs are over and archived (protocol §3).

    python scripts/v3_r4_cohort.py DIRECTORY SEASON_START_YEAR {regular,playoffs} OUT_PREFIX

``DIRECTORY`` is a snapshot or the download directory a snapshot is captured from. The two give
the same cohort, because the pins fix the bytes.

Writes ``OUT_PREFIX.txt``, with one game ID per line for ``pilot build --game-ids-file``, and
``OUT_PREFIX.json``, with the cutoff, the counts and the input digests.
"""

from __future__ import annotations

import argparse
import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import duckdb

from bil.data.pilot_inputs import archive_rows, nba_game_id
from bil.data.pilot_sources import sha256_file

PREFIXES = {"regular": "002", "playoffs": "004"}
SUFFIXES = {"regular": "", "playoffs": "_po"}
MIN_GAMES = {"regular": 300, "playoffs": 1}


def archive_game_ids(path: Path) -> set[str]:
    """The game IDs an archive contains, reading only the ``gameId`` field."""
    return {nba_game_id(row["gameId"]) for row in archive_rows(path)}


def cohort(snapshot: Path, year: int, season_type: str) -> dict[str, Any]:
    # A snapshot names the box log season-neutrally; a download directory by its ending year.
    box = snapshot / "team_game_logs.parquet"
    if not box.is_file():
        box = snapshot / f"team_game_logs_{year + 1}.parquet"
    archive = snapshot / f"nbastatsv3{SUFFIXES[season_type]}_{year}.tar.xz"
    with duckdb.connect() as connection:
        rows = connection.execute(
            "select distinct game_id, cast(game_date as date) from read_parquet(?) "
            "where left(game_id, 3) = ?",
            [str(box), PREFIXES[season_type]],
        ).fetchall()
    dated: dict[str, date] = {str(game): day for game, day in rows}
    present = archive_game_ids(archive) & dated.keys()
    if not present:
        raise SystemExit(f"{archive.name} contains no {season_type} game of the box log")
    margin = timedelta(days=1 if season_type == "regular" else 0)
    cutoff = max(dated[game] for game in present) - margin
    games = sorted(game for game, day in dated.items() if day <= cutoff)
    result = {
        "season_start_year": year,
        "season_type": season_type,
        "cutoff": cutoff.isoformat(),
        "games": len(games),
        "missing_from_archive": len([g for g in games if g not in present]),
        "box_games_after_cutoff": len(dated) - len(games),
        "inputs": {
            "team_game_logs.parquet": sha256_file(box),
            archive.name: sha256_file(archive),
        },
        "game_ids": games,
    }
    if season_type == "playoffs" and result["box_games_after_cutoff"]:
        raise SystemExit("The archive does not yet cover every playoff game in the box log")
    if len(games) < MIN_GAMES[season_type]:
        print(json.dumps({k: v for k, v in result.items() if k != "game_ids"}))
        raise SystemExit(2)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("season_start_year", type=int)
    parser.add_argument("season_type", choices=tuple(PREFIXES))
    parser.add_argument("out_prefix", type=Path)
    args = parser.parse_args()
    result = cohort(args.snapshot, args.season_start_year, args.season_type)
    out = args.out_prefix
    out.with_suffix(".txt").write_text("".join(f"{g}\n" for g in result["game_ids"]), "utf-8")
    out.with_suffix(".json").write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "game_ids"}))


if __name__ == "__main__":
    main()
