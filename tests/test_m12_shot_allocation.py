"""Issue #558 shot-allocation fixtures (synthetic, FS-free, hand-computed)."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from bil.models.m12_shot_allocation import (
    ARMS,
    STAT_NAMES,
    AllocationRow,
    BoxAgg,
    HistoryCount,
    SlateInput,
    SlatePlayerInput,
    allocate_slate,
    budget_rates,
    paired_delta,
    recent_attempt_profile,
    score_allocations,
    slice_scores,
    team_budget,
)

DAY0 = date(2024, 1, 1)


def player(pid: int, **overrides: object) -> SlatePlayerInput:
    base: dict[str, object] = dict(
        player_id=pid,
        minutes=24.0,
        p_play_proxy=0.9,
        att_rates_per_min=(0.20, 0.10, 0.05),
        conv_baseline=(0.50, 0.40, 0.75),
        skills_rates=(None, None, 0.99),
        skills_supported=(False, False, True),
        neutral_points=10.0,
        neutral_threes=1.5,
    )
    base.update(overrides)
    return SlatePlayerInput(**base)  # type: ignore[arg-type]


def slate(players: tuple[SlatePlayerInput, ...], **overrides: object) -> SlateInput:
    base: dict[str, object] = dict(
        game_id="0022400001",
        team_id="T1",
        opp_team_id="T2",
        season_start_year=2024,
        game_date=DAY0,
        origin_iso="2024-01-01T00:00:00-05:00",
        basis="unconditional",
        pace48=100.0,
        budget_attempts=(50.0, 30.0, 20.0),
        players=players,
    )
    base.update(overrides)
    return SlateInput(**base)  # type: ignore[arg-type]


def simple_slate() -> SlateInput:
    return slate(
        (
            player(1, minutes=30.0, att_rates_per_min=(0.3, 0.1, 0.1)),
            player(2, minutes=30.0, att_rates_per_min=(0.1, 0.3, 0.0)),
            # fringe: appeared in <5 of last 10 -> scenario-absent in vacancy arms
            player(3, minutes=10.0, p_play_proxy=0.25, att_rates_per_min=(0.2, 0.2, 0.2)),
            # zero minutes: inactive on every arm
            player(4, minutes=0.0, p_play_proxy=0.9),
        )
    )


def test_points_identity_and_budget_reconciliation_exact():
    alloc = allocate_slate(simple_slate())
    assert set(alloc.rows[0].counts_by_arm) == set(ARMS)
    for row in alloc.rows:
        for arm in ("neutral_shares_alloc", "vacancy_redistribute", "skills_conversion"):
            c = row.counts_by_arm[arm]
            assert c[6] == pytest.approx(2 * c[3] + 3 * c[4] + c[5], abs=1e-9)
            for j in range(3):
                assert 0.0 <= c[3 + j] <= c[j] + 1e-12
    for arm in ("neutral_shares_alloc", "vacancy_redistribute", "skills_conversion"):
        for j, budget in enumerate((50.0, 30.0, 20.0)):
            total = sum(r.counts_by_arm[arm][j] for r in alloc.rows)  # type: ignore[arg-type]
            assert total == pytest.approx(budget, abs=1e-9)


def test_neutral_shares_hand_computed_minutes_weighted():
    alloc = allocate_slate(simple_slate())
    by_id = {r.player_id: r.counts_by_arm["neutral_shares_alloc"] for r in alloc.rows}
    # 2PA weights: p1 0.3*30=9, p2 0.1*30=3, p3 0.2*10=2, p4 0 -> shares 9/14, 3/14, 2/14 of 50
    assert by_id[1][0] == pytest.approx(50 * 9 / 14)
    assert by_id[2][0] == pytest.approx(50 * 3 / 14)
    assert by_id[3][0] == pytest.approx(50 * 2 / 14)
    assert by_id[4][0] == 0.0
    # 3PA weights: p1 3, p2 9, p3 2 -> 30 * 9/14 for p2
    assert by_id[2][1] == pytest.approx(30 * 9 / 14)


def test_vacancy_redistribution_no_double_count_and_dnp_zero():
    alloc = allocate_slate(simple_slate())
    by_id = {r.player_id: r for r in alloc.rows}
    # scenario-absent fringe player: exactly zero on vacancy/skills arms only
    assert all(v == 0.0 for v in by_id[3].counts_by_arm["vacancy_redistribute"])
    assert all(v == 0.0 for v in by_id[3].counts_by_arm["skills_conversion"])
    assert by_id[3].scenario_absent
    assert by_id[3].counts_by_arm["neutral_shares_alloc"][0] > 0  # neutral keeps him
    # zero-minute player: exactly zero everywhere except the external reference
    for arm in ("neutral_shares_alloc", "vacancy_redistribute", "skills_conversion"):
        assert all(v == 0.0 for v in by_id[4].counts_by_arm[arm])
    # vacated share reallocated exactly once: eligible renormalise to budget
    vac_two = sum(r.counts_by_arm["vacancy_redistribute"][0] for r in alloc.rows)  # type: ignore[arg-type]
    assert vac_two == pytest.approx(50.0, abs=1e-9)
    # eligible 2PA weights 9 and 3 -> p1 gets 50*9/12 (absorbed p3's share exactly once)
    assert by_id[1].counts_by_arm["vacancy_redistribute"][0] == pytest.approx(50 * 9 / 12)
    assert by_id[2].counts_by_arm["vacancy_redistribute"][0] == pytest.approx(50 * 3 / 12)


def test_skills_conversion_supported_fg_and_held_back_ft_fallback():
    # player(1) default: skills fg unsupported (None), ft supported at 0.99 --
    # but the loader never marks ft supported; the pure core honours the flag
    # it is given, and the loader-level held-back rule is tested via flags in
    # the real run. Here: fg2 supported at 0.8, ft unsupported -> baseline 0.75.
    p1 = player(
        1,
        minutes=20.0,
        att_rates_per_min=(0.5, 0.0, 0.5),
        skills_rates=(0.8, None, 0.99),
        skills_supported=(True, False, False),
    )
    alloc = allocate_slate(slate((p1,)))
    vac = alloc.rows[0].counts_by_arm["vacancy_redistribute"]
    skill = alloc.rows[0].counts_by_arm["skills_conversion"]
    assert vac[:3] == skill[:3]  # same shares, only conversion moves
    assert skill[3] == pytest.approx(0.8 * vac[0])  # fg2 skills conversion applied
    assert vac[3] == pytest.approx(0.5 * vac[0])
    assert skill[5] == pytest.approx(0.75 * vac[2])  # ft baseline (unsupported -> fallback)
    assert skill[5] != pytest.approx(0.99 * vac[2])


def test_neutral_baseline_is_reference_points_and_threes_only():
    alloc = allocate_slate(simple_slate())
    neutral = alloc.rows[0].counts_by_arm["neutral_baseline"]
    assert neutral[0] is None and neutral[3] is None and neutral[5] is None
    assert neutral[4] == 1.5 and neutral[6] == 10.0


def test_future_mutation_invariance_allocation_and_profile():
    first = allocate_slate(simple_slate())
    # A later slate / future record cannot change the earlier allocation.
    later = slate(
        (player(9, minutes=30.0),),
        game_id="0022400002",
        game_date=DAY0 + timedelta(days=7),
        budget_attempts=(90.0, 40.0, 30.0),
    )
    allocate_slate(later)
    again = allocate_slate(simple_slate())
    assert again.rows[0].counts_by_arm == first.rows[0].counts_by_arm
    assert again.flags == first.flags

    hist = [
        HistoryCount(DAY0 - timedelta(days=d), 7, "T1", 30.0, (6.0, 3.0, 1.0), (3.0, 1.0, 1.0))
        for d in (3, 2, 1)
    ]
    before = recent_attempt_profile(
        hist, DAY0, league_att_per_min=(0.2, 0.1, 0.05), league_conv=(0.5, 0.4, 0.7)
    )
    future = hist + [
        HistoryCount(
            DAY0 + timedelta(days=30), 7, "T1", 30.0, (99.0, 99.0, 99.0), (99.0, 99.0, 99.0)
        )
    ]
    after = recent_attempt_profile(
        future, DAY0, league_att_per_min=(0.2, 0.1, 0.05), league_conv=(0.5, 0.4, 0.7)
    )
    assert after == before


def test_recent_attempt_profile_hand_computed_and_shrinkage():
    hist = [
        HistoryCount(DAY0 - timedelta(days=2), 7, "T1", 30.0, (6.0, 3.0, 2.0), (3.0, 1.0, 2.0)),
        HistoryCount(DAY0 - timedelta(days=1), 7, "T1", 30.0, (6.0, 3.0, 0.0), (3.0, 2.0, 0.0)),
        HistoryCount(
            DAY0, 7, "T1", 30.0, (60.0, 60.0, 60.0), (60.0, 60.0, 60.0)
        ),  # origin excluded
    ]
    profile = recent_attempt_profile(
        hist,
        DAY0,
        league_att_per_min=(0.2, 0.1, 0.05),
        league_conv=(0.5, 0.4, 0.7),
        games=10,
        shrink_k=50.0,
    )
    assert profile.att_rates_per_min[0] == pytest.approx(12 / 60)
    assert profile.att_rates_per_min[1] == pytest.approx(6 / 60)
    # fg2 conversion: (6 + 50*0.5) / (12 + 50)
    assert profile.conv_baseline[0] == pytest.approx((6 + 25) / 62)
    assert not any(profile.league_fallback)
    empty = recent_attempt_profile(
        [], DAY0, league_att_per_min=(0.2, 0.1, 0.05), league_conv=(0.5, 0.4, 0.7)
    )
    assert empty.att_rates_per_min == (0.2, 0.1, 0.05)
    assert all(empty.league_fallback)


def test_budget_rates_and_team_line_reuse_coherent():
    prior_team = BoxAgg(fga=1000, fgm=450, fg3a=350, fg3m=130)
    prior_league = BoxAgg(fga=10000, fgm=4600, fg3a=3400, fg3m=1250)
    trailing = BoxAgg(fga=900, fgm=410, fg3a=320, fg3m=120, fta=250, ftm=190, tov=130, oreb=110)
    rates, flags = budget_rates(prior_team, prior_league, trailing)
    assert rates.three_share == pytest.approx(0.35)
    assert rates.made_two_per_fga == pytest.approx(320 / 1000)
    assert rates.made_three_per_fga == pytest.approx(0.13)
    assert rates.separate_trips_per_fga == 0.0 and rates.and_ones_per_fga == 0.0
    assert "budget_event_trips_zero_box_unidentifiable" in flags
    budget, _ = team_budget(100.0, prior_team, prior_league, trailing)
    assert budget.two_pa + budget.three_pa == pytest.approx(budget.core.fga, abs=1e-9)
    assert budget.free_throws == pytest.approx(budget.core.free_throws)
    assert all(v > 0 for v in budget.attempts)
    # league fallback when the team has no prior-season FGA
    _, flags2 = budget_rates(BoxAgg(), prior_league, trailing)
    assert "budget_shooting_prior_season_league_fallback" in flags2


def test_exposure_violations_recorded_not_clipped():
    # tiny minutes but large neutral share weight via extreme attempt rate
    p1 = player(1, minutes=2.0, att_rates_per_min=(2.0, 0.0, 0.0))
    p2 = player(2, minutes=38.0, att_rates_per_min=(0.01, 0.01, 0.01))
    alloc = allocate_slate(slate((p1, p2), budget_attempts=(50.0, 10.0, 5.0)))
    assert alloc.exposure_violations  # flagged...
    # ...and not clipped: p1 still receives its full renormalised share
    share_two = (2.0 * 2.0) / (2.0 * 2.0 + 0.01 * 38.0)
    assert alloc.rows[0].counts_by_arm["neutral_shares_alloc"][0] == pytest.approx(50 * share_two)


def test_invalid_slate_inputs_fail_closed():
    with pytest.raises(ValueError, match="duplicate player"):
        slate((player(1), player(1)))
    with pytest.raises(ValueError, match="budget"):
        slate((player(1),), budget_attempts=(-1.0, 0.0, 0.0))
    with pytest.raises(ValueError, match="conversions must lie"):
        player(1, conv_baseline=(1.5, 0.4, 0.7))


def make_alloc_row(pid: int, **overrides: object) -> AllocationRow:
    row_basis = str(overrides.get("basis", "unconditional"))
    alloc = allocate_slate(
        slate(
            (player(pid, minutes=24.0), player(pid + 100, minutes=20.0)),
            basis=row_basis,
        )
    )
    mine = alloc.rows[0]
    base: dict[str, object] = dict(
        game_id="0022400001",
        season_start_year=2024,
        game_date=DAY0,
        origin_iso="2024-01-01T00:00:00-05:00",
        team_id="T1",
        opp_team_id="T2",
        player_id=pid,
        eligibility_basis="historical_proxy_recent_team",
        basis=row_basis,
        minutes_basis=24.0,
        conditional_minutes=30.0,
        expected_minutes=24.0,
        p_play_proxy=0.9,
        pace48=100.0,
        budget_attempts=(50.0, 30.0, 20.0),
        counts_by_arm=dict(mine.counts_by_arm),
        actuals=(12.0, 6.0, 4.0, 6.0, 3.0, 3.0, 24.0),
        actual_minutes=24.0,
        appeared=True,
        participated=True,
        actual_basis="appeared",
    )
    base.update(overrides)
    return AllocationRow(**base)  # type: ignore[arg-type]


def test_sample_basis_separation_and_mixing_guard():
    played = make_alloc_row(1)
    # conditional-basis twin of the same player-game must not mix into proxy
    cond_twin = make_alloc_row(1, basis="conditional", minutes_basis=30.0)
    nonapp = make_alloc_row(
        2,
        appeared=False,
        participated=False,
        actual_minutes=0.0,
        actuals=(0.0,) * 7,
        actual_basis="proxy_nonappearance",
    )
    proxy = score_allocations(
        [played, nonapp],
        sample="historical_proxy_all",
        arms=("neutral_shares_alloc", "neutral_baseline"),
    )
    assert proxy["neutral_shares_alloc"]["points"]["n"] == 2
    # neutral reference: attempts unsupported (counted, not imputed), points scored
    assert proxy["neutral_baseline"]["two_pa"]["n"] == 0
    assert proxy["neutral_baseline"]["two_pa"]["n_prediction_unsupported"] == 2
    assert proxy["neutral_baseline"]["points"]["n"] == 2

    cond = score_allocations(
        [cond_twin], sample="conditional_on_playing", arms=("neutral_baseline",)
    )
    assert cond["neutral_baseline"]["points"]["n"] == 1

    with pytest.raises(ValueError, match="unconditional-basis|eligibility_basis"):
        score_allocations([played, cond_twin], sample="historical_proxy_all")
    with pytest.raises(ValueError, match="duplicate"):
        score_allocations([played, played], sample="historical_proxy_all")


def test_paired_delta_share_and_conversion_steps():
    rows = []
    for i in range(5):
        rows.append(
            make_alloc_row(
                300 + i,
                game_id=f"002240001{i}",
                game_date=DAY0 + timedelta(days=7 * i),
                origin_iso=f"2024-01-{1 + 7 * i:02d}T00:00:00-05:00",
            )
        )
    paired = paired_delta(
        rows,
        sample="historical_proxy_all",
        candidate="vacancy_redistribute",
        control="neutral_shares_alloc",
        stat="points",
        draws=20,
    )
    assert paired["n"] == 5
    assert paired["candidate"] == "vacancy_redistribute"
    # conversion step: skills vs vacancy identical attempts for these players
    # (skills fg unsupported here) -> zero delta, matched keys.
    conv = paired_delta(
        rows,
        sample="historical_proxy_all",
        candidate="skills_conversion",
        control="vacancy_redistribute",
        stat="two_pm",
        draws=10,
    )
    assert conv["delta_mae"] == pytest.approx(0.0, abs=1e-12)


def test_slice_scores_buckets_exist():
    rows = [make_alloc_row(1), make_alloc_row(2, minutes_basis=5.0, trade_first_game=True)]
    slices = slice_scores(rows, sample="historical_proxy_all")
    assert slices["low_minute"]["low_minute_lt10"]["neutral_shares_alloc"]["points"]["n"] == 1
    assert (
        slices["trade_first_game"]["trade_first_game"]["neutral_shares_alloc"]["points"]["n"] == 1
    )
    assert slices["role_proxy"]["bench_proxy"]["neutral_shares_alloc"]["points"]["n"] >= 1
    assert set(STAT_NAMES) == {
        "two_pa",
        "three_pa",
        "free_throws",
        "two_pm",
        "three_pm",
        "free_throw_makes",
        "points",
    }
    assert (
        slices["absent_creator_slate"]["no_absent_creator_in_scenario"]["skills_conversion"][
            "points"
        ]["n"]
        == 2
    )
