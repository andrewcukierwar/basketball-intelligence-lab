"""Development screen, locked Gold/Silver stress evaluation, and isolated #671 closing
diagnostic for #748 (M12 v3 Extended 2018-2026 SDV Injury Ledger, T-30 Backfill &
Long-Term Absence-Shock Head).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any, Literal

import duckdb
import numpy as np

from bil.data.sub13_reports import PINS as REPORT_PINS
from bil.data.sub13_reports import load_reports
from bil.evaluation import m12_reference as ref
from bil.evaluation import sub13_baseline as baseline
from bil.evaluation.m12_panels import paired_bootstrap
from bil.evaluation.sub13_baseline import DEV, SCOPES, STRESS, Forecast, score_b
from bil.evaluation.sub13_comparison import compare as compare_stress
from bil.evaluation.sub13_consensus_eval import (
    _load_m11_adapters,
    _paired_week_boot,
    _substitute_eb_684,
    evaluate_three_control_decision,
)
from bil.evaluation.sub13_development import (
    digest,
    metrics,
    private_output,
    subset,
    write,
)
from bil.evaluation.sub13_reference import matched_reference
from bil.evaluation.sub13_rotation import Game, rotation, substitute
from bil.evaluation.sub13_shotquality import (
    PANEL_CACHE_MANIFEST_SHA256,
    SHOTDETAIL_SHA256,
    TEAM_LOG_SHA256,
    build_lc_xortg_srs,
)
from bil.evaluation.sub13_v4_eval import (
    ALL8_742_ARMS,
    INDEX_FIRST_SEASON,
    LINES_SHA256,
    _minute_summary,
)
from bil.evaluation.sub13_v5_eval import SOURCES as V5_SOURCES
from bil.evaluation.sub13_workload import minute_report, workloads
from bil.models import m12_direct_margin_v2 as v2
from bil.models.rapm.multiseason import REPO_ROOT, _git_head
from bil.models.spm_build import read_json
from bil.models.sub13_consensus import (
    CORE6_ARMS,
    W684_DEFAULT,
    compute_arm_slot_diffs,
    consensus_netdiff,
    fit_unified_consensus_head,
    return_eb_minutes,
)
from bil.models.sub13_v4 import (
    AUDITED_PC_SHA256,
    AUDITED_SHOT_SHA256,
    V4_ALL10_ARMS,
    V4_FAMBAL_WEIGHTS,
    V4_OD_PENALTY,
    V4_SLOPE_HL_DAYS,
    compute_v4_xrapm_suite,
    fit_v4_consensus_head,
    load_ledger_reason_buckets,
    return_eb_v3_minutes,
)
from bil.models.sub13_v5 import return_eb_v4_minutes
from bil.models.sub13_v6 import (
    SDV_CROSSWALK_SHA256,
    SDV_ESPN_SCHED_SHA256,
    SDV_INJURY_SHA256,
    V6_AVAIL_FIRST_SEASON,
    V6_LT_OUT_PENALTY,
    V6_VERSION,
    compute_long_term_out_diff,
    fit_v6_consensus_head,
    load_sdv_reports_t30,
    merge_reports_with_sdv_backfill,
)
from bil.models.sub13_xrapm import (
    DRAFT_SHA256,
    MATCHUPS_SHA256,
    PLAYER_AGE_SHA256,
    PLAYER_LOG_SHA256,
    PRE_NBA_SHA256,
    SYNERGY_SHA256,
    compute_v3_xrapm_slot_diffs,
)
from bil.models.team_outcomes import BoxIndex

V6Mode = Literal["v6_sdv_eb3_lt", "v6_sdv_eb4_lt"]
V6_MODES: tuple[V6Mode, ...] = ("v6_sdv_eb3_lt", "v6_sdv_eb4_lt")

DEV_MAX_SINGLE_SEASON_DRIFT_VS_744 = 0.015

SOURCES: dict[str, Path] = {
    "sub13_v6": Path("src/bil/models/sub13_v6.py"),
    "sub13_v6_eval": Path("src/bil/evaluation/sub13_v6_eval.py"),
    **V5_SOURCES,
}


def provenance() -> dict[str, Any]:
    """Build fail-closed code & input provenance manifest for #748."""
    commit, clean = _git_head()
    if not clean:
        raise ValueError("worktree is dirty; commit before locking #748 development or stress")
    return {
        "version": V6_VERSION,
        "tier": "retrospective_exposed",
        "commit": commit,
        "seed": 535,
        "draws": 10_000,
        "ratings": baseline.RATINGS,
        "reference": baseline.REFERENCE,
        "ledger": dict(REPORT_PINS),
        "panel_cache_manifest": PANEL_CACHE_MANIFEST_SHA256,
        "shotdetail_pins": {str(k): v for k, v in sorted(SHOTDETAIL_SHA256.items())},
        "team_log_pins": {str(k): v for k, v in sorted(TEAM_LOG_SHA256.items())},
        "player_log_pins": {str(k): v for k, v in sorted(PLAYER_LOG_SHA256.items())},
        "matchup_pins": {str(k): v for k, v in sorted(MATCHUPS_SHA256.items())},
        "draft_pins": {str(k): v for k, v in sorted(DRAFT_SHA256.items())},
        "player_age_pin": PLAYER_AGE_SHA256,
        "pre_nba_pin": PRE_NBA_SHA256,
        "synergy_pin": SYNERGY_SHA256,
        "audited_shot_pins": {str(k): v for k, v in sorted(AUDITED_SHOT_SHA256.items())},
        "audited_pc_pins": {str(k): v for k, v in sorted(AUDITED_PC_SHA256.items())},
        "sdv_injury_pins": {str(k): v for k, v in sorted(SDV_INJURY_SHA256.items())},
        "sdv_crosswalk_pins": {str(k): v for k, v in sorted(SDV_CROSSWALK_SHA256.items())},
        "sdv_espn_sched_pins": {str(k): v for k, v in sorted(SDV_ESPN_SCHED_SHA256.items())},
        "sources": {name: digest(REPO_ROOT / rel) for name, rel in SOURCES.items()},
    }


def _build_v6_candidates(
    pool: Sequence[Game],
    ratings: v2.RatingsSource,
    panel_669: Mapping[int, Any],
    reports_669: Mapping[int, Any],
    index_avail: BoxIndex,
    index_warm: BoxIndex,
    adapters: Mapping[str, Any],
    lc_xortg_net: Mapping[int, float],
    data_root: Path,
    panel_cache: Path,
    modes: Sequence[V6Mode],
) -> tuple[
    dict[str, dict[int, Forecast]],
    dict[tuple[int, str], dict[int, float]],
    dict[tuple[int, str], dict[int, float]],
    dict[str, dict[tuple[int, str], dict[int, float]]],
    dict[str, float],
    dict[str, Any],
    dict[str, Any],
]:
    """Compute exact #740, #742, #744 (`v4_744`) controls and requested #748 candidates."""
    avail_games = [g for g in pool if g.season >= DEV[0]]

    # 1. Exact #740 & #742 controls using identical 2020+ BoxIndex and untouched #669 ledger
    eb_mins, eb_rates = return_eb_minutes(avail_games, panel_669, reports_669, index_avail)
    pool_eb = _substitute_eb_684(pool, ratings, eb_mins)
    avail_eb = [g for g in pool_eb if g.season >= DEV[0]]
    m11_eb = compute_arm_slot_diffs(avail_eb, eb_mins, adapters, CORE6_ARMS)
    xrapm_742, _ = compute_v3_xrapm_slot_diffs(avail_eb, eb_mins, data_root, panel_cache)

    cons_740 = consensus_netdiff(pool_eb, avail_eb, m11_eb, CORE6_ARMS, w684=W684_DEFAULT)
    cons_742 = consensus_netdiff(
        pool_eb,
        avail_eb,
        {**m11_eb, **xrapm_742},
        ALL8_742_ARMS,
        w684=0.0,
        slope_hl_days=V4_SLOPE_HL_DAYS,
    )
    out: dict[str, dict[int, Forecast]] = {
        "v3_740": fit_unified_consensus_head(pool_eb, panel_669, cons_740, lc_xortg_net),
        "v3_742": fit_unified_consensus_head(pool_eb, panel_669, cons_742, lc_xortg_net),
    }

    # 2. Exact #744 (`v4_744` = v4_fambal_od) control using untouched #669 ledger
    ledger_dir = data_root / "processed/injury-ledger-669/full-v6"
    reason_669 = load_ledger_reason_buckets(
        ledger_dir,
        {g.game_id for g in avail_games},
        lead_minutes=30,
        expected_pins=REPORT_PINS,
    )
    eb_v3_744_mins, eb_v3_744_audit = return_eb_v3_minutes(
        avail_games, panel_669, reports_669, index_warm, reason_669
    )
    pool_v3 = _substitute_eb_684(pool, ratings, eb_v3_744_mins)
    avail_v3 = [g for g in pool_v3 if g.season >= DEV[0]]
    m11_v3 = compute_arm_slot_diffs(avail_v3, eb_v3_744_mins, adapters, CORE6_ARMS)
    v4_slots, warm_net_v4, warm_od_v4, _ = compute_v4_xrapm_suite(
        pool_v3, avail_v3, eb_v3_744_mins, index_warm, data_root, panel_cache
    )
    cons_744 = consensus_netdiff(
        pool_v3,
        avail_v3,
        {**m11_v3, **v4_slots},
        V4_ALL10_ARMS,
        w684=0.0,
        slope_hl_days=V4_SLOPE_HL_DAYS,
        arm_weights=V4_FAMBAL_WEIGHTS,
    )
    out["v4_744"] = fit_v4_consensus_head(
        pool_v3,
        panel_669,
        cons_744,
        lc_xortg_net,
        warm_v3_net=warm_net_v4,
        warm_v3_od_asym=warm_od_v4,
        od_penalty=V4_OD_PENALTY,
    )

    # 3. #748 Extended 2018-2026 SDV Injury Ledger + T-30 gap backfill + Long-Term Absence-Shock
    games_18_plus = [g for g in pool if g.season >= V6_AVAIL_FIRST_SEASON]
    origin_overrides = {
        g.game_id: reports_669[g.game_id].origin for g in avail_games if g.game_id in reports_669
    }
    sdv_reports, sdv_reasons, sdv_load_audit = load_sdv_reports_t30(
        data_root,
        games_18_plus,
        lead_minutes=30,
        origin_overrides=origin_overrides,
    )
    merged_reports, merged_reasons, merge_audit = merge_reports_with_sdv_backfill(
        games_18_plus, reports_669, reason_669, sdv_reports, sdv_reasons
    )
    panel_18_plus = workloads(games_18_plus, index_warm, merged_reports)
    lt_out_diff = compute_long_term_out_diff(
        games_18_plus, panel_18_plus, merged_reports, index_warm
    )
    game_abs_margins = {g.game_id_str: abs(float(g.margin)) for g in pool}
    dev_plus_mask = np.array([g.season >= DEV[0] for g in games_18_plus], dtype=bool)

    v6_minutes_by_mode: dict[str, dict[tuple[int, str], dict[int, float]]] = {}
    v6_mode_audits: dict[str, Any] = {}
    for mode in modes:
        if mode == "v6_sdv_eb3_lt":
            eb_m, m_audit = return_eb_v3_minutes(
                games_18_plus, panel_18_plus, merged_reports, index_warm, merged_reasons
            )
        elif mode == "v6_sdv_eb4_lt":
            eb_m, m_audit = return_eb_v4_minutes(
                games_18_plus,
                panel_18_plus,
                merged_reports,
                index_warm,
                merged_reasons,
                game_abs_margins,
            )
        else:
            raise ValueError(f"unknown #748 mode: {mode}")

        v6_minutes_by_mode[mode] = eb_m
        avail_gids = {g.game_id for g in avail_games}
        pool_m = _substitute_eb_684(
            pool, ratings, {k: v for k, v in eb_m.items() if k[0] in avail_gids}
        )
        avail_m = [g for g in pool_m if g.season >= DEV[0]]
        m11_m = compute_arm_slot_diffs(avail_m, eb_m, adapters, CORE6_ARMS)
        games_18_m = [g for g in pool_m if g.season >= V6_AVAIL_FIRST_SEASON]
        v4_m18, warm_net_m, warm_od_m, v4_m_audit = compute_v4_xrapm_suite(
            pool_m, games_18_m, eb_m, index_warm, data_root, panel_cache
        )
        v4_m_avail = {k: arr[dev_plus_mask] for k, arr in v4_m18.items()}
        cons_m = consensus_netdiff(
            pool_m,
            avail_m,
            {**m11_m, **v4_m_avail},
            V4_ALL10_ARMS,
            w684=0.0,
            slope_hl_days=V4_SLOPE_HL_DAYS,
            arm_weights=V4_FAMBAL_WEIGHTS,
        )
        out[mode] = fit_v6_consensus_head(
            pool_m,
            panel_18_plus,
            cons_m,
            lc_xortg_net,
            warm_v3_net=warm_net_m,
            warm_v3_od_asym=warm_od_m,
            lt_out_diff=lt_out_diff,
            avail_first_season=V6_AVAIL_FIRST_SEASON,
            od_penalty=V4_OD_PENALTY,
            lt_out_penalty=V6_LT_OUT_PENALTY,
        )
        v6_mode_audits[mode] = {"minutes_audit": m_audit, "xrapm_audit": v4_m_audit}

    v6_audit: dict[str, Any] = {
        "version": V6_VERSION,
        "sdv_load": sdv_load_audit,
        "sdv_merge": merge_audit,
        "modes": v6_mode_audits,
    }
    return out, eb_mins, eb_v3_744_mins, v6_minutes_by_mode, eb_rates, eb_v3_744_audit, v6_audit


def select_v6_dev_candidate(
    scores: Mapping[str, Mapping[str, Mapping[str, Any]]],
    contrasts: Mapping[str, Mapping[str, Mapping[str, Any]]],
) -> tuple[V6Mode | None, dict[str, dict[str, bool]]]:
    """Apply the prespecified #748 development selection rule."""
    checks: dict[str, dict[str, bool]] = {}
    eligible: list[V6Mode] = []
    for mode in V6_MODES:
        r21 = float(scores["2021"][mode]["margin_rmse"])
        r22 = float(scores["2022"][mode]["margin_rmse"])
        rp = float(scores["pooled"][mode]["margin_rmse"])
        rot21 = float(scores["2021"]["rotation"]["margin_rmse"])
        rot22 = float(scores["2022"]["rotation"]["margin_rmse"])
        r740p = float(scores["pooled"]["v3_740"]["margin_rmse"])
        r742p = float(scores["pooled"]["v3_742"]["margin_rmse"])
        r744_21 = float(scores["2021"]["v4_744"]["margin_rmse"])
        r744_22 = float(scores["2022"]["v4_744"]["margin_rmse"])
        r744p = float(scores["pooled"]["v4_744"]["margin_rmse"])

        ci_rot = contrasts["pooled"][f"{mode}_minus_rotation"].get("ci95")
        ci_740 = contrasts["pooled"][f"{mode}_minus_v3_740"].get("ci95")
        if ci_rot is None or len(ci_rot) != 2 or ci_rot[1] is None:
            raise ValueError(f"missing pooled ci95 vs rotation for {mode}")
        if ci_740 is None or len(ci_740) != 2 or ci_740[1] is None:
            raise ValueError(f"missing pooled ci95 vs v3_740 for {mode}")

        c = {
            "beat_2021_rotation": r21 < rot21,
            "beat_2022_rotation": r22 < rot22,
            "beat_pooled_v3_740": rp < r740p,
            "beat_pooled_v3_742": rp < r742p,
            "beat_pooled_v4_744": rp < r744p,
            "within_2021_drift_vs_744": (r21 - r744_21) <= DEV_MAX_SINGLE_SEASON_DRIFT_VS_744,
            "within_2022_drift_vs_744": (r22 - r744_22) <= DEV_MAX_SINGLE_SEASON_DRIFT_VS_744,
            "pooled_ci_below_zero_vs_rotation": float(ci_rot[1]) < 0.0,
            "pooled_ci_below_zero_vs_v3_740": float(ci_740[1]) < 0.0,
            "log_loss_beats_744": (
                float(scores["pooled"][mode]["win_log_loss"])
                < float(scores["pooled"]["v4_744"]["win_log_loss"])
            ),
            "bias_ok": (
                abs(float(scores["pooled"][mode]["bias_pred_minus_actual"])) <= 0.50
                and abs(float(scores["pooled"][mode]["win_bias"])) <= 0.015
            ),
        }
        c["passed"] = all(c.values())
        checks[mode] = c
        if c["passed"]:
            eligible.append(mode)

    if not eligible:
        return None, checks
    winner = min(eligible, key=lambda m: float(scores["pooled"][m]["margin_rmse"]))
    return winner, checks


def run_dev(
    data: Path,
    ratings_csv: Path,
    fixture: Path,
    panel_cache: Path,
    output: Path,
) -> dict[str, Any]:
    """Run strictly-development (2021-22 & 2022-23) screen and freeze lock before stress."""
    private_output(output)
    manifest = provenance()
    pool, ratings = baseline.load_pool(data, ratings_csv, DEV[-1])
    dev_games = [g for g in pool if g.season in DEV]
    _, logs, _ = v2.load_extended_games_and_logs(data, list(range(INDEX_FIRST_SEASON, DEV[-1] + 1)))
    index_warm = BoxIndex.build(logs)
    index_avail = BoxIndex.build({s: rows for s, rows in logs.items() if s >= DEV[0] - 1})
    del logs
    reports_669 = load_reports(data / "processed/injury-ledger-669/full-v6", lead_minutes=30)
    panel_669 = workloads(dev_games, index_avail, reports_669)

    updated = substitute(pool, ratings, panel_669, "return")
    base_min = score_b(updated)
    rot_fc = rotation(pool, updated, base_min, panel_669)

    lc_xortg_net, lc_audit = build_lc_xortg_srs(pool, data, panel_cache, ratings)
    adapters = _load_m11_adapters(data, fixture, DEV)
    (
        cand_fc,
        eb_mins,
        eb_v3_744_mins,
        v6_mins_map,
        eb_rates,
        eb_v3_744_audit,
        v6_audit,
    ) = _build_v6_candidates(
        pool,
        ratings,
        panel_669,
        reports_669,
        index_avail,
        index_warm,
        adapters,
        lc_xortg_net,
        data,
        panel_cache,
        V6_MODES,
    )
    del ratings

    all_fc: dict[str, dict[int, Forecast]] = {
        "rotation": rot_fc,
        "v3_740": cand_fc["v3_740"],
        "v3_742": cand_fc["v3_742"],
        "v4_744": cand_fc["v4_744"],
        **{m: cand_fc[m] for m in V6_MODES},
    }
    periods = {str(y): [g for g in dev_games if g.season == y] for y in DEV}
    periods["pooled"] = dev_games

    scores = {
        p_name: {arm: metrics(rows, subset(rows, fc)) for arm, fc in all_fc.items()}
        for p_name, rows in periods.items()
    }
    contrasts = {
        p_name: {
            **{
                f"{m}_minus_rotation": _paired_week_boot(rows, all_fc[m], all_fc["rotation"])
                for m in V6_MODES
            },
            **{
                f"{m}_minus_v3_740": _paired_week_boot(rows, all_fc[m], all_fc["v3_740"])
                for m in V6_MODES
            },
            **{
                f"{m}_minus_v3_742": _paired_week_boot(rows, all_fc[m], all_fc["v3_742"])
                for m in V6_MODES
            },
            **{
                f"{m}_minus_v4_744": _paired_week_boot(rows, all_fc[m], all_fc["v4_744"])
                for m in V6_MODES
            },
        }
        for p_name, rows in periods.items()
    }

    winner, checks = select_v6_dev_candidate(scores, contrasts)
    record: dict[str, Any] = {
        "manifest": manifest,
        "selected": winner,
        "eligible": winner is not None,
        "checks": checks,
        "eb_final_rates": eb_rates,
        "eb_v3_744_audit": eb_v3_744_audit,
        "minutes_return": minute_report(dev_games, panel_669, index_avail),
        "minutes_v6_summary": {
            p_name: {
                "return_eb": _minute_summary(rows, eb_mins, index_avail),
                "return_eb_v3_744": _minute_summary(rows, eb_v3_744_mins, index_avail),
                **{m: _minute_summary(rows, v6_mins_map[m], index_avail) for m in V6_MODES},
            }
            for p_name, rows in periods.items()
        },
        "lc_xortg_audit": lc_audit,
        "v6_audit": v6_audit,
        "scores": scores,
        "contrasts": contrasts,
    }
    write(output, record)
    print(
        json.dumps(
            {
                "sha256": digest(output),
                "selected": winner,
                "eligible": winner is not None,
                "pooled_rmse": {k: scores["pooled"][k]["margin_rmse"] for k in all_fc},
                "pooled_log_loss": {k: scores["pooled"][k]["win_log_loss"] for k in all_fc},
                "minutes_v6_pooled": record["minutes_v6_summary"]["pooled"],
            },
            indent=2,
        )
    )
    return record


def run_stress(
    data: Path,
    ratings_csv: Path,
    fixture: Path,
    panel_cache: Path,
    dev_lock: Path,
    dev_sha256: str,
    output: Path,
) -> dict[str, Any]:
    """Run one-shot Gold/Silver stress evaluation against a locked #748 development artifact."""
    if output.exists():
        raise FileExistsError(f"stress output directory already exists: {output}")
    private_output(output)

    if digest(dev_lock) != dev_sha256:
        raise ValueError("development lock SHA-256 mismatch")
    dev = read_json(dev_lock)
    manifest = provenance()
    if set(dev["manifest"]) != set(manifest):
        raise ValueError("manifest key-set drift since development lock")
    for key in manifest:
        if key == "commit":
            continue
        if dev["manifest"].get(key) != manifest[key]:
            raise ValueError(f"manifest drift in {key} since development lock")
    if not dev.get("eligible") or dev.get("selected") not in V6_MODES:
        raise ValueError("development lock is not eligible for stress scoring")
    mode: V6Mode = dev["selected"]

    pool, ratings = baseline.load_pool(data, ratings_csv, STRESS[-1])
    games = [g for g in pool if g.season in STRESS]
    dev_games = [g for g in pool if g.season in DEV]
    avail_games = [g for g in pool if g.season >= DEV[0]]

    controls, sigma = baseline.stress_controls(fixture, games)
    b_fc = score_b(pool)
    controls["b"] = subset(games, b_fc)
    pins = baseline.baseline_check(games, controls["b"], controls["ten"])

    _, logs, _ = v2.load_extended_games_and_logs(
        data, list(range(INDEX_FIRST_SEASON, STRESS[-1] + 1))
    )
    index_warm = BoxIndex.build(logs)
    index_avail = BoxIndex.build({s: rows for s, rows in logs.items() if s >= DEV[0] - 1})
    del logs
    reports_669 = load_reports(data / "processed/injury-ledger-669/full-v6", lead_minutes=30)
    panel_669 = workloads(avail_games, index_avail, reports_669)

    dev_mins_now = minute_report(dev_games, panel_669, index_avail)
    if dev_mins_now != dev["minutes_return"]:
        raise ValueError("development minutes summary drift after extending to 2025")

    updated = substitute(pool, ratings, panel_669, "return")
    base_min = score_b(updated)
    rot_fc = rotation(pool, updated, base_min, panel_669)

    lc_xortg_net, lc_audit = build_lc_xortg_srs(pool, data, panel_cache, ratings)
    adapters = _load_m11_adapters(data, fixture, (*DEV, *STRESS))
    (
        cand_fc,
        eb_mins,
        eb_v3_744_mins,
        v6_mins_map,
        eb_rates,
        eb_v3_744_audit,
        v6_audit,
    ) = _build_v6_candidates(
        pool,
        ratings,
        panel_669,
        reports_669,
        index_avail,
        index_warm,
        adapters,
        lc_xortg_net,
        data,
        panel_cache,
        (mode,),
    )
    del ratings

    challenger_all = cand_fc[mode]
    v3_740_all = cand_fc["v3_740"]
    v3_742_all = cand_fc["v3_742"]
    v4_744_all = cand_fc["v4_744"]

    # Strict 1e-9 development parity across rotation, v3_740, v3_742, v4_744, AND selected candidate
    dev_periods = {str(y): [g for g in dev_games if g.season == y] for y in DEV}
    dev_periods["pooled"] = dev_games
    for key, fc in (
        ("rotation", rot_fc),
        ("v3_740", v3_740_all),
        ("v3_742", v3_742_all),
        ("v4_744", v4_744_all),
        (mode, challenger_all),
    ):
        for period, rows in dev_periods.items():
            res = metrics(rows, subset(rows, fc))
            for stat in ("margin_rmse", "win_log_loss"):
                if not math.isclose(
                    float(res[stat]),
                    float(dev["scores"][period][key][stat]),
                    abs_tol=1e-9,
                ):
                    raise ValueError(
                        f"development drift in {key}/{period}/{stat}: "
                        f"{res[stat]} vs {dev['scores'][period][key][stat]}"
                    )

    # Strict 1e-12 minute summary parity on dev for both #744 Return-EB-v3 and selected v6 mode
    for m_name, m_map in (("return_eb_v3_744", eb_v3_744_mins), (mode, v6_mins_map[mode])):
        dev_m_now = _minute_summary(dev_games, m_map, index_avail)
        for stat in ("mae", "rmse"):
            if not math.isclose(
                dev_m_now[stat],
                float(dev["minutes_v6_summary"]["pooled"][m_name][stat]),
                abs_tol=1e-12,
            ):
                raise ValueError(f"{m_name} dev minute parity drift in {stat}")

    controls["rotation"] = subset(games, rot_fc)
    controls["v3_740"] = subset(games, v3_740_all)
    controls["v3_742"] = subset(games, v3_742_all)
    controls["v4_744"] = subset(games, v4_744_all)
    controls["candidate"] = subset(games, challenger_all)

    return_mins_stress = {
        (g.game_id, team): side.minutes["return"]
        for g in games
        for side, team in zip(panel_669[g.game_id], (g.home_team, g.away_team), strict=True)
    }
    eb_mins_stress = {
        (g.game_id, team): eb_mins[(g.game_id, team)]
        for g in games
        for team in (g.home_team, g.away_team)
    }
    ten_return_margins = matched_reference(data, fixture, return_mins_stress)
    ten_eb_margins = matched_reference(data, fixture, eb_mins_stress)
    controls["ten_return"] = baseline.normal_forecasts(ten_return_margins, sigma)
    controls["matched"] = baseline.normal_forecasts(ten_eb_margins, sigma)

    scores = compare_stress(
        games, controls, {g.game_id: panel_669[g.game_id] for g in games}, eligible=True
    )

    extra_contrasts: dict[str, dict[str, Any]] = {}
    for scope_name, years in SCOPES.items():
        rows = [g for g in games if g.season in years]
        extra_contrasts[scope_name] = {
            "candidate_minus_ten_return": _paired_week_boot(
                rows, controls["candidate"], controls["ten_return"]
            ),
            "candidate_minus_rotation": _paired_week_boot(
                rows, controls["candidate"], controls["rotation"]
            ),
            "candidate_minus_v3_740": _paired_week_boot(
                rows, controls["candidate"], controls["v3_740"]
            ),
            "candidate_minus_v3_742": _paired_week_boot(
                rows, controls["candidate"], controls["v3_742"]
            ),
            "candidate_minus_v4_744": _paired_week_boot(
                rows, controls["candidate"], controls["v4_744"]
            ),
        }

    final_decision, three_control_gates = evaluate_three_control_decision(scores, extra_contrasts)

    rows_out = [
        {
            "game_id": g.game_id,
            "season": g.season,
            "day": g.day.isoformat(),
            "margin": g.margin,
            "forecasts": {
                k: [fc[g.game_id].margin, fc[g.game_id].probability] for k, fc in controls.items()
            },
        }
        for g in games
    ]
    output.mkdir(mode=0o700)
    write(output / "predictions.json", {"rows": rows_out})
    decision_record = {
        "manifest": manifest,
        "development_sha256": dev_sha256,
        "predictions_sha256": digest(output / "predictions.json"),
        "selected": mode,
        "eb_final_rates": eb_rates,
        "eb_v3_744_audit": eb_v3_744_audit,
        "lc_xortg_audit": lc_audit,
        "v6_audit": v6_audit,
        "control_sigma": sigma,
        "baselines": pins,
        "minutes_return": minute_report(games, panel_669, index_avail),
        "minutes_v6_summary": {
            scope_name: {
                "return_eb": _minute_summary(
                    [g for g in games if g.season in years], eb_mins, index_avail
                ),
                "return_eb_v3_744": _minute_summary(
                    [g for g in games if g.season in years], eb_v3_744_mins, index_avail
                ),
                mode: _minute_summary(
                    [g for g in games if g.season in years], v6_mins_map[mode], index_avail
                ),
            }
            for scope_name, years in SCOPES.items()
        },
        "extra_contrasts": extra_contrasts,
        **scores,
        "base_two_control_decision": scores["decision"],
        "decision": final_decision,
        "three_control_gates": three_control_gates,
    }
    write(output / "decision.json", decision_record)
    all_scores = scores["scopes"]["all"]["scores"]
    print(
        json.dumps(
            {
                "decision": final_decision,
                "decision_sha256": digest(output / "decision.json"),
                "predictions_sha256": decision_record["predictions_sha256"],
                "combined_rmse": {
                    k: all_scores[k]["margin_rmse"]
                    for k in (
                        "candidate",
                        "v4_744",
                        "v3_742",
                        "v3_740",
                        "rotation",
                        "ten_return",
                        "matched",
                        "ten",
                    )
                },
            },
            indent=2,
        )
    )
    return decision_record


def run_close(
    stress_dir: Path,
    decision_sha256: str,
    fixture: Path,
    lines_parquet: Path,
) -> dict[str, Any]:
    """Isolated post-decision diagnostic vs #671 closing home spreads."""
    raw_dec = (stress_dir / "decision.json").read_bytes()
    if hashlib.sha256(raw_dec).hexdigest() != decision_sha256:
        raise ValueError("stress decision SHA-256 mismatch")
    decision = json.loads(raw_dec)
    raw_pred = (stress_dir / "predictions.json").read_bytes()
    if hashlib.sha256(raw_pred).hexdigest() != decision["predictions_sha256"]:
        raise ValueError("stress predictions SHA-256 mismatch")
    rows: list[dict[str, Any]] = json.loads(raw_pred)["rows"]

    source = ref.read_fixture(fixture)
    if source.manifest["manifest_sha256"] != baseline.REFERENCE:
        raise ValueError("wrong #536 reference fixture")
    f = source.games
    expected = {
        int(f["game_id"][i]): (int(f["season"][i]), int(f["day"][i]), float(f["margin"][i]))
        for i in np.flatnonzero(~f["playoff"])
    }
    observed = {
        r["game_id"]: (r["season"], date.fromisoformat(r["day"]).toordinal(), r["margin"])
        for r in rows
    }
    if len(expected) != 3680 or observed != expected:
        raise ValueError("prediction rows do not align with #536 fixture")

    if hashlib.sha256(lines_parquet.read_bytes()).hexdigest() != LINES_SHA256:
        raise ValueError("#671 lines.parquet SHA-256 mismatch")

    with duckdb.connect() as db:
        quotes = db.execute(
            "SELECT game_id, value FROM read_parquet(?) "
            "WHERE segment='regular' AND market='spread' AND phase='close'",
            [str(lines_parquet)],
        ).fetchall()
    close_map: dict[int, float] = {}
    for key, val in quotes:
        gid = int(key)
        if gid in close_map or val is None or not math.isfinite(float(val)):
            raise ValueError("duplicate or invalid closing line")
        close_map[gid] = -float(val)

    arms = ("candidate", "v4_744", "v3_742", "v3_740", "rotation", "ten_return", "matched", "ten")
    out_scopes: dict[str, Any] = {}
    for scope_name, years in SCOPES.items():
        sub = [r for r in rows if r["season"] in years and r["game_id"] in close_map]
        y = np.array([r["margin"] for r in sub], dtype=np.float64)
        days = [date.fromisoformat(r["day"]) for r in sub]
        weeks = np.array([d.toordinal() - d.weekday() for d in days], dtype=np.int64)
        preds = {a: np.array([r["forecasts"][a][0] for r in sub], dtype=np.float64) for a in arms}
        preds["close"] = np.array([close_map[r["game_id"]] for r in sub], dtype=np.float64)
        out_scopes[scope_name] = {
            "n": len(sub),
            "missing": len([r for r in rows if r["season"] in years]) - len(sub),
            "rmse": {a: math.sqrt(float(np.mean((v - y) ** 2))) for a, v in preds.items()},
            "candidate_minus_close": paired_bootstrap(
                y, preds["candidate"], preds["close"], weeks, draws=10_000, seed=535
            ),
        }

    report = {
        "decision_sha256": decision_sha256,
        "lines_sha256": LINES_SHA256,
        "diagnostic_only": True,
        "scopes": out_scopes,
    }
    print(json.dumps(report, indent=2))
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M12 v3 #748 v6 evaluator")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_dev = sub.add_parser("dev", help="Run strictly-development screen and lock decision")
    p_dev.add_argument("--data", type=Path, required=True)
    p_dev.add_argument("--ratings", type=Path, required=True)
    p_dev.add_argument("--fixture", type=Path, required=True)
    p_dev.add_argument("--panel-cache", type=Path, required=True)
    p_dev.add_argument("--output", type=Path, required=True)

    p_stress = sub.add_parser("stress", help="Run one-shot Gold/Silver stress evaluation")
    p_stress.add_argument("--data", type=Path, required=True)
    p_stress.add_argument("--ratings", type=Path, required=True)
    p_stress.add_argument("--fixture", type=Path, required=True)
    p_stress.add_argument("--panel-cache", type=Path, required=True)
    p_stress.add_argument("--dev-lock", type=Path, required=True)
    p_stress.add_argument("--dev-sha256", type=str, required=True)
    p_stress.add_argument("--output", type=Path, required=True)

    p_close = sub.add_parser("close", help="Run isolated #671 closing-spread diagnostic")
    p_close.add_argument("--stress", type=Path, required=True)
    p_close.add_argument("--decision-sha256", type=str, required=True)
    p_close.add_argument("--fixture", type=Path, required=True)
    p_close.add_argument("--lines", type=Path, required=True)

    args = parser.parse_args(argv)
    if args.cmd == "dev":
        run_dev(args.data, args.ratings, args.fixture, args.panel_cache, args.output)
    elif args.cmd == "stress":
        run_stress(
            args.data,
            args.ratings,
            args.fixture,
            args.panel_cache,
            args.dev_lock,
            args.dev_sha256,
            args.output,
        )
    else:
        run_close(args.stress, args.decision_sha256, args.fixture, args.lines)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
