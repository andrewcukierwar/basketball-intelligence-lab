"""Reproduce the #564 M12 referee-effect evidence on pinned private data.

Rows and crew-blind forecasts come from the #555 pipeline (the
``load_season`` pattern in ``scripts/m12_events_evidence.py``: box pin,
pilot build, raw-archive FT classes). Observed officials are streamed
from the pinned CDN ``cdnnba_<start-year>`` archives with a
column-filtered CSV reader (only ``gameId`` / ``officialId`` are read;
rows are never materialized). 2020-21 is burn-in prior exposure; scored
folds are 2021-22..2025-26. The witnessed pregame segment is reported via
``coverage_report`` over zero assignment receipts (0 games).

    ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
    PYTHONPATH=src "$ROOT/.venv/bin/python" scripts/m12_referee_evidence.py \
        --data-root "$ROOT/data" --output /tmp/m12564/evidence.json
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import tarfile
import time
from collections import Counter
from datetime import UTC, datetime
from datetime import time as day_time
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from bil.data.official_assignments import (
    ANOMALY_THRESHOLD,
    ScheduledGame,
    build_identity_crosswalk,
    coverage_report,
    receipt_manifest,
)
from bil.data.pace_four_factors import build_targets, load_box_team_games, load_pbp_team_games
from bil.models.m12_events import (
    VERSION as EVENTS_VERSION,
)
from bil.models.m12_events import (
    _sha256_file,
    build_event_rows,
    forecast_rows,
    load_ft_evidence,
    load_pilot_counts,
    reconciliation_diagnostics,
    season_coverage,
    tier_for_season,
    verify_pilot_artifacts,
    verify_sha256,
    with_box_team_oreb,
)
from bil.models.m12_referee import (
    PRIMARY_K,
    SAMPLE_FLOOR_GAMES,
    SENSITIVITY_KS,
    build_observed_multipliers,
    build_placebo_multipliers,
    build_pregame_multipliers,
    falsification_gate,
    score_referee_forecasts,
)

SEASON_LABELS = {
    2020: "2020-21",
    2021: "2021-22",
    2022: "2022-23",
    2023: "2023-24",
    2024: "2024-25",
    2025: "2025-26",
}
DEFAULT_SEASONS = (2020, 2021, 2022, 2023, 2024, 2025)
SENSITIVITY_CHANNELS = (
    "shooting_foul_trips_per_fga",
    "ftr_ordinary",
    "fouls_drawn_per_possession",
    "ft_rate",
)


def load_season(data_root: Path, year: int) -> tuple[list[Any], dict[str, Any]]:
    """Mirror ``scripts/m12_events_evidence.load_season`` (identical pinned pulls)."""
    from bil.models.lebron.luck import BOX_PINS, season_sources

    source = next(s for s in season_sources() if s.year == year)
    snapshot, _player_sha, team_sha = BOX_PINS[year]
    box_path = data_root / "raw" / source.label / snapshot / "team_game_logs.parquet"
    pilot_dir = data_root / "processed" / source.label / source.pilot_build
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


def find_snapshot_pin(
    data_root: Path, season_label: str, artifact_name: str
) -> tuple[Path, str, str] | None:
    """(snapshot path, snapshot file SHA-256, pinned artifact SHA-256) or None."""
    season_dir = data_root / "raw" / season_label
    pins: dict[str, Path] = {}
    for snapshot_path in sorted(season_dir.rglob("snapshot.json")):
        try:
            payload = json.loads(snapshot_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for artifact in payload.get("artifacts", []):
            if artifact.get("name") == artifact_name and artifact.get("sha256"):
                pins.setdefault(str(artifact["sha256"]), snapshot_path)
    if not pins:
        return None
    if len(pins) > 1:
        raise ValueError(
            f"conflicting snapshot pins for {artifact_name} under {season_label}: {sorted(pins)}"
        )
    pinned_sha, snapshot_path = next(iter(pins.items()))
    return snapshot_path, _sha256_file(snapshot_path), pinned_sha


def find_cdn_archive(data_root: Path, season_start_year: int) -> tuple[Path, dict[str, Any]]:
    """Locate the pinned ``cdnnba_<yy>.tar.xz`` and verify it against its snapshot pin."""
    season_label = SEASON_LABELS[season_start_year]
    artifact_name = f"cdnnba_{season_start_year}.tar.xz"
    pin = find_snapshot_pin(data_root, season_label, artifact_name)
    candidates = sorted((data_root / "raw" / season_label).rglob(artifact_name))
    if not candidates:
        raise FileNotFoundError(f"no {artifact_name} under raw/{season_label}")
    info: dict[str, Any] = {
        "season_label": season_label,
        "artifact": artifact_name,
        "pin_source": "snapshot_json",
    }
    if pin is not None:
        snapshot_path, snapshot_sha, pinned_sha = pin
        info.update(
            {
                "snapshot_path": str(snapshot_path.relative_to(data_root)),
                "snapshot_sha256": snapshot_sha,
                "pinned_sha256": pinned_sha,
            }
        )
        for candidate in candidates:
            if _sha256_file(candidate) == pinned_sha:
                info["archive_path"] = str(candidate.relative_to(data_root))
                info["sha256_verified_against_pin"] = True
                return candidate, info
        raise ValueError(f"no candidate {artifact_name} matches snapshot pin {pinned_sha}")
    chosen = candidates[0]
    info.update(
        {
            "pin_source": "archive_file_sha256_no_snapshot_pin_found",
            "snapshot_path": None,
            "snapshot_sha256": None,
            "pinned_sha256": _sha256_file(chosen),
            "archive_path": str(chosen.relative_to(data_root)),
            "sha256_verified_against_pin": False,
        }
    )
    return chosen, info


def load_cdn_officials(archive_path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """Stream one CDN archive, keeping only per-game official sets (never row dicts)."""
    from bil.data.official_assignments import ObservedOfficialSet

    by_game: dict[str, set[int]] = {}
    positive: Counter[str] = Counter()
    rows_scanned = 0
    regular_rows = 0
    quarantined = 0
    with tarfile.open(archive_path, "r:xz") as archive:
        members = [m for m in archive if m.isfile() and m.name.endswith(".csv")]
        if len(members) != 1:
            raise ValueError(f"expected one CSV in {archive_path.name}")
        handle = archive.extractfile(members[0])
        if handle is None:
            raise ValueError(f"unreadable CSV in {archive_path.name}")
        reader = csv.reader(io.TextIOWrapper(handle, encoding="utf-8", newline=""))
        header = next(reader, None)
        if header is None or "gameId" not in header or "officialId" not in header:
            raise ValueError(f"CDN header lacks gameId/officialId in {archive_path.name}")
        game_index = header.index("gameId")
        official_index = header.index("officialId")
        for row in reader:
            rows_scanned += 1
            if len(row) <= max(game_index, official_index):
                continue
            raw_game = row[game_index].strip()
            if not raw_game:
                continue
            game_id = raw_game.zfill(10)
            if len(game_id) != 10 or not game_id.startswith("002"):
                continue
            regular_rows += 1
            by_game.setdefault(game_id, set())
            raw_official = row[official_index].strip()
            if raw_official in ("", "0", "0.0"):
                continue
            try:
                official_id = int(raw_official)
            except ValueError:
                try:
                    as_float = float(raw_official)
                except ValueError:
                    quarantined += 1
                    continue
                if not as_float.is_integer():
                    quarantined += 1
                    continue
                official_id = int(as_float)
            if official_id <= 0:
                quarantined += 1
                continue
            by_game[game_id].add(official_id)
            positive[game_id] += 1
    observed: dict[str, Any] = {}
    histogram: Counter[str] = Counter()
    anomaly_games = 0
    for game_id in sorted(by_game):
        ids = tuple(sorted(by_game[game_id]))
        if any(official_id > ANOMALY_THRESHOLD for official_id in ids):
            anomaly_games += 1
        status = (
            "missing"
            if not ids
            else "three_ids"
            if len(ids) == 3
            else "four_ids"
            if len(ids) == 4
            else "other_count"
        )
        histogram[status] += 1
        observed[game_id] = ObservedOfficialSet(game_id, ids, positive[game_id], status)
    stats = {
        "rows_scanned": rows_scanned,
        "regular_rows": regular_rows,
        "positive_official_events": sum(positive.values()),
        "quarantined_official_values": quarantined,
        "games": len(by_game),
        "games_with_ids": sum(1 for ids in by_game.values() if ids),
        "distinct_official_ids": len({oid for ids in by_game.values() for oid in ids}),
        "count_status_histogram": dict(sorted(histogram.items())),
        "anomaly_games_gt_10m": anomaly_games,
    }
    return observed, stats


def pregame_segment(rows: list[Any]) -> dict[str, Any]:
    """Zero-receipt pregame segment over the scored games' dates (proxy tips)."""
    eastern = ZoneInfo("America/New_York")
    games: dict[str, Any] = {}
    for row in rows:
        games.setdefault(row.game_id, row.game_date)
    scheduled: list[ScheduledGame] = []
    tips: dict[str, datetime] = {}
    for game_id in sorted(games):
        tip = datetime.combine(games[game_id], day_time(19, 0), eastern).astimezone(UTC)
        tips[game_id] = tip
        scheduled.append(ScheduledGame(game_id, tip))
    crosswalk = build_identity_crosswalk(
        [],
        available_at=datetime(2020, 1, 1, tzinfo=UTC),
        version="564-zero-receipt-coverage-v1",
    )
    coverage = [
        {
            "era_season_end_year": row.era_season_end_year,
            "lead": str(row.lead),
            "scheduled": row.scheduled,
            "assigned": row.assigned,
            "incomplete_crew": row.incomplete_crew,
            "unresolved_identity": row.unresolved_identity,
            "missing_crew": row.missing_crew,
        }
        for row in coverage_report([], crosswalk, scheduled)
    ]
    pregame = build_pregame_multipliers(rows, (), crosswalk, tips)
    return {
        "assignment_receipts": 0,
        "witnessed_pregame_games": 0,
        "coverage_report": coverage,
        "receipt_manifest": receipt_manifest([]),
        "pregame_multiplier_games": len(pregame),
        "pregame_non_unit_multipliers": sum(
            1 for item in pregame.values() for channel in item.channels if channel.multiplier != 1.0
        ),
        "note": (
            "Scheduled tips are proxy 19:00 Eastern tip-offs derived from game_date; "
            "with zero receipts every lookup is missing_crew at every lead."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seasons", type=int, nargs="+", default=list(DEFAULT_SEASONS))
    parser.add_argument("--bootstrap-draws", type=int, default=10_000)
    parser.add_argument("--placebo-seed", type=int, default=564)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError(f"refusing to overwrite evidence: {args.output}")
    repo_root = Path(__file__).resolve().parent.parent
    if repo_root in args.output.resolve().parents:
        raise SystemExit("refusing evidence output inside the repository")

    started = time.monotonic()
    phase_marks: dict[str, float] = {}

    all_rows: list[Any] = []
    season_diagnostics: dict[str, Any] = {}
    for year in args.seasons:
        rows, diagnostics = load_season(args.data_root, year)
        all_rows.extend(rows)
        season_diagnostics[str(year)] = diagnostics
        print(
            f"{year}: {len(rows)} regular paired rows, {sum(r.admitted for r in rows)} admitted",
            flush=True,
        )
    phase_marks["season_load_seconds"] = time.monotonic() - started

    cdn_started = time.monotonic()
    observed_by_game: dict[str, Any] = {}
    cdn_coverage: dict[str, Any] = {}
    artifacts: dict[str, Any] = {}
    for year in args.seasons:
        archive_path, info = find_cdn_archive(args.data_root, year)
        observed, stats = load_cdn_officials(archive_path)
        overlap = set(observed) & set(observed_by_game)
        if overlap:
            raise ValueError(f"duplicate CDN games for season {year}: {sorted(overlap)[:3]}")
        observed_by_game.update(observed)
        cdn_coverage[str(year)] = stats
        artifacts[str(year)] = info
        print(
            f"{year} CDN: games={stats['games']} positive={stats['positive_official_events']} "
            f"hist={stats['count_status_histogram']}",
            flush=True,
        )
    phase_marks["cdn_stream_seconds"] = time.monotonic() - cdn_started

    scoring_started = time.monotonic()
    forecasts = forecast_rows(all_rows)
    primary_multipliers = build_observed_multipliers(all_rows, observed_by_game)
    primary_scoring = score_referee_forecasts(
        all_rows, forecasts, primary_multipliers, draws=args.bootstrap_draws, seed=535
    )
    pregame_seg = pregame_segment(all_rows)
    gate = falsification_gate(
        primary_scoring,
        witnessed_pregame_games=int(pregame_seg["witnessed_pregame_games"]),
    )

    sensitivities: dict[str, Any] = {}
    for sensitivity_k in SENSITIVITY_KS:
        mult = build_observed_multipliers(
            all_rows, observed_by_game, k=sensitivity_k, channels=SENSITIVITY_CHANNELS
        )
        sensitivities[f"k_{int(sensitivity_k)}"] = {
            "k": sensitivity_k,
            "scoring_gold_pooled": score_referee_forecasts(
                all_rows,
                forecasts,
                mult,
                channels=SENSITIVITY_CHANNELS,
                folds=("gold_pooled",),
                draws=args.bootstrap_draws,
                seed=535,
            ),
        }
    for aggregation in ("arithmetic", "median"):
        sensitivities[f"aggregation_{aggregation}"] = {
            "aggregation": aggregation,
            "scoring_gold_pooled": score_referee_forecasts(
                all_rows,
                forecasts,
                primary_multipliers,
                channels=SENSITIVITY_CHANNELS,
                aggregation=aggregation,
                folds=("gold_pooled",),
                draws=args.bootstrap_draws,
                seed=535,
            ),
        }
    sensitivities["exclude_flagged_games"] = {
        "scoring_gold_pooled": score_referee_forecasts(
            all_rows,
            forecasts,
            primary_multipliers,
            channels=SENSITIVITY_CHANNELS,
            exclude_flagged=True,
            folds=("gold_pooled",),
            draws=args.bootstrap_draws,
            seed=535,
        )
    }
    flagged_exposure = build_observed_multipliers(
        all_rows,
        observed_by_game,
        channels=SENSITIVITY_CHANNELS,
        exclude_flagged_from_exposure=True,
    )
    sensitivities["exclude_flagged_from_exposure"] = {
        "scoring_gold_pooled": score_referee_forecasts(
            all_rows,
            forecasts,
            flagged_exposure,
            channels=SENSITIVITY_CHANNELS,
            folds=("gold_pooled",),
            draws=args.bootstrap_draws,
            seed=535,
        )
    }
    reset_multipliers = build_observed_multipliers(
        all_rows, observed_by_game, channels=SENSITIVITY_CHANNELS, season_reset=True
    )
    sensitivities["season_reset"] = {
        "scoring_gold_pooled": score_referee_forecasts(
            all_rows,
            forecasts,
            reset_multipliers,
            channels=SENSITIVITY_CHANNELS,
            folds=("gold_pooled",),
            draws=args.bootstrap_draws,
            seed=535,
        )
    }
    placebo_channels = (
        "shooting_foul_trips_per_fga",
        "ftr_ordinary",
        "tov_rate",
        "ft_conversion",
    )
    placebo_multipliers = build_placebo_multipliers(
        all_rows, observed_by_game, seed=args.placebo_seed, channels=placebo_channels
    )
    sensitivities["placebo_within_date_permutation"] = {
        "seed": args.placebo_seed,
        "scoring_gold_pooled": score_referee_forecasts(
            all_rows,
            forecasts,
            placebo_multipliers,
            channels=list(placebo_channels),
            folds=("gold_pooled",),
            draws=args.bootstrap_draws,
            seed=535,
        ),
    }
    phase_marks["scoring_seconds"] = time.monotonic() - scoring_started

    payload: dict[str, Any] = {
        "version": "m12-referee-issue-564-v1",
        "m12_events_version": EVENTS_VERSION,
        "time_basis": "retrospective_observed_date_proxy",
        "claim_scope": (
            "Postgame-only shrinkage diagnostic. Observed officials are retrospective; "
            "no pregame utility or referee-bias claim. Margin/total claims out of scope."
        ),
        "seasons_requested": args.seasons,
        "burn_in_season_start_year": 2020,
        "artifacts": artifacts,
        "cdn_coverage_by_season": cdn_coverage,
        "coverage_by_season": season_coverage(all_rows),
        "reconciliation_by_season": season_diagnostics,
        "forecasts_emitted": len(forecasts),
        "primary_config": {
            "k_fga_equivalent": PRIMARY_K,
            "sensitivity_ks": list(SENSITIVITY_KS),
            "sample_floor_games": SAMPLE_FLOOR_GAMES,
            "multiplier_clip": [0.75, 1.33],
            "aggregation_primary": "geometric_mean_of_member_ratios_over_league",
            "bootstrap_draws": args.bootstrap_draws,
            "bootstrap_seed": 535,
        },
        "scoring_primary": primary_scoring,
        "falsification_gate": gate,
        "sensitivities": sensitivities,
        "pregame_segment": pregame_seg,
        "runtime_seconds": {
            **phase_marks,
            "total_seconds": time.monotonic() - started,
        },
        "gaps": {
            "witnessed_pregame_receipts": 0,
            "margin_total_claims": "unsupported_in_m12_events_out_of_scope",
            "official_identity_crosswalk": "unresolved_no_pinned_name_crosswalk",
            "anomaly_ids_gt_10m": "flagged_never_rejected_or_renamed",
        },
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    for channel in ("shooting_foul_trips_per_fga", "ftr_ordinary"):
        item = primary_scoring["folds"]["gold_pooled"]["channels"][channel]
        print(
            f"gold_pooled {channel}: rows={item['rows_scored']} "
            f"delta_mae={item['paired_delta_mae']:+.6f} week_ci={item['paired_delta_mae_week_ci95']} "
            f"delta_nll={item['paired_delta_nll_per_trial']:+.6f} "
            f"nll_week_ci={item['paired_delta_nll_week_ci95']}"
        )
    print(
        f"gate: retrospective_gate_passed={gate['retrospective_gate_passed']} "
        f"operational_decision={gate['operational_decision']}"
    )
    print(f"wrote {args.output} in {payload['runtime_seconds']['total_seconds']:.1f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
