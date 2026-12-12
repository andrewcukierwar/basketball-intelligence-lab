"""Reproduce the #555 M12 possession-event evidence on pinned private data.

Loads, per season: the Bill Mill box pin (``bil.models.lebron.luck.BOX_PINS``),
the canonical pilot build (``season_sources()`` possessions, events, actors),
and raw-archive shot/free-throw classes resolved from the pilot event
``source_refs``. Builds #552 targets, merges pilot transition counts, issues
strictly-earlier walk-forward forecasts and scores the frozen folds.

    ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
    PYTHONPATH=src "$ROOT/.venv/bin/python" scripts/m12_events_evidence.py \
        --data "$ROOT/data" --output /tmp/m12555/evidence.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from bil.data.pace_four_factors import build_targets, load_box_team_games, load_pbp_team_games
from bil.models.m12_events import (
    VERSION,
    build_event_rows,
    forecast_rows,
    load_ft_evidence,
    load_pilot_counts,
    reconciliation_diagnostics,
    score_forecasts,
    season_coverage,
    tier_for_season,
    verify_pilot_artifacts,
    verify_sha256,
    with_box_team_oreb,
)

DEFAULT_SEASONS = (2019, 2020, 2021, 2022, 2023, 2024, 2025)


def load_season(data_root: Path, year: int) -> tuple[list[Any], dict[str, Any]]:
    from bil.models.lebron.luck import BOX_PINS, season_sources

    source = next(s for s in season_sources() if s.year == year)
    snapshot, _player_sha, team_sha = BOX_PINS[year]
    box_path = data_root / "raw" / source.label / snapshot / "team_game_logs.parquet"
    pilot_dir = data_root / "processed" / source.label / source.pilot_build
    # Fail-closed pin verification before any table is read: box team SHA,
    # pilot manifest SHA, and the manifest-listed game/event/actor/possession
    # artifact hashes (raw archive refs are SHA-verified in resolve_artifact).
    verify_sha256(box_path, team_sha, label=f"{source.label} box team logs")
    verify_pilot_artifacts(pilot_dir, source.pilot_manifest_sha256)
    boxes = load_box_team_games(box_path, source="historical_box")
    pbps = load_pbp_team_games(pilot_dir / "possession.parquet")
    targets = build_targets(boxes, pbps)
    ft_evidence = load_ft_evidence(data_root, source.label, pilot_dir)
    pilot_counts, pilot_diagnostics = load_pilot_counts(pilot_dir, ft_evidence=ft_evidence)
    rows = build_event_rows(targets, pilot_counts, tiers={year: tier_for_season(year)})
    team_oreb_box: dict[tuple[str, str], int | None] = {}
    import duckdb

    connection = duckdb.connect()
    connection.execute("SET threads = 2")
    connection.execute("SET memory_limit = '2GB'")
    try:
        has_column = connection.execute(
            "SELECT count(*) FROM (DESCRIBE SELECT * FROM read_parquet(?)) WHERE column_name = 'team_oreb'",
            [str(box_path)],
        ).fetchone()
        if has_column and has_column[0]:
            for game_id, team_id, value in connection.execute(
                "SELECT game_id, team_id, team_oreb FROM read_parquet(?)", [str(box_path)]
            ).fetchall():
                team_oreb_box[(str(game_id), str(team_id))] = None if value is None else int(value)
    finally:
        connection.close()
    rows = with_box_team_oreb(rows, team_oreb_box)
    diagnostics = reconciliation_diagnostics(rows, pilot_diagnostics)
    return rows, diagnostics


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seasons", type=int, nargs="+", default=list(DEFAULT_SEASONS))
    parser.add_argument("--bootstrap-draws", type=int, default=10_000)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError(f"refusing to overwrite evidence: {args.output}")

    all_rows: list[Any] = []
    season_diagnostics: dict[str, Any] = {}
    for year in args.seasons:
        rows, diagnostics = load_season(args.data, year)
        all_rows.extend(rows)
        season_diagnostics[str(year)] = diagnostics
        print(f"{year}: {len(rows)} regular paired rows, {sum(r.admitted for r in rows)} admitted")
    forecasts = forecast_rows(all_rows)
    scored = score_forecasts(all_rows, forecasts, draws=args.bootstrap_draws, seed=535)
    payload: dict[str, Any] = {
        "version": VERSION,
        "time_basis": "retrospective_date_proxy",
        "seasons_requested": args.seasons,
        "coverage_by_season": season_coverage(all_rows),
        "reconciliation_by_season": season_diagnostics,
        "forecasts_emitted": len(forecasts),
        "scoring": scored,
        "gaps": {
            "seasons_before_2019_not_loaded": True,
            "retained_possession_foul_trips": "unsupported_none_by_design",
            "away_from_play_classification": "unsupported_by_pinned_feeds",
        },
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    for fold, fold_out in scored["folds"].items():
        for channel in ("tov_rate", "ft_rate", "ft_conversion", "orb_share_box"):
            item = fold_out["channels"].get(channel, {})
            if "paired_delta_mae" in item:
                print(
                    f"{fold} {channel}: rows={item['rows_scored']} "
                    f"delta_mae={item['paired_delta_mae']:+.5f} "
                    f"week_ci={item['paired_week_ci95']}"
                )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
