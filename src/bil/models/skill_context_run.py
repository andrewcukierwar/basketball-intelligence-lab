"""Fit calibration context adjustments and freeze factorized daily #239 forecasts."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.data.pilot_sources import sha256_file, write_json
from bil.features.box import FEATURES, Appearance
from bil.features.box_build import load_appearances
from bil.features.skill_bundle import bundle_values, rows_digest
from bil.features.skill_context import Adjustment, inverse_link, link_values
from bil.features.skill_history import target_of
from bil.models.rapm.multiseason import REPO_ROOT
from bil.models.rapm.targets import verify_protocol
from bil.models.skill_age_era_baseline import SkillsReplay
from bil.models.skill_context_hist import (
    ARM_TERMS,
    ARMS,
    BUNDLE_MANIFEST_PIN,
    BUNDLE_RESULTS_PIN,
    CODES,
    MIN_CAL_APPEARANCES,
    OUTER_SEASONS,
    PROTOCOL,
    PROTOCOL_PIN,
    REGISTRATION_PIN,
    SEASON_FOLDS,
    SeasonContextState,
    eval_arm_delta,
    fit_arm_adjustment,
    load_pinned_bundles,
    load_schedule,
    verified_box_folders,
)

FloatArray = NDArray[np.float64]


def _league_rate(replay: SkillsReplay) -> FloatArray:
    return np.asarray(
        np.divide(
            replay.league[0],
            replay.league[1],
            out=np.full(len(FEATURES), np.nan, dtype=np.float64),
            where=replay.league[1] > 0,
        ),
        dtype=np.float64,
    )


def _season_run(
    season: int,
    stage: Path,
    db: duckdb.DuckDBPyConnection,
    folders: dict[int, Path],
    prior_apps: dict[int, list[Appearance]],
    bundles: dict[int, Any],
) -> dict[str, Any]:
    bundle = bundles[season]
    cal_start, eval_start, po_start, end_date = SEASON_FOLDS[season]
    audit = load_schedule(folders[season], season)

    # Prior 3 seasons history strictly before cal_start
    prior_rows: list[Appearance] = []
    for y in bundle.history_seasons:
        prior_rows.extend(prior_apps[y])
    replay = SkillsReplay(prior_rows, bundle, cal_start)

    # Group scoring-season schedule by played date
    sched_by_day: dict[date, list[Any]] = defaultdict(list)
    for g in audit.games:
        sched_by_day[g.game_date].append(g)

    # Filter official Eastern played dates BEFORE projecting calibration box rows (< eval_start)
    cal_apps, _ = load_appearances(db, folders[season], season_start_year=season, before=eval_start)
    cal_digest = rows_digest(cal_apps)
    cal_apps_by_day: dict[date, list[Appearance]] = defaultdict(list)
    for a in cal_apps:
        if not (cal_start <= a.game_date < eval_start):
            raise ValueError(f"calibration appearance {a.key} date {a.game_date} outside window")
        cal_apps_by_day[a.game_date].append(a)

    all_days = sorted(sched_by_day)
    cal_days = [d for d in all_days if d < eval_start]
    eval_days = [d for d in all_days if d >= eval_start]
    if not cal_days or not eval_days:
        raise ValueError(f"empty calibration or evaluation calendar for {season}")

    # Audited sample parity check against bundle_values on first calibration date (<= 1e-9)
    first_day = cal_days[0]
    sample_players = sorted(replay.played)[:25]
    ref_vals = bundle_values(prior_rows, bundle, first_day, sample_players).values
    got_vals = replay.values(first_day, sample_players)
    parity_gap = float(np.nanmax(np.abs(got_vals - ref_vals)))
    if not np.isfinite(parity_gap) or parity_gap > 1e-9:
        raise ValueError(f"SkillsReplay parity gap {parity_gap} exceeds 1e-9 for {season}")

    ctx_state = SeasonContextState(season)

    # Collect calibration rows strictly chronologically before eval_start
    cal_buf: dict[str, dict[str, list[float]]] = {code: defaultdict(list) for code in CODES}
    cal_row_count = 0
    for day in cal_days:
        day_sched = sched_by_day[day]
        day_apps = cal_apps_by_day.get(day, [])
        # Evaluate strictly-earlier context and agnostic baseline BEFORE ingesting day
        ctx_cols, _ = ctx_state.features_for_day(day, day_sched)
        sched_idx = {(g.game_id, g.team_id): i for i, g in enumerate(day_sched)}
        league = _league_rate(replay)
        if np.any(~np.isfinite(league)):
            raise ValueError(f"non-finite predate league rate on calibration date {day}")

        day_players = sorted({int(a.player_id) for a in day_apps})
        player_vals = (
            replay.values(day, day_players) if day_players else np.empty((0, len(FEATURES)))
        )
        p_idx = {pid: i for i, pid in enumerate(day_players)}

        for row in day_apps:
            if row.season_type != "regular":
                continue
            s_i = sched_idx[(row.game_id, row.team_id)]
            pi = p_idx[int(row.player_id)]
            cal_row_count += 1
            for f_i, feature in enumerate(FEATURES):
                num, den, status = target_of(feature, row)
                if status != "observed" or num is None or den is None:
                    continue
                exp = den / feature.scale
                base_val = float(player_vals[pi, f_i])
                if not np.isfinite(base_val):
                    base_val = float(league[f_i])
                buf = cal_buf[feature.code]
                buf["base"].append(base_val)
                buf["num"].append(float(num))
                buf["exp"].append(float(exp))
                cdict = ctx_cols[feature.code]
                for col_name in (
                    "opp",
                    "team",
                    "b2b",
                    "rest_days",
                    "trend",
                    "calendar",
                    "designation",
                    "designation_known",
                ):
                    buf[col_name].append(float(cdict[col_name][s_i]))

        # Advance both states only after day's calibration predictions are recorded
        replay.ingest(day_apps)
        ctx_state.ingest_day(day, day_sched, day_apps)

    # Fit all arms on calibration rows and freeze coefficients BEFORE eval_start
    fits: dict[str, dict[str, Adjustment]] = {code: {} for code in CODES}
    fit_summary: dict[str, Any] = {}
    for feature in FEATURES:
        code = feature.code
        buf = cal_buf[code]
        n_rows = len(buf["base"])
        if n_rows < MIN_CAL_APPEARANCES:
            raise ValueError(
                f"{season}/{code} has {n_rows} calibration rows (< {MIN_CAL_APPEARANCES})"
            )
        base_arr = np.asarray(buf["base"], dtype=np.float64)
        num_arr = np.asarray(buf["num"], dtype=np.float64)
        exp_arr = np.asarray(buf["exp"], dtype=np.float64)
        offset = link_values(feature, base_arr)
        cols = {
            k: np.asarray(buf[k], dtype=np.float64)
            for k in ("opp", "team", "b2b", "rest_days", "trend", "calendar", "designation")
        }
        desig_known = np.asarray(buf["designation_known"], dtype=np.float64) > 0.5
        fit_summary[code] = {"calibration_rows": n_rows, "arms": {}}
        for arm in ARMS:
            if arm == "agnostic":
                continue
            adj = fit_arm_adjustment(
                feature, ARM_TERMS[arm], cols, desig_known, offset, num_arr, exp_arr
            )
            if not adj.success or not np.isfinite(adj.beta0) or not np.all(np.isfinite(adj.beta)):
                raise RuntimeError(f"fit failed to converge for {season}/{code}/{arm}")
            fits[code][arm] = adj
            fit_summary[code]["arms"][arm] = asdict(adj)

    # Freeze factorized daily forecasts across evaluation + playoff dates (>= eval_start)
    folder = stage / str(season)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    day_entries: list[dict[str, Any]] = []
    for day in eval_days:
        day_sched = sched_by_day[day]
        # Strictly earlier player universe & predate league fallback -- zero day appearances read!
        players = np.array(sorted(replay.played), dtype=np.int64)
        base = replay.values(day, players.tolist())
        league = _league_rate(replay)
        if (
            np.any(~np.isfinite(base))
            or np.any(~np.isfinite(league))
            or (base < 0).any()
            or (league < 0).any()
        ):
            raise ValueError(f"invalid base/league forecast values on {season}/{day}")

        ctx_cols, ctx_meta = ctx_state.features_for_day(day, day_sched)
        if (
            ctx_meta["max_box_source_date"] is not None
            and date.fromisoformat(ctx_meta["max_box_source_date"]) >= day
        ):
            raise ValueError(f"box context source date >= {day}")
        if (
            ctx_meta["max_rest_source_date"] is not None
            and date.fromisoformat(ctx_meta["max_rest_source_date"]) >= day
        ):
            raise ValueError(f"rest context source date >= {day}")
        if replay.last_ingested is not None and replay.last_ingested >= day:
            raise ValueError(f"SkillsReplay source date >= {day}")

        m = len(day_sched)
        desig_known = np.array([g.designation_known for g in day_sched], dtype=np.bool_)
        desig_vals = np.array([g.designation for g in day_sched], dtype=np.float64)
        rest_known = ctx_cols[CODES[0]]["rest_known"] > 0.5
        delta = np.zeros((m, len(FEATURES), len(ARMS)), dtype=np.float64)
        for f_i, feature in enumerate(FEATURES):
            cdict = ctx_cols[feature.code]
            for a_i, arm in enumerate(ARMS):
                if arm == "agnostic":
                    continue
                d_vec = eval_arm_delta(fits[feature.code][arm], cdict, desig_known)
                if not np.isfinite(d_vec).all():
                    raise ValueError(f"non-finite delta on {season}/{day}/{feature.code}/{arm}")
                # Check inverse_link finiteness on league baseline
                chk = inverse_link(feature, link_values(feature, np.full(m, league[f_i])) + d_vec)
                if not np.isfinite(chk).all() or (chk < 0).any():
                    raise ValueError(
                        f"invalid reconstructed rate on {season}/{day}/{feature.code}/{arm}"
                    )
                delta[:, f_i, a_i] = d_vec

        out_path = folder / f"{day.isoformat()}.npz"
        np.savez_compressed(
            out_path,
            players=players,
            base=base,
            league=league,
            game_id=np.array([g.game_id for g in day_sched], dtype=str),
            team_id=np.array([g.team_id for g in day_sched], dtype=str),
            opp_team_id=np.array([g.opp_team_id for g in day_sched], dtype=str),
            season_type=np.array([g.season_type for g in day_sched], dtype=str),
            designation=desig_vals,
            designation_known=desig_known,
            rest_known=rest_known,
            delta=delta,
        )
        day_entries.append(
            {
                "date": day.isoformat(),
                "file": out_path.name,
                "sha256": sha256_file(out_path),
                "players": int(players.size),
                "team_games": m,
                "max_skills_source_date": replay.last_ingested.isoformat()
                if replay.last_ingested
                else None,
                **ctx_meta,
            }
        )

        # Open and ingest day's box appearances ONLY AFTER the day's forecast file is frozen/hashed.
        if day != eval_days[-1]:
            day_apps, _ = load_appearances(
                db,
                folders[season],
                season_start_year=season,
                since=day,
                before=day + timedelta(days=1),
            )
            replay.ingest(day_apps)
            ctx_state.ingest_day(day, day_sched, day_apps)

    return {
        "bundle_fit_id": bundle.fit_id,
        "bundle_fit_cutoff": bundle.fit_cutoff.isoformat(),
        "calibration_cutoff": eval_start.isoformat(),
        "calibration_rows_digest": cal_digest,
        "replay_parity_max_abs_gap": parity_gap,
        "schedule_audit": {
            "total_games": audit.total_games,
            "known_designation_games": audit.known_designation_games,
            "unknown_designation_games": audit.unknown_designation_games,
            "calibration_games": audit.calibration_games,
            "regular_eval_games": audit.regular_eval_games,
            "playoff_games": audit.playoff_games,
        },
        "calibration_appearance_rows": cal_row_count,
        "fits": fit_summary,
        "days": day_entries,
    }


def freeze_historical_context(data: Path, output: Path, protocol_pin: str = PROTOCOL_PIN) -> str:
    """Run #239 from a clean checkout and atomically publish factorized daily forecasts."""
    if output.exists():
        raise FileExistsError(output)
    protocol = verify_protocol(PROTOCOL, protocol_pin, REPO_ROOT)
    folders = verified_box_folders(data)
    bundles = load_pinned_bundles(data)

    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    started = perf_counter()
    with TemporaryDirectory(dir=output.parent) as temp, duckdb.connect() as db:
        stage = Path(temp) / "forecasts"
        stage.mkdir(mode=0o700)
        # Preload only pre-outer history seasons (2020-2022) before 2023-24 begins.
        prior_apps: dict[int, list[Appearance]] = {
            y: load_appearances(db, folders[y], season_start_year=y)[0] for y in (2020, 2021, 2022)
        }
        seasons_out: dict[str, Any] = {}
        for season in OUTER_SEASONS:
            if season == 2024:
                # 2023-24 is now fully frozen; load 2023-24 strictly before 2024-07-01 as prior.
                prior_apps[2023] = load_appearances(
                    db, folders[2023], season_start_year=2023, before=date(2024, 7, 1)
                )[0]
            seasons_out[str(season)] = _season_run(season, stage, db, folders, prior_apps, bundles)
        write_json(
            stage / "index.json",
            {
                "protocol": protocol,
                "registration_sha256": REGISTRATION_PIN,
                "bundle_manifest_sha256": BUNDLE_MANIFEST_PIN,
                "bundle_results_sha256": BUNDLE_RESULTS_PIN,
                "arms": list(ARMS),
                "codes": list(CODES),
                "seasons": seasons_out,
                "seconds": perf_counter() - started,
            },
        )
        stage.rename(output)
    return sha256_file(output / "index.json")
