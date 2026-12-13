"""Synthetic tests for the #571 remainder study (#615). No real data files."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest

from bil.evaluation import m12_remainder as rem
from bil.models.m12_direct_margin import GameExample, fit_game_trained, predict_margin
from bil.models.m12_simulation import CalibrationGame, synthetic_game_input
from bil.models.m12_style_interactions import (
    StyleOpportunity,
    clip_prob,
    logit,
    predict_opportunities,
    sigmoid,
)


def _lock_kwargs(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "output": "total_points",
        "candidate": rem.TOTAL_CANDIDATE,
        "control": rem.TOTAL_CONTROL,
        "metric": "total_rmse",
        "n_paired": 1200,
        "coverage_fraction": 0.98,
        "coverage_label": "synthetic fixture",
        "control_loss": 20.0,
        "candidate_loss": 19.0,
        "week_ci_upper": -0.1,
        "n_nonempty_weeks": 25,
        "safety_relative_increase": 0.01,
        "safety_n": 200,
    }
    base.update(overrides)
    return base


def test_lock_all_pass_synthetic_locks() -> None:
    result = rem.evaluate_output_lock(**_lock_kwargs())  # type: ignore[arg-type]
    assert result["verdict"] == "locked_candidate"
    assert result["passes_all_computable_gates"] is True
    assert result["adoption_claim"] is False  # reproduction is external gate 4
    assert result["reproduction_status"] == "pending_external_reproduction"


def test_lock_coverage_gate_fails_first() -> None:
    result = rem.evaluate_output_lock(**_lock_kwargs(coverage_fraction=0.245))  # type: ignore[arg-type]
    assert result["verdict"] == "no_lock_insufficient_evidence"
    assert result["decision_reason"] == "insufficient_coverage"
    assert result["gates"]["coverage_ge_95pct"] is False


def test_lock_relative_failure_retains_control() -> None:
    result = rem.evaluate_output_lock(**_lock_kwargs(candidate_loss=20.5))  # type: ignore[arg-type]
    assert result["verdict"] == "no_lock_insufficient_evidence"
    assert result["decision_reason"] == "missed_relative_reduction_threshold_retains_control"


def test_lock_safety_failure_retains_control() -> None:
    result = rem.evaluate_output_lock(**_lock_kwargs(safety_relative_increase=0.05))  # type: ignore[arg-type]
    assert result["verdict"] == "no_lock_insufficient_evidence"
    assert result["decision_reason"] == "missed_safety_slice_threshold_retains_control"


def test_lock_missing_safety_evidence_fails_closed() -> None:
    result = rem.evaluate_output_lock(  # type: ignore[arg-type]
        **_lock_kwargs(safety_relative_increase=None, safety_n=0)
    )
    assert result["verdict"] == "no_lock_insufficient_evidence"
    assert result["gates"]["safety_slice_no_gt2pct_increase"] is False


def _example(i: int, *, rest: float | None, travel: float | None) -> GameExample:
    day = date(2023, 10, 22) + timedelta(days=i)
    netdiff = float((i % 17) - 8)
    return GameExample(
        game_id=22300000 + i,
        season=2023,
        day=day,
        playoff=False,
        margin=netdiff * 1.3 + float(i % 5),
        netdiff_slots=netdiff,
        prior_netdiff_slots=netdiff * 0.5,
        pace=100.0,
        rest_diff=rest,
        travel_diff=travel,
    )


def test_scheduling_zeroed_arm_equals_base_exactly() -> None:
    checkpoint_ord = date(2024, 1, 1).toordinal()
    with_sched = [_example(i, rest=2.0, travel=-300.0) for i in range(40)]
    zeroed = [rem.zero_scheduling_features(e) for e in with_sched]
    assert all(e.rest_diff is None and e.travel_diff is None for e in zeroed)
    w_full = fit_game_trained(with_sched, checkpoint_ord=checkpoint_ord, eval_season=2024)
    w_off = fit_game_trained(zeroed, checkpoint_ord=checkpoint_ord, eval_season=2024)
    assert w_full == w_off  # frozen fit never reads rest/travel
    for e_full, e_off in zip(with_sched, zeroed, strict=True):
        assert predict_margin(w_full, e_full.netdiff_slots, e_full.home) == predict_margin(
            w_off, e_off.netdiff_slots, e_off.home
        )
    block = rem.scheduling_ablation_block(zeroed)
    assert block["status"] == "n_a_not_in_forecast_path"
    assert block["n_rest_present"] == 0 and block["n_travel_present"] == 0


def test_style_zeroed_interaction_equals_main_effects_control() -> None:
    opp = StyleOpportunity(
        channel="rim_share",
        game_id="0022400001",
        team_id="AAA",
        opp_team_id="BBB",
        season_start_year=2024,
        game_date=date(2024, 10, 22),
        events=10.0,
        denominator=20.0,
        baseline_rate=0.4,
        own_trait=1.0,
        opp_trait=1.0,
        interaction=0.7,
        interaction_tracking=-0.5,
    )
    zeroed = rem.zero_style_interaction(opp)
    assert zeroed.interaction == 0.0 and zeroed.interaction_tracking == 0.0
    control = clip_prob(opp.baseline_rate)
    for beta in (-1.5, 0.0, 2.0):
        candidate = clip_prob(sigmoid(logit(control) + beta * zeroed.interaction))
        assert candidate == control  # beta * 0 == 0 for every fitted beta
    predictions, _fits = predict_opportunities([zeroed])
    assert predictions[0].candidate_rate == predictions[0].control_rate
    assert predictions[0].candidate_tracking_rate == predictions[0].control_rate


def _calibration(game: object) -> CalibrationGame:
    return CalibrationGame(
        game=game,  # type: ignore[arg-type]
        actual_home_points=110,
        actual_away_points=105,
        actual_ot_periods=0,
    )


def test_cell_wiring_sampled_skill_distinct_with_effects() -> None:
    game = synthetic_game_input()  # joined effects with uncertainty > 0
    cells, provenance = rem.run_all_cells([_calibration(game)], n_draws=40, seed=rem.SIM_SEED)
    assert provenance["any_effects_joined"] is True
    assert set(cells) == {rem.cell_name(s, r) for s, r in rem.CELLS}
    # Skill sampling acts only through centred personnel deltas, which are
    # identically zero under the expected rotation; the sampled-rotation
    # pair is where sampled skill must differ from fixed skill.
    fixed = cells[rem.cell_name("fixed", "sampled")][0]
    sampled = cells[rem.cell_name("sampled", "sampled")][0]
    assert sampled.margin_mean != fixed.margin_mean


def test_cell_wiring_sampled_skill_collapses_without_effects() -> None:
    from dataclasses import replace

    game = replace(synthetic_game_input(), home_effects={}, away_effects={})
    cells, provenance = rem.run_all_cells([_calibration(game)], n_draws=40, seed=rem.SIM_SEED)
    assert provenance["any_effects_joined"] is False
    assert "collapsed_identity" in str(provenance["sampled_skill_cells"])
    for rotation in ("expected", "sampled"):
        fixed = cells[rem.cell_name("fixed", rotation)][0]
        sampled = cells[rem.cell_name("sampled", rotation)][0]
        assert sampled.margin_mean == fixed.margin_mean
        assert sampled.win_prob_home == fixed.win_prob_home
        assert sampled.total_mean == fixed.total_mean


def test_deadline_accounting_fixture() -> None:
    block = rem.deadline_accounting([100.0, 100.0, 100.0, 100.0])
    assert block["cumulative_seconds"] == [100.0, 200.0, 300.0, 400.0]
    assert block["missed_deadlines"] == 1  # only the 400 s seal exceeds 300 s
    assert block["within_batch_budget"] is False
    assert block["batch_total_seconds"] == 400.0


def test_interval_coverage_math_fixture() -> None:
    actual = [-6.0, 0.0, 6.0, 7.0, -7.0, 20.0]
    pred = [0.0] * 6
    block = rem.gaussian_interval_block(actual, pred, 10.0)
    assert block["levels"]["50"]["coverage"] == pytest.approx(3 / 6)
    assert block["levels"]["50"]["mean_width"] == pytest.approx(2 * 0.6744897501960817 * 10.0)
    assert block["levels"]["95"]["n_covered"] == 5
    pits = rem.gaussian_pit([0.0, 10.0], [0.0, 0.0], 10.0)
    assert pits[0] == pytest.approx(0.5)
    summary = rem.pit_summary([0.05, 0.15, 0.25, 0.35, 0.45, 0.55, 0.65, 0.75, 0.85, 0.95])
    assert summary["mean"] == pytest.approx(0.5)
    assert summary["ks_vs_uniform"] <= 0.051
    assert summary["decile_counts"] == [1] * 10


def test_total_lock_coverage_fails_at_common_set_size() -> None:
    n = 84
    actual = [220.0 + float(i % 40) for i in range(n)]
    sim = [a + 1.0 for a in actual]
    det = [a + 3.0 for a in actual]
    weeks = [700000 + (i // 7) for i in range(n)]
    block = rem.score_total_lock(
        actual_total=actual,
        sim_total=sim,
        det_total=det,
        weeks=weeks,
        safety_mask=[i % 3 == 0 for i in range(n)],
        expected_schedule_games=1225,
        draws=500,
        seed=rem.BOOTSTRAP_SEED,
    )
    assert block["lock"]["verdict"] == "no_lock_insufficient_evidence"
    assert block["lock"]["decision_reason"] == "insufficient_coverage"
    assert block["lock"]["paired_coverage_fraction"] == pytest.approx(n / 1225)
    assert block["ten_arm_implied"]["status"] == "n_a"


def test_validate_output_refuses_overwrite_and_repo(tmp_path: Path) -> None:
    existing = tmp_path / "evidence.json"
    existing.write_text("{}", encoding="utf-8")
    with pytest.raises(FileExistsError):
        rem._validate_output(existing)
    repo_path = Path(__file__).resolve().parents[1] / "evidence-615.json"
    with pytest.raises(ValueError, match="outside the repository"):
        rem._validate_output(repo_path)


def test_safety_game_ids_normalise_leading_zero_ids() -> None:
    risky = _example(0, rest=None, travel=None)
    from dataclasses import replace

    risky = replace(risky, new_player_share_max=0.25)  # exposure slice flag
    calm = _example(1, rest=None, travel=None)
    ids = rem.safety_game_ids([risky, calm])
    assert int(risky.game_id) in ids
    assert rem._game_id_int("0022300000") == 22300000
    assert rem._game_id_int("synthetic-568") is None


def test_paired_week_rmse_delta_sign() -> None:
    actual = np.array([10.0, -10.0, 5.0, -5.0])
    perfect = actual.copy()
    off = actual + 5.0
    result = rem.paired_week_rmse_delta(actual, perfect, off, [1, 1, 2, 2], draws=200, seed=535)
    assert result["delta_rmse"] == pytest.approx(-5.0)
    assert result["delta_rmse_ci95"] is not None
