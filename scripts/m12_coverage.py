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
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path

import duckdb

from bil.evaluation.m12_manifest import canonical_sources, coverage

FEATURE_TABLES = ("player_game", "lineup_game", "shot")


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

        for path in sorted(tracking_root.glob("lagged_*.parquet")):
            ending_year = int(path.stem.split("_")[1])
            start_year = ending_year - 1
            players = {
                str(r[0])
                for r in db.execute(f"SELECT player_id FROM read_parquet('{path}')").fetchall()
            }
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
                "players": count_record(box_players, players) if box_players is not None else None,
                "player_rows": len(players),
                "missing_reason": None
                if box_players is not None
                else "no pinned feature box player denominator for this season in features-v2.1",
                "fallback": "box_lineup_core_retained_missing_tracking_explicit_never_zero",
            }

        for start_year in sorted(schedule_by_year):
            season = seasons[start_year]
            season.setdefault(
                "pregame_schedule_context",
                {
                    "games": count_record(
                        schedule_by_year[start_year], schedule_by_year[start_year]
                    ),
                    "missing_reason": None,
                    "forecast_excluded_fields": ["postgame_attendance"],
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
        for start_year in range(1996, 2002):
            label = season_label(start_year)
            candidates = [
                processed / label / "issue-491-two-rules-v4/game.parquet",
                processed / label / "batch4-v1/game.parquet",
            ]
            path = next((c for c in candidates if c.exists()), None)
            if path is None:
                bronze[label] = {
                    "games": None,
                    "missing_reason": "no pinned bronze game parquet found",
                }
                continue
            games = distinct(db, path, "game_id")
            bronze[label] = {
                "games": count_record(schedule_by_year.get(start_year, set()), games),
                "artifact": str(path.relative_to(root)),
                "artifact_sha256": sha256_file(path),
                "by_season_type": {
                    str(kind): len(
                        {
                            str(r[0]).zfill(10)
                            for r in db.execute(
                                f"SELECT game_id FROM read_parquet('{path}') WHERE season_type = '{kind}'"
                            ).fetchall()
                        }
                    )
                    for kind in ("regular", "playoffs")
                },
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
