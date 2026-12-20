"""Development screen, locked Gold/Silver stress evaluation, and isolated #671 closing
diagnostic for the #740 M12 v3 Consensus + Return-EB + LC xORTG challenger.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from bil.data.sub13_reports import PINS as REPORT_PINS
from bil.data.sub13_reports import load_reports
from bil.evaluation import m12_reference as ref
from bil.evaluation import sub13_baseline as baseline
from bil.evaluation.m12_panels import paired_bootstrap
from bil.evaluation.sub13_baseline import DEV, SCOPES, STRESS, Forecast, score_b
from bil.evaluation.sub13_comparison import compare as compare_stress
from bil.evaluation.sub13_development import (
    digest,
    metrics,
    private_output,
    subset,
    write,
)
from bil.evaluation.sub13_reference import matched_reference
from bil.evaluation.sub13_rotation import Game, rotation, substitute
from bil.evaluation.sub13_shotquality import build_lc_xortg_srs
from bil.evaluation.sub13_workload import minute_report, workloads
from bil.models import m12_direct_margin_v2 as v2
from bil.models.rapm.multiseason import REPO_ROOT, _git_head
from bil.models.spm_build import checked_file, read_json
from bil.models.sub13_consensus import (
    CANDIDATE_MODES,
    CORE6_ARMS,
    PRECISION_GAMMA,
    W684_DEFAULT,
    ConsensusMode,
    compute_arm_slot_diffs,
    consensus_netdiff,
    fit_unified_consensus_head,
    return_eb_minutes,
)
from bil.models.team_outcomes import BoxIndex

VERSION = "v3-consensus-issue-740-v1"
LINES_SHA256 = "322bfd8c37090024a49de1aaf0093e94724795f133e14a33ad5e7d0bfb4467e7"
SOURCES = (
    "docs/research/v3-consensus-protocol.md",
    "src/bil/models/sub13_consensus.py",
    "src/bil/evaluation/sub13_shotquality.py",
    "src/bil/evaluation/sub13_consensus_eval.py",
    "src/bil/data/sub13_reports.py",
    "src/bil/models/sub13_minutes.py",
    "src/bil/evaluation/sub13_baseline.py",
    "src/bil/evaluation/sub13_workload.py",
    "src/bil/evaluation/sub13_rotation.py",
    "src/bil/evaluation/sub13_reference.py",
)


def provenance() -> dict[str, Any]:
    head, clean = _git_head()
    if not clean:
        raise ValueError("commit all changes before scoring")
    return {
        "version": VERSION,
        "commit": head,
        "sources": {f: digest(REPO_ROOT / f) for f in SOURCES},
        "ledger": REPORT_PINS,
        "ratings": baseline.RATINGS,
        "reference": baseline.REFERENCE,
        "tier": "retrospective_exposed",
        "seed": 535,
        "draws": 10000,
    }


def _paired_week_boot(
    rows: Sequence[Game], cand: Mapping[int, Forecast], ctrl: Mapping[int, Forecast]
) -> dict[str, Any]:
    y = np.array([g.margin for g in rows], dtype=np.float64)
    p_cand = np.array([cand[g.game_id].margin for g in rows], dtype=np.float64)
    p_ctrl = np.array([ctrl[g.game_id].margin for g in rows], dtype=np.float64)
    weeks = np.array([g.week_monday_ord for g in rows], dtype=np.int64)
    return dict(paired_bootstrap(y, p_cand, p_ctrl, weeks, draws=10000, seed=535))


def _load_m11_adapters(data: Path, fixture_dir: Path, seasons: Sequence[int]) -> dict[str, Any]:
    fixture = ref.read_fixture(fixture_dir)
    manifest = fixture.manifest
    del fixture
    frozen = read_json(checked_file(ref.FREEZE, manifest["input_hashes"]["freeze"]))
    ref.historical_record(data, frozen)
    ref.verify_export_files(data, frozen)
    return dict(ref._adapters(data, frozen, list(seasons)))


def _build_candidates(
    pool: Sequence[Game],
    avail_games: Sequence[Game],
    panel: Mapping[int, Any],
    reports: Mapping[int, Any],
    index: BoxIndex,
    adapters: Mapping[str, Any],
    lc_xortg_net: Mapping[int, float],
    modes: Sequence[ConsensusMode],
) -> tuple[
    dict[ConsensusMode, dict[int, Forecast]],
    dict[tuple[int, str], dict[int, float]],
    dict[str, float],
]:
    eb_mins, eb_rates = return_eb_minutes(avail_games, panel, reports, index)
    needed_arms = tuple(ref.ARMS) if "all10_prec_eb_lc" in modes else CORE6_ARMS
    arm_diffs = compute_arm_slot_diffs(avail_games, eb_mins, adapters, needed_arms)

    forecasts: dict[ConsensusMode, dict[int, Forecast]] = {}
    for mode in modes:
        if mode == "core6_eb_lc":
            cons = consensus_netdiff(
                pool, avail_games, arm_diffs, CORE6_ARMS, w684=W684_DEFAULT, precision_gamma=0.0
            )
        elif mode == "all10_prec_eb_lc":
            cons = consensus_netdiff(
                pool,
                avail_games,
                arm_diffs,
                ref.ARMS,
                w684=W684_DEFAULT,
                precision_gamma=PRECISION_GAMMA,
            )
        else:
            raise ValueError(f"unknown consensus mode: {mode}")
        forecasts[mode] = fit_unified_consensus_head(pool, panel, cons, lc_xortg_net)
    return forecasts, eb_mins, eb_rates


def select_dev_candidate(
    scores: Mapping[str, Any], contrasts: Mapping[str, Any]
) -> tuple[str | None, dict[str, dict[str, bool]]]:
    """Select lowest pooled dev RMSE candidate passing all prespecified dev gates."""
    checks: dict[str, dict[str, bool]] = {}
    eligible: list[str] = []
    for mode in CANDIDATE_MODES:
        beat_21 = float(scores["2021"][mode]["margin_rmse"]) < float(
            scores["2021"]["rotation"]["margin_rmse"]
        )
        beat_22 = float(scores["2022"][mode]["margin_rmse"]) < float(
            scores["2022"]["rotation"]["margin_rmse"]
        )
        ci_hi = float(contrasts["pooled"][f"{mode}_minus_rotation"]["ci_high"])
        ci_below_zero = ci_hi < 0.0
        ll_ok = (
            float(scores["pooled"][mode]["win_log_loss"])
            <= float(scores["pooled"]["rotation"]["win_log_loss"]) + 0.001
        )
        bias_ok = (
            abs(float(scores["pooled"][mode]["bias_pred_minus_actual"])) <= 1.0
            and abs(float(scores["pooled"][mode]["win_bias"])) <= 0.02
        )
        passed = beat_21 and beat_22 and ci_below_zero and ll_ok and bias_ok
        checks[mode] = {
            "beat_2021_rotation": beat_21,
            "beat_2022_rotation": beat_22,
            "pooled_ci_below_zero": ci_below_zero,
            "log_loss_ok": ll_ok,
            "bias_ok": bias_ok,
            "passed": passed,
        }
        if passed:
            eligible.append(mode)
    chosen = (
        min(eligible, key=lambda m: float(scores["pooled"][m]["margin_rmse"])) if eligible else None
    )
    return chosen, checks


def run_dev(
    data: Path,
    ratings_csv: Path,
    fixture: Path,
    panel_cache: Path,
    output: Path,
) -> dict[str, Any]:
    """Run strictly-development (2021-22 & 2022-23) screen and freeze decision before stress."""
    private_output(output)
    manifest = provenance()
    pool, ratings = baseline.load_pool(data, ratings_csv, DEV[-1])
    dev_games = [g for g in pool if g.season in DEV]
    _, logs, _ = v2.load_extended_games_and_logs(data, DEV)
    index = BoxIndex.build(logs)
    del logs
    reports = load_reports(data / "processed/injury-ledger-669/full-v6", lead_minutes=30)
    panel = workloads(dev_games, index, reports)

    # Verify exact #728 Rotation baseline parity on dev!
    updated = substitute(pool, ratings, panel, "return")
    base_min = score_b(updated)
    rot_fc = rotation(pool, updated, base_min, panel)

    lc_xortg_net, lc_audit = build_lc_xortg_srs(pool, data, panel_cache, ratings)
    del ratings
    adapters = _load_m11_adapters(data, fixture, DEV)
    cand_fc, _eb_mins, eb_rates = _build_candidates(
        pool, dev_games, panel, reports, index, adapters, lc_xortg_net, CANDIDATE_MODES
    )

    all_fc: dict[str, dict[int, Forecast]] = {
        "rotation": rot_fc,
        **{m: cand_fc[m] for m in CANDIDATE_MODES},
    }
    periods = {str(y): [g for g in dev_games if g.season == y] for y in DEV}
    periods["pooled"] = dev_games

    scores = {
        p_name: {arm: metrics(rows, subset(rows, fc)) for arm, fc in all_fc.items()}
        for p_name, rows in periods.items()
    }
    contrasts = {
        p_name: {
            f"{m}_minus_rotation": _paired_week_boot(rows, all_fc[m], all_fc["rotation"])
            for m in CANDIDATE_MODES
        }
        for p_name, rows in periods.items()
    }
    selected, checks = select_dev_candidate(scores, contrasts)

    record = {
        "manifest": manifest,
        "eb_final_rates": eb_rates,
        "lc_xortg_audit": lc_audit,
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
                "eligible": selected is not None,
                "pooled_rmse": {k: scores["pooled"][k]["margin_rmse"] for k in all_fc},
            },
            indent=2,
        ),
        flush=True,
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
    """Authenticate frozen development decision, verify dev parity, and score Gold + Silver once."""
    private_output(output)
    raw_dev = dev_lock.read_bytes()
    if hashlib.sha256(raw_dev).hexdigest() != dev_sha256:
        raise ValueError("development lock SHA-256 mismatch")
    dev = json.loads(raw_dev)
    manifest = provenance()
    if {**manifest, "commit": dev["manifest"]["commit"]} != dev["manifest"]:
        raise ValueError("source or input pin changed after development freeze")
    selected = dev["selected"]
    if not dev["eligible"] or selected not in CANDIDATE_MODES:
        raise ValueError("development screen did not qualify a stress candidate")
    mode: ConsensusMode = selected

    pool, ratings = baseline.load_pool(data, ratings_csv, STRESS[-1])
    earlier = [g for g in pool if g.season in DEV]
    games = [g for g in pool if g.season in STRESS]
    controls, sigma = baseline.stress_controls(fixture, games)
    b_fc = score_b(pool)
    controls["b"] = subset(games, b_fc)
    pins = baseline.baseline_check(games, controls["b"], controls["ten"])

    _, logs, _ = v2.load_extended_games_and_logs(data, (*DEV, *STRESS))
    index = BoxIndex.build(logs)
    del logs
    reports = load_reports(data / "processed/injury-ledger-669/full-v6", lead_minutes=30)
    avail_games = earlier + games
    panel = workloads(avail_games, index, reports)

    # Verify exact development workload parity under history extension!
    if minute_report(earlier, panel, index) != dev["minutes_return"]:
        raise ValueError("development Return workloads drifted under history extension")

    updated = substitute(pool, ratings, panel, "return")
    base_min = score_b(updated)
    rot_fc = rotation(pool, updated, base_min, panel)
    lc_xortg_net, lc_audit = build_lc_xortg_srs(pool, data, panel_cache, ratings)
    del ratings

    adapters = _load_m11_adapters(data, fixture, (*DEV, *STRESS))
    cand_fc, eb_mins, eb_rates = _build_candidates(
        pool, avail_games, panel, reports, index, adapters, lc_xortg_net, (mode,)
    )
    challenger_all = cand_fc[mode]

    # Verify exact development margin & log-loss parity (<= 1e-9) before touching stress!
    for key, fc in (("rotation", rot_fc), (mode, challenger_all)):
        for period in ("2021", "2022", "pooled"):
            rows = [g for g in earlier if period == "pooled" or str(g.season) == period]
            res = metrics(rows, subset(rows, fc))
            for stat in ("margin_rmse", "win_log_loss"):
                if not math.isclose(
                    res[stat], dev["scores"][period][key][stat], rel_tol=0.0, abs_tol=1e-9
                ):
                    raise ValueError(
                        f"development drift in {key}/{period}/{stat}: "
                        f"{res[stat]} vs {dev['scores'][period][key][stat]}"
                    )

    controls["rotation"] = subset(games, rot_fc)
    controls["candidate"] = subset(games, challenger_all)

    # Matched-minutes controls:
    # 1. ten_return: Ten + Return (primary #723 research benchmark)
    # 2. matched: Ten + Return-EB (exact challenger minutes!)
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

    # Full standard #729 comparison (candidate vs ten AND candidate vs matched [Ten+Return-EB])
    scores = compare_stress(
        games, controls, {g.game_id: panel[g.game_id] for g in games}, eligible=True
    )

    # Also compute explicit paired weekly contrasts vs Ten+Return and vs Rotation+Return!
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
            "ten_return_eb_minus_ten_return": _paired_week_boot(
                rows, controls["matched"], controls["ten_return"]
            ),
        }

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
        "control_sigma": sigma,
        "baselines": pins,
        "minutes_return": minute_report(games, panel, index),
        "extra_contrasts": extra_contrasts,
        **scores,
    }
    write(output / "decision.json", decision_record)
    print(
        json.dumps(
            {
                "decision": scores["decision"],
                "decision_sha256": digest(output / "decision.json"),
                "predictions_sha256": decision_record["predictions_sha256"],
                "combined_rmse": {
                    k: scores["scores"]["all"][k]["margin_rmse"]
                    for k in ("candidate", "rotation", "ten_return", "matched", "ten")
                },
            },
            indent=2,
        ),
        flush=True,
    )
    return decision_record


def run_close(stress_dir: Path, decision_sha256: str, fixture: Path, lines: Path) -> dict[str, Any]:
    """Isolated post-decision #671 closing-spread diagnostic (never informs selection)."""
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

    if hashlib.sha256(lines.read_bytes()).hexdigest() != LINES_SHA256:
        raise ValueError("#671 lines.parquet SHA-256 mismatch")

    with duckdb.connect() as db:
        quotes = db.execute(
            "SELECT game_id, value FROM read_parquet(?) "
            "WHERE segment='regular' AND market='spread' AND phase='close'",
            [str(lines)],
        ).fetchall()
    close_map: dict[int, float] = {}
    for key, val in quotes:
        gid = int(key)
        if gid in close_map or val is None or not math.isfinite(float(val)):
            raise ValueError("duplicate or invalid closing line")
        close_map[gid] = -float(val)

    arms = ("candidate", "rotation", "ten_return", "matched", "ten")
    scopes_out: dict[str, Any] = {}
    for scope_name, years in SCOPES.items():
        sub = [r for r in rows if r["season"] in years and r["game_id"] in close_map]
        y = np.array([r["margin"] for r in sub], dtype=np.float64)
        days = [date.fromisoformat(r["day"]) for r in sub]
        weeks = np.array([d.toordinal() - d.weekday() for d in days], dtype=np.int64)
        preds = {a: np.array([r["forecasts"][a][0] for r in sub], dtype=np.float64) for a in arms}
        preds["close"] = np.array([close_map[r["game_id"]] for r in sub], dtype=np.float64)
        scopes_out[scope_name] = {
            "n": len(sub),
            "missing": len([r for r in rows if r["season"] in years]) - len(sub),
            "rmse": {a: math.sqrt(float(np.mean((v - y) ** 2))) for a, v in preds.items()},
            "candidate_minus_close": paired_bootstrap(
                y, preds["candidate"], preds["close"], weeks, draws=10000, seed=535
            ),
        }
    out = {
        "decision_sha256": decision_sha256,
        "lines_sha256": LINES_SHA256,
        "diagnostic_only": True,
        "scopes": scopes_out,
    }
    print(json.dumps(out, indent=2, allow_nan=False))
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_dev = sub.add_parser("dev")
    for k in ("data", "ratings", "fixture", "panel-cache", "output"):
        p_dev.add_argument("--" + k, required=True, type=Path)

    p_str = sub.add_parser("stress")
    for k in ("data", "ratings", "fixture", "panel-cache", "dev-lock", "output"):
        p_str.add_argument("--" + k, required=True, type=Path)
    p_str.add_argument("--dev-sha256", required=True, type=str)

    p_cls = sub.add_parser("close")
    for k in ("stress", "fixture", "lines"):
        p_cls.add_argument("--" + k, required=True, type=Path)
    p_cls.add_argument("--decision-sha256", required=True, type=str)

    args = parser.parse_args()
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


if __name__ == "__main__":
    main()
