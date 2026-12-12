import math
from datetime import date, timedelta

import pytest

from bil.models.m12_player_lines import (
    ARMS,
    POISSON_FLOOR,
    STATS,
    ForecastRow,
    HistoryAppearance,
    _forecast_csv_rows,
    arm_means,
    beats_control,
    matched_key_check,
    monday_week,
    paired_week_delta,
    poisson_log_score,
    rates_from_window,
    recent_window,
    score_forecasts,
    score_sets,
)

DAY0 = date(2024, 1, 1)


def hist(day_offset: int, minutes: float, counts, poss: float | None = 50.0) -> HistoryAppearance:
    return HistoryAppearance(
        game_date=DAY0 + timedelta(days=day_offset),
        player_id=7,
        minutes=minutes,
        possessions=poss,
        counts=tuple(counts),
    )


def test_recent_window_excludes_origin_and_future_and_takes_last_ten():
    history = [hist(i, 36.0, (36, 10, 5, 3)) for i in range(15)]
    history.append(hist(20, 36.0, (99, 99, 99, 99)))  # future
    origin = DAY0 + timedelta(days=12)
    window = recent_window(history, origin)
    assert len(window) == 10
    assert window[0].game_date == DAY0 + timedelta(days=2)
    assert window[-1].game_date == DAY0 + timedelta(days=11)
    assert all(r.game_date < origin for r in window)


def test_rates_from_window_hand_computed_and_league_fallback():
    window = [
        hist(0, 36.0, (36, 12, 6, 3), poss=60.0),
        hist(7, 36.0, (18, None, 6, 0), poss=60.0),
    ]
    rates = rates_from_window(
        window, league_per36=(20.0, 8.0, 4.0, 1.0), league_per_possession=(0.5, 0.2, 0.1, 0.03)
    )
    assert rates.per36[0] == pytest.approx(27.0)  # (36+18)*36/72
    assert rates.per36[1] == pytest.approx(12.0)  # only first game has rebounds
    assert rates.per36[3] == pytest.approx(1.5)
    assert rates.per_possession[0] == pytest.approx(54 / 120)
    assert rates.minutes_exposure[0] == pytest.approx(72.0)
    assert rates.minutes_exposure[1] == pytest.approx(36.0)
    assert not any(rates.league_fallback_per_minute)

    empty = rates_from_window(
        [], league_per36=(20.0, 8.0, 4.0, 1.0), league_per_possession=(0.5, 0.2, 0.1, 0.03)
    )
    assert empty.per36 == (20.0, 8.0, 4.0, 1.0)
    assert all(empty.league_fallback_per_minute)
    assert all(empty.league_fallback_per_possession)


def test_arm_means_fixed_minutes_and_pace():
    cond, uncond = arm_means(
        neutral_per36=(36.0, 36.0, 18.0, 9.0),
        recent_per36=(18.0, 9.0, 9.0, 4.5),
        recent_per_possession=(0.5, 0.25, 0.25, 0.125),
        league_per36=(9.0, 9.0, 9.0, 9.0),
        conditional_minutes=36.0,
        expected_minutes=18.0,
        pace48=100.0,
    )
    assert cond["neutral_309"] == (36.0, 36.0, 18.0, 9.0)
    assert uncond["neutral_309"] == (18.0, 18.0, 9.0, 4.5)
    assert cond["recent_per_minute"] == (18.0, 9.0, 9.0, 4.5)
    # Per-possession at the same minutes/pace: 36 min -> 75 possessions.
    assert cond["recent_per_possession"] == (37.5, 18.75, 18.75, 9.375)
    assert uncond["recent_per_possession"][0] == pytest.approx(18.75)
    assert set(cond) == set(ARMS) == set(uncond)
    with pytest.raises(ValueError, match="pace"):
        arm_means(
            neutral_per36=(1, 1, 1, 1),
            recent_per36=(1, 1, 1, 1),
            recent_per_possession=(1, 1, 1, 1),
            league_per36=(1, 1, 1, 1),
            conditional_minutes=10,
            expected_minutes=10,
            pace48=0,
        )


def make_row(**overrides) -> ForecastRow:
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
        recent_minutes_exposure=300.0,
        recent_possessions_exposure=500.0,
        fallback_flags=(),
        conditional_means={arm: (30.0, 10.0, 5.0, 3.0) for arm in ARMS},
        unconditional_means={arm: (24.0, 8.0, 4.0, 2.0) for arm in ARMS},
        actuals=(30.0, 9.0, 6.0, 2.0),
        actual_minutes=30.0,
        appeared=True,
        participated=True,
        actual_basis="appeared",
    )
    base.update(overrides)
    return ForecastRow(**base)


def test_forecast_row_guards_proxy_probability_and_participation():
    with pytest.raises(ValueError, match="no supported playing probability"):
        make_row(playing_probability=0.5)
    with pytest.raises(ValueError, match="participated"):
        make_row(participated=True, appeared=False, actual_minutes=0.0)
    with pytest.raises(ValueError, match="arms"):
        make_row(unconditional_means={"neutral_309": (1.0, 1.0, 1.0, 1.0)})


def test_scorer_samples_are_strict_and_never_mixed():
    played = make_row()
    nonapp = make_row(
        player_id=8,
        appeared=False,
        participated=False,
        actual_minutes=0.0,
        actuals=(0.0, 0.0, 0.0, 0.0),
        actual_basis="proxy_nonappearance",
    )
    rows = [played, nonapp]

    cond = score_forecasts(rows, sample="conditional_on_playing", arms=("neutral_309",))
    assert cond["neutral_309"]["points"]["n"] == 1
    assert cond["neutral_309"]["points"]["n_sample_excluded"] == 1
    assert cond["neutral_309"]["points"]["mae"] == pytest.approx(0.0)

    proxy = score_forecasts(rows, sample="historical_proxy_all", arms=("neutral_309",))
    # Played error 6 (24 pred vs 30 actual) + nonappearance 24 (pred vs proxy 0) -> MAE 15.
    assert proxy["neutral_309"]["points"]["n"] == 2
    assert proxy["neutral_309"]["points"]["mae"] == pytest.approx(15.0)
    assert proxy["neutral_309"]["points"]["rmse"] == pytest.approx(((36 + 576) / 2) ** 0.5)

    with pytest.raises(ValueError, match="eligible_roster sample requires"):
        score_forecasts(rows, sample="eligible_roster")

    verified = make_row(
        player_id=9,
        eligibility_basis="verified_roster",
        playing_probability=0.7,
        playing_probability_basis="verified_roster",
        p_play_historical_proxy=None,
        appeared=False,
        participated=False,
        actual_minutes=0.0,
        actuals=(None, None, None, None),
        actual_basis="explicit_dnp",
        explicit_dnp=True,
    )
    eligible = score_forecasts([verified], sample="eligible_roster", arms=("neutral_309",))
    assert eligible["neutral_309"]["points"]["n"] == 1
    assert eligible["neutral_309"]["points"]["mae"] == pytest.approx(24.0)

    unknown = make_row(
        player_id=10,
        eligibility_basis="verified_roster",
        playing_probability=0.7,
        playing_probability_basis="verified_roster",
        p_play_historical_proxy=None,
        appeared=False,
        participated=False,
        actual_minutes=0.0,
        actuals=(None, None, None, None),
        actual_basis="unknown",
        explicit_dnp=None,
    )
    unknown_scored = score_forecasts([unknown], sample="eligible_roster", arms=("neutral_309",))
    assert unknown_scored["neutral_309"]["points"]["n"] == 0
    assert unknown_scored["neutral_309"]["points"]["n_unknown_actual"] == 1
    assert unknown_scored["neutral_309"]["points"]["mae"] is None

    with pytest.raises(ValueError, match="mix eligibility bases"):
        score_forecasts([played, verified], sample="conditional_on_playing")


def test_unknown_actual_component_is_counted_not_zeroed():
    row = make_row(actuals=(30.0, None, 6.0, 2.0))
    scored = score_forecasts([row], sample="historical_proxy_all", arms=("neutral_309",))
    assert scored["neutral_309"]["rebounds"]["n"] == 0
    assert scored["neutral_309"]["rebounds"]["n_unknown_actual"] == 1
    assert scored["neutral_309"]["points"]["n"] == 1


def test_paired_delta_and_matched_keys():
    rows = []
    for i in range(6):
        day = DAY0 + timedelta(days=7 * i)
        rows.append(
            make_row(
                game_id=f"002240000{i}",
                game_date=day,
                origin_iso=f"2024-01-{1 + 7 * i:02d}T00:00:00-05:00",
                player_id=100 + i,
                unconditional_means={
                    "neutral_309": (24.0, 8.0, 4.0, 2.0),
                    "recent_per_minute": (30.0, 9.0, 6.0, 2.0),
                    "recent_per_possession": (24.0, 8.0, 4.0, 2.0),
                    "league_prior": (12.0, 4.0, 2.0, 1.0),
                },
            )
        )
    paired = paired_week_delta(
        rows,
        sample="historical_proxy_all",
        candidate="recent_per_minute",
        control="league_prior",
        stat="points",
        draws=200,
    )
    assert paired["n"] == 6
    assert paired["delta_mae"] == pytest.approx(-18.0)
    assert paired["ci95_week_mae"][1] < 0
    assert beats_control(paired)
    assert monday_week(rows[1].game_date) == rows[1].game_date - timedelta(
        days=rows[1].game_date.weekday()
    )

    with pytest.raises(ValueError, match="keys differ"):
        matched_key_check([("a", 1)], [("a", 2)])
    with pytest.raises(ValueError, match="mix|requires"):
        paired_week_delta(
            rows
            + [
                make_row(
                    player_id=999,
                    eligibility_basis="verified_roster",
                    playing_probability=0.5,
                    playing_probability_basis="verified_roster",
                    p_play_historical_proxy=None,
                )
            ],
            sample="historical_proxy_all",
            candidate="recent_per_minute",
            control="league_prior",
            stat="points",
            draws=10,
        )


def test_stats_cover_acceptance_outcomes():
    assert STATS == ("points", "rebounds", "assists", "threes")


def test_poisson_log_score_hand_computed_floor_and_guards():
    # y=2, lambda=2: 2*log(2) - 2 - log(2!) = -0.30685... - 1 = -(2 - log 2) + ... computed directly.
    expected = 2 * math.log(2.0) - 2.0 - math.lgamma(3.0)
    assert poisson_log_score(2.0, 2.0) == pytest.approx(expected)
    assert poisson_log_score(2.0, 2.0) == pytest.approx(-1.3068528194400547)
    # Zero prediction is floored at the declared floor, not -inf.
    floored = poisson_log_score(0.0, 0.0)
    assert floored == pytest.approx(-POISSON_FLOOR)
    assert poisson_log_score(1.0, 0.0) == pytest.approx(math.log(POISSON_FLOOR) - POISSON_FLOOR)
    with pytest.raises(ValueError, match="actual"):
        poisson_log_score(-1.0, 1.0)
    with pytest.raises(ValueError, match="mean"):
        poisson_log_score(1.0, float("nan"))
    with pytest.raises(ValueError, match="floor"):
        poisson_log_score(1.0, 1.0, floor=0.0)


def test_count_score_in_scorer_and_floored_count():
    row = make_row(
        unconditional_means={arm: (0.0, 8.0, 4.0, 2.0) for arm in ARMS},
    )
    scored = score_forecasts([row], sample="historical_proxy_all", arms=("neutral_309",))
    points = scored["neutral_309"]["points"]
    expected = 30.0 * math.log(POISSON_FLOOR) - POISSON_FLOOR - math.lgamma(31.0)
    assert points["poisson_log_score"] == pytest.approx(expected)
    assert points["poisson_nll"] == pytest.approx(-expected)
    assert points["poisson_floor"] == POISSON_FLOOR
    assert points["n_poisson_floored"] == 1
    assert scored["neutral_309"]["rebounds"]["n_poisson_floored"] == 0
    # Same matched n across arms/statistics structure.
    all_arms = score_forecasts([row], sample="historical_proxy_all")
    assert {all_arms[arm]["points"]["n"] for arm in ARMS} == {1}


def test_forecast_row_rejects_nonfinite_negative_and_contradictions():
    bad_means = {arm: (24.0, 8.0, 4.0, 2.0) for arm in ARMS}
    bad_means["neutral_309"] = (-1.0, 8.0, 4.0, 2.0)
    with pytest.raises(ValueError, match="nonnegative means"):
        make_row(unconditional_means=bad_means)
    with pytest.raises(ValueError, match="nonnegative"):
        make_row(actuals=(-1.0, 9.0, 6.0, 2.0))
    with pytest.raises(ValueError, match="nonnegative"):
        make_row(actuals=(float("inf"), 9.0, 6.0, 2.0))
    with pytest.raises(ValueError, match="conditional_minutes"):
        make_row(conditional_minutes=float("nan"))
    with pytest.raises(ValueError, match="expected_minutes_39"):
        make_row(expected_minutes_39=-1.0)
    with pytest.raises(ValueError, match="recent_minutes_exposure"):
        make_row(recent_minutes_exposure=-1.0)
    # Contradictory DNP / participation evidence.
    with pytest.raises(ValueError, match="explicit"):
        make_row(explicit_dnp=True)  # participated/appeared with an explicit DNP claim
    with pytest.raises(ValueError, match="explicit|proxy"):
        make_row(
            appeared=False,
            participated=False,
            actual_minutes=0.0,
            actual_basis="proxy_nonappearance",
            explicit_dnp=True,
        )
    with pytest.raises(ValueError, match="explicit"):
        make_row(
            eligibility_basis="verified_roster",
            playing_probability=0.7,
            playing_probability_basis="verified_roster",
            p_play_historical_proxy=None,
            appeared=False,
            participated=False,
            actual_minutes=0.0,
            actuals=(None, None, None, None),
            actual_basis="explicit_dnp",
            explicit_dnp=None,
        )
    with pytest.raises(ValueError, match="proxy nonappearances"):
        make_row(
            eligibility_basis="verified_roster",
            playing_probability=0.7,
            playing_probability_basis="verified_roster",
            p_play_historical_proxy=None,
            appeared=False,
            participated=False,
            actual_minutes=0.0,
            actuals=(None, None, None, None),
            actual_basis="proxy_nonappearance",
        )
    with pytest.raises(ValueError, match="minutes without"):
        make_row(appeared=False, participated=False, actual_minutes=5.0, actual_basis="unknown")
    with pytest.raises(ValueError, match="appeared.*must carry|requires an appearance"):
        make_row(actual_basis="unknown")  # appeared=True by default
    with pytest.raises(ValueError, match="unknown actual basis"):
        make_row(actual_basis="guessed")


def test_verified_and_unverified_unknowns_remain_unknown():
    played = make_row()
    unverified_nonapp = make_row(
        player_id=11,
        appeared=False,
        participated=False,
        actual_minutes=0.0,
        actuals=(None, None, None, None),
        actual_basis="unknown",
    )
    proxy = score_forecasts(
        [played, unverified_nonapp], sample="historical_proxy_all", arms=("neutral_309",)
    )
    # The unverified nonappearance is not scored as a zero.
    assert proxy["neutral_309"]["points"]["n"] == 1
    assert proxy["neutral_309"]["points"]["n_unknown_actual"] == 1

    verified_false = make_row(
        player_id=12,
        eligibility_basis="verified_roster",
        playing_probability=0.7,
        playing_probability_basis="verified_roster",
        p_play_historical_proxy=None,
        appeared=False,
        participated=False,
        actual_minutes=0.0,
        actuals=(None, None, None, None),
        actual_basis="unknown",
        explicit_dnp=False,
    )
    eligible = score_forecasts([verified_false], sample="eligible_roster", arms=("neutral_309",))
    assert eligible["neutral_309"]["points"]["n"] == 0
    assert eligible["neutral_309"]["points"]["n_unknown_actual"] == 1
    assert eligible["neutral_309"]["points"]["poisson_log_score"] is None


def test_paired_poisson_delta_favours_better_arm():
    rows = []
    for i in range(4):
        rows.append(
            make_row(
                game_id=f"002240001{i}",
                player_id=200 + i,
                origin_iso=f"2024-01-{1 + 7 * i:02d}T00:00:00-05:00",
                game_date=DAY0 + timedelta(days=7 * i),
                unconditional_means={
                    "neutral_309": (24.0, 8.0, 4.0, 2.0),
                    "recent_per_minute": (30.0, 9.0, 6.0, 2.0),
                    "recent_per_possession": (24.0, 8.0, 4.0, 2.0),
                    "league_prior": (12.0, 4.0, 2.0, 1.0),
                },
            )
        )
    paired = paired_week_delta(
        rows,
        sample="historical_proxy_all",
        candidate="recent_per_minute",
        control="league_prior",
        stat="points",
        draws=50,
    )
    assert paired["delta_poisson_log_score"] > 0
    assert paired["ci95_week_poisson_log_score"][0] > 0
    assert paired["poisson_nll_candidate"] < paired["poisson_nll_control"]


def test_neutral_clock_flag_per_set_and_csv_row():
    dev_row = make_row(season_start_year=2021, game_id="0022100001", player_id=301)
    gold_row = make_row(season_start_year=2023, game_id="0022300001", player_id=302)
    sets = score_sets([dev_row, gold_row], draws=5)
    assert sets["development_2021_22"]["neutral_309_clock"] == {
        "parent_train_cutoff": "2023-07-01",
        "diagnostic_only": True,
        "diagnostic_only_seasons": [2021],
    }
    assert sets["gold_2023_24"]["neutral_309_clock"]["diagnostic_only"] is False
    assert sets["gold_pooled"]["neutral_309_clock"]["diagnostic_only_seasons"] == []

    records = _forecast_csv_rows([dev_row, gold_row])
    assert records[0]["neutral_parent_train_cutoff"] == "2023-07-01"
    assert records[0]["neutral_diagnostic_only"] == 1
    assert records[1]["neutral_diagnostic_only"] == 0
