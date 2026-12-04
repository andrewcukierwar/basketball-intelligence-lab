"""Unit and adversarial leakage tests for #283 Checkpoint 2 separate calibration scorer."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

import numpy as np
import pytest

from bil.evaluation.eligibility import digest
from bil.models.epm_calibration_registration import ProspectivePin
from bil.models.epm_calibration_scorer import (
    GameReceipt,
    evaluate_checkpoint2_verdict,
    score_cohort,
)
from bil.models.team_outcomes import normal_cdf


def _encode(obj: dict[str, Any]) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _synthetic_cohort(
    n_games: int = 320,
    *,
    control_head: dict[str, float] | None = None,
    candidate_head: dict[str, float] | None = None,
    seed: int = 283,
) -> tuple[list[str], str, list[GameReceipt]]:
    rng = np.random.default_rng(seed)
    ctrl = control_head or {"a": 2.0, "b": 0.45, "sigma": 13.5}
    cand = candidate_head or {"a": 2.0, "b": 1.00, "sigma": 13.5}
    team_head = {"a": 2.0, "b": 1.00, "sigma": 13.5}
    hca_head = {"a": 2.0, "b": 0.0, "sigma": 15.0}

    ctrl_cal = _encode(
        {
            "labels_known_through_at": "2026-06-30T00:00:00+00:00",
            "fit_cutoff_at": "2026-07-01T00:00:00+00:00",
            "generated_at": "2026-07-02T00:00:00+00:00",
            "sources": {"ei": ctrl},
        }
    )
    cand_cal = _encode(
        {
            "labels_known_through_at": "2026-06-30T00:00:00+00:00",
            "fit_cutoff_at": "2026-07-01T00:00:00+00:00",
            "generated_at": "2026-07-02T00:00:00+00:00",
            "sources": {"ei": cand},
        }
    )
    ctrl_sha = digest(ctrl_cal)
    cand_sha = digest(cand_cal)
    sched_sha = "a" * 64

    start_day = date(2026, 12, 7)  # Monday
    sched_ids: list[str] = []
    receipts: list[GameReceipt] = []
    for i in range(n_games):
        gid = f"00226{i:05d}"
        sched_ids.append(gid)
        gday = start_day + timedelta(days=(i * 60) // n_games)  # spans 9 Monday-start weeks
        origin = datetime(gday.year, gday.month, gday.day, 18, 0, tzinfo=UTC)
        raw = float(rng.normal(0.0, 7.0))
        actual = float(2.0 + 1.0 * raw + rng.normal(0.0, 13.5))

        parent = _encode(
            {
                "game_id": gid,
                "schedule_sha256": sched_sha,
                "origin_at": origin.isoformat(),
                "fit_as_of_at": "2026-10-01T00:00:00+00:00",
                "fit_outcomes_through_at": "2026-06-30T00:00:00+00:00",
                "inputs_known_through_at": origin.isoformat(),
                "generated_at": (origin + timedelta(minutes=1)).isoformat(),
                "raw_margin": raw,
            }
        )
        p_sha = digest(parent)

        def _make_child(head: dict[str, float], cal_sha: str) -> bytes:
            m = head["a"] + head["b"] * raw
            prob = float(normal_cdf(np.asarray([m / head["sigma"]]))[0])
            return _encode(
                {
                    "game_id": gid,
                    "schedule_sha256": sched_sha,
                    "origin_at": origin.isoformat(),
                    "generated_at": (origin + timedelta(minutes=2)).isoformat(),
                    "parent_sha256": p_sha,
                    "calibration_sha256": cal_sha,
                    "player_artifact_sha256": "b" * 64,
                    "source": "ei",
                    "margin": m,
                    "home_win_prob": prob,
                }
            )

        c_bytes = _make_child(ctrl, ctrl_sha)
        k_bytes = _make_child(cand, cand_sha)

        def _make_pin(child_bytes: bytes, cal_sha: str) -> ProspectivePin:
            return ProspectivePin(
                game_id=gid,
                registered_at=origin - timedelta(days=2),
                origin_at=origin,
                deadline_at=origin + timedelta(minutes=30),
                actual_tip_at=origin + timedelta(hours=1),
                witness_at=origin + timedelta(minutes=5),
                witness_sha256=digest(child_bytes),
                parent_sha256=p_sha,
                calibration_sha256=cal_sha,
                schedule_sha256=sched_sha,
            )

        receipts.append(
            GameReceipt(
                game_id=gid,
                game_date=gday,
                parent=parent,
                control_forecast=c_bytes,
                candidate_forecast=k_bytes,
                control_calibration=ctrl_cal,
                candidate_calibration=cand_cal,
                control_pin=_make_pin(c_bytes, ctrl_sha),
                candidate_pin=_make_pin(k_bytes, cand_sha),
                actual_margin=actual,
                team_raw=raw,
                team_calibration=team_head,
                hca_calibration=hca_head,
            )
        )
    return sched_ids, sched_sha, receipts


def test_passing_prospective_cohort_advances_box_only_head_review() -> None:
    sched_ids, sched_sha, receipts = _synthetic_cohort(n_games=400)
    res = score_cohort(
        scheduled_game_ids=sched_ids,
        schedule_sha256=sched_sha,
        receipts=receipts,
        evidence_mode="prospective",
        bootstrap_draws=400,
    )
    assert res["denominator"]["verified_paired_games"] == 400
    assert res["denominator"]["coverage_rate"] == pytest.approx(1.0)
    assert res["denominator"]["weeks"] >= 8
    assert res["invariance"]["player_and_possession_invariant"] is True
    assert res["decision"]["verdict"] == "advance_box_only_head_review"
    assert res["decision"]["failed_gates"] == []
    assert 0.72 <= res["metrics"]["candidate"]["empirical_80_margin_coverage"] <= 0.88


def test_leakage_and_parent_mismatch_receipts_are_rejected_and_kept_in_denominator() -> None:
    sched_ids, sched_sha, receipts = _synthetic_cohort(n_games=40)
    # 1. Post-tip witness on game 0
    r0 = receipts[0]
    receipts[0] = replace(
        r0,
        candidate_pin=replace(r0.candidate_pin, witness_at=r0.candidate_pin.actual_tip_at),
    )
    # 2. Mismatched raw parent between control and candidate on game 1
    r1 = receipts[1]
    receipts[1] = replace(
        r1,
        candidate_pin=replace(r1.candidate_pin, parent_sha256="f" * 64),
    )
    # 3. Drop game 2 (missed origin)
    receipts = receipts[:2] + receipts[3:]

    res = score_cohort(
        scheduled_game_ids=sched_ids,
        schedule_sha256=sched_sha,
        receipts=receipts,
        evidence_mode="prospective",
        bootstrap_draws=200,
    )
    assert res["denominator"]["scheduled_games"] == 40
    assert res["denominator"]["verified_paired_games"] == 37
    assert res["denominator"]["missed_origin_games"] == 1
    assert res["denominator"]["rejected_receipt_games"] == 2
    assert res["denominator"]["coverage_rate"] == pytest.approx(37 / 40)
    assert res["decision"]["verdict"] == "retain_frozen_head"
    assert "coverage_ge_95pct" in res["decision"]["failed_gates"]


def test_falsifiers_retain_frozen_head_on_slope_miss_or_inconclusive_ci() -> None:
    v_slope = evaluate_checkpoint2_verdict(
        coverage_rate=1.0,
        verified_games=320,
        weeks=9,
        candidate_slope=1.22,
        candidate_minus_control={
            "log_loss_ci95_game": [-0.005, -0.001],
            "log_loss_ci95_week": [-0.006, -0.001],
            "rmse_ci95_week": [-0.10, 0.01],
        },
        player_and_possession_invariant=True,
        evidence_mode="prospective",
    )
    assert v_slope["verdict"] == "retain_frozen_head"
    assert "slope_in_085_115_band" in v_slope["failed_gates"]

    v_inconc = evaluate_checkpoint2_verdict(
        coverage_rate=1.0,
        verified_games=320,
        weeks=9,
        candidate_slope=1.00,
        candidate_minus_control={
            "log_loss_ci95_game": [-0.003, 0.001],
            "log_loss_ci95_week": [-0.003, 0.001],
            "rmse_ci95_week": [-0.05, 0.04],
        },
        player_and_possession_invariant=True,
        evidence_mode="prospective",
    )
    assert v_inconc["verdict"] == "retain_frozen_head"
    assert "log_loss_game_ci_below_zero" in v_inconc["failed_gates"]
    assert "log_loss_week_ci_below_zero" in v_inconc["failed_gates"]
