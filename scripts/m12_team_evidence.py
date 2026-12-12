"""Reproduce the #556 team-score evidence on pinned private data.

Joins, on identical oriented regular-season keys: #553 ``predict_schedule``
pace arms, a #554 predictions CSV (``prior_season_box_team`` primary,
``prior_season_box_league`` named benchmark, ``combined`` chart alternative),
and #555 event forecasts (``.control`` primary, ``.candidate`` alternatives)
from ``m12_events_evidence.load_season`` for 2019..2025. Scores regulation
points against verified box totals (OT scaled by 48/duration, no-OT subset
reported separately) and writes one JSON outside the repository.

    ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
    export PYTHONPATH=src OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 MKL_NUM_THREADS=2
    OUT="${TMPDIR:-/tmp}/m12team556"; mkdir -p "$OUT"
    "$ROOT/.venv/bin/python" -m bil.models.m12_shooting --data-root "$ROOT/data" \
        --output "$OUT/shooting-evidence.json" \
        --predictions-output "$OUT/shooting-predictions.csv"
    "$ROOT/.venv/bin/python" scripts/m12_team_evidence.py --data-root "$ROOT/data" \
        --output "$OUT/team-evidence.json" \
        --shooting-predictions "$OUT/shooting-predictions.csv" \
        --shooting-predictions-sha256 "$SHOOTING_SHA256" \
        --teamline-output "$OUT/teamline-primary.csv"
"""

from __future__ import annotations

import os

os.environ.setdefault("OMP_NUM_THREADS", "2")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")
os.environ.setdefault("MKL_NUM_THREADS", "2")

import argparse
import csv
import hashlib
import json
import time
from collections import Counter
from pathlib import Path
from typing import Any

from bil.data.pace_four_factors import BoxTeamGame
from bil.evaluation.eligibility import eastern_origin
from bil.models.m12_events import forecast_rows
from bil.models.m12_pace import (
    EVAL_SEASONS,
    build_fixed_controls,
    load_verified_season_data,
    predict_schedule,
    shared_game_targets,
)
from bil.models.m12_team import (
    ARM_SPECS,
    EXPECTED_ORIENTED_EVAL_GAMES,
    VERSION,
    ActualGame,
    ScoredGame,
    ShootingRates,
    event_rates,
    event_rates_for_spec,
    expanding_direct_predictions,
    fixed_pace_for_season,
    game_from_parts,
    pre_dev_fixed_pace48,
    rates_from_parts,
    score_games,
)

try:  # Running as a script puts scripts/ on sys.path.
    from m12_events_evidence import load_season
except ImportError:  # pragma: no cover - package-style invocation
    from scripts.m12_events_evidence import load_season  # type: ignore[import-not-found]

EVENT_SEASONS = (2019, 2020, 2021, 2022, 2023, 2024, 2025)
TEAMLINE_FIELDS = (
    "game_id",
    "team_id",
    "opp_team_id",
    "season_start_year",
    "game_date",
    "cutoff_eastern_midnight",
    "is_home",
    "arm",
    "pace48",
    "three_share",
    "made_two_per_fga",
    "made_three_per_fga",
    "tov_per_possession",
    "ft_per_fga",
    "ft_conversion",
    "separate_trips_per_fga",
    "and_ones_per_fga",
    "continuation",
    "expected_possessions",
    "expected_turnovers",
    "expected_fga",
    "expected_three_attempts",
    "expected_made_twos",
    "expected_made_threes",
    "expected_free_throws",
    "expected_made_free_throws",
    "expected_separate_trips",
    "expected_and_ones",
    "expected_reboundable_misses",
    "expected_offensive_rebounds",
    "expected_points",
    "game_total_points",
    "game_margin_home_minus_away",
)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _validate_shooting_row(row: dict[str, str], game: Any, team_id: str, opp_id: str) -> None:
    expected_cutoff = eastern_origin(game.game_date).isoformat()
    checks = {
        "opp_team_id": opp_id,
        "season_start_year": str(game.season_start_year),
        "game_date": game.game_date.isoformat(),
        "cutoff_utc": expected_cutoff,
    }
    for field, expected in checks.items():
        if row.get(field) != expected:
            raise ValueError(
                f"#554 key mismatch {(game.game_id, team_id)} field {field}: "
                f"{row.get(field)!r} != {expected!r} (fail closed, no last-wins)"
            )


def _validate_event_forecast(forecast: Any, game: Any, team_id: str, opp_id: str) -> None:
    checks = {
        "opp_team_id": opp_id,
        "season_start_year": game.season_start_year,
        "game_date": game.game_date,
    }
    for field, expected in checks.items():
        if getattr(forecast, field) != expected:
            raise ValueError(
                f"#555 key mismatch {(game.game_id, team_id)} field {field}: "
                f"{getattr(forecast, field)!r} != {expected!r} (fail closed)"
            )


def _write_csv_atomic(path: Path, rows: list[dict[str, Any]], fields: tuple[str, ...]) -> None:
    tmp = path.with_name(path.name + ".tmp")
    if tmp.exists():
        raise FileExistsError(f"refusing to overwrite temp export: {tmp}")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with tmp.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(fields))
            writer.writeheader()
            writer.writerows(rows)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _write_text_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    if tmp.exists():
        raise FileExistsError(f"refusing to overwrite temp output: {tmp}")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _box_points(row: BoxTeamGame) -> int | None:
    if row.fgm is not None and row.fg3m is not None and row.ftm is not None:
        return 2 * (row.fgm - row.fg3m) + 3 * row.fg3m + row.ftm
    return row.pts


def _actual_games(
    scheduled: Any, boxes: list[BoxTeamGame]
) -> tuple[dict[str, ActualGame], Counter[str]]:
    box_by_key: dict[tuple[str, str], BoxTeamGame] = {}
    for row in boxes:
        key = (row.game_id, row.team_id)
        if key in box_by_key:
            raise ValueError(f"duplicate box key {key} (fail closed, no last-wins)")
        box_by_key[key] = row
    out: dict[str, ActualGame] = {}
    failures: Counter[str] = Counter()
    for game in scheduled:
        if game.home_team_id is None or game.away_team_id is None:
            failures["unoriented"] += 1
            continue
        home = box_by_key.get((game.game_id, game.home_team_id))
        away = box_by_key.get((game.game_id, game.away_team_id))
        if home is None or away is None:
            failures["missing_box_side"] += 1
            continue
        home_pts, away_pts = _box_points(home), _box_points(away)
        minutes_values = [m for m in (home.minutes, away.minutes) if m is not None]
        if home_pts is None or away_pts is None or not minutes_values:
            failures["missing_box_points_or_minutes"] += 1
            continue
        if game.game_id in out:
            raise ValueError(f"duplicate scheduled game {game.game_id} (fail closed)")
        out[game.game_id] = ActualGame(
            game_id=game.game_id,
            season_start_year=game.season_start_year,
            game_date=game.game_date,
            home_team_id=game.home_team_id,
            away_team_id=game.away_team_id,
            home_points_final=float(home_pts),
            away_points_final=float(away_pts),
            minutes=float(sum(minutes_values) / len(minutes_values)),
        )
    return out, failures


def _shooting_rates(row: dict[str, str], arm: str) -> ShootingRates:
    return ShootingRates(
        three_share=float(row[f"pred_3pa_share_{arm}"]),
        made_two_per_fga=float(row[f"made_two_rate_{arm}"]),
        made_three_per_fga=float(row[f"made_three_rate_{arm}"]),
    )


def run(args: argparse.Namespace) -> dict[str, Any]:
    started = time.perf_counter()
    data_root: Path = args.data_root.resolve()
    output: Path = args.output.resolve()
    shooting_path: Path = args.shooting_predictions.resolve()
    teamline_output: Path | None = (
        args.teamline_output.resolve() if args.teamline_output is not None else None
    )
    outputs = {output, shooting_path} | ({teamline_output} if teamline_output else set())
    if len(outputs) != len(
        {output, shooting_path} | ({teamline_output} if teamline_output else set())
    ):
        raise FileExistsError("evidence, shooting input and team-line outputs collide")
    if output.exists():
        raise FileExistsError(f"refusing to overwrite evidence: {output}")
    if teamline_output is not None and teamline_output.exists():
        raise FileExistsError(f"refusing to overwrite team-line export: {teamline_output}")
    if not shooting_path.exists():
        raise FileNotFoundError(f"#554 predictions CSV not found: {shooting_path}")
    # Pin the exact #554 replay externally: when an expected SHA-256 is
    # supplied (recorded from the upstream #554 run), fail closed on any
    # other bytes; the observed digest is always recorded in the evidence.
    shooting_sha256 = _sha256_file(shooting_path)
    if (
        args.shooting_predictions_sha256
        and args.shooting_predictions_sha256.lower() != shooting_sha256
    ):
        raise ValueError(
            f"#554 predictions SHA-256 {shooting_sha256} differs from pin "
            f"{args.shooting_predictions_sha256.lower()} (fail closed)"
        )

    loaded = load_verified_season_data(data_root)
    shared, target_accounting = shared_game_targets(loaded.targets, loaded.home_by_game_team)
    fixed_553 = build_fixed_controls(shared, loaded.boxes)
    pre_dev_fixed = pre_dev_fixed_pace48(shared)
    pace_predictions = predict_schedule(loaded.scheduled, shared, fixed_553, seasons=EVAL_SEASONS)
    pace_by_game: dict[str, Any] = {}
    for prediction in pace_predictions:
        if prediction.game_id in pace_by_game:
            raise ValueError(f"duplicate #553 pace prediction {prediction.game_id} (fail closed)")
        pace_by_game[prediction.game_id] = prediction

    oriented_eval = [
        g
        for g in loaded.scheduled
        if g.season_start_year in EVAL_SEASONS
        and g.home_team_id is not None
        and g.away_team_id is not None
    ]
    oriented_by_set: dict[str, int] = {}
    set_by_season = {
        2021: "development_2021_22",
        2022: "development_2022_23",
        2023: "gold_2023_24",
        2024: "gold_2024_25",
        2025: "silver_2025_26",
    }
    for game in oriented_eval:
        # Gold pooled is the union of the two gold seasons (counted below too).
        oriented_by_set[set_by_season[game.season_start_year]] = (
            oriented_by_set.get(set_by_season[game.season_start_year], 0) + 1
        )
    oriented_by_set["gold_pooled"] = oriented_by_set.get("gold_2023_24", 0) + oriented_by_set.get(
        "gold_2024_25", 0
    )

    actual_all, actual_failures = _actual_games(loaded.scheduled, loaded.boxes)
    direct_by_game = expanding_direct_predictions(list(actual_all.values()))

    # #554 keyed predictions (pregame CSV; actuals are never read from it).
    shooting_by_key: dict[tuple[str, str], dict[str, str]] = {}
    shooting_flag_counts: Counter[str] = Counter()
    with shooting_path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            key = (row["game_id"], row["team_id"])
            if key in shooting_by_key:
                raise ValueError(f"duplicate #554 key {key} (fail closed, no last-wins)")
            shooting_by_key[key] = row
            for flag in row.get("flags", "").split(";"):
                if flag:
                    shooting_flag_counts[flag] += 1

    # #555 forecasts for 2019..25 (history from 2019, per the predeclared plan).
    event_rows: list[Any] = []
    event_season_counts: dict[str, Any] = {}
    for year in EVENT_SEASONS:
        rows, diagnostics = load_season(data_root, year)
        event_rows.extend(rows)
        event_season_counts[str(year)] = {
            "rows": len(rows),
            "admitted": sum(1 for r in rows if r.admitted),
        }
        print(f"#555 {year}: {len(rows)} rows loaded", flush=True)
    event_forecasts = forecast_rows(event_rows)
    event_by_key: dict[tuple[str, str], Any] = {}
    for forecast in event_forecasts:
        key = (forecast.game_id, forecast.team_id)
        if key in event_by_key:
            raise ValueError(f"duplicate #555 key {key} (fail closed, no last-wins)")
        event_by_key[key] = forecast
    event_mode_counts: Counter[str] = Counter()
    for forecast in event_forecasts:
        if forecast.season_start_year in EVAL_SEASONS:
            for channel in forecast.channels:
                event_mode_counts[f"{channel.channel}:control:{channel.control_mode}"] += 1
                event_mode_counts[f"{channel.channel}:candidate:{channel.candidate_mode}"] += 1

    failures: Counter[str] = Counter()
    scored: list[ScoredGame] = []
    direct_fallbacks = Counter[str]()
    arm_predicted_counts: Counter[str] = Counter()
    primary_store: dict[str, dict[str, Any]] = {}
    for game in sorted(oriented_eval, key=lambda g: (g.game_date, g.game_id)):
        pace_pred = pace_by_game.get(game.game_id)
        actual = actual_all.get(game.game_id)
        if pace_pred is None:
            failures["missing_pace_prediction"] += 1
            continue
        if (
            pace_pred.game_date != game.game_date
            or pace_pred.season_start_year != game.season_start_year
            or pace_pred.home_team_id != game.home_team_id
            or pace_pred.away_team_id != game.away_team_id
        ):
            raise ValueError(f"#553 pace key mismatch for {game.game_id} (fail closed)")
        if actual is None:
            # Pregame predictions/export are still built; only scoring skips.
            failures["missing_box_actual"] += 1
        home_id, away_id = game.home_team_id, game.away_team_id
        assert home_id is not None and away_id is not None
        home_shooting_row = shooting_by_key.get((game.game_id, home_id))
        away_shooting_row = shooting_by_key.get((game.game_id, away_id))
        home_event = event_by_key.get((game.game_id, home_id))
        away_event = event_by_key.get((game.game_id, away_id))
        if home_shooting_row is not None:
            _validate_shooting_row(home_shooting_row, game, home_id, away_id)
        if away_shooting_row is not None:
            _validate_shooting_row(away_shooting_row, game, away_id, home_id)
        if home_event is not None:
            _validate_event_forecast(home_event, game, home_id, away_id)
        if away_event is not None:
            _validate_event_forecast(away_event, game, away_id, home_id)
        if home_shooting_row is None or away_shooting_row is None:
            failures["missing_shooting_row"] += 1
        if home_event is None or away_event is None:
            failures["missing_event_forecast"] += 1
        predictions: dict[str, tuple[float, float]] = {}
        primary_three_share: float | None = None
        if (
            home_shooting_row is not None
            and away_shooting_row is not None
            and home_event is not None
            and away_event is not None
        ):
            fixed_pace = fixed_pace_for_season(
                game.season_start_year, pre_dev_fixed, fixed_553.pace48_true_refit
            )
            pace_values = {
                "rolling": pace_pred.pace_by_arm["rolling_team"],
                "candidate": pace_pred.pace_by_arm["candidate"],
                "fixed": fixed_pace,
            }
            home_control = event_rates(home_event, "control")
            away_control = event_rates(away_event, "control")
            home_candidate = event_rates(home_event, "candidate")
            away_candidate = event_rates(away_event, "candidate")
            shooting_cache: dict[str, tuple[ShootingRates, ShootingRates]] = {}
            for spec in ARM_SPECS:
                if spec.shooting_arm not in shooting_cache:
                    try:
                        shooting_cache[spec.shooting_arm] = (
                            _shooting_rates(home_shooting_row, spec.shooting_arm),
                            _shooting_rates(away_shooting_row, spec.shooting_arm),
                        )
                    except (KeyError, ValueError) as exc:
                        failures[f"{spec.name}:shooting_parse:{exc}"] += 1
                        continue
                home_shooting, away_shooting = shooting_cache[spec.shooting_arm]
                if spec.name == "primary":
                    primary_three_share = 0.5 * (
                        home_shooting.three_share + away_shooting.three_share
                    )
                home_events_sel = event_rates_for_spec(spec, home_control, home_candidate)
                away_events_sel = event_rates_for_spec(spec, away_control, away_candidate)
                try:
                    line = game_from_parts(
                        pace_values[spec.pace_kind],
                        home_shooting,
                        away_shooting,
                        home_events_sel,
                        away_events_sel,
                    )
                except ValueError as exc:
                    # Incoherent component rates: reject this arm for this
                    # game, count it, never drop the key silently.
                    failures[f"{spec.name}:incoherent:{exc}"] += 1
                    continue
                predictions[spec.name] = (line.home.points, line.away.points)
                if spec.name == "primary":
                    primary_store[game.game_id] = {
                        "game": game,
                        "pace_pred": pace_pred,
                        "pace": pace_values[spec.pace_kind],
                        "home_rates": rates_from_parts(home_shooting, home_events_sel),
                        "away_rates": rates_from_parts(away_shooting, away_events_sel),
                        "line": line,
                    }
        direct = direct_by_game.get(game.game_id)
        if direct is not None:
            predictions["direct_ridge"] = (direct.home_points, direct.away_points)
            predictions["rolling_strength"] = (
                direct.rolling_home_points,
                direct.rolling_away_points,
            )
            if direct.fallback:
                direct_fallbacks[direct.fallback] += 1
        else:
            failures["missing_direct_prediction"] += 1
        for arm_name in predictions:
            arm_predicted_counts[arm_name] += 1
        if actual is not None:
            scored.append(
                ScoredGame(
                    game_id=game.game_id,
                    season_start_year=game.season_start_year,
                    game_date=game.game_date,
                    actual=actual,
                    predictions=predictions,
                    pace_primary=pace_pred.pace_by_arm["rolling_team"],
                    three_share_primary=primary_three_share,
                )
            )

    # Pregame-only primary team-line export for downstream #558/#559: keys,
    # dates, pace, every rate/factor fed to the count core and the expected
    # counts it reconciles. No realized points, minutes, OT or actual rates.
    export_rows: list[dict[str, Any]] = []
    for game_id in sorted(
        primary_store, key=lambda gid: (primary_store[gid]["game"].game_date, gid)
    ):
        stored = primary_store[game_id]
        game = stored["game"]
        line = stored["line"]
        for is_home, team_line, rates in (
            (1, line.home, stored["home_rates"]),
            (0, line.away, stored["away_rates"]),
        ):
            team_id = game.home_team_id if is_home else game.away_team_id
            opp_id = game.away_team_id if is_home else game.home_team_id
            export_rows.append(
                {
                    "game_id": game.game_id,
                    "team_id": team_id,
                    "opp_team_id": opp_id,
                    "season_start_year": game.season_start_year,
                    "game_date": game.game_date.isoformat(),
                    "cutoff_eastern_midnight": stored["pace_pred"].cutoff_eastern_midnight,
                    "is_home": is_home,
                    "arm": "primary",
                    "pace48": stored["pace"],
                    "three_share": rates.three_share,
                    "made_two_per_fga": rates.made_two_per_fga,
                    "made_three_per_fga": rates.made_three_per_fga,
                    "tov_per_possession": rates.turnovers_per_possession,
                    "ft_per_fga": rates.free_throws_per_fga,
                    "ft_conversion": rates.ft_conversion,
                    "separate_trips_per_fga": rates.separate_trips_per_fga,
                    "and_ones_per_fga": rates.and_ones_per_fga,
                    "continuation": rates.continuation,
                    "expected_possessions": team_line.possessions,
                    "expected_turnovers": team_line.turnovers,
                    "expected_fga": team_line.fga,
                    "expected_three_attempts": team_line.three_attempts,
                    "expected_made_twos": team_line.made_twos,
                    "expected_made_threes": team_line.made_threes,
                    "expected_free_throws": team_line.free_throws,
                    "expected_made_free_throws": team_line.made_free_throws,
                    "expected_separate_trips": team_line.separate_trips,
                    "expected_and_ones": team_line.and_ones,
                    "expected_reboundable_misses": team_line.reboundable_misses,
                    "expected_offensive_rebounds": team_line.offensive_rebounds,
                    "expected_points": team_line.points,
                    "game_total_points": line.total,
                    "game_margin_home_minus_away": line.margin,
                }
            )
    export_keys = [(r["game_id"], r["team_id"]) for r in export_rows]
    if len(export_keys) != len(set(export_keys)):
        raise ValueError("duplicate keys in team-line export (fail closed, no output)")
    if len(export_rows) != 2 * len(primary_store):
        raise ValueError("team-line export row count mismatch (fail closed, no output)")

    scored_result = score_games(
        scored,
        oriented_by_set=oriented_by_set,
        bootstrap_draws=args.bootstrap_draws,
    )
    payload: dict[str, Any] = {
        "version": VERSION,
        "evidence_class": (
            "retrospective exploratory development evidence on pinned artifacts; "
            "predeclared primary fixed before combined scoring; no adoption claim"
        ),
        "config": {
            "primary": "rolling_team pace + prior_season_box_team shooting + #555 control events",
            "named_benchmark": (
                "shooting_prior_league arm (#554 prior-season league shooting), "
                "explicitly compared with the predeclared prior-season team primary"
            ),
            "arms": [spec.name for spec in ARM_SPECS] + ["rolling_strength", "direct_ridge"],
            "fixed_pace": {
                "pre_dev_2019_2020": pre_dev_fixed,
                "refit_553_dev": fixed_553.pace48_true_refit,
                "rule": "2021/22 use pre-dev fit; 2023+ use #553 per48 refit",
            },
            "direct_ridge_lambda": 10.0,
            "bootstrap_draws": args.bootstrap_draws,
            "bootstrap_seed": 535,
            "shooting_predictions_csv": str(shooting_path),
            "shooting_predictions_sha256": shooting_sha256,
            "shooting_predictions_sha256_pin": args.shooting_predictions_sha256,
            "teamline_output": str(teamline_output) if teamline_output else None,
        },
        "input_counts": {
            "schedule_counts_all_seasons": loaded.schedule_counts,
            "oriented_eval_games": len(oriented_eval),
            "expected_oriented_eval_games": EXPECTED_ORIENTED_EVAL_GAMES,
            "pace_predictions_eval": len(pace_predictions),
            "shooting_rows": len(shooting_by_key),
            "shooting_flag_counts": dict(sorted(shooting_flag_counts.items())),
            "event_seasons": event_season_counts,
            "event_forecasts": len(event_forecasts),
            "actual_games_all_seasons_oriented": len(actual_all),
            "actual_failures": dict(sorted(actual_failures.items())),
            "target_accounting_eval_seasons": {
                str(y): target_accounting.get(str(y), {}) for y in EVAL_SEASONS
            },
        },
        "coverage": {
            "oriented_by_set": oriented_by_set,
            "actual_scored_games": len(scored),
            "direct_fallbacks": dict(sorted(direct_fallbacks.items())),
            "event_mode_counts_eval": dict(sorted(event_mode_counts.items())),
            "failures": dict(sorted(failures.items())),
        },
        "coverage_proof": {
            "expected_oriented_eval_games": EXPECTED_ORIENTED_EVAL_GAMES,
            "oriented_eval_games": len(oriented_eval),
            "oriented_equals_expected": len(oriented_eval) == EXPECTED_ORIENTED_EVAL_GAMES,
            "pace_predictions_eval": len(pace_predictions),
            "actual_scored_games": len(scored),
            "arm_predicted_games": dict(sorted(arm_predicted_counts.items())),
            "primary_export_games": len(primary_store),
            "primary_export_rows": len(export_rows),
            "primary_export_unique_team_keys": len(set(export_keys)),
            "teamline_fields": list(TEAMLINE_FIELDS),
            "matched_primary_direct_by_set": {
                set_name: entry["paired"]["direct_ridge_minus_primary"]["margin"].get("n_matched")
                for set_name, entry in scored_result["sets"].items()
            },
            "note": (
                "Every oriented eval key is accounted for above: predicted per arm, "
                "exported for the primary arm, scored where box actuals exist, or "
                "counted under an explicit failure reason. Structural mismatches "
                "(duplicates, wrong date/season/cutoff/teams, hash pin) abort "
                "before any output is written."
            ),
        },
        "results": scored_result,
        "runtime_seconds": round(time.perf_counter() - started, 1),
    }
    # Outputs are written only after every validation above has passed, each
    # via a sibling temp file replaced atomically (never a partial target).
    if teamline_output is not None:
        _write_csv_atomic(teamline_output, export_rows, TEAMLINE_FIELDS)
    _write_text_atomic(output, json.dumps(payload, indent=2, sort_keys=True) + "\n")
    for set_name, entry in scored_result["sets"].items():
        primary_margin = entry["arms"]["primary"]["margin"]["mae"]
        direct_margin = entry["arms"]["direct_ridge"]["margin"]["mae"]
        print(
            f"{set_name}: scored={entry['actual_scored_games']} "
            f"primary_margin_mae={primary_margin} direct_margin_mae={direct_margin}"
        )
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="evidence JSON (must not exist)")
    parser.add_argument(
        "--shooting-predictions",
        type=Path,
        required=True,
        help="#554 predictions CSV from --predictions-output (read-only input)",
    )
    parser.add_argument(
        "--shooting-predictions-sha256",
        default=None,
        help="expected SHA-256 of the #554 CSV (from the upstream #554 run); fail closed on mismatch",
    )
    parser.add_argument(
        "--teamline-output",
        type=Path,
        default=None,
        help="pregame-only primary team-line CSV for #558/#559 (must not exist)",
    )
    parser.add_argument("--bootstrap-draws", type=int, default=10_000)
    args = parser.parse_args()
    run(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
