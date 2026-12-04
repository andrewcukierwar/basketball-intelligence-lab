"""Separate Checkpoint 2 receipt verifier, scorer, and falsification verdict engine for #283.

Implements the separate scoring contract defined in
``docs/research/epm-checked-calibration-protocol.md``:
1. Verifies every scheduled game's witnessed control and candidate receipts via
   ``verify_pretip_head`` (exact SHA-256 ancestry, strict pre-tip clocks, arithmetic
   reproduction of margin and both probability tails).
2. Enforces head-only invariance (control and candidate bind identical raw parent bytes,
   origin, schedule digest, and valid SHA-256 ``player_artifact_sha256``), enforces a single
   frozen calibration head across the cohort (no in-cohort refits), fails closed on duplicate
   receipts for the same game, and keeps missed-origin and rejected games inside the full
   schedule denominator.
3. Computes matched margin RMSE/MAE, win log loss/Brier, logistic calibration intercept
   and slope with decile reliability, nominal 80% margin interval coverage, Monday-week
   slope 95% bootstrap intervals (2,000 draws, seed 39), and paired game/week intervals
   against the frozen control, daily team ridge, and home-court floor.
4. Evaluates every registered falsifier (including team parity and HCA floor) and defaults
   to ``retain_frozen_head`` on any missing lineage, inadequate coverage, slope miss,
   observed harm, or inconclusive gain.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
from collections import defaultdict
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
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

MIN_COVERAGE = 0.95
MIN_VERIFIED_GAMES = 300
MIN_WEEKS = 8
SLOPE_MIN = 0.85
SLOPE_MAX = 1.15
MAX_CANDIDATE_MINUS_CONTROL_RMSE_WEEK_UPPER = 0.05
TEAM_PARITY_RMSE_TOL = 0.05
TEAM_PARITY_LOG_LOSS_TOL = 0.0025

THRESHOLDS: dict[str, Any] = {
    "min_coverage": MIN_COVERAGE,
    "min_verified_games": MIN_VERIFIED_GAMES,
    "min_weeks": MIN_WEEKS,
    "slope_band": [SLOPE_MIN, SLOPE_MAX],
    "max_rmse_week_upper": MAX_CANDIDATE_MINUS_CONTROL_RMSE_WEEK_UPPER,
    "team_parity_rmse_tol": TEAM_PARITY_RMSE_TOL,
    "team_parity_log_loss_tol": TEAM_PARITY_LOG_LOSS_TOL,
}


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
    team_margin: float
    team_prob: float
    team_sigma: float
    hca_margin: float
    hca_prob: float
    hca_sigma: float
    control_calibration_sha256: str
    candidate_calibration_sha256: str
    team_head_key: tuple[float, float, float]
    hca_head_key: tuple[float, float]


def _is_sha256(value: Any) -> bool:
    return isinstance(value, str) and bool(SHA256_RE.fullmatch(value))


def _head_numbers(
    mapping: Mapping[str, Any] | None, *, label: str, require_b: bool = True
) -> tuple[float, float, float]:
    if not isinstance(mapping, Mapping):
        raise ValidationError(f"Missing {label} calibration head")
    a = number(mapping.get("a"), f"{label} intercept")
    b = number(mapping.get("b"), f"{label} multiplier") if require_b else 0.0
    sigma = number(mapping.get("sigma"), f"{label} sigma")
    if sigma <= 0:
        raise ValidationError(f"{label} sigma must be positive")
    return a, b, sigma


def _verify_game_pair(
    receipt: GameReceipt,
    *,
    expected_schedule_sha256: str,
    control_source: str,
    candidate_source: str,
    expected_control_calibration_sha256: str | None = None,
    expected_candidate_calibration_sha256: str | None = None,
) -> VerifiedGame:
    """Verify both arms' pre-tip receipts and enforce identical raw-parent & player invariance."""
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
    if (
        expected_control_calibration_sha256 is not None
        and receipt.control_pin.calibration_sha256 != expected_control_calibration_sha256
    ):
        raise ValidationError("Control calibration digest differs from cohort frozen head")
    if (
        expected_candidate_calibration_sha256 is not None
        and receipt.candidate_pin.calibration_sha256 != expected_candidate_calibration_sha256
    ):
        raise ValidationError("Candidate calibration digest differs from cohort frozen head")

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
    c_player_sha = c_child.get("player_artifact_sha256")
    k_player_sha = k_child.get("player_artifact_sha256")
    if not _is_sha256(c_player_sha) or not _is_sha256(k_player_sha):
        raise ValidationError("Control and candidate must both bind a valid player_artifact_sha256")
    if c_player_sha != k_player_sha:
        raise ValidationError("Control and candidate bind different player artifacts")

    c_sigma = number(
        json_record(receipt.control_calibration)["sources"][control_source]["sigma"],
        "control sigma",
    )
    k_sigma = number(
        json_record(receipt.candidate_calibration)["sources"][candidate_source]["sigma"],
        "candidate sigma",
    )

    if receipt.team_raw is None:
        raise ValidationError("Missing required team_raw comparator")
    team_raw_val = number(receipt.team_raw, "team_raw")
    t_a, t_b, t_sigma = _head_numbers(receipt.team_calibration, label="team", require_b=True)
    t_margin = number(t_a + t_b * team_raw_val, "team margin")
    t_prob = float(normal_cdf(np.asarray([t_margin / t_sigma]))[0])

    h_a, _, h_sigma = _head_numbers(receipt.hca_calibration, label="hca", require_b=False)
    h_margin = number(h_a, "hca margin")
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
        control_calibration_sha256=receipt.control_pin.calibration_sha256,
        candidate_calibration_sha256=receipt.candidate_pin.calibration_sha256,
        team_head_key=(t_a, t_b, t_sigma),
        hca_head_key=(h_a, h_sigma),
    )


def evaluate_checkpoint2_verdict(
    *,
    coverage_rate: float,
    verified_games: int,
    weeks: int,
    candidate_slope: float,
    candidate_minus_control: Mapping[str, Any],
    candidate_minus_team_daily: Mapping[str, Any] | None,
    has_hca: bool,
    player_and_possession_invariant: bool,
    single_frozen_head_across_cohort: bool,
    evidence_mode: str,
) -> dict[str, Any]:
    """Evaluate all registered #283 falsification rules and return a structured verdict."""
    ll_game_upper = float(candidate_minus_control["log_loss_ci95_game"][1])
    ll_week_upper = float(candidate_minus_control["log_loss_ci95_week"][1])
    rmse_week_upper = float(candidate_minus_control["rmse_ci95_week"][1])

    team_parity_rmse = False
    team_parity_ll = False
    if candidate_minus_team_daily is not None:
        team_parity_rmse = (
            float(candidate_minus_team_daily["rmse_delta"]) <= TEAM_PARITY_RMSE_TOL
            and float(candidate_minus_team_daily["rmse_ci95_game"][0]) <= 0.0
            and float(candidate_minus_team_daily["rmse_ci95_week"][0]) <= 0.0
        )
        team_parity_ll = (
            float(candidate_minus_team_daily["log_loss_delta"]) <= TEAM_PARITY_LOG_LOSS_TOL
            and float(candidate_minus_team_daily["log_loss_ci95_game"][0]) <= 0.0
            and float(candidate_minus_team_daily["log_loss_ci95_week"][0]) <= 0.0
        )

    gates = {
        "prospective_evidence_mode": evidence_mode == "prospective",
        "player_and_possession_invariant": player_and_possession_invariant,
        "single_frozen_head_across_cohort": single_frozen_head_across_cohort,
        "coverage_ge_95pct": coverage_rate >= MIN_COVERAGE,
        "verified_games_ge_300": verified_games >= MIN_VERIFIED_GAMES,
        "weeks_ge_8": weeks >= MIN_WEEKS,
        "slope_in_085_115_band": SLOPE_MIN <= candidate_slope <= SLOPE_MAX,
        "log_loss_game_ci_below_zero": ll_game_upper < 0.0,
        "log_loss_week_ci_below_zero": ll_week_upper < 0.0,
        "rmse_week_ci_upper_le_005": rmse_week_upper <= MAX_CANDIDATE_MINUS_CONTROL_RMSE_WEEK_UPPER,
        "team_parity_rmse": team_parity_rmse,
        "team_parity_log_loss": team_parity_ll,
        "hca_floor_reported": has_hca,
    }
    failed = [name for name, ok in gates.items() if not ok]
    verdict = "advance_box_only_head_review" if not failed else "retain_frozen_head"
    return {
        "verdict": verdict,
        "gates": gates,
        "failed_gates": failed,
        "thresholds": dict(THRESHOLDS),
    }


def score_cohort(
    *,
    scheduled_game_ids: Sequence[str],
    schedule_sha256: str,
    receipts: Sequence[GameReceipt],
    control_source: str = "ei",
    candidate_source: str = "ei",
    expected_control_calibration_sha256: str | None = None,
    expected_candidate_calibration_sha256: str | None = None,
    evidence_mode: str = "prospective",
    bootstrap_draws: int = BOOTSTRAP_DRAWS,
    bootstrap_seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Verify receipts across the full schedule denominator and compute Checkpoint 2 metrics."""
    denom_set = set(scheduled_game_ids)
    if len(denom_set) != len(scheduled_game_ids) or not denom_set:
        raise ValidationError("Scheduled denominator must be non-empty and unique")

    grouped: dict[str, list[GameReceipt]] = defaultdict(list)
    out_of_denominator: list[dict[str, str]] = []
    for rec in receipts:
        if rec.game_id not in denom_set:
            out_of_denominator.append(
                {"game_id": rec.game_id, "reason": "Receipt game_id outside schedule denominator"}
            )
            continue
        grouped[rec.game_id].append(rec)

    verified: list[VerifiedGame] = []
    missed_origin_games: list[str] = []
    rejected_games: list[dict[str, str]] = []

    ctrl_head_sha = expected_control_calibration_sha256
    cand_head_sha = expected_candidate_calibration_sha256
    team_head_ref: tuple[float, float, float] | None = None
    hca_head_ref: tuple[float, float] | None = None

    for gid in scheduled_game_ids:
        items = grouped.get(gid)
        if not items:
            missed_origin_games.append(gid)
            continue
        if len(items) > 1:
            rejected_games.append(
                {
                    "game_id": gid,
                    "reason": f"Duplicate receipts for game_id ({len(items)} submitted; fail closed)",
                }
            )
            continue
        try:
            vg = _verify_game_pair(
                items[0],
                expected_schedule_sha256=schedule_sha256,
                control_source=control_source,
                candidate_source=candidate_source,
                expected_control_calibration_sha256=ctrl_head_sha,
                expected_candidate_calibration_sha256=cand_head_sha,
            )
            if ctrl_head_sha is None:
                ctrl_head_sha = vg.control_calibration_sha256
            if cand_head_sha is None:
                cand_head_sha = vg.candidate_calibration_sha256
            if team_head_ref is None:
                team_head_ref = vg.team_head_key
            elif vg.team_head_key != team_head_ref:
                raise ValidationError("Team comparator calibration changed within cohort")
            if hca_head_ref is None:
                hca_head_ref = vg.hca_head_key
            elif vg.hca_head_key != hca_head_ref:
                raise ValidationError("HCA floor calibration changed within cohort")
            verified.append(vg)
        except ValidationError as exc:
            rejected_games.append({"game_id": gid, "reason": str(exc)})

    n_sched = len(scheduled_game_ids)
    n_ver = len(verified)
    coverage = n_ver / n_sched
    single_head = (
        len({g.control_calibration_sha256 for g in verified}) <= 1
        and len({g.candidate_calibration_sha256 for g in verified}) <= 1
        and len({g.team_head_key for g in verified}) <= 1
        and len({g.hca_head_key for g in verified}) <= 1
        and not any(
            "calibration" in r["reason"].lower() and "cohort" in r["reason"].lower()
            for r in rejected_games
        )
    )

    if n_ver == 0:
        return {
            "version": VERSION,
            "evidence_mode": evidence_mode,
            "schedule_sha256": schedule_sha256,
            "denominator": {
                "scheduled_games": n_sched,
                "verified_paired_games": 0,
                "weeks": 0,
                "coverage_rate": 0.0,
                "missed_origin_games": len(missed_origin_games),
                "rejected_receipt_games": len(rejected_games),
                "out_of_denominator_receipts": len(out_of_denominator),
                "rejections": rejected_games,
                "out_of_denominator": out_of_denominator,
            },
            "invariance": {
                "player_and_possession_invariant": False,
                "single_frozen_head_across_cohort": single_head,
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
                "thresholds": dict(THRESHOLDS),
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

    t_m = np.asarray([g.team_margin for g in verified], dtype=np.float64)
    t_p = np.asarray([g.team_prob for g in verified], dtype=np.float64)
    t_s = np.asarray([g.team_sigma for g in verified], dtype=np.float64)

    h_m = np.asarray([g.hca_margin for g in verified], dtype=np.float64)
    h_p = np.asarray([g.hca_prob for g in verified], dtype=np.float64)
    h_s = np.asarray([g.hca_sigma for g in verified], dtype=np.float64)

    arms_metrics: dict[str, Any] = {
        "control": _arm_stats(c_m, c_p, c_s),
        "candidate": _arm_stats(k_m, k_p, k_s),
        "team_daily": _arm_stats(t_m, t_p, t_s),
        "hca": _arm_stats(h_m, h_p, h_s),
    }
    contrasts: dict[str, Any] = {
        "candidate_minus_control": paired(y, (k_m, k_p), (c_m, c_p), clusters),
        "candidate_minus_team_daily": paired(y, (k_m, k_p), (t_m, t_p), clusters),
        "control_minus_team_daily": paired(y, (c_m, c_p), (t_m, t_p), clusters),
        "candidate_minus_hca": paired(y, (k_m, k_p), (h_m, h_p), clusters),
    }

    cand_slope = float(arms_metrics["candidate"]["calibration"]["slope"])
    decision = evaluate_checkpoint2_verdict(
        coverage_rate=coverage,
        verified_games=n_ver,
        weeks=n_weeks,
        candidate_slope=cand_slope,
        candidate_minus_control=contrasts["candidate_minus_control"],
        candidate_minus_team_daily=contrasts["candidate_minus_team_daily"],
        has_hca=True,
        player_and_possession_invariant=True,
        single_frozen_head_across_cohort=single_head,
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
            "rejected_receipt_games": len(rejected_games),
            "out_of_denominator_receipts": len(out_of_denominator),
            "rejections": rejected_games,
            "out_of_denominator": out_of_denominator,
        },
        "invariance": {
            "player_and_possession_invariant": True,
            "single_frozen_head_across_cohort": single_head,
            "control_calibration_sha256": ctrl_head_sha,
            "candidate_calibration_sha256": cand_head_sha,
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
    sched_ids = [r["game_id"] for r in rows]
    if set(outcomes) != set(sched_ids):
        raise ValueError("2024-25 transfer replay outcome keys differ from pinned raw.csv")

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

    receipts: list[GameReceipt] = []
    for r in rows:
        gid = r["game_id"]
        gday = date.fromisoformat(r["date"])
        g_out = outcomes[gid]
        if (r["date"], r["home"], r["away"]) != (g_out.day.isoformat(), g_out.home, g_out.away):
            raise ValueError(f"Outcome identity mismatch for {gid}")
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
        expected_control_calibration_sha256=ctrl_cal_sha,
        expected_candidate_calibration_sha256=cand_cal_sha,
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
                "denominator": {
                    k: v
                    for k, v in res["denominator"].items()
                    if k not in ("rejections", "out_of_denominator")
                },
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
