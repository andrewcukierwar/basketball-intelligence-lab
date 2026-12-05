"""2025–26 silver-tier daily on-court Expected Impact replay (#166, ADR-0051).

Retrospective development comparison (``development_exposed``; preserves #42's box-only
confirmatory verdict unchanged). Reuses the frozen #30 SPM fit, #36 W2 penalties, and #39
minutes/pace/calibration/team-ridge settings to isolate the effect of daily 2025–26 on-court
RAPM refreshes against stale on-court box-only EI and the daily team ridge baseline.
"""

from __future__ import annotations

import argparse
import json
import time
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.features.box import Appearance
from bil.features.box_build import load_appearances
from bil.models.expected_impact import (
    SPM_MANIFEST,
    SPM_RUN,
    WINDOW,
    fit_informed,
    predict_informed,
    prepare,
    spm_fit,
)
from bil.models.expected_impact_outer import ADDENDUM, outer_logs
from bil.models.expected_impact_outer import parse_config as parse_addendum
from bil.models.rapm.baseline import _peak_memory_mib
from bil.models.rapm.context_ablation import (
    CONTEXT_SQL,
    TIMING_SQL,
    period_start_ms,
    register,
)
from bil.models.rapm.multiseason import (
    ROW_SQL,
    SEASON_PINS,
    Analysis,
    Scenario,
    SeasonLoad,
    SeasonPin,
    _count,
    assemble,
    build_matrix,
    load_season,
    paired_delta,
    predict,
    verify_pilot,
    verify_row_set,
    week_clusters,
)
from bil.models.refresh_cadence import Refresh, _box_only, _published_games, _snapshot, latest
from bil.models.spm_build import LOG_PINS, checked_file, checked_logs, read_json
from bil.models.team_outcomes import (
    BoxIndex,
    Game,
    metrics,
    normal_cdf,
    paired,
    project_minutes,
    ridge_team_ratings,
    team_games,
    team_net,
)

FloatArray = NDArray[np.float64]

VERSION = "issue-166-silver-replay-v1"
SILVER_2025_PIN = SeasonPin(
    label="2025-26",
    row_manifest_sha256="93ea5e2e4fc69d4d06d2e1f67f84e7f60b157823e2e5d89d810b66b26885b527",
    pilot_build="issue-166-silver-v1",
    pilot_manifest_sha256="93ebe4d0be27e0a3b093494dec5d67ecff02b49e233ce76da7727f3824a1bae5",
    row_set="issue-166-silver-v1-rows",
)
LOG_SEASONS = (2019, 2020, 2021, 2022, 2023, 2024, 2025)
TARGET_SEASON = 2025


def _load_silver_season(
    processed: Path,
    season: int,
    pin: SeasonPin,
    temp: Path,
    *,
    include_stream_revision: bool = False,
) -> SeasonLoad:
    """Verify and load an ADR-0051 silver modern season without relaxing multiseason's guard."""
    row_dir = processed / pin.label / pin.row_set
    pilot_dir = processed / pin.label / pin.pilot_build
    manifest = verify_row_set(row_dir, season, pin)
    digests = verify_pilot(pilot_dir, pin, manifest)
    conn = duckdb.connect()
    conn.execute(f"SET temp_directory = '{str(temp).replace(chr(39), chr(39) * 2)}'")
    register(conn, row_dir, pilot_dir)
    for table in ("game", "model_row"):
        years = {
            r[0] for r in conn.execute(f"SELECT DISTINCT season_start_year FROM {table}").fetchall()
        }
        if years != {season}:
            raise ValueError(f"{pin.label} {table} has seasons {years}")
    if conn.execute("SELECT count(*) FROM model_row WHERE weight <> 1.0").fetchone() != (0,):
        raise ValueError("model rows must have unit weight (ADR-0013)")
    conn.execute(f"CREATE OR REPLACE TEMP TABLE context AS {CONTEXT_SQL}")
    conn.execute(
        "CREATE OR REPLACE TEMP VIEW game_latest AS SELECT game_id, home_team_id, away_team_id "
        "FROM game QUALIFY row_number() OVER (PARTITION BY game_id ORDER BY revision DESC) = 1"
    )
    audit = {name: _count(conn, sql) for name, sql in TIMING_SQL.items()}
    if audit["own_points_sequenced_before_start"] or audit["event_and_allocation_scores_disagree"]:
        raise ValueError(f"{pin.label} pre-possession covariates fail the timing audit: {audit}")
    players = ", ".join(
        f"CAST(c.{side}_player_ids[{i}] AS BIGINT) AS {side[0]}{i}"
        for side in ("offense", "defense")
        for i in range(1, 6)
    )
    query = ROW_SQL.format(
        players=players,
        stream_revision="c.stream_revision, " if include_stream_revision else "",
        game_revision="",
        outcome="c.model_points, ",
    )
    data = conn.execute(query).fetchnumpy()
    if np.any(data["off_n"] != 5) or np.any(data["def_n"] != 5):
        raise ValueError("every model row needs five players on each side")
    period = np.asarray(data["period"], dtype=np.int64)
    elapsed = np.asarray(data["elapsed_before_ms"], dtype=np.float64)
    audit["prior_clock_before_period_start_clamped"] = int(
        np.sum(elapsed < period_start_ms(period))
    )
    audit["possessions_without_prior_event"] = int(np.sum(data["no_prior"]))
    reconciliation = str(row_dir / "game_reconciliation.parquet").replace("'", "''")
    coverage_rows = conn.execute(
        f"SELECT season_type, count(*), count(*) FILTER (accepted), "
        f"count(*) FILTER (NOT accepted), sum(eligible) FILTER (accepted) "
        f"FROM read_parquet('{reconciliation}') GROUP BY 1 ORDER BY 1"
    ).fetchall()
    coverage = {
        r[0]: {
            "games_in_reconciliation": int(r[1]),
            "games_accepted": int(r[2]),
            "games_quarantined_not_scored": int(r[3]),
            "eligible_possessions": int(r[4] or 0),
        }
        for r in coverage_rows
    }
    no_livedata = {
        r[0]
        for r in conn.execute(
            f"SELECT game_id FROM read_parquet('{reconciliation}') "
            "WHERE accepted AND list_contains(strata, 'no_livedata')"
        ).fetchall()
    }
    conn.close()
    return SeasonLoad(season, pin, manifest, digests, audit, coverage, data, no_livedata)


def _load_2025_logs(raw: Path) -> tuple[list[Appearance], list[Game]]:
    snap = raw / "2025-26" / "issue-133-r3-v1"
    with duckdb.connect() as conn:
        appearances, _ = load_appearances(conn, snap, season_start_year=TARGET_SEASON)
    games, _ = team_games(snap, TARGET_SEASON)
    return appearances, games


def _score_subset(
    games: Sequence[Game],
    preds: Mapping[str, tuple[FloatArray, FloatArray]],
    mask: NDArray[np.bool_],
) -> dict[str, Any]:
    idx = np.flatnonzero(mask)
    sub_games = [games[int(i)] for i in idx]
    margin = np.asarray([g.margin for g in sub_games], dtype=np.float64)
    weeks = week_clusters(np.asarray([g.day.toordinal() for g in sub_games], dtype=np.int64))
    arm_scores: dict[str, Any] = {}
    for name, (m_hat, p_hat) in preds.items():
        arm_scores[name] = metrics(margin, m_hat[idx], p_hat[idx])

    contrasts_spec = {
        "daily_on_court_vs_daily_box": ("ei_daily_on_court", "ei_daily_box"),
        "daily_on_court_vs_stale_opening": ("ei_daily_on_court", "ei_stale_opening"),
        "daily_on_court_vs_team_daily": ("ei_daily_on_court", "team_daily"),
        "daily_box_vs_team_daily": ("ei_daily_box", "team_daily"),
        "stale_opening_vs_team_daily": ("ei_stale_opening", "team_daily"),
        "daily_on_court_vs_hca": ("ei_daily_on_court", "hca"),
    }
    game_ids = np.arange(idx.size, dtype=np.int64)
    clusters = {"game": game_ids, "week": weeks}
    contrasts: dict[str, Any] = {}
    for label, (a, b) in contrasts_spec.items():
        contrasts[label] = paired(
            margin,
            (preds[a][0][idx], preds[a][1][idx]),
            (preds[b][0][idx], preds[b][1][idx]),
            clusters,
        )
    return {
        "games": int(idx.size),
        "weeks": int(np.unique(weeks).size),
        "arms": arm_scores,
        "contrasts": contrasts,
    }


def run_replay(raw: Path, processed: Path, output: Path) -> dict[str, Any]:
    started = time.perf_counter()
    output.mkdir(parents=True, exist_ok=True)

    addendum = parse_addendum(ADDENDUM.read_text(encoding="utf-8"))
    ei_config = addendum["models"]["ei"]
    penalties = (float(ei_config["offense_ridge"]), float(ei_config["defense_ridge"]))
    if ei_config["window"] != WINDOW.name:
        raise ValueError("frozen EI window mismatch")

    team_results, _ = _published_games(processed)
    calib = team_results["calibration"]
    pace = float(team_results["pace"])
    team_config = (
        float(team_results["selected_team_config"]["half_life"]),
        float(team_results["selected_team_config"]["ridge"]),
    )

    spm_dir = processed / "spm" / SPM_RUN
    checked_file(spm_dir / "manifest.json", SPM_MANIFEST)
    spm = spm_fit(
        read_json(checked_file(spm_dir / addendum["spm_fit"], addendum["spm_fit_sha256"]))
    )

    logs: dict[int, list[Appearance]] = {}
    all_games: list[Game] = []
    for season in LOG_SEASONS:
        if season in LOG_PINS:
            logs[season], _ = checked_logs(raw, season)
            directory = raw / SEASON_PINS[season].label / LOG_PINS[season][0]
            all_games.extend(team_games(directory, season)[0])
        elif season == TARGET_SEASON:
            logs[season], g25 = _load_2025_logs(raw)
            all_games.extend(g25)
        else:
            pin = addendum["box_logs"][str(season)]
            logs[season], _ = outer_logs(raw, season, pin)
            directory = raw / SEASON_PINS[season].label / pin["snapshot"]
            all_games.extend(team_games(directory, season)[0])

    index = BoxIndex.build(logs)
    teams = sorted({t for g in all_games for t in g.teams})
    scored_games = [
        g
        for g in all_games
        if g.season == TARGET_SEASON and g.home is not None and g.away is not None
    ]
    game_days = sorted({g.day for g in scored_games})
    opening = date(TARGET_SEASON, 10, 1)
    cutoffs = sorted({opening, *game_days})

    with TemporaryDirectory(prefix=".ei166-", dir=output) as sandbox:
        temp = Path(sandbox) / "duckdb_tmp"
        temp.mkdir()
        loads = [
            load_season(processed, 2023, (2023, 2024), temp, SEASON_PINS),
            load_season(processed, 2024, (2023, 2024), temp, SEASON_PINS),
            _load_silver_season(processed, TARGET_SEASON, SILVER_2025_PIN, temp),
        ]
        rows = assemble(loads)
        design = build_matrix(rows.offense, rows.defense)

    analysis = Analysis(rows, design, Scenario("primary", np.ones(len(rows), dtype=bool)), [], [])
    in_target = rows.season == TARGET_SEASON

    daily_refreshes: dict[date, Refresh] = {}
    daily_box_refreshes: dict[date, Refresh] = {}
    pred_poss: dict[str, FloatArray] = {
        "ei_daily_on_court": np.full(len(rows), np.nan),
        "ei_daily_box": np.full(len(rows), np.nan),
        "ei_stale_opening": np.full(len(rows), np.nan),
    }

    bounds = [*cutoffs[1:], None]
    opening_refresh: Refresh | None = None

    for cutoff, end in zip(cutoffs, bounds, strict=True):
        t0 = time.perf_counter()
        p = prepare(analysis, cutoff, spm, logs[TARGET_SEASON - 1], logs[TARGET_SEASON])

        scored_mask = in_target & (rows.day >= cutoff.toordinal())
        if end is not None:
            scored_mask &= rows.day < end.toordinal()
        scored = np.flatnonzero(scored_mask).astype(np.int64)

        fit = fit_informed(analysis, p, *penalties, f"daily_2025:{cutoff}")
        if scored.size:
            overlap = np.intersect1d(rows.game[p.index], rows.game[scored])
            if overlap.size:
                raise ValueError(f"leakage guard: {cutoff} overlapped {overlap.size} games")
            pred_poss["ei_daily_on_court"][scored] = predict_informed(analysis, p, fit, scored)[
                "ei"
            ]
        snap = _snapshot(p, fit, analysis, "daily_2025")
        ref = Refresh(p, fit, snap, time.perf_counter() - t0)
        daily_refreshes[cutoff] = ref
        if opening_refresh is None:
            opening_refresh = ref

        # Daily box prior with on-court deviation frozen at Oct 1, 2025
        box_snap, box_fit = _box_only(p, opening_refresh, analysis)
        daily_box_refreshes[cutoff] = Refresh(p, box_fit, box_snap, 0.0)
        if scored.size:
            b = opening_refresh.prepared
            pred_poss["ei_daily_box"][scored] = (
                predict(box_fit, analysis.design, scored)
                + rows.context[scored] @ b.gamma
                + p.offset[scored]
            )
            pred_poss["ei_stale_opening"][scored] = (
                predict(opening_refresh.fit, analysis.design, scored)
                + rows.context[scored] @ b.gamma
                + b.offset[scored]
            )

    assert opening_refresh is not None

    # Score possession MSE on 2025-26 regular season
    reg_poss_mask = in_target & (~rows.playoff) & np.isfinite(pred_poss["ei_daily_on_court"])
    reg_idx = np.flatnonzero(reg_poss_mask)
    y_reg = rows.y[reg_idx]
    game_clusters = rows.game[reg_idx]
    poss_results = {
        "regular_possessions": int(reg_idx.size),
        "regular_games_in_rows": int(np.unique(game_clusters).size),
        "mse": {
            k: float(np.mean((y_reg - pred_poss[k][reg_idx]) ** 2))
            for k in ("ei_daily_on_court", "ei_daily_box", "ei_stale_opening")
        },
        "deltas": {
            "daily_on_court_minus_daily_box": paired_delta(
                y_reg,
                pred_poss["ei_daily_on_court"][reg_idx],
                pred_poss["ei_daily_box"][reg_idx],
                {"game": game_clusters},
            ),
            "daily_on_court_minus_stale_opening": paired_delta(
                y_reg,
                pred_poss["ei_daily_on_court"][reg_idx],
                pred_poss["ei_stale_opening"][reg_idx],
                {"game": game_clusters},
            ),
        },
    }

    # Team-game forecasts
    raw_preds: dict[str, list[float]] = {
        "ei_daily_on_court": [],
        "ei_daily_box": [],
        "ei_stale_opening": [],
        "team_daily": [],
        "hca": [],
    }
    team_fits: dict[date, dict[str, float]] = {}
    for g in scored_games:
        assert g.home is not None and g.away is not None
        home = project_minutes(index, g.season, g.home, g.day)
        away = project_minutes(index, g.season, g.away, g.day)
        day = latest(cutoffs, g.day)

        for name, snap in (
            ("ei_daily_on_court", daily_refreshes[day].snapshot),
            ("ei_daily_box", daily_box_refreshes[day].snapshot),
            ("ei_stale_opening", opening_refresh.snapshot),
        ):
            (h, _), (a, _) = (team_net(p.minutes, snap) for p in (home, away))
            raw_preds[name].append((h - a) * pace / 100.0)

        if g.day not in team_fits:
            team_fits[g.day] = ridge_team_ratings(all_games, g.day, teams, *team_config)[1]
        raw_preds["team_daily"].append(team_fits[g.day][g.home] - team_fits[g.day][g.away])
        raw_preds["hca"].append(0.0)

    calibrated_preds: dict[str, tuple[FloatArray, FloatArray]] = {}
    for name, vals in raw_preds.items():
        arr = np.asarray(vals, dtype=np.float64)
        if name == "hca":
            c = calib["hca"]
            m = np.full(arr.shape, float(c["a"]), dtype=np.float64)
            calibrated_preds[name] = (m, normal_cdf(m / float(c["sigma"])))
        else:
            c = calib["ei" if name.startswith("ei_") else "team_rating"]
            m = float(c["a"]) + float(c["b"]) * arr
            calibrated_preds[name] = (m, normal_cdf(m / float(c["sigma"])))

    playoff_flags = np.asarray([g.playoff for g in scored_games], dtype=bool)
    results = {
        "version": VERSION,
        "provenance": "development_exposed (silver tier, ADR-0051; #42 verdict unchanged)",
        "silver_pin": {
            "pilot_build": SILVER_2025_PIN.pilot_build,
            "pilot_manifest_sha256": SILVER_2025_PIN.pilot_manifest_sha256,
            "row_set": SILVER_2025_PIN.row_set,
            "row_manifest_sha256": SILVER_2025_PIN.row_manifest_sha256,
        },
        "refreshes": len(cutoffs),
        "runtime_seconds": round(time.perf_counter() - started, 2),
        "peak_memory_mib": round(_peak_memory_mib(), 1),
        "possessions": poss_results,
        "regular_season": _score_subset(scored_games, calibrated_preds, ~playoff_flags),
        "playoffs": _score_subset(scored_games, calibrated_preds, playoff_flags),
    }

    (output / "results.json").write_text(
        json.dumps(results, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return results


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run #166 2025-26 silver daily on-court EI replay")
    parser.add_argument("raw", type=Path)
    parser.add_argument("processed", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args(argv)
    res = run_replay(args.raw, args.processed, args.output)
    reg = res["regular_season"]
    print(
        json.dumps(
            {
                "runtime_seconds": res["runtime_seconds"],
                "regular_games": reg["games"],
                "regular_possessions": res["possessions"]["regular_possessions"],
                "poss_delta_on_court_vs_box": res["possessions"]["deltas"][
                    "daily_on_court_minus_daily_box"
                ],
                "rmse": {k: round(v["margin_rmse"], 4) for k, v in reg["arms"].items()},
                "log_loss": {k: round(v["log_loss"], 5) for k, v in reg["arms"].items()},
                "daily_on_court_vs_team_daily": reg["contrasts"]["daily_on_court_vs_team_daily"],
                "daily_on_court_vs_daily_box": reg["contrasts"]["daily_on_court_vs_daily_box"],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
