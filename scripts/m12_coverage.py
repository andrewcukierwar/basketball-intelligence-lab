"""Report M12 historical evidence coverage by season on pinned artifacts (#537).

Reads only the pinned processed artifacts under ``--data-root`` and writes one
JSON receipt to ``--output`` (use a path outside the repository). Denominators
are explicit: schedule games come from the pinned game-context ledger, box
players from the pinned feature store, and every absent optional family is
reported with a missing reason and its documented fallback instead of a zero.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import asdict, replace
from datetime import date
from pathlib import Path

import duckdb

from bil.evaluation.eligibility import eastern_origin
from bil.evaluation.m12_manifest import (
    assert_forecast_fields,
    bronze_entry_from_row,
    build_manifest,
    canonical_sources,
    coverage,
    feature_entry_from_row,
    forecast_excluded_fields,
    is_postgame_field,
    schedule_entry_from_row,
    select_retrospective,
)

FEATURE_TABLES = ("player_game", "lineup_game", "shot")
# Documented bronze builds (docs/research/historical-backfill-1996-2002.md):
# issue-491-two-rules-v4 for 1996-97..2000-01, issue-53-two-rules-v1 after.
BRONZE_BUILD_BY_START_YEAR = {
    **{year: "issue-491-two-rules-v4" for year in range(1996, 2001)},
    2001: "issue-53-two-rules-v1",
    2002: "issue-53-two-rules-v1",
}
PREGAME_FIELDS = (
    "game_date",
    "designated_home",
    "neutral_site",
    "venue",
    "venue_role",
    "rest_days",
    "b2b",
    "three_in_four",
    "four_in_six",
    "travel_miles",
    "timezone_change_hours",
    "previous_game_date",
    "standings_through",
    "pregame_wins",
    "pregame_losses",
    "win_pct",
)


def season_label(start_year: int) -> str:
    return f"{start_year}-{str(start_year + 1)[2:]}"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def distinct(db, path: Path, expression: str) -> set[str]:
    rows = db.execute(f"SELECT DISTINCT {expression} FROM read_parquet('{path}')").fetchall()
    return {str(row[0]).zfill(10) if len(str(row[0])) == 9 else str(row[0]) for row in rows}


def count_record(denominator: set[str], present: set[str]) -> dict:
    return coverage(denominator, present).record()


def rows_as_dicts(db, sql: str) -> list[dict]:
    cursor = db.execute(sql)
    columns = [description[0] for description in cursor.description]
    return [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]


def verify_against_manifest(path: Path, expected_sha256: str) -> None:
    if sha256_file(path) != expected_sha256:
        raise ValueError(f"{path} differs from its manifest digest")


def source_by_id(source_id: str):
    return next(item for item in canonical_sources() if item.source_id == source_id)


def is_measured_value(value: object) -> bool:
    return value is not None and not (isinstance(value, float) and math.isnan(value))


LAGGED_META_COLUMNS = frozenset({"player_id", "source_season", "target_season"})
LAGGED_HUSTLE_COLUMNS = frozenset(
    {
        "playoff_deflections_36",
        "playoff_contests_36",
        "playoff_boxouts_36",
        "contests_36",
        "deflections_36",
        "charges_36",
        "screens_36",
        "loose_balls_36",
        "boxouts_36",
    }
)


def lagged_metric_columns(columns: Iterable[str]) -> tuple[str, ...]:
    """Player-tracking metric columns (excludes ids, seasons, bio and hustle)."""
    return tuple(
        column
        for column in columns
        if column not in LAGGED_META_COLUMNS
        and column not in LAGGED_HUSTLE_COLUMNS
        and not column.startswith("bio_")
    )


def measured_player_ids(
    rows: Iterable[Mapping[str, object]], metric_columns: Iterable[str]
) -> set[str]:
    """Players with at least one non-null, non-NaN value in the metric columns."""
    metrics = tuple(metric_columns)
    return {
        str(row["player_id"])
        for row in rows
        if any(is_measured_value(row.get(column)) for column in metrics)
    }


def bronze_accepted_games(
    stream_rows: Iterable[Mapping[str, object]], possession_game_ids: Iterable[str]
) -> tuple[set[str], set[str]]:
    """Accepted bronze games: stream quality accepted and present in possessions."""

    def normalize(value: object) -> str:
        text = str(value)
        return text.zfill(10) if len(text) == 9 else text

    stream_ids = {normalize(row["game_id"]) for row in stream_rows}
    accepted_quality = {
        normalize(row["game_id"]) for row in stream_rows if row.get("quality") == "accepted"
    }
    accepted = accepted_quality & {normalize(game_id) for game_id in possession_game_ids}
    return accepted, stream_ids - accepted


def verified_receipt(directory: Path, tables: tuple[str, ...]) -> dict:
    manifest_path = directory / "manifest.json"
    receipt = json.loads(manifest_path.read_bytes())
    outputs = {}
    for name in tables:
        path = directory / f"{name}.parquet"
        item = receipt["outputs"][name]
        actual = sha256_file(path)
        if actual != item["sha256"]:
            raise ValueError(f"{path} differs from its manifest digest")
        outputs[name] = item["sha256"]
    rows = {name: receipt["outputs"][name]["rows"] for name in tables}
    return {"manifest_sha256": sha256_file(manifest_path), "outputs": outputs, "rows": rows}


def family_record(present_games, schedule_games, present_players, box_players, missing_reason):
    if present_games is None:
        return {"games": None, "players": None, "missing_reason": missing_reason}
    return {
        "games": count_record(schedule_games, present_games),
        "players": count_record(box_players, present_players) if box_players is not None else None,
        "missing_reason": None,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root: Path = args.data_root
    processed = root / "processed"
    features_root = processed / "features-v2-1-audited"
    matchups_root = processed / "matchups-v2-remediation"
    tracking_root = processed / "lagged-tracking-v2-1-release"
    context_path = processed / "game-context-v3-release/game_context.parquet"
    context_manifest = processed / "game-context-v3-release/manifest.json"
    split490_root = processed / "stint-split-v1-issue490"

    seasons: dict[int, dict] = defaultdict(dict)
    feature_games_all: set[str] = set()
    feature_receipts: dict[str, dict] = {}
    matchup_both_all: set[str] = set()
    matchup_both_by_year: dict[int, set[str]] = {}
    sources: dict[str, object] = {
        "canonical_sources": [asdict(source) for source in canonical_sources()],
    }

    with duckdb.connect() as db:
        schedule_by_year: dict[int, set[str]] = {}
        # game_context.season is the starting year (2021 == 2021-22).
        for ending_year, game_id in db.execute(
            f"SELECT season, game_id FROM read_parquet('{context_path}')"
        ).fetchall():
            schedule_by_year.setdefault(int(ending_year), set()).add(str(game_id).zfill(10))
        for start_year in schedule_by_year:
            seasons[start_year]["schedule"] = {
                "games": {
                    "numerator": len(schedule_by_year[start_year]),
                    "denominator": len(schedule_by_year[start_year]),
                    "rate": 1.0,
                    "present_outside_denominator": 0,
                },
                "missing_reason": None,
            }

        # Pregame quality is measured from the real schedule columns, and the
        # forecast-excluded fields are derived from the actual schema.
        context_receipt = json.loads(context_manifest.read_bytes())
        verify_against_manifest(context_path, context_receipt["output_sha256"])
        context_columns = [
            row[0]
            for row in db.execute(
                f"DESCRIBE SELECT * FROM read_parquet('{context_path}')"
            ).fetchall()
        ]
        excluded_all = forecast_excluded_fields(context_columns)
        excluded_postgame = [c for c in context_columns if is_postgame_field(c)]
        excluded_coach = [
            c for c in context_columns if "coach" in c.lower() and c not in excluded_postgame
        ]
        pregame_used = tuple(
            field
            for field in PREGAME_FIELDS
            if field in context_columns and field not in excluded_all
        )
        assert_forecast_fields(pregame_used)
        sources["game_context_output_sha256"] = context_receipt["output_sha256"]
        sources["game_context_output_verified"] = True
        sources["pregame_forecast_excluded_fields"] = {
            "postgame": excluded_postgame,
            "coach_game_night": excluded_coach,
            "all": list(excluded_all),
        }
        sources["pregame_fields_used"] = list(pregame_used)
        coach_expr = "count(head_coach_id)" if "head_coach_id" in context_columns else "0"
        quality_rows = rows_as_dicts(
            db,
            f"SELECT season, count(*) AS team_rows, count(designated_home) AS designated_home_known, "
            f"count(venue) AS venue_known, count(rest_days) AS rest_days_known, "
            f"sum(CASE WHEN previous_game_date IS NULL THEN 1 ELSE 0 END) AS first_in_season_rows, "
            f"count(pregame_wins) AS pregame_wins_known, {coach_expr} AS head_coach_known "
            f"FROM read_parquet('{context_path}') GROUP BY 1 ORDER BY 1",
        )
        quality_by_year = {int(row["season"]): row for row in quality_rows}
        complete_games_by_year: dict[int, set[str]] = defaultdict(set)
        for season_value, game_id in db.execute(
            f"SELECT season, game_id FROM read_parquet('{context_path}') "
            f"GROUP BY 1, 2 HAVING count(designated_home) = count(*) AND count(venue) = count(*)"
        ).fetchall():
            complete_games_by_year[int(season_value)].add(str(game_id).zfill(10))
        context_source = source_by_id("game-context-v3")
        schedule_entries = [
            schedule_entry_from_row(
                row,
                source=context_source,
                field_names=pregame_used,
                source_artifact_id=context_receipt["output_sha256"],
            )
            for row in rows_as_dicts(db, f"SELECT * FROM read_parquet('{context_path}')")
        ]
        schedule_manifest = build_manifest(schedule_entries)
        sources["schedule_entries"] = {
            "rows": len(schedule_entries),
            "admitted": len(schedule_manifest.entries),
            "quarantined": len(schedule_manifest.quarantined),
            "manifest_digest_sha256": schedule_manifest.digest_sha256,
        }

        for directory in sorted(features_root.iterdir()):
            if not (directory / "player_game.parquet").exists():
                continue
            start_year = int(directory.name[:4])
            season = seasons[start_year]
            feature_receipts[directory.name] = verified_receipt(directory, FEATURE_TABLES)
            schedule = schedule_by_year.get(start_year, set())
            box_games = distinct(db, directory / "player_game.parquet", "game_id")
            feature_games_all |= box_games
            box_players = distinct(db, directory / "player_game.parquet", "player_id")
            box_players.discard("nan")
            box_by_type = {}
            for kind in ("regular", "playoffs"):
                box_by_type[kind] = len(
                    {
                        str(r[0]).zfill(10)
                        for r in db.execute(
                            f"SELECT game_id FROM read_parquet('{directory / 'player_game.parquet'}') "
                            f"WHERE season_type = '{kind}'"
                        ).fetchall()
                    }
                )
            season["box"] = family_record(box_games, schedule, box_players, box_players, None) | {
                "by_season_type": box_by_type
            }
            box_source = source_by_id("features-v2.1:player_game")
            player_rows = rows_as_dicts(
                db, f"SELECT * FROM read_parquet('{directory / 'player_game.parquet'}')"
            )
            box_field_names = tuple(
                field
                for field in ("fga", "xfg_sum", "xpts_sum")
                if player_rows and field in player_rows[0]
            )
            box_entries = [
                feature_entry_from_row(
                    row,
                    source=box_source,
                    field_names=box_field_names,
                    source_artifact_id=feature_receipts[directory.name]["manifest_sha256"],
                )
                for row in player_rows
            ]
            box_manifest = build_manifest(box_entries)
            season["box"]["entries_admitted"] = len(box_manifest.entries)
            season["box"]["entries_quarantined"] = len(box_manifest.quarantined)
            season["box"]["manifest_digest_sha256"] = box_manifest.digest_sha256
            lineup_games = distinct(db, directory / "lineup_game.parquet", "game_id")
            lineup_players = {
                str(r[0])
                for r in db.execute(
                    f"SELECT DISTINCT unnest(player_ids) FROM read_parquet('{directory / 'lineup_game.parquet'}')"
                ).fetchall()
            }
            season["lineup"] = family_record(
                lineup_games, schedule, lineup_players, box_players, None
            )
            season["core_box_lineup_games"] = count_record(schedule, box_games & lineup_games)
            shot_games = distinct(db, directory / "shot.parquet", "game_id")
            shot_players = distinct(db, directory / "shot.parquet", "player_id")
            season["shot"] = family_record(shot_games, schedule, shot_players, box_players, None)
            season["box_players"] = len(box_players)

        matchup_manifest = json.loads((matchups_root / "manifest.json").read_bytes())
        entry_by_year = {int(item["season"]): item for item in matchup_manifest}
        for ending_year, item in sorted(entry_by_year.items()):
            start_year = ending_year
            path = matchups_root / f"{ending_year}.parquet"
            if sha256_file(path) != item["output_sha256"]:
                raise ValueError(f"{path} differs from its manifest digest")
            rows = db.execute(
                f"SELECT game_id, team_id, sum(case when partial_possessions > 0 then 1 else 0 end) "
                f"FROM read_parquet('{path}') GROUP BY 1, 2"
            ).fetchall()
            per_game: dict[str, list[int]] = defaultdict(list)
            for game_id, _team, positives in rows:
                per_game[str(game_id).zfill(10)].append(int(positives))
            both = {
                g
                for g, counts in per_game.items()
                if len(counts) >= 2 and all(c > 0 for c in counts)
            }
            matchup_both_by_year[ending_year] = both
            matchup_both_all |= both
            players = {
                str(r[0])
                for r in db.execute(
                    f"SELECT DISTINCT player_id FROM read_parquet('{path}') WHERE status = 'observed'"
                ).fetchall()
            }
            season = seasons[start_year]
            box_players = (
                {
                    str(r[0])
                    for r in db.execute(
                        f"SELECT DISTINCT player_id FROM read_parquet('{features_root / season_label(start_year) / 'player_game.parquet'}')"
                    ).fetchall()
                }
                if (features_root / season_label(start_year) / "player_game.parquet").exists()
                else None
            )
            schedule = schedule_by_year.get(start_year, set())
            record = family_record(both, schedule, players, box_players, None)
            record["both_team_positive_definition"] = (
                "every team present in the matchup file has at least one "
                "partial_possessions > 0 row for the game"
            )
            if (features_root / season_label(start_year) / "player_game.parquet").exists():
                feature_games = distinct(
                    db, features_root / season_label(start_year) / "player_game.parquet", "game_id"
                )
                record["intersection_with_feature_box_games"] = count_record(
                    feature_games, both & feature_games
                )
            else:
                record["intersection_missing_reason"] = (
                    "season has no pinned features-v2.1 directory; counted in the "
                    "matchup-only total, absent from the feature-base intersection"
                )
            record["games_any_matchup_row"] = len(per_game)
            season["matchup"] = record

        tracking_receipt = json.loads((tracking_root / "manifest.json").read_bytes())
        for path in sorted(tracking_root.glob("lagged_*.parquet")):
            verify_against_manifest(path, tracking_receipt["outputs"][path.name])
            ending_year = int(path.stem.split("_")[1])
            start_year = ending_year - 1
            lagged_rows = rows_as_dicts(db, f"SELECT * FROM read_parquet('{path}')")
            metric_columns = lagged_metric_columns(lagged_rows[0]) if lagged_rows else ()
            measured = measured_player_ids(lagged_rows, metric_columns)
            box_path = features_root / season_label(start_year) / "player_game.parquet"
            box_players = (
                {
                    str(r[0])
                    for r in db.execute(
                        f"SELECT DISTINCT player_id FROM read_parquet('{box_path}')"
                    ).fetchall()
                }
                if box_path.exists()
                else None
            )
            seasons[start_year]["lagged_tracking"] = {
                "players": count_record(box_players, measured) if box_players is not None else None,
                "player_rows": len(lagged_rows),
                "rows_with_player_tracking_measurement": len(measured),
                "player_tracking_metric_columns": len(metric_columns),
                "measurement_definition": (
                    "player-tracking metric columns (excluding player_id, bio_*, "
                    "hustle and source/target season) with at least one non-null, non-NaN value"
                ),
                "missing_reason": None
                if box_players is not None
                else "no pinned feature box player denominator for this season in features-v2.1",
                "fallback": "box_lineup_core_retained_missing_tracking_explicit_never_zero",
            }
        sources["lagged_tracking_outputs_verified"] = True

        for start_year in sorted(schedule_by_year):
            season = seasons[start_year]
            quality = quality_by_year.get(start_year, {})
            season["pregame_schedule_context"] = {
                "games": count_record(
                    schedule_by_year[start_year], complete_games_by_year.get(start_year, set())
                ),
                "complete_definition": ("both team rows have designated_home and venue known"),
                "quality": {
                    "team_rows": int(quality.get("team_rows", 0)),
                    "designated_home_known_rows": int(quality.get("designated_home_known", 0)),
                    "venue_known_rows": int(quality.get("venue_known", 0)),
                    "rest_days_known_rows": int(quality.get("rest_days_known", 0)),
                    "first_in_season_rows": int(quality.get("first_in_season_rows", 0)),
                    "pregame_wins_known_rows": int(quality.get("pregame_wins_known", 0)),
                    "head_coach_known_rows_excluded_from_forecast": int(
                        quality.get("head_coach_known", 0)
                    ),
                },
                "missing_reason": None,
                "forecast_excluded_fields": list(excluded_all),
                "forecast_fields_used": list(pregame_used),
                "fallback": "schedule_based_row_retained_missing_batch_explicit",
            }
            season.setdefault(
                "pregame_availability_witnessed",
                {
                    "games": None,
                    "players": None,
                    "missing_reason": (
                        "no witnessed pregame availability pin exists in the historical "
                        "artifacts; the schedule-based row is retained as the fallback"
                    ),
                    "fallback": "schedule_based_row_retained_missing_batch_explicit",
                },
            )

        for directory in sorted(split490_root.iterdir()):
            segment = directory / "possession_segment.parquet"
            if not directory.is_dir() or not segment.exists():
                continue
            manifest = json.loads((directory / "manifest.json").read_bytes())
            if sha256_file(segment) != manifest["output_sha256"]["possession_segment"]:
                raise ValueError(f"{segment} differs from its manifest digest")
            start_year = int(directory.name[:4])
            games = distinct(db, segment, "game_id")
            seasons[start_year]["issue490_regular_only_extension"] = {
                "games": count_record(schedule_by_year.get(start_year, set()), games),
                "season_types": manifest["season_types"],
                "missing_reason": None,
                "note": "regular-only extension, never pooled as playoffs and excluded from the 24,304 feature base",
            }

        bronze: dict[str, dict] = {}
        bronze_source = source_by_id("issue-491-bronze")
        for start_year in range(1996, 2003):
            label = season_label(start_year)
            build_name = BRONZE_BUILD_BY_START_YEAR[start_year]
            directory = processed / label / build_name
            manifest_path = directory / "manifest.json"
            if not manifest_path.exists():
                bronze[label] = {
                    "games": None,
                    "missing_reason": f"no pinned bronze build {build_name} found",
                }
                continue
            manifest = json.loads(manifest_path.read_bytes())
            artifacts = {item["filename"]: item["sha256"] for item in manifest["output_artifacts"]}
            for filename in ("game.parquet", "game_stream.parquet", "possession.parquet"):
                verify_against_manifest(directory / filename, artifacts[filename])
            stream_rows = rows_as_dicts(
                db, f"SELECT * FROM read_parquet('{directory / 'game_stream.parquet'}')"
            )
            possession_ids = distinct(db, directory / "possession.parquet", "game_id")
            accepted_ids, quarantined_ids = bronze_accepted_games(stream_rows, possession_ids)
            joined_rows = rows_as_dicts(
                db,
                f"SELECT s.game_id, s.revision, s.available_at, s.availability_basis, "
                f"s.ingested_at, s.observed_date, s.quality, g.home_team_id, g.away_team_id, "
                f"g.game_date, g.season_type, g.finalized_at, g.actual_tip_at "
                f"FROM read_parquet('{directory / 'game_stream.parquet'}') s "
                f"JOIN read_parquet('{directory / 'game.parquet'}') g USING (game_id)",
            )
            season_source = replace(bronze_source, version=build_name)
            entries = [
                bronze_entry_from_row(
                    row,
                    source=season_source,
                    field_names=("game_date", "season_type"),
                    source_artifact_id=sha256_file(manifest_path),
                    missing_reason=(
                        None
                        if str(row["game_id"]).zfill(10) in accepted_ids
                        else "bronze_quarantined_no_modeling_exposure"
                    ),
                )
                for row in joined_rows
            ]
            bronze_manifest = build_manifest(entries)
            rating_day = date(start_year + 1, 7, 1)
            retrospective = select_retrospective(
                bronze_manifest,
                cutoff=eastern_origin(rating_day),
                rating_date=rating_day,
                label=f"bronze-{label}-pinned-replay",
            )
            accepted_by_type = {
                kind: len(
                    {
                        str(row["game_id"]).zfill(10)
                        for row in joined_rows
                        if row.get("season_type") == kind
                        and str(row["game_id"]).zfill(10) in accepted_ids
                    }
                )
                for kind in ("regular", "playoffs")
            }
            schedule_games = schedule_by_year.get(start_year, set())
            bronze[label] = {
                "games": count_record(schedule_games, accepted_ids),
                "schedule_denominator_missing_reason": (
                    None
                    if schedule_games
                    else "no game-context schedule games for this season (ledger starts 2001-02)"
                ),
                "build": build_name,
                "accepted_games": len(accepted_ids),
                "quarantined_games": len(quarantined_ids),
                "game_parquet_games": len(distinct(db, directory / "game.parquet", "game_id")),
                "possession_games": len(possession_ids),
                "by_season_type_accepted": accepted_by_type,
                "manifest_entries_admitted": len(bronze_manifest.entries),
                "manifest_entries_quarantined": len(bronze_manifest.quarantined),
                "manifest_digest_sha256": bronze_manifest.digest_sha256,
                "retrospective_selected_games": len(
                    {entry.game_id for entry in retrospective.entries}
                ),
                "retrospective_label": retrospective.label,
                "hashes_verified": ["game.parquet", "game_stream.parquet", "possession.parquet"],
                "artifact": str(directory.relative_to(root)),
                "missing_reason": None,
            }
            seasons[start_year]["issue491_bronze"] = bronze[label]
        sources["game_context_manifest_sha256"] = sha256_file(context_manifest)
        sources["features_manifests"] = feature_receipts
        sources["matchup_manifest_sha256"] = sha256_file(matchups_root / "manifest.json")
        sources["lagged_tracking_manifest_sha256"] = sha256_file(tracking_root / "manifest.json")

    both_in_base = matchup_both_all & feature_games_all
    reconciliation = {
        "feature_base_games": len(feature_games_all),
        "feature_base_definition": (
            "distinct game_id in features-v2.1-audited player_game.parquet across its "
            "pinned season directories (box-matched player games)"
        ),
        "matchup_both_team_positive_games_all_matchup_seasons": len(matchup_both_all),
        "matchup_both_team_positive_games_intersect_feature_base": len(both_in_base),
        "difference_explained": (
            "all-matchup-seasons both-team-positive total minus the feature-base "
            "intersection equals games in matchup seasons with no matching pinned "
            "feature-base game (see matchup_only_by_file_season_start_year)"
        ),
        "matchup_only_by_file_season_start_year": {
            str(year): len(games - feature_games_all)
            for year, games in sorted(matchup_both_by_year.items())
        },
        "matchup_only_total": len(matchup_both_all - feature_games_all),
        "issue490_regular_only_seasons": sorted(
            label
            for label, record in (
                (season_label(y), seasons[y].get("issue490_regular_only_extension"))
                for y in seasons
            )
            if record
        ),
        "issue491_bronze_seasons": sorted(bronze),
    }

    for season in seasons.values():
        season.setdefault(
            "schedule",
            {
                "games": None,
                "missing_reason": "no pinned game-context schedule games for this season",
            },
        )
        season.setdefault(
            "pregame_schedule_context",
            {
                "games": None,
                "missing_reason": "no pinned game-context schedule row for this season",
                "fallback": "schedule_based_row_retained_missing_batch_explicit",
            },
        )
        season.setdefault(
            "pregame_availability_witnessed",
            {
                "games": None,
                "players": None,
                "missing_reason": (
                    "no witnessed pregame availability pin exists in the historical "
                    "artifacts; the schedule-based row is retained as the fallback"
                ),
                "fallback": "schedule_based_row_retained_missing_batch_explicit",
            },
        )
        for family in ("box", "lineup", "shot", "matchup", "lagged_tracking"):
            if family not in season:
                season[family] = {
                    "games": None,
                    "players": None,
                    "missing_reason": f"no pinned {family} artifact for this season",
                    "fallback": "box_lineup_core_retained_when_present_missing_explicit_never_zero",
                }

    result = {
        "version": "m12-coverage-v1",
        "issue": 537,
        "sources": sources,
        "reconciliation": reconciliation,
        "issue491_bronze": bronze,
        "seasons": {season_label(y): seasons[y] for y in sorted(seasons)},
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(
        f"feature_base={len(feature_games_all)} "
        f"matchup_both={len(matchup_both_all)} intersect={len(both_in_base)} "
        f"seasons={len(seasons)} output={args.output}"
    )


if __name__ == "__main__":
    main()
