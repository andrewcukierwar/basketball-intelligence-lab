"""Chronological M9 DARKO/DPM development selection & EPM head-to-head validation (#299, #300).

Replays development and previously inspected evaluation cohorts:
1. **Pre-2023 Development Selection (< 2023-07-01)**:
   - Fits no-aging Kalman parents up to each fold origin. The final outer parent comes from #298.
   - Evaluates Box DPM ``ridge``, ``gbdt``, and ``blend`` on chronological inner CV
     (2021-22 and 2022-23) against independent #28 multi-season RAPM targets.
   - Selects on-court temporal decay (``W2``, ``H180``, ``H365``, ``H730``) and ridge penalties
     strictly on pre-2023 possession MSE (2021-22 and 2022-23 blocks).
   - Fits pre-2023 team-margin calibration ``(a, b, sigma)`` for DARKO DPM on 2021-23 games.
2. **Outer Gold Benchmark (2023-24 & 2024-25, regular season)**:
   - Daily walk-forward refreshes for ``darko_dpm_daily``, ``darko_box_dpm``, frozen ``ei_daily``
     (#129/#226 incumbent), ``team_daily``, and ``hca`` on identical matched possessions & games.
3. **2025-26 Silver Benchmark (``development_exposed``, regular season)**:
   - Daily walk-forward refreshes on ADR-0051 silver 2025-26 possessions (#166 pin) matching
     ``ei_daily`` and ``team_daily``.
4. **DARKO vs. EPM & Uncertainty Diagnostics**:
   - Pearson/Spearman correlations (O/D/Total), top-25 overlap, rookie vs. veteran behavior,
     and uncertainty calibration (does higher mid-season ``dpm_total_std`` predict larger
     subsequent rating movement?).
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import time
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray
from scipy.stats import spearmanr  # type: ignore[import-untyped]

from bil.features.box import Appearance
from bil.features.box_build import load_appearances
from bil.models.darko.aging import load_birthdates
from bil.models.darko.dpm import (
    BoxDPMFit,
    DPMSnapshot,
    KalmanSkillTracker,
    ModelKind,
    build_box_dpm_features,
    fit_box_dpm,
    fit_dpm_as_of,
    predict_box_dpm,
    predict_dpm_possessions,
)
from bil.models.darko.kalman_skills import SkillSnapshot, StatKalmanParams, fit_kalman_params
from bil.models.darko.run_skills_benchmark import WARMUP_END
from bil.models.ei_2025_silver_replay import SILVER_2025_PIN, _load_silver_season
from bil.models.expected_impact import (
    SPM_MANIFEST,
    SPM_RUN,
    fit_informed,
    predict_informed,
    prepare,
    spm_fit,
)
from bil.models.expected_impact import (
    WINDOW as EI_WINDOW,
)
from bil.models.expected_impact_outer import ADDENDUM, outer_logs
from bil.models.expected_impact_outer import parse_config as parse_addendum
from bil.models.rapm.baseline import _peak_memory_mib
from bil.models.rapm.multiseason import (
    SEASON_PINS,
    TEMPORAL_BY_NAME,
    Analysis,
    Scenario,
    Temporal,
    assemble,
    build_matrix,
    load_season,
    paired_delta,
    season_blocks,
    week_clusters,
)
from bil.models.refresh_cadence import _published_games, _snapshot, latest
from bil.models.spm import MIN_POSSESSIONS
from bil.models.spm_build import LOG_PINS, checked_file, checked_logs, read_json
from bil.models.team_outcomes import (
    BoxIndex,
    Game,
    Snapshot,
    fit_calibration,
    metrics,
    normal_cdf,
    paired,
    project_minutes,
    ridge_team_ratings,
    team_games,
    team_net,
)

FloatArray = NDArray[np.float64]

VERSION = "m9-darko-dpm-validation-v2"
DEV_END = date(2023, 7, 1)
TARGETS_CSV = Path("data/processed/rapm_targets/issue-28-v1/targets.csv")
SKILLS_BENCH = Path("data/processed/darko/m9_skills_benchmark_v1.json")
AGE_PARQUET = Path("data/processed/player-age-v2-2026-11-29/player_age.parquet")


def _load_kalman_params(path: Path) -> dict[str, StatKalmanParams]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if date.fromisoformat(raw["train_cutoff"]) != DEV_END:
        raise ValueError("unexpected final Kalman training cutoff")
    out: dict[str, StatKalmanParams] = {}
    for code, d in raw["params_no_age"].items():
        out[code] = StatKalmanParams(
            feature_code=str(d["feature_code"]),
            prior_mean=float(d["prior_mean"]),
            prior_var=float(d["prior_var"]),
            obs_var=float(d["obs_var"]),
            q_day=float(d["q_day"]),
            q_off=float(d["q_off"]),
            rho_off=float(d["rho_off"]),
            w_ref=float(d["w_ref"]),
        )
    return out


def _load_contiguous_targets(
    path: Path,
) -> dict[str, dict[tuple[int, int], tuple[float, float, float, float]]]:
    """Load ``origin -> {(season, player_id): (off, def, off_poss, def_poss)}``."""
    out: dict[str, dict[tuple[int, int], tuple[float, float, float, float]]] = defaultdict(dict)
    with path.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row["reference"] != "contiguous":
                continue
            off_p = float(row["offense_possessions"])
            def_p = float(row["defense_possessions"])
            if min(off_p, def_p) < MIN_POSSESSIONS:
                continue
            season = int(row["target_season"])
            pid = int(row["player_id"])
            out[row["origin"]][(season, pid)] = (
                float(row["offense"]),
                float(row["defense"]),
                off_p,
                def_p,
            )
    return dict(out)


def _load_all_logs_and_games(
    raw: Path, addendum: Mapping[str, Any]
) -> tuple[dict[int, list[Appearance]], list[Game]]:
    logs: dict[int, list[Appearance]] = {}
    games: list[Game] = []
    for season in (2018, 2019, 2020, 2021, 2022, 2023, 2024, 2025):
        if season in LOG_PINS:
            logs[season], _ = checked_logs(raw, season)
            directory = raw / SEASON_PINS[season].label / LOG_PINS[season][0]
            games.extend(team_games(directory, season)[0])
        elif season == 2025:
            snap = raw / "2025-26" / "issue-133-r3-v1"
            with duckdb.connect() as conn:
                logs[season], _ = load_appearances(conn, snap, season_start_year=2025)
            games.extend(team_games(snap, 2025)[0])
        else:
            pin = addendum["box_logs"][str(season)]
            logs[season], _ = outer_logs(raw, season, pin)
            directory = raw / SEASON_PINS[season].label / pin["snapshot"]
            games.extend(team_games(directory, season)[0])
    return logs, games


def _build_season_end_snapshots(
    logs: Mapping[int, Sequence[Appearance]],
    params: Mapping[str, StatKalmanParams],
    birthdates: Mapping[str, date],
    seasons: Sequence[int],
) -> dict[int, SkillSnapshot]:
    tracker = KalmanSkillTracker([a for s in seasons for a in logs[s]], params, birthdates)
    return {
        s: tracker.advance_to(max(a.game_date for a in logs[s]) + timedelta(days=1))
        for s in seasons
    }


BoxDataset = tuple[FloatArray, FloatArray, FloatArray, FloatArray, FloatArray, FloatArray]


@dataclass
class DevelopmentFold:
    cutoff: date
    last_game: date
    evaluation_origin: str
    params: dict[str, StatKalmanParams]
    train: BoxDataset
    validation: BoxDataset


def _development_folds(
    logs: Mapping[int, Sequence[Appearance]],
    targets: Mapping[str, Mapping[tuple[int, int], tuple[float, float, float, float]]],
    birthdates: Mapping[str, date],
) -> dict[int, DevelopmentFold]:
    folds = {}
    for season in (2021, 2022):
        earlier = tuple(range(2018, season))
        training = [a for s in earlier for a in logs[s]]
        last_game = max(a.game_date for a in training)
        cutoff = last_game + timedelta(days=1)
        if min(a.game_date for a in logs[season]) <= cutoff:
            raise ValueError("DARKO development seasons overlap")
        origin = f"contiguous@{cutoff}"
        params = fit_kalman_params(training, birthdates, score_after=WARMUP_END)
        snapshots = _build_season_end_snapshots(logs, params, birthdates, (*earlier, season))
        evaluation_origin = f"contiguous@{snapshots[season].cutoff}"
        folds[season] = DevelopmentFold(
            cutoff,
            last_game,
            evaluation_origin,
            params,
            _assemble_box_dataset(targets[origin], earlier, snapshots, params, birthdates),
            _assemble_box_dataset(
                targets[evaluation_origin], (season,), snapshots, params, birthdates
            ),
        )
    return folds


def _assemble_box_dataset(
    targets: Mapping[tuple[int, int], tuple[float, float, float, float]],
    seasons: Sequence[int],
    snaps: Mapping[int, SkillSnapshot],
    params: Mapping[str, StatKalmanParams],
    birthdates: Mapping[str, date],
) -> tuple[FloatArray, FloatArray, FloatArray, FloatArray, FloatArray, FloatArray]:
    xs, ratios, y_offs, y_defs, w_offs, w_defs = [], [], [], [], [], []
    for s in seasons:
        snap = snaps[s]
        eligible = sorted(pid for (ts, pid) in targets if ts == s and str(pid) in snap.means)
        if not eligible:
            continue
        x_s, r_s = build_box_dpm_features(snap, [str(p) for p in eligible], params, birthdates)
        xs.append(x_s)
        ratios.append(r_s)
        for p in eligible:
            o, d, wo, wd = targets[(s, p)]
            y_offs.append(o)
            y_defs.append(d)
            w_offs.append(wo)
            w_defs.append(wd)
    return (
        np.vstack(xs),
        np.concatenate(ratios),
        np.asarray(y_offs, dtype=np.float64),
        np.asarray(y_defs, dtype=np.float64),
        np.asarray(w_offs, dtype=np.float64),
        np.asarray(w_defs, dtype=np.float64),
    )


def _select_box_dpm_dev(
    folds: Mapping[int, DevelopmentFold],
    full_tr: BoxDataset,
) -> tuple[BoxDPMFit, dict[str, Any]]:
    """Select model family on fold-local features and refit on the full development panel."""
    candidates: list[tuple[str, ModelKind, dict[str, Any]]] = [
        ("ridge_a10", "ridge", {"ridge_alpha": 10.0}),
        ("ridge_a50", "ridge", {"ridge_alpha": 50.0}),
        ("ridge_a100", "ridge", {"ridge_alpha": 100.0}),
        ("ridge_a300", "ridge", {"ridge_alpha": 300.0}),
        ("ridge_a1000", "ridge", {"ridge_alpha": 1000.0}),
        (
            "gbdt_i40",
            "gbdt",
            {
                "gbdt_max_iter": 40,
                "gbdt_max_depth": 3,
                "gbdt_min_samples_leaf": 30,
                "gbdt_l2": 10.0,
            },
        ),
        (
            "gbdt_i80",
            "gbdt",
            {
                "gbdt_max_iter": 80,
                "gbdt_max_depth": 3,
                "gbdt_min_samples_leaf": 30,
                "gbdt_l2": 10.0,
            },
        ),
        (
            "gbdt_i150",
            "gbdt",
            {
                "gbdt_max_iter": 150,
                "gbdt_max_depth": 3,
                "gbdt_min_samples_leaf": 30,
                "gbdt_l2": 10.0,
            },
        ),
    ]

    cv_scores: dict[str, dict[str, float]] = {}

    def _eval_cand(kind: ModelKind, kw: dict[str, Any]) -> dict[str, float]:
        se_o, se_d, se_t, w_o_sum, w_d_sum = 0.0, 0.0, 0.0, 0.0, 0.0
        for fold in folds.values():
            tr, va, cutoff = fold.train, fold.validation, fold.cutoff
            fit = fit_box_dpm(
                tr[0],
                tr[2],
                tr[3],
                tr[4],
                tr[5],
                model_kind=kind,
                train_cutoff=cutoff,
                **kw,
            )
            po, pd, _, _ = predict_box_dpm(fit, va[0], va[1])
            se_o += float(np.sum(va[4] * (va[2] - po) ** 2))
            se_d += float(np.sum(va[5] * (va[3] - pd) ** 2))
            w_avg = 0.5 * (va[4] + va[5])
            se_t += float(np.sum(w_avg * ((va[2] + va[3]) - (po + pd)) ** 2))
            w_o_sum += float(np.sum(va[4]))
            w_d_sum += float(np.sum(va[5]))
        return {
            "off_rmse": round(math.sqrt(se_o / w_o_sum), 4),
            "def_rmse": round(math.sqrt(se_d / w_d_sum), 4),
            "total_rmse": round(math.sqrt(se_t / (0.5 * (w_o_sum + w_d_sum))), 4),
        }

    for name, kind, kw in candidates:
        cv_scores[name] = _eval_cand(kind, kw)

    best_ridge_name = min(
        (n for n, k, _ in candidates if k == "ridge"), key=lambda n: cv_scores[n]["total_rmse"]
    )
    best_gbdt_name = min(
        (n for n, k, _ in candidates if k == "gbdt"), key=lambda n: cv_scores[n]["total_rmse"]
    )
    best_ridge_kw = dict(next(kw for n, _, kw in candidates if n == best_ridge_name))
    best_gbdt_kw = dict(next(kw for n, _, kw in candidates if n == best_gbdt_name))
    blend_kw = {**best_ridge_kw, **best_gbdt_kw}
    cv_scores["blend_best"] = _eval_cand("blend", blend_kw)

    all_cands: list[tuple[str, ModelKind, dict[str, Any]]] = [
        (best_ridge_name, "ridge", best_ridge_kw),
        (best_gbdt_name, "gbdt", best_gbdt_kw),
        ("blend_best", "blend", blend_kw),
    ]
    winner_name, winner_kind, winner_kw = min(
        all_cands, key=lambda c: cv_scores[c[0]]["total_rmse"]
    )

    # Final pre-2023 refit on 2018-2022 (strictly < 2023-07-01).
    selected = fit_box_dpm(
        full_tr[0],
        full_tr[2],
        full_tr[3],
        full_tr[4],
        full_tr[5],
        model_kind=winner_kind,
        train_cutoff=DEV_END,
        **winner_kw,
    )
    summary = {
        "cv_candidates": cv_scores,
        "best_ridge": best_ridge_name,
        "best_gbdt": best_gbdt_name,
        "selected_name": winner_name,
        "selected_kind": winner_kind,
        "selected_hyperparams": winner_kw,
        "final_train_rows": selected.train_rows,
        "base_off_std": round(math.sqrt(selected.base_off_var), 4),
        "base_def_std": round(math.sqrt(selected.base_def_var), 4),
    }
    return selected, summary


def _dpm_to_team_snapshot(
    dpm_snap: DPMSnapshot,
    skill_snap: Any,
    box_fit: BoxDPMFit,
    kalman_params: Mapping[str, StatKalmanParams],
    birthdates: Mapping[str, date],
    *,
    box_only: bool = False,
    label: str = "darko",
) -> Snapshot:
    x_cold, r_cold = build_box_dpm_features(skill_snap, ["__cold__"], kalman_params, birthdates)
    co, cd, _, _ = predict_box_dpm(box_fit, x_cold, r_cold)
    cold_val = float(co[0] + cd[0])
    net_map = dpm_snap.to_box_net_map() if box_only else dpm_snap.to_net_map()
    return Snapshot(as_of=dpm_snap.cutoff, total=net_map, cold=cold_val, snapshot_id=label)


def _select_oncourt_and_calib_dev(
    processed: Path,
    all_apps: Sequence[Appearance],
    all_games: Sequence[Game],
    index: BoxIndex,
    folds: Mapping[int, DevelopmentFold],
    birthdates: Mapping[str, date],
    winner_kind: ModelKind,
    winner_kw: Mapping[str, Any],
    pace: float,
    temp: Path,
) -> tuple[Temporal, tuple[float, float], dict[str, Any]]:
    """Select on-court temporal decay + ridge penalties & team calibration strictly on 2021-23."""
    loads = [
        load_season(processed, s, (2018, 2019, 2020, 2021, 2022), temp, SEASON_PINS)
        for s in (2018, 2019, 2020, 2021, 2022)
    ]
    rows = assemble(loads)
    design = build_matrix(rows.offense, rows.defense)
    analysis = Analysis(rows, design, Scenario("primary", np.ones(len(rows), dtype=bool)), [], [])

    # Fit leak-free fold Box DPMs for 2021 (trained 2018-20) and 2022 (trained 2018-21).
    box_fits: dict[int, BoxDPMFit] = {}
    for s, fold in folds.items():
        tr = fold.train
        box_fits[s] = fit_box_dpm(
            tr[0],
            tr[2],
            tr[3],
            tr[4],
            tr[5],
            model_kind=winner_kind,
            train_cutoff=fold.cutoff,
            **winner_kw,
        )

    blocks = [
        b
        for s in (2021, 2022)
        for b in season_blocks(rows, s)
        if b.role == "regular" and b.scored.any()
    ]
    blocks.sort(key=lambda b: b.cutoff)

    trackers = {s: KalmanSkillTracker(all_apps, f.params, birthdates) for s, f in folds.items()}
    block_skills = {b.label: trackers[b.season].advance_to(b.cutoff) for b in blocks}

    temporals = [TEMPORAL_BY_NAME[n] for n in ("W2", "H180", "H365", "H730")]
    penalty_grid = ((4000.0, 8000.0), (6000.0, 12000.0), (8000.0, 16000.0), (12000.0, 24000.0))

    grid_results: dict[str, float] = {}
    best_key: tuple[Temporal, tuple[float, float]] | None = None
    best_mse = float("inf")
    best_snaps: dict[str, DPMSnapshot] = {}

    for temp_cfg in temporals:
        for pen in penalty_grid:
            se = 0.0
            n_tot = 0
            cur_snaps: dict[str, DPMSnapshot] = {}
            for b in blocks:
                scored = np.flatnonzero(b.scored).astype(np.int64)
                snap = fit_dpm_as_of(
                    analysis,
                    cutoff=b.cutoff,
                    skill_snapshot=block_skills[b.label],
                    box_fit=box_fits[b.season],
                    kalman_params=folds[b.season].params,
                    birthdates=birthdates,
                    temporal=temp_cfg,
                    offense_ridge=pen[0],
                    defense_ridge=pen[1],
                    label=f"dev_{temp_cfg.name}_{b.label}",
                )
                pred = predict_dpm_possessions(analysis, snap, scored, box_only=False)
                se += float(np.sum((rows.y[scored] - pred) ** 2))
                n_tot += int(scored.size)
                cur_snaps[b.label] = snap
            mse = se / n_tot
            grid_results[f"{temp_cfg.name}_{int(pen[0])}_{int(pen[1])}"] = round(mse, 4)
            if mse < best_mse:
                best_mse = mse
                best_key = (temp_cfg, pen)
                best_snaps = cur_snaps

    assert best_key is not None
    sel_temporal, sel_penalties = best_key

    # Fit OLS margin calibration (a, b, sigma) strictly on 2021-22 & 2022-23 regular games.
    dev_games = [
        g
        for g in all_games
        if g.season in (2021, 2022)
        and not g.playoff
        and g.home is not None
        and g.away is not None
        and g.margin is not None
    ]
    by_season_blocks: dict[int, dict[date, Snapshot]] = defaultdict(dict)
    for b in blocks:
        by_season_blocks[b.season][b.cutoff] = _dpm_to_team_snapshot(
            best_snaps[b.label],
            block_skills[b.label],
            box_fits[b.season],
            folds[b.season].params,
            birthdates,
            label=f"dev_{b.label}",
        )

    # Retain only one daily rating map at a time. The two heads use identical
    # games, projected minutes and pace, varying only the rating refresh cadence.
    day_trackers = {s: KalmanSkillTracker(all_apps, f.params, birthdates) for s, f in folds.items()}
    block_raw: list[float] = []
    daily_raw: list[float] = []
    margins: list[float] = []
    current_day = None
    for g in sorted(dev_games, key=lambda game: (game.day, game.game_id)):
        assert g.home is not None and g.away is not None and g.margin is not None
        if g.day != current_day:
            current_day = g.day
            skills = day_trackers[g.season].advance_to(g.day)
            params = folds[g.season].params
            # Analysis memoizes windows. Each daily window is used only on this date.
            day_analysis = Analysis(rows, design, analysis.scenario, [], [])
            snap = fit_dpm_as_of(
                day_analysis,
                cutoff=g.day,
                skill_snapshot=skills,
                box_fit=box_fits[g.season],
                kalman_params=params,
                birthdates=birthdates,
                temporal=sel_temporal,
                offense_ridge=sel_penalties[0],
                defense_ridge=sel_penalties[1],
            )
            daily = _dpm_to_team_snapshot(snap, skills, box_fits[g.season], params, birthdates)
        cuts = by_season_blocks[g.season]
        block = cuts[latest(sorted(cuts), g.day)]
        h = project_minutes(index, g.season, g.home, g.day)
        a = project_minutes(index, g.season, g.away, g.day)
        for raw, snapshot in ((block_raw, block), (daily_raw, daily)):
            raw.append(
                (team_net(h.minutes, snapshot)[0] - team_net(a.minutes, snapshot)[0]) * pace / 100
            )
        margins.append(g.margin)

    dev_summary = {
        "temporal_penalty_grid_mse": grid_results,
        "selected_temporal": sel_temporal.name,
        "selected_penalties": {
            "offense_ridge": sel_penalties[0],
            "defense_ridge": sel_penalties[1],
        },
        "best_dev_poss_mse": round(best_mse, 4),
        "dev_games": len(margins),
        "daily_calibration": fit_calibration(np.asarray(daily_raw), np.asarray(margins)),
        "block_calibration": fit_calibration(np.asarray(block_raw), np.asarray(margins)),
    }
    return sel_temporal, sel_penalties, dev_summary


def _run_period_benchmark(
    *,
    label: str,
    target_seasons: Sequence[int],
    analysis: Analysis,
    logs: Mapping[int, list[Appearance]],
    all_apps: Sequence[Appearance],
    all_games: Sequence[Game],
    index: BoxIndex,
    teams: Sequence[str],
    team_config: tuple[float, float],
    pace: float,
    ei_calib: Mapping[str, Any],
    darko_calib: Mapping[str, float],
    block_calib: Mapping[str, float],
    spm: Any,
    ei_penalties: tuple[float, float],
    box_fit: BoxDPMFit,
    kalman_params: Mapping[str, StatKalmanParams],
    birthdates: Mapping[str, date],
    darko_temporal: Temporal,
    darko_penalties: tuple[float, float],
    diag_dates: Sequence[date],
    capture: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """Run matched daily walk-forward benchmark for DARKO DPM vs frozen EPM & baselines.

    ``capture``, when given, receives the scored possessions' keys and predictions and the
    scored games' calibrated predictions under ``label``, so another model (#318) can be
    scored on exactly the same rows and games. It does not change any result."""
    t0 = time.perf_counter()
    rows = analysis.rows
    in_target = np.isin(rows.season, list(target_seasons))
    scored_games = [
        g
        for g in all_games
        if g.season in target_seasons
        and not g.playoff
        and g.home is not None
        and g.away is not None
    ]
    game_days = sorted({g.day for g in scored_games})
    openings = [date(s, 10, 1) for s in target_seasons]
    cutoffs = sorted({*openings, *game_days})
    bounds = [*cutoffs[1:], None]

    tracker = KalmanSkillTracker(all_apps, kalman_params, birthdates)

    pred_poss: dict[str, FloatArray] = {
        "darko_dpm_daily": np.full(len(rows), np.nan),
        "darko_box_dpm": np.full(len(rows), np.nan),
        "ei_daily": np.full(len(rows), np.nan),
    }
    darko_maps: dict[date, Snapshot] = {}
    darko_box_maps: dict[date, Snapshot] = {}
    ei_maps: dict[date, Snapshot] = {}

    diag_snaps: dict[str, dict[str, Any]] = {}
    diag_targets = set(diag_dates)

    for cutoff, end in zip(cutoffs, bounds, strict=True):
        # Determine which season this cutoff belongs to for EI's 2-season box log slice.
        cur_season = cutoff.year if cutoff.month >= 9 else cutoff.year - 1
        skill_snap = tracker.advance_to(cutoff)

        dpm_snap = fit_dpm_as_of(
            analysis,
            cutoff=cutoff,
            skill_snapshot=skill_snap,
            box_fit=box_fit,
            kalman_params=kalman_params,
            birthdates=birthdates,
            temporal=darko_temporal,
            offense_ridge=darko_penalties[0],
            defense_ridge=darko_penalties[1],
            label=f"darko_{label}:{cutoff}",
        )
        darko_maps[cutoff] = _dpm_to_team_snapshot(
            dpm_snap,
            skill_snap,
            box_fit,
            kalman_params,
            birthdates,
            box_only=False,
            label=f"darko_{label}:{cutoff}",
        )
        darko_box_maps[cutoff] = _dpm_to_team_snapshot(
            dpm_snap,
            skill_snap,
            box_fit,
            kalman_params,
            birthdates,
            box_only=True,
            label=f"darko_box_{label}:{cutoff}",
        )

        p_ei = prepare(analysis, cutoff, spm, logs[cur_season - 1], logs[cur_season])
        fit_ei = fit_informed(analysis, p_ei, *ei_penalties, f"ei_{label}:{cutoff}")
        ei_maps[cutoff] = _snapshot(p_ei, fit_ei, analysis, f"ei_{label}")

        scored_mask = in_target & (rows.day >= cutoff.toordinal())
        if end is not None:
            scored_mask &= rows.day < end.toordinal()
        scored = np.flatnonzero(scored_mask).astype(np.int64)
        if scored.size:
            overlap = np.intersect1d(rows.game[p_ei.index], rows.game[scored])
            if overlap.size:
                raise ValueError(f"leakage guard: {cutoff} overlapped {overlap.size} games")
            pred_poss["darko_dpm_daily"][scored] = predict_dpm_possessions(
                analysis, dpm_snap, scored, box_only=False
            )
            pred_poss["darko_box_dpm"][scored] = predict_dpm_possessions(
                analysis, dpm_snap, scored, box_only=True
            )
            pred_poss["ei_daily"][scored] = predict_informed(analysis, p_ei, fit_ei, scored)["ei"]

        # Capture diagnostic snapshot on/just after requested diagnostic dates.
        for dd in list(diag_targets):
            if cutoff >= dd:
                # Extract EI offense/defense per player for O/D correlation.
                m = analysis.design.size
                ei_off = p_ei.priors[:, 0].copy()
                ei_def = p_ei.priors[:, 1].copy()
                ei_off[:m] += fit_ei.effects[:m]
                ei_def[:m] += fit_ei.effects[m:]
                diag_snaps[dd.isoformat()] = {
                    "actual_cutoff": cutoff.isoformat(),
                    "dpm": dpm_snap,
                    "skill": skill_snap,
                    "ei_off": {
                        int(p): float(v) for p, v in zip(p_ei.player_ids, ei_off, strict=True)
                    },
                    "ei_def": {
                        int(p): float(v) for p, v in zip(p_ei.player_ids, ei_def, strict=True)
                    },
                    "ei_tot": {
                        int(p): float(o + d)
                        for p, o, d in zip(p_ei.player_ids, ei_off, ei_def, strict=True)
                    },
                }
                diag_targets.remove(dd)

    # Possession-level scoring on regular-season possessions.
    reg_mask = (
        in_target
        & (~rows.playoff)
        & np.isfinite(pred_poss["darko_dpm_daily"])
        & np.isfinite(pred_poss["ei_daily"])
    )
    reg_idx = np.flatnonzero(reg_mask)
    y_reg = rows.y[reg_idx]
    game_clusters = rows.game[reg_idx]
    poss_results = {
        "regular_possessions": int(reg_idx.size),
        "regular_games_in_rows": int(np.unique(game_clusters).size),
        "mse": {
            k: round(float(np.mean((y_reg - pred_poss[k][reg_idx]) ** 2)), 4)
            for k in ("darko_dpm_daily", "darko_box_dpm", "ei_daily")
        },
        "deltas": {
            "darko_dpm_minus_ei_daily": paired_delta(
                y_reg,
                pred_poss["darko_dpm_daily"][reg_idx],
                pred_poss["ei_daily"][reg_idx],
                {"game": game_clusters},
            ),
            "darko_dpm_minus_darko_box": paired_delta(
                y_reg,
                pred_poss["darko_dpm_daily"][reg_idx],
                pred_poss["darko_box_dpm"][reg_idx],
                {"game": game_clusters},
            ),
            "darko_box_minus_ei_daily": paired_delta(
                y_reg,
                pred_poss["darko_box_dpm"][reg_idx],
                pred_poss["ei_daily"][reg_idx],
                {"game": game_clusters},
            ),
        },
    }

    # Team-game scoring on matched regular-season games.
    raw_preds: dict[str, list[float]] = {
        "darko_dpm_daily": [],
        "darko_dpm_ei_calib": [],
        "darko_dpm_block_calib": [],
        "darko_box_dpm": [],
        "ei_daily": [],
        "team_daily": [],
        "hca": [],
    }
    team_fits: dict[date, dict[str, float]] = {}
    for g in scored_games:
        assert g.home is not None and g.away is not None
        home = project_minutes(index, g.season, g.home, g.day)
        away = project_minutes(index, g.season, g.away, g.day)
        day = latest(cutoffs, g.day)

        for name, snap_map in (
            ("darko_dpm_daily", darko_maps[day]),
            ("darko_dpm_ei_calib", darko_maps[day]),
            ("darko_dpm_block_calib", darko_maps[day]),
            ("darko_box_dpm", darko_box_maps[day]),
            ("ei_daily", ei_maps[day]),
        ):
            (h, _), (a, _) = (team_net(p.minutes, snap_map) for p in (home, away))
            raw_preds[name].append((h - a) * pace / 100.0)

        if g.day not in team_fits:
            team_fits[g.day] = ridge_team_ratings(all_games, g.day, teams, *team_config)[1]
        raw_preds["team_daily"].append(team_fits[g.day][g.home] - team_fits[g.day][g.away])
        raw_preds["hca"].append(0.0)

    calibrated: dict[str, tuple[FloatArray, FloatArray]] = {}
    for name, vals in raw_preds.items():
        arr = np.asarray(vals, dtype=np.float64)
        if name == "hca":
            c = ei_calib["hca"]
            m_hat = np.full(arr.shape, float(c["a"]), dtype=np.float64)
            calibrated[name] = (m_hat, normal_cdf(m_hat / float(c["sigma"])))
        elif name in ("darko_dpm_daily", "darko_box_dpm", "darko_dpm_block_calib"):
            head = block_calib if name == "darko_dpm_block_calib" else darko_calib
            m_hat = float(head["a"]) + float(head["b"]) * arr
            calibrated[name] = (m_hat, normal_cdf(m_hat / float(head["sigma"])))
        elif name in ("darko_dpm_ei_calib", "ei_daily"):
            c = ei_calib["ei"]
            m_hat = float(c["a"]) + float(c["b"]) * arr
            calibrated[name] = (m_hat, normal_cdf(m_hat / float(c["sigma"])))
        else:
            c = ei_calib["team_rating"]
            m_hat = float(c["a"]) + float(c["b"]) * arr
            calibrated[name] = (m_hat, normal_cdf(m_hat / float(c["sigma"])))

    margin = np.asarray([g.margin for g in scored_games], dtype=np.float64)
    weeks = week_clusters(np.asarray([g.day.toordinal() for g in scored_games], dtype=np.int64))
    clusters = {"game": np.arange(len(scored_games), dtype=np.int64), "week": weeks}
    arms = {k: metrics(margin, v[0], v[1]) for k, v in calibrated.items()}
    contrasts = {
        "darko_dpm_vs_ei_daily": paired(
            margin, calibrated["darko_dpm_daily"], calibrated["ei_daily"], clusters
        ),
        "darko_dpm_ei_calib_vs_ei_daily": paired(
            margin, calibrated["darko_dpm_ei_calib"], calibrated["ei_daily"], clusters
        ),
        "darko_dpm_vs_darko_box": paired(
            margin, calibrated["darko_dpm_daily"], calibrated["darko_box_dpm"], clusters
        ),
        "darko_dpm_vs_team_daily": paired(
            margin, calibrated["darko_dpm_daily"], calibrated["team_daily"], clusters
        ),
        "ei_daily_vs_team_daily": paired(
            margin, calibrated["ei_daily"], calibrated["team_daily"], clusters
        ),
        "darko_dpm_vs_hca": paired(
            margin, calibrated["darko_dpm_daily"], calibrated["hca"], clusters
        ),
    }

    for comparator in ("darko_dpm_block_calib", "darko_dpm_ei_calib"):
        contrasts[f"daily_head_minus_{comparator}"] = paired(
            margin, calibrated["darko_dpm_daily"], calibrated[comparator], clusters
        )

    if capture is not None:
        capture[label] = {
            "game_id": np.asarray([rows.game_ids[g] for g in rows.game[reg_idx]], dtype=str),
            "possession_seq": rows.possession_seq[reg_idx].copy(),
            "y": y_reg.copy(),
            "pred": {k: v[reg_idx].copy() for k, v in pred_poss.items()},
            "games": [g.game_id for g in scored_games],
            "game_days": [g.day for g in scored_games],
            "margin": margin.copy(),
            "calibrated": calibrated,
        }

    return (
        {
            "label": label,
            "target_seasons": list(target_seasons),
            "refreshes": len(cutoffs),
            "runtime_seconds": round(time.perf_counter() - t0, 2),
            "possessions": poss_results,
            "regular_season": {
                "games": len(scored_games),
                "weeks": int(np.unique(weeks).size),
                "arms": arms,
                "contrasts": contrasts,
            },
        },
        diag_snaps,
    )


def _compute_player_diagnostics(
    diag_snaps: Mapping[str, Mapping[str, Any]],
    uncertainty_pairs: Sequence[tuple[str, str]],
) -> dict[str, Any]:
    """Compute DARKO vs EPM player correlations, top-25 overlap, and uncertainty calibration."""
    comparisons: dict[str, Any] = {}
    for key, rec in diag_snaps.items():
        dpm: DPMSnapshot = rec["dpm"]
        skill = rec["skill"]
        ei_off: dict[int, float] = rec["ei_off"]
        ei_def: dict[int, float] = rec["ei_def"]
        ei_tot: dict[int, float] = rec["ei_tot"]

        d_off = {int(p): float(v) for p, v in zip(dpm.player_ids, dpm.offense, strict=True)}
        d_def = {int(p): float(v) for p, v in zip(dpm.player_ids, dpm.defense, strict=True)}
        d_tot = {int(p): float(v) for p, v in zip(dpm.player_ids, dpm.total, strict=True)}

        # Filter to active rotation players with >= 500 career minutes at snapshot.
        active = sorted(
            p for p in d_tot if p in ei_tot and skill.career_minutes.get(str(p), 0.0) >= 500.0
        )
        if len(active) < 30:
            continue

        def _corr(m1: Mapping[int, float], m2: Mapping[int, float]) -> dict[str, float]:
            a = np.asarray([m1[p] for p in active], dtype=np.float64)
            b = np.asarray([m2[p] for p in active], dtype=np.float64)
            return {
                "pearson": round(float(np.corrcoef(a, b)[0, 1]), 4),
                "spearman": round(float(spearmanr(a, b).statistic), 4),
                "mae": round(float(np.mean(np.abs(a - b))), 4),
            }

        top25_d = {p for p in sorted(active, key=lambda x: d_tot[x], reverse=True)[:25]}
        top25_e = {p for p in sorted(active, key=lambda x: ei_tot[x], reverse=True)[:25]}
        overlap = len(top25_d & top25_e)

        # Rookie/low-exposure (< 1500 career min) vs Veteran (>= 5000 career min) std check.
        low_exp = [
            float(dpm.total_std[i])
            for i, p in enumerate(dpm.player_ids)
            if int(p) in active and skill.career_minutes.get(str(int(p)), 0.0) < 1500.0
        ]
        vet_exp = [
            float(dpm.total_std[i])
            for i, p in enumerate(dpm.player_ids)
            if int(p) in active and skill.career_minutes.get(str(int(p)), 0.0) >= 5000.0
        ]

        comparisons[key] = {
            "actual_cutoff": rec["actual_cutoff"],
            "active_players": len(active),
            "offense": _corr(d_off, ei_off),
            "defense": _corr(d_def, ei_def),
            "total": _corr(d_tot, ei_tot),
            "top25_overlap": overlap,
            "top25_jaccard": round(overlap / len(top25_d | top25_e), 4),
            "mean_std_low_exp": round(float(np.mean(low_exp)), 4) if low_exp else None,
            "mean_std_veteran": round(float(np.mean(vet_exp)), 4) if vet_exp else None,
        }

    # Uncertainty calibration: does mid-season dpm_total_std predict subsequent rating shift?
    unc_calib: dict[str, Any] = {}
    for mid_key, end_key in uncertainty_pairs:
        if mid_key not in diag_snaps or end_key not in diag_snaps:
            continue
        mid_dpm: DPMSnapshot = diag_snaps[mid_key]["dpm"]
        end_dpm: DPMSnapshot = diag_snaps[end_key]["dpm"]
        mid_skill = diag_snaps[mid_key]["skill"]
        end_tot = {int(p): float(v) for p, v in zip(end_dpm.player_ids, end_dpm.total, strict=True)}
        stds, shifts = [], []
        for i, p in enumerate(mid_dpm.player_ids):
            pid = int(p)
            if pid in end_tot and mid_skill.career_minutes.get(str(pid), 0.0) >= 200.0:
                stds.append(float(mid_dpm.total_std[i]))
                shifts.append(abs(end_tot[pid] - float(mid_dpm.total[i])))
        if len(stds) >= 40:
            s_arr = np.asarray(stds, dtype=np.float64)
            d_arr = np.asarray(shifts, dtype=np.float64)
            qs = np.quantile(s_arr, [0.0, 0.25, 0.5, 0.75, 1.0])
            quartiles = []
            for q in range(4):
                lo, hi = qs[q], qs[q + 1]
                mask = (s_arr >= lo) & (s_arr <= hi if q == 3 else s_arr < hi)
                quartiles.append(
                    {
                        "quartile": q + 1,
                        "n": int(mask.sum()),
                        "mean_pred_std": round(float(np.mean(s_arr[mask])), 4),
                        "mean_abs_shift": round(float(np.mean(d_arr[mask])), 4),
                        "rms_shift": round(float(np.sqrt(np.mean(d_arr[mask] ** 2))), 4),
                    }
                )
            unc_calib[f"{mid_key}_to_{end_key}"] = {
                "players": len(stds),
                "spearman_std_vs_abs_shift": round(float(spearmanr(s_arr, d_arr).statistic), 4),
                "quartiles": quartiles,
            }

    return {"darko_vs_epm": comparisons, "uncertainty_calibration": unc_calib}


def run_validation(
    raw: Path, processed: Path, output_json: Path, capture: dict[str, Any] | None = None
) -> dict[str, Any]:
    started = time.perf_counter()
    output_json.parent.mkdir(parents=True, exist_ok=True)

    addendum = parse_addendum(ADDENDUM.read_text(encoding="utf-8"))
    ei_cfg = addendum["models"]["ei"]
    ei_penalties = (float(ei_cfg["offense_ridge"]), float(ei_cfg["defense_ridge"]))
    if ei_cfg["window"] != EI_WINDOW.name:
        raise ValueError("frozen EI window mismatch")

    team_results, _ = _published_games(processed)
    ei_calib = team_results["calibration"]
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

    skills_path, age_path, targets_path = (
        processed / p.relative_to("data/processed")
        for p in (SKILLS_BENCH, AGE_PARQUET, TARGETS_CSV)
    )
    kalman_params = _load_kalman_params(skills_path)
    birthdates = load_birthdates(age_path)
    targets_by_origin = _load_contiguous_targets(targets_path)

    logs, all_games = _load_all_logs_and_games(raw, addendum)
    all_apps = [a for s in sorted(logs) for a in logs[s]]
    index = BoxIndex.build(logs)
    teams = sorted({t for g in all_games for t in g.teams})

    # Phase 1: Pre-2023 development selection (strictly < 2023-07-01).
    pre2023_apps = [a for s in (2018, 2019, 2020, 2021, 2022) for a in logs[s]]
    folds = _development_folds(logs, targets_by_origin, birthdates)
    seasons = tuple(range(2018, 2023))
    pre2023_snaps = _build_season_end_snapshots(logs, kalman_params, birthdates, seasons)
    full_target_origin = f"contiguous@{pre2023_snaps[2022].cutoff}"
    full_tr = _assemble_box_dataset(
        targets_by_origin[full_target_origin], seasons, pre2023_snaps, kalman_params, birthdates
    )
    selected_box, box_dev_summary = _select_box_dpm_dev(folds, full_tr)

    with TemporaryDirectory(prefix=".darko-val-", dir=output_json.parent) as sandbox:
        temp = Path(sandbox) / "duckdb_tmp"
        temp.mkdir()
        darko_temporal, darko_penalties, oncourt_dev_summary = _select_oncourt_and_calib_dev(
            processed,
            pre2023_apps,
            all_games,
            index,
            folds,
            birthdates,
            selected_box.model_kind,
            box_dev_summary["selected_hyperparams"],
            pace,
            temp,
        )

        # Phase 2: Outer Gold Benchmark (2023-24 & 2024-25).
        gold_loads = [
            load_season(processed, s, (2019, 2020, 2021, 2022, 2023, 2024), temp, SEASON_PINS)
            for s in (2019, 2020, 2021, 2022, 2023, 2024)
        ]
        gold_rows = assemble(gold_loads)
        gold_design = build_matrix(gold_rows.offense, gold_rows.defense)
        gold_analysis = Analysis(
            gold_rows, gold_design, Scenario("primary", np.ones(len(gold_rows), dtype=bool)), [], []
        )
        gold_res, gold_diags = _run_period_benchmark(
            label="outer_gold_2023_25",
            target_seasons=(2023, 2024),
            analysis=gold_analysis,
            logs=logs,
            all_apps=all_apps,
            all_games=all_games,
            index=index,
            teams=teams,
            team_config=team_config,
            pace=pace,
            ei_calib=ei_calib,
            darko_calib=oncourt_dev_summary["daily_calibration"],
            block_calib=oncourt_dev_summary["block_calibration"],
            spm=spm,
            ei_penalties=ei_penalties,
            box_fit=selected_box,
            kalman_params=kalman_params,
            birthdates=birthdates,
            darko_temporal=darko_temporal,
            darko_penalties=darko_penalties,
            diag_dates=(
                date(2024, 1, 15),
                date(2024, 4, 14),
                date(2025, 1, 15),
                date(2025, 4, 13),
            ),
            capture=capture,
        )

        # Phase 3: 2025-26 Silver Benchmark (development_exposed).
        silver_loads = [
            load_season(processed, s, (2021, 2022, 2023, 2024), temp, SEASON_PINS)
            for s in (2021, 2022, 2023, 2024)
        ] + [_load_silver_season(processed, 2025, SILVER_2025_PIN, temp)]
        silver_rows = assemble(silver_loads)
        silver_design = build_matrix(silver_rows.offense, silver_rows.defense)
        silver_analysis = Analysis(
            silver_rows,
            silver_design,
            Scenario("primary", np.ones(len(silver_rows), dtype=bool)),
            [],
            [],
        )
        silver_res, silver_diags = _run_period_benchmark(
            label="silver_2025_26",
            target_seasons=(2025,),
            analysis=silver_analysis,
            logs=logs,
            all_apps=all_apps,
            all_games=all_games,
            index=index,
            teams=teams,
            team_config=team_config,
            pace=pace,
            ei_calib=ei_calib,
            darko_calib=oncourt_dev_summary["daily_calibration"],
            block_calib=oncourt_dev_summary["block_calibration"],
            spm=spm,
            ei_penalties=ei_penalties,
            box_fit=selected_box,
            kalman_params=kalman_params,
            birthdates=birthdates,
            darko_temporal=darko_temporal,
            darko_penalties=darko_penalties,
            diag_dates=(date(2026, 1, 15), date(2026, 4, 12)),
            capture=capture,
        )

    all_diags = {**gold_diags, **silver_diags}
    diagnostics = _compute_player_diagnostics(
        all_diags,
        uncertainty_pairs=(
            ("2024-01-15", "2024-04-14"),
            ("2025-01-15", "2025-04-13"),
            ("2026-01-15", "2026-04-12"),
        ),
    )

    results = {
        "version": VERSION,
        "runtime_seconds": round(time.perf_counter() - started, 2),
        "peak_memory_mib": round(_peak_memory_mib(), 1),
        "protocol": {
            "kalman_source": str(skills_path),
            "kalman_aging_enabled": False,
            "targets_source": str(targets_path),
            "dev_cutoff": DEV_END.isoformat(),
            "development_folds": {
                s: {
                    "last_training_game": str(f.last_game),
                    "train_target_origin": f"contiguous@{f.cutoff}",
                    "validation_target_origin": f.evaluation_origin,
                }
                for s, f in folds.items()
            },
            "season_snapshot_dates": {
                s: str(snapshot.cutoff) for s, snapshot in pre2023_snaps.items()
            },
            "final_target_origin": full_target_origin,
            "input_sha256": {
                p.name: sha256(p.read_bytes()).hexdigest()
                for p in (skills_path, targets_path, age_path)
            },
            "gold_provenance": "Previously inspected, including the M9.3 age ablation on 2023–25",
            "zero_darko_labels_used": True,
            "silver_provenance": "development_exposed (ADR-0051; #42 verdict unchanged)",
        },
        "dev_selection": {
            "box_dpm": box_dev_summary,
            "oncourt_and_calibration": oncourt_dev_summary,
        },
        "outer_gold_2023_25": gold_res,
        "silver_2025_26": silver_res,
        "diagnostics": diagnostics,
    }

    output_json.write_text(json.dumps(results, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return results


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run M9 DARKO/DPM chronological validation")
    parser.add_argument("--raw", type=Path, default=Path("data/raw"))
    parser.add_argument("--processed", type=Path, default=Path("data/processed"))
    parser.add_argument(
        "--output", type=Path, default=Path("data/processed/darko/m9_dpm_validation_v2.json")
    )
    args = parser.parse_args(argv)
    res = run_validation(args.raw, args.processed, args.output)
    print(
        json.dumps(
            {
                "runtime_seconds": res["runtime_seconds"],
                "dev_selected": {
                    "box": res["dev_selection"]["box_dpm"]["selected_name"],
                    "temporal": res["dev_selection"]["oncourt_and_calibration"][
                        "selected_temporal"
                    ],
                    "penalties": res["dev_selection"]["oncourt_and_calibration"][
                        "selected_penalties"
                    ],
                },
                "outer_gold_2023_25": {
                    "poss_mse": res["outer_gold_2023_25"]["possessions"]["mse"],
                    "poss_delta_vs_ei": res["outer_gold_2023_25"]["possessions"]["deltas"][
                        "darko_dpm_minus_ei_daily"
                    ],
                    "rmse": {
                        k: round(v["margin_rmse"], 4)
                        for k, v in res["outer_gold_2023_25"]["regular_season"]["arms"].items()
                    },
                    "log_loss": {
                        k: round(v["log_loss"], 5)
                        for k, v in res["outer_gold_2023_25"]["regular_season"]["arms"].items()
                    },
                    "darko_vs_ei_game": res["outer_gold_2023_25"]["regular_season"]["contrasts"][
                        "darko_dpm_vs_ei_daily"
                    ],
                },
                "silver_2025_26": {
                    "poss_mse": res["silver_2025_26"]["possessions"]["mse"],
                    "poss_delta_vs_ei": res["silver_2025_26"]["possessions"]["deltas"][
                        "darko_dpm_minus_ei_daily"
                    ],
                    "rmse": {
                        k: round(v["margin_rmse"], 4)
                        for k, v in res["silver_2025_26"]["regular_season"]["arms"].items()
                    },
                    "log_loss": {
                        k: round(v["log_loss"], 5)
                        for k, v in res["silver_2025_26"]["regular_season"]["arms"].items()
                    },
                    "darko_vs_ei_game": res["silver_2025_26"]["regular_season"]["contrasts"][
                        "darko_dpm_vs_ei_daily"
                    ],
                },
                "diagnostics": res["diagnostics"],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
