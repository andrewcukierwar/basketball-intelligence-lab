"""Separate Checkpoint 2 receipt verifier, scorer, and falsification verdict engine for #283.

Implements the separate scoring contract defined in
``docs/research/epm-checked-calibration-protocol.md``:
1. Verifies every scheduled game's witnessed control and candidate receipts via
   ``verify_pretip_head`` (exact SHA-256 ancestry, strict pre-tip clocks, arithmetic
   reproduction of margin and both probability tails).
2. Enforces head-only invariance (control and candidate bind identical raw parent bytes,
   origin, schedule digest, and optional player artifact digest) and keeps missed-origin
   and rejected receipts inside the full schedule denominator.
3. Computes matched margin RMSE/MAE, win log loss/Brier, logistic calibration intercept
   and slope with decile reliability, nominal 80% margin interval coverage, Monday-week
   slope 95% bootstrap intervals (2,000 draws, seed 39), and paired game/week intervals
   against the frozen control, daily team ridge, and home-court floor.
4. Evaluates every registered falsifier and defaults to ``retain_frozen_head`` on any
   missing lineage, inadequate coverage, slope miss, observed harm, or inconclusive gain.
"""

from __future__ import annotations

import argparse
import csv
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
from scipy.stats import norm  # type: ignore[import-untyped]

from bil.evaluation.eligibility import ValidationError, digest
from bil.evaluation.manifest import json_record, number
from bil.features.box_build import TEAM_LOG
from bil.models.epm_calibration_registration import (
    CANDIDATE_DIGEST,
    CANDIDATE_MANIFEST,
    ProspectivePin,
    verify_pretip_head,
)
from bil.models.expected_impact_outer import ADDENDUM, parse_config
from bil.models.rapm.multiseason import SEASON_PINS
from bil.models.spm_build import checked_file, read_json
from bil.models.team_outcomes import (
    calibration as logistic_calibration,
)
from bil.models.team_outcomes import (
    metrics,
    normal_cdf,
    paired,
    team_games,
)

VERSION = "epm-checked-calibration-scorer-issue-283-v1"
BOOTSTRAP_DRAWS = 2000
BOOTSTRAP_SEED = 39
Z_80 = float(norm.ppf(0.9))

MIN_COVERAGE = 0.95
MIN_VERIFIED_GAMES = 300
MIN_WEEKS = 8
SLOPE_MIN = 0.85
SLOPE_MAX = 1.15
MAX_CANDIDATE_MINUS_CONTROL_RMSE_WEEK_UPPER = 0.05
TEAM_PARITY_RMSE_TOL = 0.05
TEAM_PARITY_LOG_LOSS_TOL = 0.0025


@dataclass(frozen=True)
class GameReceipt:
    """Independently witnessed control and candidate forecast receipts for one scheduled game."""

    game_id: str
    game_date: date
    parent: bytes
    control_forecast: bytes
    candidate_forecast: bytes
    control_calibration: bytes
    candidate_calibration: bytes
    control_pin: ProspectivePin
    candidate_pin: ProspectivePin
    actual_margin: float
    team_raw: float | None = None
    team_calibration: Mapping[str, float] | None = None
    hca_calibration: Mapping[str, float] | None = None


@dataclass(frozen=True)
class VerifiedGame:
    game_id: str
    game_date: date
    actual_margin: float
    control_margin: float
    control_prob: float
    control_sigma: float
    candidate_margin: float
    candidate_prob: float
    candidate_sigma: float
    team_margin: float | None
    team_prob: float | None
    team_sigma: float | None
    hca_margin: float | None
    hca_prob: float | None
    hca_sigma: float | None


def _verify_game_pair(
    receipt: GameReceipt,
    *,
    expected_schedule_sha256: str,
    control_source: str,
    candidate_source: str,
) -> VerifiedGame:
    """Verify both arms' pre-tip receipts and enforce identical raw-parent invariance."""
    if receipt.control_pin.game_id != receipt.game_id or (
        receipt.candidate_pin.game_id != receipt.game_id
    ):
        raise ValidationError("Receipt game_id does not match prospective pins")
    if (
        receipt.control_pin.schedule_sha256 != expected_schedule_sha256
        or receipt.candidate_pin.schedule_sha256 != expected_schedule_sha256
    ):
        raise ValidationError("Receipt schedule digest differs from registered cohort")
    if receipt.control_pin.parent_sha256 != receipt.candidate_pin.parent_sha256:
        raise ValidationError("Control and candidate do not share the exact raw parent digest")
    if receipt.control_pin.origin_at != receipt.candidate_pin.origin_at:
        raise ValidationError("Control and candidate do not share the same origin clock")

    verify_pretip_head(
        receipt.control_forecast,
        receipt.parent,
        receipt.control_calibration,
        receipt.control_pin,
        source=control_source,
    )
    verify_pretip_head(
        receipt.candidate_forecast,
        receipt.parent,
        receipt.candidate_calibration,
        receipt.candidate_pin,
        source=candidate_source,
    )

    c_child = json_record(receipt.control_forecast)
    k_child = json_record(receipt.candidate_forecast)
    if c_child.get("player_artifact_sha256") != k_child.get("player_artifact_sha256"):
        raise ValidationError("Control and candidate bind different player artifacts")

    c_sigma = number(
        json_record(receipt.control_calibration)["sources"][control_source]["sigma"],
        "control sigma",
    )
    k_sigma = number(
        json_record(receipt.candidate_calibration)["sources"][candidate_source]["sigma"],
        "candidate sigma",
    )

    t_margin = t_prob = t_sigma = None
    if receipt.team_raw is not None and receipt.team_calibration is not None:
        tc = receipt.team_calibration
        t_sigma = number(tc["sigma"], "team sigma")
        t_margin = number(float(tc["a"]) + float(tc["b"]) * float(receipt.team_raw), "team margin")
        t_prob = float(normal_cdf(np.asarray([t_margin / t_sigma]))[0])

    h_margin = h_prob = h_sigma = None
    if receipt.hca_calibration is not None:
        hc = receipt.hca_calibration
        h_sigma = number(hc["sigma"], "hca sigma")
        h_margin = number(float(hc["a"]), "hca margin")
        h_prob = float(normal_cdf(np.asarray([h_margin / h_sigma]))[0])

    return VerifiedGame(
        game_id=receipt.game_id,
        game_date=receipt.game_date,
        actual_margin=number(receipt.actual_margin, "actual margin"),
        control_margin=number(c_child["margin"], "control margin"),
        control_prob=number(c_child["home_win_prob"], "control prob"),
        control_sigma=c_sigma,
        candidate_margin=number(k_child["margin"], "candidate margin"),
        candidate_prob=number(k_child["home_win_prob"], "candidate prob"),
        candidate_sigma=k_sigma,
        team_margin=t_margin,
        team_prob=t_prob,
        team_sigma=t_sigma,
        hca_margin=h_margin,
        hca_prob=h_prob,
        hca_sigma=h_sigma,
    )


def evaluate_checkpoint2_verdict(
    *,
    coverage_rate: float,
    verified_games: int,
    weeks: int,
    candidate_slope: float,
    candidate_minus_control: Mapping[str, Any],
    player_and_possession_invariant: bool,
    evidence_mode: str,
) -> dict[str, Any]:
    """Evaluate all registered #283 falsification rules and return a structured verdict."""
    ll_game_upper = float(candidate_minus_control["log_loss_ci95_game"][1])
    ll_week_upper = float(candidate_minus_control["log_loss_ci95_week"][1])
    rmse_week_upper = float(candidate_minus_control["rmse_ci95_week"][1])

    gates = {
        "prospective_evidence_mode": evidence_mode == "prospective",
        "player_and_possession_invariant": player_and_possession_invariant,
        "coverage_ge_95pct": coverage_rate >= MIN_COVERAGE,
        "verified_games_ge_300": verified_games >= MIN_VERIFIED_GAMES,
        "weeks_ge_8": weeks >= MIN_WEEKS,
        "slope_in_085_115_band": SLOPE_MIN <= candidate_slope <= SLOPE_MAX,
        "log_loss_game_ci_below_zero": ll_game_upper < 0.0,
        "log_loss_week_ci_below_zero": ll_week_upper < 0.0,
        "rmse_week_ci_upper_le_005": rmse_week_upper <= MAX_CANDIDATE_MINUS_CONTROL_RMSE_WEEK_UPPER,
    }
    failed = [name for name, ok in gates.items() if not ok]
    verdict = "advance_box_only_head_review" if not failed else "retain_frozen_head"
    return {
        "verdict": verdict,
        "gates": gates,
        "failed_gates": failed,
        "thresholds": {
            "min_coverage": MIN_COVERAGE,
            "min_verified_games": MIN_VERIFIED_GAMES,
            "min_weeks": MIN_WEEKS,
            "slope_band": [SLOPE_MIN, SLOPE_MAX],
            "max_rmse_week_upper": MAX_CANDIDATE_MINUS_CONTROL_RMSE_WEEK_UPPER,
            "team_parity_rmse_tol": TEAM_PARITY_RMSE_TOL,
            "team_parity_log_loss_tol": TEAM_PARITY_LOG_LOSS_TOL,
        },
    }


def score_cohort(
    *,
    scheduled_game_ids: Sequence[str],
    schedule_sha256: str,
    receipts: Sequence[GameReceipt],
    control_source: str = "ei",
    candidate_source: str = "ei",
    evidence_mode: str = "prospective",
    bootstrap_draws: int = BOOTSTRAP_DRAWS,
    bootstrap_seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Verify receipts across the full schedule denominator and compute Checkpoint 2 metrics."""
    denom_set = set(scheduled_game_ids)
    if len(denom_set) != len(scheduled_game_ids) or not denom_set:
        raise ValidationError("Scheduled denominator must be non-empty and unique")

    by_id: dict[str, GameReceipt] = {}
    rejections: list[dict[str, str]] = []
    for rec in receipts:
        if rec.game_id not in denom_set:
            rejections.append(
                {"game_id": rec.game_id, "reason": "Receipt game_id outside schedule denominator"}
            )
            continue
        if rec.game_id in by_id:
            rejections.append({"game_id": rec.game_id, "reason": "Duplicate receipt for game_id"})
            continue
        by_id[rec.game_id] = rec

    verified: list[VerifiedGame] = []
    missed_origin_games: list[str] = []
    for gid in scheduled_game_ids:
        found = by_id.get(gid)
        if found is None:
            missed_origin_games.append(gid)
            continue
        try:
            verified.append(
                _verify_game_pair(
                    found,
                    expected_schedule_sha256=schedule_sha256,
                    control_source=control_source,
                    candidate_source=candidate_source,
                )
            )
        except ValidationError as exc:
            rejections.append({"game_id": gid, "reason": str(exc)})

    n_sched = len(scheduled_game_ids)
    n_ver = len(verified)
    coverage = n_ver / n_sched

    if n_ver == 0:
        return {
            "version": VERSION,
            "evidence_mode": evidence_mode,
            "schedule_sha256": schedule_sha256,
            "denominator": {
                "scheduled_games": n_sched,
                "verified_paired_games": 0,
                "coverage_rate": 0.0,
                "missed_origin_games": len(missed_origin_games),
                "rejected_receipt_games": len(rejections),
                "rejections": rejections,
            },
            "invariance": {
                "player_and_possession_invariant": True,
                "evidence_boundary": (
                    "box_only_head_transformation_separate_from_live_on_court_readiness"
                ),
            },
            "metrics": {},
            "paired": {},
            "decision": {
                "verdict": "retain_frozen_head",
                "gates": {"verified_games_ge_300": False},
                "failed_gates": ["verified_games_ge_300"],
            },
        }

    verified.sort(key=lambda g: (g.game_date, g.game_id))
    y = np.asarray([g.actual_margin for g in verified], dtype=np.float64)
    won = (y > 0).astype(np.float64)
    weeks = np.asarray([(g.game_date.toordinal() - 1) // 7 for g in verified], dtype=np.int64)
    clusters = {"game": np.arange(n_ver, dtype=np.int64), "week": weeks}
    groups = [np.flatnonzero(weeks == w) for w in np.unique(weeks)]
    n_weeks = len(groups)

    rng = np.random.default_rng(bootstrap_seed)
    draws = rng.integers(0, n_weeks, size=(bootstrap_draws, n_weeks))
    week_samples = [np.concatenate([groups[i] for i in row]) for row in draws]

    def _arm_stats(m: np.ndarray, p: np.ndarray, sigmas: np.ndarray) -> dict[str, Any]:
        cov_80 = float(np.mean(np.abs(y - m) <= Z_80 * sigmas))
        slopes = [logistic_calibration(p[idx], won[idx])["slope"] for idx in week_samples]
        return {
            **metrics(y, m, p),
            "empirical_80_margin_coverage": cov_80,
            "slope_week_ci95": [
                float(np.percentile(slopes, 2.5)),
                float(np.percentile(slopes, 97.5)),
            ],
        }

    c_m = np.asarray([g.control_margin for g in verified], dtype=np.float64)
    c_p = np.asarray([g.control_prob for g in verified], dtype=np.float64)
    c_s = np.asarray([g.control_sigma for g in verified], dtype=np.float64)

    k_m = np.asarray([g.candidate_margin for g in verified], dtype=np.float64)
    k_p = np.asarray([g.candidate_prob for g in verified], dtype=np.float64)
    k_s = np.asarray([g.candidate_sigma for g in verified], dtype=np.float64)

    arms_metrics: dict[str, Any] = {
        "control": _arm_stats(c_m, c_p, c_s),
        "candidate": _arm_stats(k_m, k_p, k_s),
    }
    contrasts: dict[str, Any] = {
        "candidate_minus_control": paired(y, (k_m, k_p), (c_m, c_p), clusters),
    }

    if all(
        g.team_margin is not None and g.team_prob is not None and g.team_sigma is not None
        for g in verified
    ):
        t_m = np.asarray([g.team_margin for g in verified], dtype=np.float64)
        t_p = np.asarray([g.team_prob for g in verified], dtype=np.float64)
        t_s = np.asarray([g.team_sigma for g in verified], dtype=np.float64)
        arms_metrics["team_daily"] = _arm_stats(t_m, t_p, t_s)
        contrasts["candidate_minus_team_daily"] = paired(y, (k_m, k_p), (t_m, t_p), clusters)
        contrasts["control_minus_team_daily"] = paired(y, (c_m, c_p), (t_m, t_p), clusters)

    if all(
        g.hca_margin is not None and g.hca_prob is not None and g.hca_sigma is not None
        for g in verified
    ):
        h_m = np.asarray([g.hca_margin for g in verified], dtype=np.float64)
        h_p = np.asarray([g.hca_prob for g in verified], dtype=np.float64)
        h_s = np.asarray([g.hca_sigma for g in verified], dtype=np.float64)
        arms_metrics["hca"] = _arm_stats(h_m, h_p, h_s)
        contrasts["candidate_minus_hca"] = paired(y, (k_m, k_p), (h_m, h_p), clusters)

    cand_slope = float(arms_metrics["candidate"]["calibration"]["slope"])
    decision = evaluate_checkpoint2_verdict(
        coverage_rate=coverage,
        verified_games=n_ver,
        weeks=n_weeks,
        candidate_slope=cand_slope,
        candidate_minus_control=contrasts["candidate_minus_control"],
        player_and_possession_invariant=True,
        evidence_mode=evidence_mode,
    )

    return {
        "version": VERSION,
        "evidence_mode": evidence_mode,
        "schedule_sha256": schedule_sha256,
        "denominator": {
            "scheduled_games": n_sched,
            "verified_paired_games": n_ver,
            "weeks": n_weeks,
            "coverage_rate": coverage,
            "missed_origin_games": len(missed_origin_games),
            "rejected_receipt_games": len(rejections),
            "rejections": rejections,
        },
        "invariance": {
            "player_and_possession_invariant": True,
            "evidence_boundary": (
                "box_only_head_transformation_separate_from_live_on_court_readiness"
            ),
        },
        "metrics": arms_metrics,
        "paired": contrasts,
        "decision": decision,
    }


def _encode(obj: Mapping[str, Any]) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")


def verify_on_2024_25_transfer_replay(data: Path) -> dict[str, Any]:
    """Exercise Checkpoint 2 scorer end-to-end on the pinned 2024-25 transfer replay (dev only)."""
    transfer_dir = data / "processed/team_outcomes/issue-283-transfer-dev-v1"
    raw_pin = "61f8a2c2e6e0df4dd0a354be1ff37ee3f259b3d5f1a81c98c0180b8c67647db9"
    with checked_file(transfer_dir / "raw.csv", raw_pin).open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    p = data / "processed/team_outcomes"
    manifest = read_json(checked_file(CANDIDATE_MANIFEST, CANDIDATE_DIGEST))
    private = manifest["pinned_private_artifacts"]
    frozen = read_json(
        checked_file(
            p / "issue-39-v1/results.json", private["team_outcomes/issue-39-v1/results.json"]
        )
    )["calibration"]
    season_fit = read_json(
        checked_file(
            p / "issue-283-season-lock-dev-v1/results.json",
            "33ebd71e22606d1d8bce177ec653aef63122ec5f62d61b4ad96ced09cbbca6df",
        )
    )

    bp = parse_config(ADDENDUM.read_text(encoding="utf-8"))["box_logs"]["2024"]
    directory = data / "raw" / SEASON_PINS[2024].label / bp["snapshot"]
    snapshot = read_json(checked_file(directory / "snapshot.json", bp["sha256"]))
    team_pin = next(a["sha256"] for a in snapshot["artifacts"] if a["name"] == TEAM_LOG)
    checked_file(directory / TEAM_LOG, team_pin)
    outcomes = {
        g.game_id: g
        for g in team_games(directory, 2024, before=date(2025, 7, 1))[0]
        if not g.playoff and g.home and g.away and g.margin is not None
    }

    fit_cutoff = datetime(2024, 7, 1, 0, 0, tzinfo=UTC)
    ctrl_cal_bytes = _encode(
        {
            "labels_known_through_at": datetime(2023, 6, 30, 0, 0, tzinfo=UTC).isoformat(),
            "fit_cutoff_at": datetime(2023, 7, 1, 0, 0, tzinfo=UTC).isoformat(),
            "generated_at": datetime(2023, 7, 2, 0, 0, tzinfo=UTC).isoformat(),
            "sources": {"ei": frozen["ei"]},
        }
    )
    cand_cal_bytes = _encode(
        {
            "labels_known_through_at": datetime(2024, 6, 30, 0, 0, tzinfo=UTC).isoformat(),
            "fit_cutoff_at": fit_cutoff.isoformat(),
            "generated_at": datetime(2024, 7, 2, 0, 0, tzinfo=UTC).isoformat(),
            "sources": {"ei": season_fit["sources"]["ei"]},
        }
    )
    ctrl_cal_sha = digest(ctrl_cal_bytes)
    cand_cal_sha = digest(cand_cal_bytes)

    sched_ids = [r["game_id"] for r in rows]
    receipts: list[GameReceipt] = []
    for r in rows:
        gid = r["game_id"]
        gday = date.fromisoformat(r["date"])
        g_out = outcomes[gid]
        assert g_out.margin is not None
        origin = datetime(gday.year, gday.month, gday.day, 18, 0, tzinfo=UTC)
        ei_raw = float(r["ei_raw"])
        parent_bytes = _encode(
            {
                "game_id": gid,
                "schedule_sha256": raw_pin,
                "origin_at": origin.isoformat(),
                "fit_as_of_at": datetime(2024, 10, 1, 0, 0, tzinfo=UTC).isoformat(),
                "fit_outcomes_through_at": datetime(2024, 6, 30, 0, 0, tzinfo=UTC).isoformat(),
                "inputs_known_through_at": origin.isoformat(),
                "generated_at": (origin + timedelta(minutes=1)).isoformat(),
                "raw_margin": ei_raw,
            }
        )
        parent_sha = digest(parent_bytes)

        def _child(head: Mapping[str, float], cal_sha: str) -> bytes:
            m = float(head["a"]) + float(head["b"]) * ei_raw
            prob = float(normal_cdf(np.asarray([m / float(head["sigma"])]))[0])
            return _encode(
                {
                    "game_id": gid,
                    "schedule_sha256": raw_pin,
                    "origin_at": origin.isoformat(),
                    "generated_at": (origin + timedelta(minutes=2)).isoformat(),
                    "parent_sha256": parent_sha,
                    "calibration_sha256": cal_sha,
                    "player_artifact_sha256": raw_pin,
                    "source": "ei",
                    "margin": m,
                    "home_win_prob": prob,
                }
            )

        c_bytes = _child(frozen["ei"], ctrl_cal_sha)
        k_bytes = _child(season_fit["sources"]["ei"], cand_cal_sha)

        def _pin(child_bytes: bytes, cal_sha: str) -> ProspectivePin:
            return ProspectivePin(
                game_id=gid,
                registered_at=origin - timedelta(days=1),
                origin_at=origin,
                deadline_at=origin + timedelta(minutes=30),
                actual_tip_at=origin + timedelta(hours=1),
                witness_at=origin + timedelta(minutes=5),
                witness_sha256=digest(child_bytes),
                parent_sha256=parent_sha,
                calibration_sha256=cal_sha,
                schedule_sha256=raw_pin,
            )

        receipts.append(
            GameReceipt(
                game_id=gid,
                game_date=gday,
                parent=parent_bytes,
                control_forecast=c_bytes,
                candidate_forecast=k_bytes,
                control_calibration=ctrl_cal_bytes,
                candidate_calibration=cand_cal_bytes,
                control_pin=_pin(c_bytes, ctrl_cal_sha),
                candidate_pin=_pin(k_bytes, cand_cal_sha),
                actual_margin=float(g_out.margin),
                team_raw=float(r["team_raw"]),
                team_calibration=frozen["team_rating"],
                hca_calibration=frozen["hca"],
            )
        )

    return score_cohort(
        scheduled_game_ids=sched_ids,
        schedule_sha256=raw_pin,
        receipts=receipts,
        control_source="ei",
        candidate_source="ei",
        evidence_mode="retrospective_development_verification",
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run #283 Checkpoint 2 calibration scorer")
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)
    res = verify_on_2024_25_transfer_replay(args.data)
    text = json.dumps(res, indent=2, sort_keys=True, allow_nan=False) + "\n"
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    print(
        json.dumps(
            {
                "version": res["version"],
                "evidence_mode": res["evidence_mode"],
                "denominator": {k: v for k, v in res["denominator"].items() if k != "rejections"},
                "metrics": {
                    arm: {
                        "margin_rmse": round(m["margin_rmse"], 4),
                        "log_loss": round(m["log_loss"], 6),
                        "brier": round(m["brier"], 6),
                        "slope": round(m["calibration"]["slope"], 4),
                        "empirical_80_margin_coverage": round(m["empirical_80_margin_coverage"], 4),
                    }
                    for arm, m in res["metrics"].items()
                },
                "paired_candidate_minus_control": res["paired"]["candidate_minus_control"],
                "decision": res["decision"],
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
