"""Synthetic fixtures for opponent-style interactions (#566, M12.7.2).

Covers projected-minutes trait aggregation, home/away exchange invariance,
strictly-earlier (future-mutation) invariance of covariates and baselines,
the skills-only fallback identity with no tracking coverage, unseen-pairing
logic, beta suppression/fitting, Holm adjustment, and a scoring smoke test.
All fixtures are in-memory; no filesystem or pinned-data access.
"""

from __future__ import annotations

import math
from datetime import date, timedelta

from bil.models.m12_style_interactions import (
    CHANNEL_SPECS,
    StyleOpportunity,
    TeamGameCount,
    aggregate_player_traits,
    dreb_weakness_trait,
    expanding_logit_baselines,
    fit_interaction_beta,
    holm_adjust,
    logit,
    predict_opportunities,
    prepare_opportunities,
    rim_pressure_trait,
    rim_protection_trait,
    score_predictions,
    sigmoid,
    tov_security_trait,
)


def opp(
    channel: str,
    idx: int,
    day: date,
    *,
    team: str = "A",
    opponent: str = "B",
    season: int = 2022,
    baseline: float = 0.30,
    own: float | None = 1.0,
    opp_trait: float | None = 2.0,
    tracking: float | None = None,
    supported: bool = False,
    events: float | None = None,
    denominator: float | None = 100.0,
) -> StyleOpportunity:
    return StyleOpportunity(
        channel=channel,
        game_id=f"002{season}{idx:06d}",
        team_id=team,
        opp_team_id=opponent,
        season_start_year=season,
        game_date=day,
        events=30.0 if events is None else events,
        denominator=denominator,
        baseline_rate=baseline,
        own_trait=own,
        opp_trait=opp_trait,
        opp_trait_tracking=tracking,
        tracking_supported=supported,
    )


# --- trait aggregation over projected minutes -----------------------------------


def test_trait_aggregation_over_projected_minutes() -> None:
    projected = {1: 36.0, 2: 12.0}
    traits = {
        "1": {"fta_per_36": 5.0, "fga_per_36": 20.0, "rim_share": 0.5, "tov_per_36": 2.0},
        "2": {"fta_per_36": 2.0, "fga_per_36": 10.0, "rim_share": 0.2, "tov_per_36": 4.0},
    }
    agg, coverage = aggregate_player_traits(projected, traits)
    assert agg["fga_per_36"] == (20.0 * 36 + 10.0 * 12) / 48
    assert agg["fta_per_36"] == (5.0 * 36 + 2.0 * 12) / 48
    assert agg["rim_share"] == (0.5 * 36 + 0.2 * 12) / 48
    assert coverage["rim_share"] == 1.0
    # Rim pressure is the ratio of aggregates plus aggregated rim share.
    expected = agg["fta_per_36"] / agg["fga_per_36"] + agg["rim_share"]  # type: ignore[operator]
    assert rim_pressure_trait(agg) == expected
    assert tov_security_trait(agg) == -((2.0 * 36 + 4.0 * 12) / 48)
    assert rim_protection_trait({"blk_per_36": 1.5}, 0.62) == 2.12
    assert rim_protection_trait({"blk_per_36": 1.5}, None) is None
    assert dreb_weakness_trait({"dreb_per_36": 6.0}) == -6.0


def test_trait_aggregation_excludes_missing_rates_not_zero() -> None:
    projected = {"1": 36.0, "2": 12.0}
    traits = {"1": {"rim_share": 0.5}, "2": {"rim_share": None}}
    agg, coverage = aggregate_player_traits(projected, traits)
    assert agg["rim_share"] == 0.5
    assert coverage["rim_share"] == 0.75


# --- expanding baseline: strictly earlier ----------------------------------------


def _count_rows(mutate_last: bool = False) -> list[TeamGameCount]:
    rows = []
    base = date(2022, 10, 1)
    pairs = [("A", "B"), ("A", "C"), ("B", "C")]
    total_games = len(pairs) * 3
    for gi in range(total_games):
        team, opponent = pairs[gi % len(pairs)]
        game_id = f"0022200{gi:04d}"
        for side_team, side_opp in ((team, opponent), (opponent, team)):
            events = 30.0
            if mutate_last and gi == total_games - 1 and side_team == team:
                events = 99.0
            rows.append(
                TeamGameCount(
                    game_id=game_id,
                    team_id=side_team,
                    opp_team_id=side_opp,
                    game_date=base + timedelta(days=gi),
                    events=events,
                    denominator=100.0,
                )
            )
    return rows


def test_expanding_baseline_future_mutation_invariance() -> None:
    before = expanding_logit_baselines(_count_rows(), prior=0.30, pseudo_count=250.0)
    after = expanding_logit_baselines(_count_rows(mutate_last=True), prior=0.30, pseudo_count=250.0)
    # Every key before the mutated final date is unchanged.
    last_game = _count_rows()[-1].game_id
    early = [k for k in before if k[0] != last_game]
    assert early
    for key in early:
        assert before[key] == after[key]


# --- exchange invariance -------------------------------------------------------------


def test_exchange_invariance_swapped_roles_same_interaction() -> None:
    # Prior history with own == opp values makes the two role statistics equal.
    rows: list[StyleOpportunity] = []
    day = date(2022, 10, 1)
    for i, value in enumerate([0.0, 1.0, 2.0, 3.0] * 3):
        rows.append(
            opp(
                "tov_rate",
                i,
                day + timedelta(days=i),
                team="A",
                opponent="B",
                own=value,
                opp_trait=value,
            )
        )
    target_day = day + timedelta(days=30)
    rows.append(opp("tov_rate", 100, target_day, team="A", opponent="B", own=3.0, opp_trait=1.0))
    rows.append(opp("tov_rate", 100, target_day, team="B", opponent="A", own=1.0, opp_trait=3.0))
    prepared = prepare_opportunities(rows)
    a_side = next(p for p in prepared if p.game_id.endswith("000100") and p.team_id == "A")
    b_side = next(p for p in prepared if p.game_id.endswith("000100") and p.team_id == "B")
    # Same game_id string is shared by both directional rows here by design.
    assert a_side.interaction == b_side.interaction


def test_team_order_permutation_invariance() -> None:
    rows = [
        opp("rim_share", i, date(2023, 1, 1) + timedelta(days=i), own=float(i % 5))
        for i in range(12)
    ]
    forward = {p.key: p for p in prepare_opportunities(rows)}
    reversed_prepared = {p.key: p for p in prepare_opportunities(list(reversed(rows)))}
    assert forward.keys() == reversed_prepared.keys()
    for key, row in forward.items():
        other = reversed_prepared[key]
        assert row.interaction == other.interaction
        assert row.interaction_tracking == other.interaction_tracking
        assert row.unseen_pairing == other.unseen_pairing


# --- strictly-earlier covariates ----------------------------------------------------


def test_future_mutation_does_not_change_earlier_interactions() -> None:
    rows = [
        opp(
            "tov_rate",
            i,
            date(2022, 10, 1) + timedelta(days=i),
            own=float(i % 7),
            opp_trait=float(i % 3),
            events=20.0 + i,
        )
        for i in range(20)
    ]
    before = prepare_opportunities(rows)
    mutated = list(rows)
    last = mutated[-1]
    mutated[-1] = StyleOpportunity(
        **{
            **last.__dict__,
            "own_trait": 999.0,
            "opp_trait": -999.0,
            "events": 0.0,
        }
    )
    after = prepare_opportunities(mutated)
    for first, second in zip(before[:-1], after[:-1], strict=True):
        assert first.interaction == second.interaction
        assert first.interaction_tracking == second.interaction_tracking
        assert first.unseen_pairing == second.unseen_pairing


# --- fallback identity (no tracking coverage) ----------------------------------------


def test_no_tracking_coverage_fallback_identity() -> None:
    rows = [
        opp(
            "tov_rate",
            i,
            date(2022, 10, 1) + timedelta(days=i),
            own=float(i % 5),
            opp_trait=float(i % 4),
        )
        for i in range(15)
    ]
    prepared = prepare_opportunities(rows)
    for row in prepared:
        assert not row.tracking_supported
        assert row.interaction_tracking == row.interaction
    predictions, _fits = predict_opportunities(prepared)
    for pred in predictions:
        assert pred.candidate_tracking_rate == pred.candidate_rate


def test_tracking_supported_row_uses_tracking_covariate() -> None:
    rows = [
        opp(
            "rim_share",
            i,
            date(2022, 10, 1) + timedelta(days=i),
            own=float(i % 5),
            opp_trait=float(i % 4),
            tracking=10.0 + i,
            supported=True,
        )
        for i in range(15)
    ]
    prepared = prepare_opportunities(rows)
    last = prepared[-1]
    assert last.tracking_supported
    assert last.interaction_tracking != last.interaction


# --- unseen pairing --------------------------------------------------------------------


def test_unseen_pairing_logic() -> None:
    day1 = date(2022, 10, 1)
    day2 = date(2022, 10, 8)
    rows = [
        opp("orb_share_box", 1, day1, team="A", opponent="B"),
        opp("orb_share_box", 2, day1, team="B", opponent="A"),
        opp("orb_share_box", 3, day2, team="A", opponent="B"),
        opp("orb_share_box", 4, day2, team="A", opponent="C"),
        opp("orb_share_box", 5, day2, team="C", opponent="A"),
    ]
    prepared = {row.key: row for row in prepare_opportunities(rows)}
    assert prepared[("orb_share_box", "0022022000001", "A")].unseen_pairing is True
    assert prepared[("orb_share_box", "0022022000003", "A")].unseen_pairing is False
    # Same-date first meetings are unseen (whole-date batching).
    assert prepared[("orb_share_box", "0022022000004", "A")].unseen_pairing is True
    assert prepared[("orb_share_box", "0022022000005", "C")].unseen_pairing is True


# --- beta fitting and suppression -------------------------------------------------------


def test_beta_recovers_planted_interaction() -> None:
    rows: list[StyleOpportunity] = []
    day = date(2022, 10, 1)
    for i in range(800):
        x = 1.0 if i % 2 == 0 else -1.0
        p = sigmoid(logit(0.30) + 0.5 * x)
        row = opp(
            "tov_rate",
            i,
            day + timedelta(days=i // 4),
            own=1.0,
            opp_trait=1.0,
            events=round(100 * p),
            denominator=100.0,
        )
        # Preset the covariate directly; fit_interaction_beta does not recompute it.
        rows.append(StyleOpportunity(**{**row.__dict__, "interaction": x, "traits_present": True}))
    fit = fit_interaction_beta(rows, channel="tov_rate", seasons_before=2023)
    assert not fit.suppressed
    assert 0.3 < fit.beta < 0.7


def test_tracking_fit_fallback_coverage_counts_skills_traits() -> None:
    # No tracking trait anywhere: the tracking covariate falls back to the
    # skills covariate, so the tracking fit must not suppress on coverage.
    rows: list[StyleOpportunity] = []
    day = date(2022, 10, 1)
    for i in range(800):
        x = 1.0 if i % 2 == 0 else -1.0
        p = sigmoid(logit(0.30) + 0.5 * x)
        row = opp(
            "orb_share_box",
            i,
            day + timedelta(days=i // 4),
            own=1.0,
            opp_trait=1.0,
            events=round(100 * p),
            denominator=100.0,
        )
        rows.append(
            StyleOpportunity(
                **{
                    **row.__dict__,
                    "interaction": x,
                    "interaction_tracking": x,
                    "traits_present": True,
                }
            )
        )
    fit = fit_interaction_beta(
        rows, channel="orb_share_box", outcome="tracking", seasons_before=2023
    )
    assert not fit.suppressed
    assert fit.trait_coverage == 1.0
    assert 0.3 < fit.beta < 0.7


def test_thin_training_suppresses_beta_to_control() -> None:
    rows = [opp("rim_share", i, date(2022, 10, 1) + timedelta(days=i)) for i in range(10)]
    fit = fit_interaction_beta(rows, channel="rim_share", seasons_before=2023)
    assert fit.suppressed
    assert fit.reason == "thin_training_rows"
    assert fit.beta == 0.0
    prepared = prepare_opportunities(rows)
    predictions, _fits = predict_opportunities(prepared)
    for pred in predictions:
        assert pred.candidate_rate == pred.control_rate


# --- Holm --------------------------------------------------------------------------------


def test_holm_adjustment_fixture() -> None:
    adjusted = holm_adjust({"a": 0.01, "b": 0.04, "c": 0.03})
    assert adjusted["a"] == 0.03
    assert adjusted["c"] == 0.06
    assert adjusted["b"] == 0.06
    assert holm_adjust({"x": None, "y": 0.5}) == {"x": None, "y": 0.5}


def test_frozen_specs_cover_three_primary_channels() -> None:
    assert set(CHANNEL_SPECS) == {"rim_share", "tov_rate", "orb_share_box"}
    assert CHANNEL_SPECS["rim_share"].expected_beta_sign == -1
    assert CHANNEL_SPECS["orb_share_box"].expected_beta_sign == 1


# --- scoring smoke ------------------------------------------------------------------------


def _smoke_opportunities() -> list[StyleOpportunity]:
    rows: list[StyleOpportunity] = []
    idx = 0
    for season in (2023, 2024):
        for channel in ("rim_share", "tov_rate", "orb_share_box"):
            for week in range(4):
                day = date(season, 10, 3) + timedelta(weeks=week)
                idx += 1
                rows.append(
                    opp(
                        channel,
                        idx,
                        day,
                        team="A",
                        opponent="B",
                        season=season,
                        own=float(week),
                        opp_trait=float(week % 3),
                        events=25.0 + week,
                    )
                )
    return rows


def test_scoring_smoke_gold_pooled_and_holm() -> None:
    prepared = prepare_opportunities(_smoke_opportunities())
    predictions, fits = predict_opportunities(prepared)
    scored = score_predictions(prepared, predictions, beta_fits=fits, draws=200, seed=535)
    assert "gold_pooled" in scored["folds"]
    assert set(scored["multiple_testing"]["holm_adjusted_p"]) == {
        "rim_share",
        "tov_rate",
        "orb_share_box",
    }
    for channel, entry in scored["primary_gold_pooled"].items():
        assert entry["verdict"] in {
            "qualified_for_adoption_review",
            "not_qualified_suppress_interaction_keep_main_effects_control",
        }
        _ = channel
    # Suppressed thin fits keep candidate == control on this smoke schedule.
    assert all(p.candidate_rate == p.control_rate for p in predictions)


def test_logit_sigmoid_roundtrip() -> None:
    for p in (0.05, 0.3, 0.9):
        assert abs(sigmoid(logit(p)) - p) < 1e-9
    assert math.log(0.3 / 0.7) == logit(0.3)
