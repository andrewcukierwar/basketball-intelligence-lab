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
    n_games: int = 400,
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
    assert res["invariance"]["single_frozen_head_across_cohort"] is True
    assert res["decision"]["verdict"] == "advance_box_only_head_review"
    assert res["decision"]["failed_gates"] == []
    assert 0.72 <= res["metrics"]["candidate"]["empirical_80_margin_coverage"] <= 0.88


def test_leakage_parent_mismatch_and_duplicate_equivocation_fail_closed() -> None:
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
    # 3. Duplicate receipt equivocation on game 3 (appending tampered duplicate must reject game 3)
    tampered_dup = replace(
        receipts[3],
        candidate_pin=replace(
            receipts[3].candidate_pin, witness_at=receipts[3].candidate_pin.actual_tip_at
        ),
    )
    # 4. Drop game 2 (missed origin) and add an out-of-denominator receipt
    extra = replace(receipts[4], game_id="0022699999")
    receipts = receipts[:2] + receipts[3:] + [tampered_dup, extra]

    res = score_cohort(
        scheduled_game_ids=sched_ids,
        schedule_sha256=sched_sha,
        receipts=receipts,
        evidence_mode="prospective",
        bootstrap_draws=200,
    )
    d = res["denominator"]
    assert d["scheduled_games"] == 40
    assert d["verified_paired_games"] == 36
    assert d["missed_origin_games"] == 1
    assert d["rejected_receipt_games"] == 3
    assert d["out_of_denominator_receipts"] == 1
    assert d["verified_paired_games"] + d["missed_origin_games"] + d["rejected_receipt_games"] == 40
    assert d["coverage_rate"] == pytest.approx(36 / 40)
    assert res["decision"]["verdict"] == "retain_frozen_head"
    assert "coverage_ge_95pct" in res["decision"]["failed_gates"]


def test_in_cohort_refit_missing_player_sha_and_missing_comparators_are_rejected() -> None:
    sched_ids, sched_sha, receipts = _synthetic_cohort(n_games=10)

    # Game 1: mid-cohort candidate refit (new valid calibration digest)
    r1 = receipts[1]
    new_cal = _encode(
        {
            "labels_known_through_at": "2026-12-01T00:00:00+00:00",
            "fit_cutoff_at": "2026-12-02T00:00:00+00:00",
            "generated_at": "2026-12-03T00:00:00+00:00",
            "sources": {"ei": {"a": 2.1, "b": 1.0, "sigma": 13.5}},
        }
    )
    new_cal_sha = digest(new_cal)
    k_obj = json.loads(r1.candidate_forecast)
    raw = json.loads(r1.parent)["raw_margin"]
    m_new = 2.1 + 1.0 * raw
    k_obj["calibration_sha256"] = new_cal_sha
    k_obj["margin"] = m_new
    k_obj["home_win_prob"] = float(normal_cdf(np.asarray([m_new / 13.5]))[0])
    k_bytes = _encode(k_obj)
    receipts[1] = replace(
        r1,
        candidate_forecast=k_bytes,
        candidate_calibration=new_cal,
        candidate_pin=replace(
            r1.candidate_pin, witness_sha256=digest(k_bytes), calibration_sha256=new_cal_sha
        ),
    )

    # Game 2: omit player_artifact_sha256 from both control and candidate
    r2 = receipts[2]
    c2 = json.loads(r2.control_forecast)
    k2 = json.loads(r2.candidate_forecast)
    c2.pop("player_artifact_sha256")
    k2.pop("player_artifact_sha256")
    c2_b, k2_b = _encode(c2), _encode(k2)
    receipts[2] = replace(
        r2,
        control_forecast=c2_b,
        candidate_forecast=k2_b,
        control_pin=replace(r2.control_pin, witness_sha256=digest(c2_b)),
        candidate_pin=replace(r2.candidate_pin, witness_sha256=digest(k2_b)),
    )

    # Game 3: missing team_raw comparator
    receipts[3] = replace(receipts[3], team_raw=None)

    res = score_cohort(
        scheduled_game_ids=sched_ids,
        schedule_sha256=sched_sha,
        receipts=receipts,
        evidence_mode="prospective",
        bootstrap_draws=100,
    )
    assert res["denominator"]["verified_paired_games"] == 7
    assert res["denominator"]["rejected_receipt_games"] == 3
    assert res["invariance"]["single_frozen_head_across_cohort"] is False
    assert "single_frozen_head_across_cohort" in res["decision"]["failed_gates"]


def test_falsifiers_enforce_team_parity_slope_and_log_loss() -> None:
    good_ll = {
        "log_loss_ci95_game": [-0.005, -0.001],
        "log_loss_ci95_week": [-0.006, -0.001],
        "rmse_ci95_week": [-0.10, 0.01],
    }
    good_team = {
        "rmse_delta": 0.02,
        "rmse_ci95_game": [-0.05, 0.09],
        "rmse_ci95_week": [-0.06, 0.10],
        "log_loss_delta": 0.001,
        "log_loss_ci95_game": [-0.003, 0.005],
        "log_loss_ci95_week": [-0.004, 0.006],
    }
    bad_team = {
        "rmse_delta": 0.40,
        "rmse_ci95_game": [0.15, 0.65],
        "rmse_ci95_week": [0.16, 0.63],
        "log_loss_delta": 0.016,
        "log_loss_ci95_game": [0.007, 0.024],
        "log_loss_ci95_week": [0.007, 0.024],
    }

    v_team = evaluate_checkpoint2_verdict(
        coverage_rate=1.0,
        verified_games=320,
        weeks=9,
        candidate_slope=1.00,
        candidate_minus_control=good_ll,
        candidate_minus_team_daily=bad_team,
        has_hca=True,
        player_and_possession_invariant=True,
        single_frozen_head_across_cohort=True,
        evidence_mode="prospective",
    )
    assert v_team["verdict"] == "retain_frozen_head"
    assert "team_parity_rmse" in v_team["failed_gates"]
    assert "team_parity_log_loss" in v_team["failed_gates"]

    v_slope = evaluate_checkpoint2_verdict(
        coverage_rate=1.0,
        verified_games=320,
        weeks=9,
        candidate_slope=1.22,
        candidate_minus_control=good_ll,
        candidate_minus_team_daily=good_team,
        has_hca=True,
        player_and_possession_invariant=True,
        single_frozen_head_across_cohort=True,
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
        candidate_minus_team_daily=good_team,
        has_hca=True,
        player_and_possession_invariant=True,
        single_frozen_head_across_cohort=True,
        evidence_mode="prospective",
    )
    assert v_inconc["verdict"] == "retain_frozen_head"
    assert "log_loss_game_ci_below_zero" in v_inconc["failed_gates"]
    assert "log_loss_week_ci_below_zero" in v_inconc["failed_gates"]
