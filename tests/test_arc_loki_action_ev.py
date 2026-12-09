"""Unit tests for M11c.2 bottom-up action-EV possession accounting (#364)."""

from __future__ import annotations

from datetime import date

import pytest

from bil.models.arc_loki.action_ev import (
    ZONES,
    ActionPricing,
    PossessionEvent,
    PossessionRecord,
    estimate_action_pricing,
    score_possessions,
    verify_team_reconciliation,
)


def _sample_pricing() -> ActionPricing:
    return ActionPricing(
        season=2022,
        n_possessions=1000,
        mu=1.14,
        mu_trans=1.30,
        delta_trans=0.16,
        v_oreb=1.10,
        p_ft=0.78,
        p_oreb_ft=0.12,
        v_miss_ft=0.132,
        xpts_ft_trip={"1": 0.912, "2": 1.692, "3": 2.472},
        xpts_and1=0.78 + 0.22 * 0.132,
        ft_avg_k=2.0,
        ft_and1_share=0.15,
        ft_avg_xpts=1.692,
        p_make={z: (0.65 if z == "rim" else 0.37 if "3" in z else 0.45) for z in ZONES},
        p_oreb={z: 0.26 for z in ZONES},
        v_miss={z: 0.286 for z in ZONES},
        xpts={
            z: (
                0.65 * 2.0 + 0.35 * 0.286
                if z == "rim"
                else 0.37 * 3.0 + 0.63 * 0.286
                if "3" in z
                else 0.45 * 2.0 + 0.55 * 0.286
            )
            for z in ZONES
        },
        ast_share={z: 0.60 for z in ZONES},
        v_ast_sel=0.05,
        v_ast_conv=0.80,
        v_miss_avg=0.286,
        p_make_2pt_avg=0.53,
        ft_sel_avg=0.70,
        league_opp_efg=0.54,
    )


def _poss(
    pseq: int,
    off_team: str,
    def_team: str,
    off_p: tuple[str, ...],
    def_p: tuple[str, ...],
    pts: float,
    end_reason: str,
    events: tuple[PossessionEvent, ...],
) -> PossessionRecord:
    return PossessionRecord(
        game_id="0022200001",
        game_date=date(2022, 10, 20),
        season_type="regular",
        possession_seq=pseq,
        period=1,
        offense_team_id=off_team,
        defense_team_id=def_team,
        offense_players=off_p,
        defense_players=def_p,
        model_points=pts,
        end_reason=end_reason,
        events=events,
    )


def test_telescoping_shot_oreb_and1_steal_and_conservation() -> None:
    pricing = _sample_pricing()
    team_a = ("101", "102", "103", "104", "105")
    team_b = ("201", "202", "203", "204", "205")

    possessions = [
        # 1. Missed 3PT -> OReb -> Assisted Made 2PT (rim)
        _poss(
            1,
            "A",
            "B",
            team_a,
            team_b,
            2.0,
            "made_shot",
            (
                PossessionEvent(1, "shot", "A", 0.0, "101", None, None, "atb3"),
                PossessionEvent(2, "rebound", "A", 0.0, "102", None, None),
                PossessionEvent(3, "shot", "A", 2.0, "103", "104", None, "rim"),
            ),
        ),
        # 2. Blocked 2PT -> DReb
        _poss(
            2,
            "B",
            "A",
            team_b,
            team_a,
            0.0,
            "defensive_rebound",
            (
                PossessionEvent(4, "shot", "B", 0.0, "201", None, "105", "rim"),
                PossessionEvent(5, "rebound", "A", 0.0, "105", None, None),
            ),
        ),
        # 3. Live-ball steal by B (202) off A (101)
        _poss(
            3,
            "A",
            "B",
            team_a,
            team_b,
            0.0,
            "turnover",
            (PossessionEvent(6, "turnover", "A", 0.0, "101", "202", None),),
        ),
        # 4. Ensuing transition possession for B: made and-1 rim + MISSED bonus FT -> DReb by A
        _poss(
            4,
            "B",
            "A",
            team_b,
            team_a,
            2.0,
            "defensive_rebound",
            (
                PossessionEvent(7, "shot", "B", 2.0, "203", None, None, "rim"),
                PossessionEvent(8, "foul", "A", 0.0, "104", "203", None),
                PossessionEvent(9, "free_throw", "B", 0.0, "203", None, None),
                PossessionEvent(10, "rebound", "A", 0.0, "102", None, None),
            ),
        ),
        # 5. Dead-ball turnover by A
        _poss(
            5,
            "A",
            "B",
            team_a,
            team_b,
            0.0,
            "turnover",
            (PossessionEvent(11, "turnover", "A", 0.0, "103", None, None),),
        ),
        # 6. 2-FT trip by B (make 1, miss 2 -> DReb by A)
        _poss(
            6,
            "B",
            "A",
            team_b,
            team_a,
            1.0,
            "defensive_rebound",
            (
                PossessionEvent(12, "foul", "A", 0.0, "101", "204", None),
                PossessionEvent(13, "free_throw", "B", 1.0, "204", None, None),
                PossessionEvent(14, "free_throw", "B", 0.0, "204", None, None),
                PossessionEvent(15, "rebound", "A", 0.0, "105", None, None),
            ),
        ),
    ]

    ebv_acc, sub_acc, team_stats = score_possessions(
        possessions, pricing, alpha_ast=0.25, alpha_foul=0.50, collect_subskills=True
    )

    # 1. Exact team-level reconciliation (zero error on non-period-end synthetic game!)
    rec = verify_team_reconciliation(team_stats, pricing)
    assert rec["max_abs_o_err_100"] == pytest.approx(0.0, abs=1e-9)
    assert rec["max_abs_d_err_100"] == pytest.approx(0.0, abs=1e-9)
    assert rec["max_abs_net_err_100"] == pytest.approx(0.0, abs=1e-9)
    assert rec["within_tolerance"] is True

    # 2. Exact zero-sum across O and D across all players
    total_o = sum(float(v[2:6].sum()) for v in ebv_acc.values())
    total_d = sum(float(v[6:10].sum()) for v in ebv_acc.values())
    assert total_o + total_d == pytest.approx(0.0, abs=1e-12)

    # 3. Blocker (105) received direct positive d_shot_conversion on blocked rim shot
    p105 = ebv_acc[("0022200001", date(2022, 10, 20), "regular", "A", "105")]
    assert p105[7] > 0.0

    # 4. Stealer (202) received +(mu + delta_trans) on d_poss_generation
    p202 = ebv_acc[("0022200001", date(2022, 10, 20), "regular", "B", "202")]
    # Also got 1/5 of dead-ball turnover by A (+mu/5)
    assert p202[8] == pytest.approx(pricing.mu + pricing.delta_trans + pricing.mu / 5.0, abs=1e-12)

    # 5. Subskills collected accurately
    s104 = sub_acc[("0022200001", date(2022, 10, 20), "regular", "A", "104")]
    assert s104[15] == 1.0  # 1 assist
    s202 = sub_acc[("0022200001", date(2022, 10, 20), "regular", "B", "202")]
    assert s202[19] == 1.0  # 1 steal


def test_estimate_action_pricing_roundtrip() -> None:
    team_a = ("101", "102", "103", "104", "105")
    team_b = ("201", "202", "203", "204", "205")
    possessions = [
        _poss(
            1,
            "A",
            "B",
            team_a,
            team_b,
            3.0,
            "made_shot",
            (PossessionEvent(1, "shot", "A", 3.0, "101", "102", None, "corner3"),),
        ),
        _poss(
            2,
            "B",
            "A",
            team_b,
            team_a,
            0.0,
            "turnover",
            (PossessionEvent(2, "turnover", "B", 0.0, "201", "103", None),),
        ),
        _poss(
            3,
            "A",
            "B",
            team_a,
            team_b,
            2.0,
            "made_shot",
            (PossessionEvent(3, "shot", "A", 2.0, "103", None, None, "rim"),),
        ),
    ]
    pricing = estimate_action_pricing(2022, possessions)
    assert pricing.mu == pytest.approx(5.0 / 3.0, abs=1e-9)
    assert pricing.mu_trans == pytest.approx(2.0, abs=1e-9)
    assert pricing.delta_trans == pytest.approx(2.0 - 5.0 / 3.0, abs=1e-9)
    rt = ActionPricing.from_dict(pricing.to_dict())
    assert rt == pricing


def test_dead_ball_team_rebound_between_fts_grouped_as_single_trip() -> None:
    pricing = _sample_pricing()
    team_a = ("101", "102", "103", "104", "105")
    team_b = ("201", "202", "203", "204", "205")
    # Missed 1st FT -> dead-ball team rebound (p1=None) -> Made 2nd FT
    possessions = [
        _poss(
            1,
            "A",
            "B",
            team_a,
            team_b,
            1.0,
            "final_free_throw",
            (
                PossessionEvent(1, "foul", "B", 0.0, "201", "101", None),
                PossessionEvent(2, "free_throw", "A", 0.0, "101", None, None),
                PossessionEvent(3, "rebound", "A", 0.0, None, None, None),
                PossessionEvent(4, "free_throw", "A", 1.0, "101", None, None),
            ),
        )
    ]
    ebv_acc, sub_acc, team_stats = score_possessions(possessions, pricing, collect_subskills=True)
    # Exactly 1 FT trip, 2 FTA, 1 FTM, 0 OReb
    s101 = sub_acc[("0022200001", date(2022, 10, 20), "regular", "A", "101")]
    assert s101[12] == 1.0  # ft_trips
    assert s101[13] == 2.0  # fta
    assert s101[14] == 1.0  # ftm
    assert s101[18] == 0.0  # oreb
    # Exact conservation: 1.0 - mu
    rec = verify_team_reconciliation(team_stats, pricing)
    assert rec["max_abs_o_err_100"] == pytest.approx(0.0, abs=1e-9)
    assert rec["max_abs_net_err_100"] == pytest.approx(0.0, abs=1e-9)
    # Zero O-PossGen credit from dead-ball team rebound
    p101 = ebv_acc[("0022200001", date(2022, 10, 20), "regular", "A", "101")]
    assert p101[4] == pytest.approx(0.0, abs=1e-12)
