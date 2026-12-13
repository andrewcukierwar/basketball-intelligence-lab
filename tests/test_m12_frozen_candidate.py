"""Issue #571 frozen-candidate fixtures (synthetic, hand-computed gates)."""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pytest

from bil.models import m12_frozen_candidate as fc
from bil.models.m12_direct_margin import (
    DIRECT_GAME,
    DIRECT_POSSESSION,
    TEAM_DAILY,
    TEN_ARM,
    GameExample,
    ReferencePred,
    score_fold,
    win_prob,
)
from bil.models.m12_frozen_candidate import (
    SIMULATED,
    ArmForecast,
    CommonRow,
    SimForecast,
    assemble_common_rows,
    common_keys,
    evaluate_candidate_gate,
    paired_week_bootstrap,
    score_common_rows,
    select_from_gates,
)
from bil.models.m12_simulation import SimulationConfig, simulate_games, synthetic_game_input


def _prob(margin: float, sigma: float = 13.5) -> float:
    return float(win_prob(np.array([margin]), sigma)[0])


def _rows(
    n_games: int = 175,
    *,
    n_weeks: int = 25,
    direct_offset: float = 0.0,
    sim_offset: float = 4.0,
    ten_offset: float = 3.0,
) -> list[CommonRow]:
    """Games spread over ``n_weeks`` Monday weeks; offsets are pred-actual bias sizes."""
    rows: list[CommonRow] = []
    start = date(2024, 10, 21)  # a Monday
    for i in range(n_games):
        week = i % n_weeks
        day = start + timedelta(days=7 * week + (i // n_weeks) % 3)
        margin = float(((i * 7) % 31) - 15) + (2.0 if i % 3 == 0 else -1.0)
        if margin == 0.0:
            margin = 3.0
        forecasts = {
            TEN_ARM: ArmForecast(margin + ten_offset, _prob(margin + ten_offset)),
            DIRECT_GAME: ArmForecast(margin + direct_offset, _prob(margin + direct_offset)),
            DIRECT_POSSESSION: ArmForecast(margin + direct_offset + 1.0, _prob(margin + 1.0)),
            SIMULATED: ArmForecast(
                margin + sim_offset, _prob(margin + sim_offset), total_pred=220.0 + margin + 2.0
            ),
            TEAM_DAILY: ArmForecast(margin + 2.0, _prob(margin + 2.0)),
        }
        rows.append(
            CommonRow(
                game_id=700000 + i,
                season=2024,
                day=day,
                playoff=False,
                margin=margin,
                total=220.0 + margin,
                forecasts=forecasts,
                extra_totals={"deterministic_556": 221.0},
            )
        )
    return rows


def test_gate_logic_each_gate_failing_and_passing() -> None:
    ok = evaluate_candidate_gate(0.05, -0.1, 25)
    assert ok["passes_all_computable_gates"] is True
    assert ok["gate_relative_improvement_ge_1pct"] is True
    assert ok["gate_week_ci_upper_lt_0"] is True
    assert ok["gate_at_least_20_nonempty_weeks"] is True
    # exactly 1% passes; 0.5% fails
    assert evaluate_candidate_gate(0.01, -0.1, 25)["gate_relative_improvement_ge_1pct"] is True
    assert evaluate_candidate_gate(0.005, -0.1, 25)["gate_relative_improvement_ge_1pct"] is False
    assert evaluate_candidate_gate(0.005, -0.1, 25)["passes_all_computable_gates"] is False
    # CI upper must be strict < 0 (0.0 and positive fail)
    assert evaluate_candidate_gate(0.05, 0.0, 25)["gate_week_ci_upper_lt_0"] is False
    assert evaluate_candidate_gate(0.05, 0.4, 25)["passes_all_computable_gates"] is False
    # weeks: 19 fails, 20 passes
    assert evaluate_candidate_gate(0.05, -0.1, 19)["gate_at_least_20_nonempty_weeks"] is False
    assert evaluate_candidate_gate(0.05, -0.1, 19)["passes_all_computable_gates"] is False
    assert evaluate_candidate_gate(0.05, -0.1, 20)["gate_at_least_20_nonempty_weeks"] is True
    # missing values fail closed
    assert evaluate_candidate_gate(None, None, 25)["passes_all_computable_gates"] is False


def test_selection_outcomes_and_tiebreak() -> None:
    gate_table = {
        DIRECT_GAME: {"passes_all_computable_gates": True, "candidate_rmse": 13.0},
        SIMULATED: {"passes_all_computable_gates": True, "candidate_rmse": 13.5},
    }
    sel = select_from_gates(gate_table)
    assert sel["selected_candidate"] == DIRECT_GAME
    assert sel["reproduction_status"] == "pending_external_reproduction"
    assert sel["adoption_claim"] is False
    # simulated wins when strictly lower RMSE
    gate_table[SIMULATED] = {"passes_all_computable_gates": True, "candidate_rmse": 12.0}
    assert select_from_gates(gate_table)["selected_candidate"] == SIMULATED
    # exact tie -> declared order (direct first)
    gate_table[SIMULATED] = {"passes_all_computable_gates": True, "candidate_rmse": 13.0}
    assert select_from_gates(gate_table)["selected_candidate"] == DIRECT_GAME
    # none pass -> null + ten-arm retained
    none_table = {
        DIRECT_GAME: {"passes_all_computable_gates": False, "candidate_rmse": 15.0},
        SIMULATED: {"passes_all_computable_gates": False, "candidate_rmse": 16.0},
    }
    sel_none = select_from_gates(none_table)
    assert sel_none["selected_candidate"] == "null_insufficient_evidence"
    assert sel_none["retained_reference"] == TEN_ARM


def test_align_fail_closed_and_counts() -> None:
    common, counts = common_keys([1, 2, 3, 4], [3, 4, 5])
    assert common == [3, 4]
    assert counts == {
        "direct_games": 4,
        "sim_games": 3,
        "common_games": 2,
        "direct_only": 2,
        "sim_only": 1,
    }
    # duplicate keys inside the common restriction fail closed via align_keys
    with pytest.raises(ValueError):
        common_keys([1, 2, 2], [2, 3])
    with pytest.raises(ValueError):
        common_keys([1, 2], [2, 2, 3])


def _example(gid: int, day: date, margin: float) -> GameExample:
    return GameExample(
        game_id=gid,
        season=2024,
        day=day,
        playoff=False,
        margin=margin,
        netdiff_slots=margin,
        prior_netdiff_slots=0.5 * margin,
        pace=100.0,
    )


def test_assemble_simulated_is_exactly_sim_mean_not_blended() -> None:
    """Single counting: simulated forecast equals the sim draw mean exactly,
    whatever the direct forecasts say; changing direct inputs cannot move it."""
    train = [
        _example(100 + i, date(2023, 10, 24) + timedelta(days=2 * i), float((i % 9) - 4))
        for i in range(45)
    ]
    eval_ex = [
        _example(5000 + i, date(2024, 10, 22) + timedelta(days=2 * i), float(((i * 3) % 17) - 8))
        for i in range(30)
    ]
    ref = {
        e.game_id: ReferencePred(
            ten_arm_margin=e.margin + 3.0,
            ten_arm_prob=_prob(e.margin + 3.0),
            team_daily_margin=e.margin + 2.0,
            team_daily_prob=_prob(e.margin + 2.0),
        )
        for e in eval_ex
    }
    score = score_fold(eval_ex, train + eval_ex, ref, draws=5)
    sim_by_game = {
        int(e.game_id): SimForecast(
            margin_mean=7.25,  # planted: must survive verbatim
            win_prob_home=0.6,
            total_mean=215.0,
            n_succeeded=1000,
        )
        for e in eval_ex[:20]
    }
    for e in eval_ex[20:]:
        sim_by_game[int(e.game_id)] = SimForecast(0.0, 0.5, 200.0, n_succeeded=1000)
    totals = {k: 220.0 for k in sim_by_game}
    rows, counts = assemble_common_rows(score, sim_by_game, totals, {k: 219.0 for k in sim_by_game})
    assert counts["common_games"] == 30
    first = rows[0]
    assert first.forecasts[SIMULATED].margin_pred == pytest.approx(7.25)
    assert first.forecasts[SIMULATED].win_prob == pytest.approx(0.6)
    # not an average with the direct game-trained forecast for that game
    direct_pred = float(score.preds[DIRECT_GAME][0])
    assert first.forecasts[SIMULATED].margin_pred != pytest.approx((7.25 + direct_pred) / 2.0)
    assert first.forecasts[DIRECT_GAME].margin_pred == pytest.approx(direct_pred)


def test_week_bootstrap_direction_and_determinism() -> None:
    rows = _rows(175, direct_offset=0.0, ten_offset=3.0)
    margin = np.array([r.margin for r in rows])
    hw = np.array([r.home_win for r in rows], dtype=bool)
    weeks = [r.week_monday_ord for r in rows]
    cand_p, cand_pr = fc._arrays(rows, DIRECT_GAME)
    ten_p, ten_pr = fc._arrays(rows, TEN_ARM)
    a = paired_week_bootstrap(
        margin, hw, cand_p, cand_pr, ten_p, ten_pr, weeks, draws=500, seed=535
    )
    b = paired_week_bootstrap(
        margin, hw, cand_p, cand_pr, ten_p, ten_pr, weeks, draws=500, seed=535
    )
    assert a == b
    assert a["delta_rmse"] == pytest.approx(-3.0)
    assert a["delta_rmse_ci95"] is not None and a["delta_rmse_ci95"][1] < 0.0
    assert a["n_nonempty_weeks"] == 25


def test_score_selection_passes_when_candidate_perfect() -> None:
    core = score_common_rows(_rows(175, direct_offset=0.0, ten_offset=3.0), draws=1000, seed=535)
    assert core["arms"][DIRECT_GAME]["margin_rmse"] == pytest.approx(0.0)
    # relative improvement vs ten-arm (RMSE 3.0) is 100% -> direct passes gates
    assert core["gate_table"][DIRECT_GAME]["passes_all_computable_gates"] is True
    assert core["selection"]["selected_candidate"] == DIRECT_GAME
    assert core["selection"]["reproduction_status"] == "pending_external_reproduction"
    assert core["selection"]["gate4_independent_reproduction"] == "pending_external_reproduction"
    # simulated trails (offset 4.0 vs ten 3.0): fails the relative gate
    assert core["gate_table"][SIMULATED]["passes_all_computable_gates"] is False
    # matchup reported, not a gate
    assert core["matchup_simulated_minus_direct_game_trained"]["role"] == "reported_only_not_a_gate"
    assert core["matchup_simulated_minus_direct_game_trained"]["week"]["delta_rmse"] is not None


def test_score_selection_null_when_candidate_worse_than_ten_arm() -> None:
    # mirrors the expected #570/#568 outcome: challengers trail the ten-arm
    core = score_common_rows(
        _rows(175, direct_offset=2.0, sim_offset=4.0, ten_offset=0.5), draws=1000, seed=535
    )
    assert core["selection"]["selected_candidate"] == "null_insufficient_evidence"
    assert core["selection"]["retained_reference"] == TEN_ARM
    assert core["gate_table"][DIRECT_GAME]["gate_relative_improvement_ge_1pct"] is False


def test_weeks_gate_blocks_selection_despite_perfect_candidate() -> None:
    rows = _rows(70, n_weeks=10, direct_offset=0.0, ten_offset=3.0)
    assert len({r.week_monday_ord for r in rows}) == 10
    core = score_common_rows(rows, draws=500, seed=535)
    assert core["gate_table"][DIRECT_GAME]["gate_at_least_20_nonempty_weeks"] is False
    assert core["selection"]["selected_candidate"] == "null_insufficient_evidence"


def test_determinism_sim_seed_and_selection() -> None:
    game = synthetic_game_input()
    cfg = SimulationConfig(n_draws=60, seed=571, rotation_mode="expected")
    r1 = simulate_games(game, cfg)
    r2 = simulate_games(game, cfg)
    assert [d.margin for d in r1.draws] == [d.margin for d in r2.draws]
    # selection is a pure function of the rows: identical rows -> identical verdict
    rows = _rows(175, direct_offset=0.0, ten_offset=3.0)
    c1 = score_common_rows(rows, draws=1000, seed=535)["selection"]
    c2 = score_common_rows(rows, draws=1000, seed=535)["selection"]
    assert c1 == c2


def test_total_points_scored_and_ten_arm_na() -> None:
    core = score_common_rows(_rows(175), draws=200, seed=535)
    totals = core["total_points"]
    # sim total pred = actual + 2 on every row -> RMSE exactly 2
    assert totals["simulated"]["total_rmse"] == pytest.approx(2.0)
    assert totals["deterministic_556"]["status"] == "scored"
    assert totals["ten_arm_implied"]["status"] == "n_a"
    assert "margin forecasts only" in totals["ten_arm_implied"]["reason"]


def test_row_validation_and_empty_common_set() -> None:
    with pytest.raises(ValueError):
        score_common_rows([], draws=10)
    rows = _rows(7, n_weeks=2)
    with pytest.raises(ValueError):
        CommonRow(
            game_id=1,
            season=2024,
            day=date(2024, 10, 21),
            playoff=False,
            margin=1.0,
            total=None,
            forecasts={TEN_ARM: ArmForecast(1.0, 0.5)},  # missing arms
        )
    assert rows[0].week_monday_ord == week_monday(rows[0].day)


def week_monday(day: date) -> int:
    return day.toordinal() - day.weekday()


def test_direct_possession_reported_but_never_selectable() -> None:
    core = score_common_rows(_rows(175, direct_offset=0.0, ten_offset=3.0), draws=500, seed=535)
    poss = core["gate_table"][DIRECT_POSSESSION]
    assert poss["selectable"] is False
    assert poss["passes_all_computable_gates"] is False
    assert DIRECT_POSSESSION in core["arms"]


def test_module_constants_frozen_rule() -> None:
    assert fc.PRIMARY_METRIC == "margin_rmse"
    assert fc.MIN_REL_IMPROVEMENT == pytest.approx(0.01)
    assert fc.MIN_NONEMPTY_WEEKS == 20
    assert fc.BOOTSTRAP_SEED == 535
    assert fc.SIM_DRAWS_PER_GAME == 1000
    assert fc.CANDIDATE_ORDER == (DIRECT_GAME, SIMULATED)
