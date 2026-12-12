"""Zero-receipt pregame coverage by era and tip-lead clock, plus observed counts (#563).

Reads the pinned ESPN schedule (``game_date_time`` TIMESTAMPTZ + ``time_valid``) joined
through the pinned NBA<->ESPN schedule crosswalk, restricts to mapped NBA regular-season
games (``002*``) with a valid clock, and reports ``coverage_report`` with zero assignment
receipts. Optionally prints retrospective observed-official counts for Bentes-style
parquets (``game_id``/``official_id`` columns) via ``build_observed_officials``.

Reproduction (maintainer data root, temp output is stdout only):

    ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
    PYTHONPATH=src "$ROOT/.venv/bin/python" scripts/referee_assignment_coverage.py \
      --data-root "$ROOT/data" \
      --observed-parquet "$ROOT/data/raw/corroboration/eval-2025-26/pbp_regular_2026.parquet" \
      --observed-parquet "$ROOT/data/raw/local-captures/objects/3f/3f125235609428c6e1b42a5b7549b2bc06ce1ca2dc969e9de98d068a39ab8142.parquet"
"""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import duckdb

from bil.data.official_assignments import (
    ScheduledGame,
    build_identity_crosswalk,
    build_observed_officials,
    coverage_report,
)


def mapped_schedule(
    data_root: Path, season_end_year: int
) -> tuple[list[ScheduledGame], dict[str, int]]:
    espn = data_root / "raw" / "m12-sdv" / "espn" / f"nba_schedule_{season_end_year}.parquet"
    crosswalk = (
        data_root
        / "raw"
        / "m12-sdv"
        / "crosswalk"
        / f"nba_schedule_crosswalk_{season_end_year}.parquet"
    )
    for path in (espn, crosswalk):
        if not path.is_file():
            raise SystemExit(f"missing pinned input: {path}")
    with duckdb.connect() as connection:
        espn_rows = connection.execute(f"SELECT count(*) FROM read_parquet('{espn}')").fetchone()[0]
        unmapped_regular = connection.execute(
            f"""
            SELECT count(*) FROM read_parquet('{crosswalk}')
            WHERE season_type = 'Regular Season'
              AND nba_game_id LIKE '002%'
              AND espn_game_id IS NULL
            """
        ).fetchone()[0]
        rows = connection.execute(
            f"""
            SELECT c.nba_game_id, e.game_date_time, e.time_valid
            FROM read_parquet('{crosswalk}') AS c
            JOIN read_parquet('{espn}') AS e ON CAST(e.game_id AS VARCHAR) = c.espn_game_id
            WHERE c.nba_game_id LIKE '002%' AND c.espn_game_id IS NOT NULL
            ORDER BY e.game_date_time
            """
        ).fetchall()
    scheduled: list[ScheduledGame] = []
    seen: set[str] = set()
    invalid_clock = 0
    for nba_game_id, tip_at, time_valid in rows:
        if nba_game_id in seen:
            raise SystemExit(f"duplicate mapped NBA game id in crosswalk: {nba_game_id}")
        seen.add(nba_game_id)
        if not time_valid or tip_at is None:
            invalid_clock += 1
            continue
        scheduled.append(ScheduledGame(nba_game_id, tip_at))
    stats = {
        "espn_rows": int(espn_rows),
        "mapped_regular": len(rows),
        "valid_clock_regular": len(scheduled),
        "invalid_clock_regular": invalid_clock,
        "unmapped_regular_stats_only": int(unmapped_regular),
    }
    print(f"season_end={season_end_year} espn={espn}")
    print(f"season_end={season_end_year} crosswalk={crosswalk}")
    print(f"season_end={season_end_year} {stats}")
    return scheduled, stats


def observed_counts(path: Path) -> None:
    if not path.is_file():
        raise SystemExit(f"missing observed parquet: {path}")
    with duckdb.connect() as connection:
        rows = connection.execute(
            f"SELECT game_id, official_id FROM read_parquet('{path}')"
        ).fetchall()
    build = build_observed_officials(
        [{"game_id": game_id, "official_id": official_id} for game_id, official_id in rows]
    )
    distinct = len({official for game in build.per_game for official in game.official_ids})
    print(
        f"observed {path} games={len(build.per_game)} "
        f"hist={dict(sorted(Counter(game.count_status for game in build.per_game).items()))} "
        f"distinct_ids={distinct} quarantined={build.quarantined_events}"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--data-root", type=Path, required=True, help="data/ directory of the pinned checkout"
    )
    parser.add_argument(
        "--season-end-year",
        type=int,
        action="append",
        dest="seasons",
        help="season ending year file suffix (repeatable; default 2026 2027)",
    )
    parser.add_argument(
        "--observed-parquet",
        type=Path,
        action="append",
        default=[],
        help="Bentes-style parquet with game_id/official_id (repeatable)",
    )
    args = parser.parse_args()

    scheduled: list[ScheduledGame] = []
    for season_end_year in args.seasons or [2026, 2027]:
        games, _stats = mapped_schedule(args.data_root, season_end_year)
        scheduled.extend(games)

    empty_crosswalk = build_identity_crosswalk(
        [],
        available_at=datetime(2020, 1, 1, tzinfo=UTC),
        version="zero-receipt-coverage-v1",
    )
    print("era lead scheduled assigned incomplete unresolved missing (zero assignment receipts)")
    for row in coverage_report([], empty_crosswalk, scheduled):
        print(
            f"{row.era_season_end_year} {row.lead} {row.scheduled} {row.assigned} "
            f"{row.incomplete_crew} {row.unresolved_identity} {row.missing_crew}"
        )
    for path in args.observed_parquet:
        observed_counts(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
