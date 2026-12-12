import math
from datetime import date, timedelta

import pytest

from bil.models.m12_player_lines import POISSON_FLOOR
from bil.models.m12_sparse_defense import (
    ARMS,
    STATS,
    ExposureForecast,
    ForecastRowSparse,
    OpponentRates,
    SparseHistory,
    _forecast_csv_rows,
    arm_means_sparse,
    count_pmf,
    estimate_negbin_r,
    evaluate_distribution,
    exposure_adj_means,
    exposures_at_minutes,
    frequency_band,
    minutes_band,
    opponent_rates,
    paired_week_delta_sparse,
    score_forecasts_sparse,
    score_sets_sparse,
    score_subgroups,
    shrunk_rate,
    sparse_rates_from_window,
    sparse_recent_window,
    verdict_for_stat,
)

DAY0 = date(2024, 1, 1)


def hist(day_offset, minutes, counts, denoms=(10.0, 50.0, 60.0)) -> SparseHistory:
    return SparseHistory(
        game_date=DAY0 + timedelta(days=day_offset),
        player_id=7,
        minutes=minutes,
        counts=tuple(counts),
        denominators=tuple(denoms),
    )


def test_shrunk_rate_hand_computed_and_none_prior():
    assert shrunk_rate(10.0, 100.0, 0.2, 25.0) == pytest.approx(15.0 / 125.0)
    assert shrunk_rate(0.0, 0.0, 0.2, 25.0) == pytest.approx(0.2)
    assert shrunk_rate(0.0, 0.0, None, 25.0) is None
    assert shrunk_rate(5.0, 50.0, None, 25.0) == pytest.approx(0.1)


def test_recent_window_strictly_earlier_excludes_same_day_and_future():
    history = [hist(i, 30.0, (1, 1, 3)) for i in range(15)]
    history.append(hist(20, 30.0, (9, 9, 9)))  # future
    origin = DAY0 + timedelta(days=12)
    window = sparse_recent_window(history, origin)
    assert len(window) == 10
    assert window[0].game_date == DAY0 + timedelta(days=2)
    assert window[-1].game_date == DAY0 + timedelta(days=11)
    same_day = sparse_recent_window(history, DAY0 + timedelta(days=5))
    assert all(r.game_date < DAY0 + timedelta(days=5) for r in same_day)


def test_future_and_same_day_mutation_invariance():
    base = [hist(i, 30.0, (i % 3, 1, 2)) for i in range(12)]
    mutated = list(base)
    mutated.append(hist(12, 30.0, (99, 99, 99)))  # same-day as origin below
    mutated.append(hist(30, 30.0, (99, 99, 99)))  # future
    origin = DAY0 + timedelta(days=12)
    league36 = (1.5, 1.0, 4.0)
    league_den = (0.2, 0.02, 0.05)
    a = sparse_rates_from_window(
        sparse_recent_window(base, origin),
        league_per36=league36,
        league_rate_per_denominator=league_den,
    )
    b = sparse_rates_from_window(
        sparse_recent_window(mutated, origin),
        league_per36=league36,
        league_rate_per_denominator=league_den,
    )
    assert a == b


def test_sparse_rates_hand_computed_shrinkage_bands_and_fallback():
    window = [
        hist(0, 36.0, (2, 0, 4), denoms=(10.0, 50.0, 60.0)),
        hist(7, 36.0, (0, 1, 2), denoms=(10.0, 50.0, 60.0)),
    ]
    rates = sparse_rates_from_window(
        window, league_per36=(1.0, 1.0, 3.0), league_rate_per_denominator=(0.2, 0.02, 0.05)
    )
    # STL: 2 steals / 72 min -> 1.0 per36; shrunk per live-TOV:
    # (2 + 25*0.2) / (20 + 25) = 7/45.
    assert rates.per36[0] == pytest.approx(1.0)
    assert rates.shrunk_rate_per_denominator[0] == pytest.approx(7.0 / 45.0)
    # BLK: (1 + 250*0.02) / (100 + 250) = 6/350.
    assert rates.shrunk_rate_per_denominator[1] == pytest.approx(6.0 / 350.0)
    # PF: (6 + 200*0.05) / (120 + 200) = 16/320 = 0.05.
    assert rates.shrunk_rate_per_denominator[2] == pytest.approx(0.05)
    assert rates.frequency_bands == ("sparse", "sparse", "regular")
    assert not any(rates.league_fallback_per_minute)
    assert not any(rates.denominator_league_fallback)

    empty = sparse_rates_from_window(
        [], league_per36=(1.0, 1.0, 3.0), league_rate_per_denominator=(0.2, 0.02, 0.05)
    )
    assert empty.per36 == (1.0, 1.0, 3.0)
    assert all(empty.league_fallback_per_minute)
    assert all(empty.denominator_league_fallback)
    assert empty.frequency_bands == ("unknown", "unknown", "unknown")
    assert empty.shrunk_rate_per_denominator == (0.2, 0.02, 0.05)
    assert all(r is None for r in empty.negbin_r)

    no_league = sparse_rates_from_window(
        [], league_per36=(None, None, None), league_rate_per_denominator=(None, None, None)
    )
    assert no_league.per36 == (None, None, None)
    assert no_league.shrunk_rate_per_denominator == (None, None, None)


def test_frequency_and_minutes_bands():
    assert frequency_band(0.0, 100.0) == "zero"
    assert frequency_band(1.99, 100.0) == "sparse"
    assert frequency_band(2.0, 100.0) == "regular"
    assert frequency_band(1.0, 0.0) == "unknown"
    assert minutes_band(5.0) == "<10"
    assert minutes_band(10.0) == "10-20"
    assert minutes_band(19.9) == "10-20"
    assert minutes_band(20.0) == "20-30"
    assert minutes_band(30.0) == "30+"


def test_negbin_moments_hand_computed_clip_and_fallbacks():
    # mu_i = 2 for all; x = [0,4,0,4,0,4]: num = 6*4=24;
    # excess = sum((x-2)^2 - 2) = 6*(4-2)=12 -> r = 2.0 (inside sparse clip).
    pairs = [(0.0, 2.0), (4.0, 2.0)] * 3
    assert estimate_negbin_r(pairs, "sparse") == pytest.approx(2.0)
    # Same pairs in the regular band also give 2.0 inside (0.5, 50).
    assert estimate_negbin_r(pairs, "regular") == pytest.approx(2.0)
    # Zero band never estimates (Poisson fallback).
    assert estimate_negbin_r(pairs, "zero") is None
    # Short window -> fallback.
    assert estimate_negbin_r(pairs[:4], "regular") is None
    # No excess variance -> fallback.
    flat = [(2.0, 2.0)] * 6
    assert estimate_negbin_r(flat, "regular") is None
    # Huge raw r is clipped to the band maximum: mu=5, five exact hits and
    # one x=11 give excess = 5*(-5) + (36-5) = 6, num = 150, raw r = 25.
    assert estimate_negbin_r([(5.0, 5.0)] * 5 + [(11.0, 5.0)], "sparse") == pytest.approx(20.0)
    # Tiny raw r is clipped to the band minimum.
    wild = [(0.0, 2.0), (6.0, 2.0)] * 3
    assert estimate_negbin_r(wild, "sparse") == pytest.approx(1.0)


def test_distribution_pmfs_sum_pf_censor_and_intervals():
    # Poisson and NB pmfs over a wide support sum to 1.
    assert sum(count_pmf("steals", k, 1.3) for k in range(60)) == pytest.approx(1.0, abs=1e-9)
    assert sum(count_pmf("blocks", k, 0.8, 2.0) for k in range(80)) == pytest.approx(1.0, abs=1e-9)
    # PF censored at 6: support <= 6, sums to 1, tail mass sits at 6.
    pf_probs = [count_pmf("personal_fouls", k, 3.5, 3.0) for k in range(10)]
    assert pf_probs[7:] == [0.0, 0.0, 0.0]
    assert sum(pf_probs) == pytest.approx(1.0, abs=1e-12)
    assert pf_probs[6] == pytest.approx(
        1.0 - sum(count_pmf("personal_fouls", k, 3.5, 3.0) for k in range(6))
    )
    ev = evaluate_distribution("personal_fouls", 6.0, 3.5, 3.0)
    assert ev.tail_negbin == pytest.approx(pf_probs[6])
    assert ev.p0_negbin == pytest.approx(count_pmf("personal_fouls", 0, 3.5, 3.0))
    # Intervals nest and widen with coverage; a typical actual is covered at 95%.
    assert ev.intervals_negbin[0][0] >= ev.intervals_negbin[2][0]
    assert ev.intervals_negbin[0][1] <= ev.intervals_negbin[2][1]
    assert ev.intervals_negbin[2][1] <= 6
    stl = evaluate_distribution("steals", 1.0, 1.2, 2.0)
    assert stl.intervals_poisson[2][0] <= 1 <= stl.intervals_poisson[2][1]
    # Poisson fallback: NB log score equals Poisson log score.
    fb = evaluate_distribution("steals", 2.0, 1.0, None)
    assert fb.negbin_is_poisson_fallback
    assert fb.negbin_log_score == pytest.approx(fb.poisson_log_score)


def rates_fixture() -> OpponentRates:
    return opponent_rates(
        team_tov=13.0,
        team_poss=100.0,
        team_fga=88.0,
        team_pfd=22.0,
        league_tov=1400.0,
        league_poss=10000.0,
        league_fga=8600.0,
        league_pfd=2000.0,
    )


def test_opponent_rates_shrinkage_and_frozen_priors():
    r = rates_fixture()
    # League rates: tov .14, fga .86, pfd .20. Team shrunk with pseudo 250:
    # tov (13 + 250*.14)/350 = 48/350; fga (88+250*.86)/350=303/350;
    # pfd (22+50)/350 = 72/350, adj = (72/350)/0.20.
    assert r.tov_per_poss == pytest.approx(48.0 / 350.0)
    assert r.fga_per_poss == pytest.approx(303.0 / 350.0)
    assert r.fouls_drawn_adj == pytest.approx((72.0 / 350.0) / 0.20)

    cold = opponent_rates(
        team_tov=0.0,
        team_poss=0.0,
        team_fga=0.0,
        team_pfd=0.0,
        league_tov=0.0,
        league_poss=0.0,
        league_fga=0.0,
        league_pfd=0.0,
    )
    assert cold.tov_per_poss == pytest.approx(0.14)
    assert cold.fga_per_poss == pytest.approx(0.85)
    assert cold.fouls_drawn_adj == pytest.approx(1.0)


def test_exposures_and_caps_zero_live_tov_and_missing():
    rates = rates_fixture()
    exp = exposures_at_minutes(48.0, 100.0, rates)  # full game: 100 def poss
    assert exp.def_possessions_faced == pytest.approx(100.0)
    assert exp.opp_live_tovs_faced == pytest.approx(100.0 * (48.0 / 350.0) * 0.55)
    assert exp.opp_fga_faced == pytest.approx(100.0 * 303.0 / 350.0)

    shrunk = (0.25, 0.03, 0.04)
    means = exposure_adj_means(shrunk, exp)
    assert means[0] == pytest.approx(0.25 * exp.opp_live_tovs_faced)
    assert means[1] == pytest.approx(0.03 * exp.opp_fga_faced)
    assert means[2] == pytest.approx(0.04 * 100.0 * exp.fouls_drawn_adj)

    # Zero live-TOV exposure -> STL mean exactly 0 (and capped).
    zero_exp = ExposureForecast(100.0, 0.0, 80.0, 1.0)
    assert exposure_adj_means(shrunk, zero_exp)[0] == 0.0
    # BLK cap: a rate above 1 per FGA is capped at the FGA exposure.
    assert exposure_adj_means((0.5, 2.0, 0.04), zero_exp)[1] == pytest.approx(80.0)
    # STL cap likewise.
    capped = exposure_adj_means((2.0, 0.03, 0.04), ExposureForecast(100.0, 5.0, 80.0, 1.0))
    assert capped[0] == pytest.approx(5.0)
    # Missing exposure -> None, never 0.
    missing = exposure_adj_means(shrunk, ExposureForecast(None, None, None, None))
    assert missing == (None, None, None)
    partial = exposure_adj_means(shrunk, ExposureForecast(100.0, None, 80.0, None))
    assert partial[0] is None and partial[2] is None and partial[1] is not None


def test_arm_means_fixed_minutes_pace_pf_cap_and_none_rates():
    cond, uncond = arm_means_sparse(
        pooled_per36=(1.0, 1.0, 3.0),
        recent_per36=(2.0, 0.5, 6.0),
        neutral_per36=(1.5, 1.5, 5.0),
        exposure_conditional=(0.8, 0.4, 2.5),
        exposure_unconditional=(0.4, 0.2, 1.25),
        conditional_minutes=36.0,
        expected_minutes=18.0,
        pace48=100.0,
    )
    assert cond["pooled_count"] == (1.0, 1.0, 3.0)
    assert uncond["recent_per_minute"][0] == pytest.approx(1.0)
    # PF capped at 6 even though recent per36 x 36 min would be 6.0 exactly here;
    # double minutes would exceed, so check the cap via a 48-min call.
    cond48, _ = arm_means_sparse(
        pooled_per36=(1.0, 1.0, 3.0),
        recent_per36=(2.0, 0.5, 6.0),
        neutral_per36=(1.5, 1.5, 5.0),
        exposure_conditional=(0.8, 0.4, 2.5),
        exposure_unconditional=(0.4, 0.2, 1.25),
        conditional_minutes=48.0,
        expected_minutes=18.0,
        pace48=100.0,
    )
    assert cond48["recent_per_minute"][2] == pytest.approx(6.0)
    assert cond["exposure_adj"] == (0.8, 0.4, 2.5)
    assert set(cond) == set(ARMS) == set(uncond)
    cond_none, _ = arm_means_sparse(
        pooled_per36=(None, 1.0, 3.0),
        recent_per36=(2.0, 0.5, 6.0),
        neutral_per36=(1.5, 1.5, 5.0),
        exposure_conditional=(None, 0.4, 2.5),
        exposure_unconditional=(0.4, 0.2, 1.25),
        conditional_minutes=36.0,
        expected_minutes=18.0,
        pace48=100.0,
    )
    assert cond_none["pooled_count"][0] is None
    assert cond_none["exposure_adj"][0] is None


def make_row(**overrides) -> ForecastRowSparse:
    exposure = ExposureForecast(60.0, 5.0, 50.0, 1.0)
    base = dict(
        game_id="0022400001",
        season_start_year=2024,
        game_date=DAY0,
        origin_iso="2024-01-01T00:00:00-05:00",
        team_id="1610612738",
        opp_team_id="1610612737",
        player_id=7,
        eligibility_basis="historical_proxy_recent_team",
        playing_probability=None,
        playing_probability_basis="unsupported_historical_proxy_only",
        p_play_historical_proxy=0.8,
        conditional_minutes=30.0,
        expected_minutes_39=24.0,
        projected_pace48=100.0,
        recent_games=10,
        recent_minutes_exposure=(300.0, 300.0, 300.0),
        trailing_per36=(1.5, 1.0, 4.0),
        frequency_bands=("sparse", "sparse", "regular"),
        negbin_r=(2.0, None, 3.0),
        exposure_conditional=exposure,
        exposure_unconditional=exposure,
        fallback_flags=(),
        conditional_means={arm: (1.2, 0.8, 3.0) for arm in ARMS},
        unconditional_means={arm: (1.0, 0.6, 2.4) for arm in ARMS},
        actuals=(1.0, 0.0, 3.0),
        actual_minutes=30.0,
        appeared=True,
        participated=True,
        actual_basis="appeared",
    )
    base.update(overrides)
    return ForecastRowSparse(**base)


def test_forecast_row_guards():
    with pytest.raises(ValueError, match="no supported playing probability"):
        make_row(playing_probability=0.5)
    bad = {arm: (1.0, 0.6, 7.0) for arm in ARMS}
    with pytest.raises(ValueError, match="capped at 6"):
        make_row(unconditional_means=bad)
    with pytest.raises(ValueError, match="arms"):
        make_row(unconditional_means={"pooled_count": (1.0, 1.0, 1.0)})
    with pytest.raises(ValueError, match="frequency band"):
        make_row(frequency_bands=("often", "sparse", "regular"))


def test_scorer_overall_hand_computed_and_null_counts():
    means = {
        "pooled_count": (1.0, 1.0, 3.0),
        "recent_per_minute": (1.0, 1.0, 3.0),
        "exposure_adj": (None, 1.0, 3.0),
        "neutral_309": (1.0, 1.0, 3.0),
    }
    row = make_row(unconditional_means=means, actuals=(0.0, 3.0, 6.0))
    scored = score_forecasts_sparse([row], sample="historical_proxy_all")
    stl_pooled = scored["steals"]["pooled_count"]
    assert stl_pooled["n"] == 1 and stl_pooled["mae"] == pytest.approx(1.0)
    assert stl_pooled["empirical_zero_rate"] == pytest.approx(1.0)
    assert stl_pooled["predicted_p0_poisson"] == pytest.approx(math.exp(-1.0))
    assert stl_pooled["empirical_tail_rate"] == pytest.approx(0.0)
    stl_exp = scored["steals"]["exposure_adj"]
    assert stl_exp["n"] == 0 and stl_exp["n_null_prediction"] == 1
    assert stl_exp["mae"] is None
    blk = scored["blocks"]["pooled_count"]
    assert blk["empirical_tail_rate"] == pytest.approx(1.0)  # 3 blocks is a tail event
    assert blk["predicted_tail_poisson"] == pytest.approx(1.0 - math.exp(-1.0) * (1 + 1 + 0.5))
    pf = scored["personal_fouls"]["pooled_count"]
    assert pf["empirical_tail_rate"] == pytest.approx(1.0)  # foul-out at 6
    # NB fallback counted when r is None (blocks band row above).
    assert blk["n_negbin_poisson_fallback"] == 1
    assert blk["negbin_log_score"] == pytest.approx(blk["poisson_log_score"])
    # Coverage fields present for all three levels under both distributions.
    assert set(blk["coverage_poisson"]) == {"50", "80", "95"}
    assert set(blk["coverage_negbin"]) == {"50", "80", "95"}


def test_scorer_sample_mixing_raises_and_subgroups():
    played = make_row()
    verified = make_row(
        player_id=9,
        eligibility_basis="verified_roster",
        playing_probability=0.7,
        playing_probability_basis="verified_roster",
        p_play_historical_proxy=None,
        appeared=False,
        participated=False,
        actual_minutes=0.0,
        actuals=(None, None, None),
        actual_basis="explicit_dnp",
        explicit_dnp=True,
    )
    with pytest.raises(ValueError, match="mix eligibility bases"):
        score_forecasts_sparse([played, verified], sample="conditional_on_playing")
    with pytest.raises(ValueError, match="requires eligibility_basis"):
        score_forecasts_sparse([played], sample="eligible_roster")

    bench = make_row(
        player_id=11,
        game_id="0022400002",
        conditional_minutes=5.0,
        frequency_bands=("zero", "zero", "sparse"),
        negbin_r=(None, None, None),
    )
    groups = score_subgroups([played, bench], sample="conditional_on_playing")
    assert groups["30+|sparse"]["steals"]["pooled_count"]["n"] == 1
    assert groups["<10|zero"]["steals"]["pooled_count"]["n"] == 1
    assert groups["<10|sparse"]["personal_fouls"]["pooled_count"]["n"] == 1
    assert groups["<10|zero"]["steals"]["pooled_count"]["n_negbin_poisson_fallback"] == 1


def test_paired_delta_exposure_minus_pooled_signs_and_nulls():
    rows = []
    for i in range(6):
        day = DAY0 + timedelta(days=7 * i)
        rows.append(
            make_row(
                game_id=f"002240001{i}",
                game_date=day,
                origin_iso=f"2024-01-{1 + 7 * i:02d}T00:00:00-05:00",
                player_id=100 + i,
                unconditional_means={
                    "pooled_count": (2.0, 1.0, 3.0),
                    "recent_per_minute": (1.5, 1.0, 3.0),
                    "exposure_adj": (1.0, 1.0, 3.0),
                    "neutral_309": (2.0, 1.0, 3.0),
                },
                actuals=(1.0, 1.0, 3.0),
            )
        )
    paired = paired_week_delta_sparse(
        rows,
        sample="historical_proxy_all",
        candidate="exposure_adj",
        control="pooled_count",
        stat="steals",
        draws=200,
    )
    assert paired["n"] == 6
    assert paired["delta_mae"] == pytest.approx(-1.0)
    assert paired["ci95_week_mae"][1] < 0
    assert paired["delta_poisson_log_score"] > 0
    assert paired["delta_negbin_log_score"] > 0
    assert paired["n_null_paired"] == 0 and paired["weeks"] == 6

    null_row = make_row(
        player_id=999,
        unconditional_means={
            "pooled_count": (2.0, 1.0, 3.0),
            "recent_per_minute": (1.5, 1.0, 3.0),
            "exposure_adj": (None, 1.0, 3.0),
            "neutral_309": (2.0, 1.0, 3.0),
        },
    )
    paired_null = paired_week_delta_sparse(
        rows + [null_row],
        sample="historical_proxy_all",
        candidate="exposure_adj",
        control="pooled_count",
        stat="steals",
        draws=10,
    )
    assert paired_null["n"] == 6 and paired_null["n_null_paired"] == 1


def test_verdict_rule():
    good = {
        "delta_mae": -0.1,
        "ci95_week_mae": (-0.2, -0.01),
        "delta_poisson_log_score": 0.02,
        "delta_negbin_log_score": 0.01,
    }
    weak = {
        "delta_mae": 0.05,
        "ci95_week_mae": (-0.02, 0.12),
        "delta_poisson_log_score": -0.01,
        "delta_negbin_log_score": 0.0,
    }
    assert verdict_for_stat(good, weak)["verdict"] == "adopt_exposure_adj"
    stronger_neutral = dict(good, delta_mae=-0.2)
    assert verdict_for_stat(good, stronger_neutral)["verdict"] == "neutral_309_best_diagnostic"
    assert verdict_for_stat(weak, weak)["verdict"] == "retain_pooled_count"
    assert verdict_for_stat({}, {})["verdict"] == "retain_pooled_count"


def test_neutral_clock_per_set_and_csv_pregame_only():
    dev_row = make_row(season_start_year=2021, game_id="0022100001", player_id=301)
    gold_row = make_row(season_start_year=2023, game_id="0022300001", player_id=302)
    sets = score_sets_sparse([dev_row, gold_row], draws=5)
    assert sets["development_2021_22"]["neutral_309_clock"] == {
        "parent_train_cutoff": "2023-07-01",
        "diagnostic_only": True,
        "diagnostic_only_seasons": [2021],
    }
    assert sets["gold_2023_24"]["neutral_309_clock"]["diagnostic_only"] is False
    assert sets["gold_pooled"]["eligible_roster"] == {
        "available": False,
        "rows_with_verified_basis": 0,
        "reason": sets["gold_pooled"]["eligible_roster"]["reason"],
    }
    records = _forecast_csv_rows([dev_row, gold_row])
    assert records[0]["neutral_diagnostic_only"] == 1
    assert records[1]["neutral_diagnostic_only"] == 0
    assert records[0]["tov_live_share_frozen"] == pytest.approx(0.55)
    assert not any("actual" in key for key in records[0])
    assert records[0]["pooled_count_conditional_steals"] == pytest.approx(1.2)
    assert records[0]["frequency_band_steals"] == "sparse"
    assert records[0]["exposure_conditional_opp_live_tovs_faced"] == pytest.approx(5.0)


def test_stats_and_arms_cover_acceptance_surface():
    assert STATS == ("steals", "blocks", "personal_fouls")
    assert set(ARMS) == {"pooled_count", "recent_per_minute", "exposure_adj", "neutral_309"}
    # Poisson floor guard: a zero mean scores at the declared floor, not -inf.
    ev = evaluate_distribution("steals", 0.0, 0.0, None)
    assert ev.poisson_log_score == pytest.approx(-POISSON_FLOOR)
    assert ev.p0_poisson == pytest.approx(math.exp(-POISSON_FLOOR))
