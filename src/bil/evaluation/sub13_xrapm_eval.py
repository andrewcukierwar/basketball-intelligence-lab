"""Development screen, locked Gold/Silver stress evaluation, and isolated #671 closing
diagnostic for #742 (M12 v3 Dual-Target v3-xRAPM + Drift-Proof Consensus + Era HCA).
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

VERSION = "v3-xrapm-issue-742-v1"
SLOPE_HL_DAYS = 250.0
HCA_TREND_PENALTY = 500.0
XRAPM_ARMS: tuple[str, ...] = ("v3_xrapm_luck", "v3_xrapm_actual")
ALL8_ARMS: tuple[str, ...] = (*CORE6_ARMS, *XRAPM_ARMS)

FAMBAL_WEIGHTS: dict[str, float] = {
    "darko_dpm": 0.13,
    "epm_v2": 0.11,
    "current_pulse": 0.07,
    "ei_daily": 0.03,
    "xpm": 0.09,
    "openrapm": 0.07,
    "v3_xrapm_luck": 0.25,
    "v3_xrapm_actual": 0.25,
}

XrapmMode = Literal["equal8_xrapm", "fambal_xrapm_hca"]
XRAPM_MODES: tuple[XrapmMode, ...] = ("equal8_xrapm", "fambal_xrapm_hca")

LINES_SHA256 = "322bfd8c37090024a49de1aaf0093e94724795f133e14a33ad5e7d0bfb4467e7"

SOURCES: tuple[str, ...] = (
    "docs/research/v3-xrapm-protocol.md",
    "src/bil/models/sub13_xrapm.py",
    "src/bil/models/sub13_consensus.py",
    "src/bil/evaluation/sub13_shotquality.py",
    "src/bil/evaluation/sub13_xrapm_eval.py",
    "src/bil/evaluation/sub13_consensus_eval.py",
    "src/bil/evaluation/sub13_baseline.py",
    "src/bil/evaluation/sub13_comparison.py",
    "src/bil/evaluation/sub13_development.py",
    "src/bil/evaluation/sub13_reference.py",
    "src/bil/evaluation/sub13_rotation.py",
    "src/bil/evaluation/sub13_workload.py",
    "src/bil/evaluation/m11_ratings.py",
    "src/bil/evaluation/m12_panels.py",
    "src/bil/evaluation/m12_reference.py",
    "src/bil/data/sub13_reports.py",
    "src/bil/models/availability_minutes.py",
    "src/bil/models/m12_direct_margin_v2.py",
    "src/bil/models/sub13_minutes.py",
    "src/bil/models/team_outcomes.py",
)


def provenance() -> dict[str, Any]:
    commit, clean = _git_head()
    if not clean:
        raise ValueError("refusing to record provenance from a dirty worktree")
    return {
        "version": VERSION,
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
        "player_age_pin": PLAYER_AGE_SHA256,
        "pre_nba_pin": PRE_NBA_SHA256,
        "synergy_pin": SYNERGY_SHA256,
        "draft_pins": {str(k): v for k, v in sorted(DRAFT_SHA256.items())},
        "sources": {
            rel: hashlib.sha256((REPO_ROOT / rel).read_bytes()).hexdigest() for rel in SOURCES
        },
    }


def _build_xrapm_candidates(
    pool: Sequence[Game],
    ratings: v2.RatingsSource,
    panel: Mapping[int, Any],
    reports: Mapping[int, Any],
    index: BoxIndex,
    adapters: Mapping[str, Any],
    lc_xortg_net: Mapping[int, float],
    data_root: Path,
    panel_cache: Path,
    modes: Sequence[XrapmMode],
) -> tuple[
    dict[str, dict[int, Forecast]],
    dict[tuple[int, str], dict[int, float]],
    dict[str, float],
    dict[str, object],
]:
    """Compute #740 baseline (`v3_740`) plus requested #742 candidates on identical Return-EB."""
    avail_games = [g for g in pool if g.season >= DEV[0]]
    eb_mins, eb_rates = return_eb_minutes(avail_games, panel, reports, index)
    pool_eb = _substitute_eb_684(pool, ratings, eb_mins)
    avail_eb = [g for g in pool_eb if g.season >= DEV[0]]

    m11_diffs = compute_arm_slot_diffs(avail_eb, eb_mins, adapters, CORE6_ARMS)
    xrapm_diffs, xrapm_audit = compute_v3_xrapm_slot_diffs(
        avail_eb, eb_mins, data_root, panel_cache
    )
    all_diffs = {**m11_diffs, **xrapm_diffs}

    # Exact #740 Core6 + 15% #684 comparator
    cons_740 = consensus_netdiff(pool_eb, avail_eb, m11_diffs, CORE6_ARMS, w684=W684_DEFAULT)
    out: dict[str, dict[int, Forecast]] = {
        "v3_740": fit_unified_consensus_head(pool_eb, panel, cons_740, lc_xortg_net)
    }

    for mode in modes:
        if mode == "equal8_xrapm":
            cons_net = consensus_netdiff(
                pool_eb,
                avail_eb,
                all_diffs,
                ALL8_ARMS,
                w684=0.0,
                slope_hl_days=SLOPE_HL_DAYS,
            )
            out[mode] = fit_unified_consensus_head(pool_eb, panel, cons_net, lc_xortg_net)
        elif mode == "fambal_xrapm_hca":
            cons_net = consensus_netdiff(
                pool_eb,
                avail_eb,
                all_diffs,
                ALL8_ARMS,
                w684=0.0,
                slope_hl_days=SLOPE_HL_DAYS,
                arm_weights=FAMBAL_WEIGHTS,
            )
            out[mode] = fit_unified_consensus_head(
                pool_eb,
                panel,
                cons_net,
                lc_xortg_net,
                hca_trend_penalty=HCA_TREND_PENALTY,
            )
        else:
            raise ValueError(f"unknown #742 mode: {mode}")

    return out, eb_mins, eb_rates, xrapm_audit


def select_xrapm_dev_candidate(
    scores: Mapping[str, Mapping[str, Mapping[str, Any]]],
    contrasts: Mapping[str, Mapping[str, Mapping[str, Any]]],
) -> tuple[XrapmMode | None, dict[str, dict[str, bool]]]:
    """Select lowest pooled DEV RMSE candidate beating BOTH Rotation and #740 in both dev seasons."""
    checks: dict[str, dict[str, bool]] = {}
    eligible: list[XrapmMode] = []
    for mode in XRAPM_MODES:
        beat_21_rot = float(scores["2021"][mode]["margin_rmse"]) < float(
            scores["2021"]["rotation"]["margin_rmse"]
        )
        beat_22_rot = float(scores["2022"][mode]["margin_rmse"]) < float(
            scores["2022"]["rotation"]["margin_rmse"]
        )
        beat_21_740 = float(scores["2021"][mode]["margin_rmse"]) < float(
            scores["2021"]["v3_740"]["margin_rmse"]
        )
        beat_22_740 = float(scores["2022"][mode]["margin_rmse"]) < float(
            scores["2022"]["v3_740"]["margin_rmse"]
        )
        ci95 = contrasts["pooled"][f"{mode}_minus_rotation"].get("ci95")
        if ci95 is None or len(ci95) != 2 or ci95[1] is None:
            raise ValueError(f"missing pooled ci95 upper bound for {mode}")
        ci_below_zero = float(ci95[1]) < 0.0
        ll_ok = (
            float(scores["pooled"][mode]["win_log_loss"])
            <= float(scores["pooled"]["rotation"]["win_log_loss"]) + 0.001
        )
        bias_ok = (
            abs(float(scores["pooled"][mode]["bias_pred_minus_actual"])) <= 1.0
            and abs(float(scores["pooled"][mode]["win_bias"])) <= 0.02
        )
        passed = (
            beat_21_rot
            and beat_22_rot
            and beat_21_740
            and beat_22_740
            and ci_below_zero
            and ll_ok
            and bias_ok
        )
        checks[mode] = {
            "beat_2021_rotation": beat_21_rot,
            "beat_2022_rotation": beat_22_rot,
            "beat_2021_v3_740": beat_21_740,
            "beat_2022_v3_740": beat_22_740,
            "pooled_ci_below_zero_vs_rotation": ci_below_zero,
            "log_loss_ok": ll_ok,
            "bias_ok": bias_ok,
            "passed": passed,
        }
        if passed:
            eligible.append(mode)
    chosen: XrapmMode | None = (
        min(eligible, key=lambda m: float(scores["pooled"][str(m)]["margin_rmse"]))
        if eligible
        else None
    )
    return chosen, checks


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
    _, logs, _ = v2.load_extended_games_and_logs(data, DEV)
    index = BoxIndex.build(logs)
    del logs
    reports = load_reports(data / "processed/injury-ledger-669/full-v6", lead_minutes=30)
    panel = workloads(dev_games, index, reports)

    updated = substitute(pool, ratings, panel, "return")
    base_min = score_b(updated)
    rot_fc = rotation(pool, updated, base_min, panel)

    lc_xortg_net, lc_audit = build_lc_xortg_srs(pool, data, panel_cache, ratings)
    adapters = _load_m11_adapters(data, fixture, DEV)
    cand_fc, _eb_mins, eb_rates, xrapm_audit = _build_xrapm_candidates(
        pool,
        ratings,
        panel,
        reports,
        index,
        adapters,
        lc_xortg_net,
        data,
        panel_cache,
        XRAPM_MODES,
    )
    del ratings

    all_fc: dict[str, dict[int, Forecast]] = {
        "rotation": rot_fc,
        "v3_740": cand_fc["v3_740"],
        **{m: cand_fc[m] for m in XRAPM_MODES},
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
                for m in XRAPM_MODES
            },
            **{
                f"{m}_minus_v3_740": _paired_week_boot(rows, all_fc[m], all_fc["v3_740"])
                for m in XRAPM_MODES
            },
        }
        for p_name, rows in periods.items()
    }
    selected, checks = select_xrapm_dev_candidate(scores, contrasts)

    record = {
        "manifest": manifest,
        "eb_final_rates": eb_rates,
        "lc_xortg_audit": lc_audit,
        "xrapm_audit": xrapm_audit,
        "minutes_return": minute_report(dev_games, panel, index),
        "scores": scores,
        "contrasts": contrasts,
        "checks": checks,
        "selected": selected,
        "eligible": selected is not None,
    }
    write(output, record)
    print(
        json.dumps(
            {
                "sha256": digest(output),
                "selected": selected,
                "eligible": record["eligible"],
                "pooled_rmse": {
                    k: scores["pooled"][k]["margin_rmse"]
                    for k in ("rotation", "v3_740", *XRAPM_MODES)
                },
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
    """Run one-shot locked Gold + Silver stress evaluation for #742."""
    private_output(output)
    if output.exists():
        raise FileExistsError(f"refusing to overwrite existing stress directory: {output}")
    if digest(dev_lock) != dev_sha256:
        raise ValueError("development lock SHA-256 mismatch")
    dev = read_json(dev_lock)
    manifest = provenance()
    if {k: v for k, v in dev["manifest"].items() if k != "commit"} != {
        k: v for k, v in manifest.items() if k != "commit"
    }:
        raise ValueError("manifest drift since development lock")
    if not dev.get("eligible") or dev.get("selected") not in XRAPM_MODES:
        raise ValueError("development lock did not select an eligible candidate")
    mode: XrapmMode = dev["selected"]

    pool, ratings = baseline.load_pool(data, ratings_csv, STRESS[-1])
    games = [g for g in pool if g.season in STRESS]
    dev_games = [g for g in pool if g.season in DEV]
    avail_games = [g for g in pool if g.season >= DEV[0]]

    controls, sigma = baseline.stress_controls(fixture, games)
    b_fc = score_b(pool)
    controls["b"] = subset(games, b_fc)
    pins = baseline.baseline_check(games, controls["b"], controls["ten"])

    _, logs, _ = v2.load_extended_games_and_logs(data, (*DEV, *STRESS))
    index = BoxIndex.build(logs)
    del logs
    reports = load_reports(data / "processed/injury-ledger-669/full-v6", lead_minutes=30)
    panel = workloads(avail_games, index, reports)

    # Verify exact development minute summaries parity
    dev_mins_now = minute_report(dev_games, panel, index)
    if dev_mins_now != dev["minutes_return"]:
        raise ValueError("development minutes summary drift after extending to 2025")

    updated = substitute(pool, ratings, panel, "return")
    base_min = score_b(updated)
    rot_fc = rotation(pool, updated, base_min, panel)

    lc_xortg_net, lc_audit = build_lc_xortg_srs(pool, data, panel_cache, ratings)
    adapters = _load_m11_adapters(data, fixture, (*DEV, *STRESS))
    cand_fc, eb_mins, eb_rates, xrapm_audit = _build_xrapm_candidates(
        pool,
        ratings,
        panel,
        reports,
        index,
        adapters,
        lc_xortg_net,
        data,
        panel_cache,
        (mode,),
    )
    del ratings

    challenger_all = cand_fc[mode]
    v3_740_all = cand_fc["v3_740"]

    # Strict 1e-9 development parity across rotation, v3_740, AND selected candidate!
    dev_periods = {str(y): [g for g in dev_games if g.season == y] for y in DEV}
    dev_periods["pooled"] = dev_games
    for key, fc in (("rotation", rot_fc), ("v3_740", v3_740_all), (mode, challenger_all)):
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

    controls["rotation"] = subset(games, rot_fc)
    controls["v3_740"] = subset(games, v3_740_all)
    controls["candidate"] = subset(games, challenger_all)

    return_mins_stress = {
        (g.game_id, team): side.minutes["return"]
        for g in games
        for side, team in zip(panel[g.game_id], (g.home_team, g.away_team), strict=True)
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
        games, controls, {g.game_id: panel[g.game_id] for g in games}, eligible=True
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
        "lc_xortg_audit": lc_audit,
        "xrapm_audit": xrapm_audit,
        "control_sigma": sigma,
        "baselines": pins,
        "minutes_return": minute_report(games, panel, index),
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
                    for k in ("candidate", "v3_740", "rotation", "ten_return", "matched", "ten")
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

    arms = ("candidate", "v3_740", "rotation", "ten_return", "matched", "ten")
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
    parser = argparse.ArgumentParser(description="M12 v3 #742 v3-xRAPM evaluator")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_dev = sub.add_parser("dev", help="Run strictly-development screen and lock decision")
    p_dev.add_argument("--data", type=Path, required=True)
    p_dev.add_argument("--ratings", type=Path, required=True)
    p_dev.add_argument("--fixture", type=Path, required=True)
    p_dev.add_argument("--panel-cache", type=Path, required=True)
    p_dev.add_argument("--output", type=Path, required=True)

    p_stress = sub.add_parser("stress", help="Run one-shot locked Gold+Silver stress evaluation")
    p_stress.add_argument("--data", type=Path, required=True)
    p_stress.add_argument("--ratings", type=Path, required=True)
    p_stress.add_argument("--fixture", type=Path, required=True)
    p_stress.add_argument("--panel-cache", type=Path, required=True)
    p_stress.add_argument("--dev-lock", type=Path, required=True)
    p_stress.add_argument("--dev-sha256", type=str, required=True)
    p_stress.add_argument("--output", type=Path, required=True)

    p_close = sub.add_parser("close", help="Isolated post-decision #671 closing-spread diagnostic")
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
    elif args.cmd == "close":
        run_close(args.stress, args.decision_sha256, args.fixture, args.lines)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
