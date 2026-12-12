"""Synthetic fixtures for the M12 referee partial-pooling diagnostic (#564).

Hand-computed shrinkage / floor / geometric-mean cases, whole-date batch
leakage proofs, exact crew-blind fallback, anomaly flagging, deterministic
bootstrap equality, fail-closed undefined intervals, and rejection of
observed officials on the pregame path. All synthetic: no filesystem data.
"""

from __future__ import annotations

import math
from datetime import UTC, date, datetime, timedelta

import pytest

from bil.data.official_assignments import (
    ObservedOfficialSet,
    build_identity_crosswalk,
)
from bil.models.m12_events import (
    TIME_BASIS as EVENTS_TIME_BASIS,
)
from bil.models.m12_events import (
    PilotCounts,
    TeamGameEventRow,
    forecast_rows,
)
from bil.models.m12_referee import (
    GATE_FOLDS,
    PREGAME_TIME_BASIS,
    PRIMARY_CHANNELS,
    TIME_BASIS,
    aware_rate,
    build_observed_multipliers,
    build_pregame_multipliers,
    falsification_gate,
    game_flags,
    is_flagged_game,
    permuted_crew_by_game,
    score_referee_forecasts,
)

DAY0 = date(2023, 10, 24)


def make_row(
    game_id: str,
    team_id: str,
    day: date,
    *,
    year: int = 2023,
    fga: int = 80,
    fta_ordinary: int = 18,
    shooting: int = 8,
    fouls_drawn: int = 20,
    tov: int = 12,
    poss: int = 100,
    fta: int = 20,
    ftm: int = 15,
    admitted: bool = True,
) -> TeamGameEventRow:
    opp = "B" if team_id == "A" else "A"
    return TeamGameEventRow(
        game_id=game_id,
        team_id=team_id,
        opp_team_id=opp,
        season_start_year=year,
        game_date=day,
        tier="gold",
        admitted=admitted,
        possessions=float(poss),
        tov=tov,
        fga=fga,
        ftm=ftm,
        fta=fta,
        oreb=10,
        dreb=30,
        team_oreb_box=None,
        pilot=PilotCounts(
            tov_live=6,
            tov_dead=6,
            tov_other_status=0,
            tov_team_only=0,
            fta_ordinary=fta_ordinary,
            fta_technical=1,
            fta_flagrant=1,
            fta_unknown_class=0,
            ftm_ordinary_pilot=ftm,
            fouls_committed=20,
            fouls_drawn=fouls_drawn,
            and_one_trips=2,
            shooting_foul_trips=shooting,
        ),
        quality_flags=(),
    )


def pair(index: int, day: date, **kwargs: object) -> list[TeamGameEventRow]:
    game_id = f"00223{index:05d}"
    return [
        make_row(game_id, "A", day, **kwargs),  # type: ignore[arg-type]
        make_row(game_id, "B", day, **kwargs),  # type: ignore[arg-type]
    ]


def series(
    count: int,
    *,
    start: int = 1,
    crew: tuple[int, ...] = (101, 202, 303),
    crews: dict[str, tuple[int, ...]] | None = None,
    **kwargs: object,
) -> tuple[list[TeamGameEventRow], dict[str, tuple[int, ...]]]:
    rows: list[TeamGameEventRow] = []
    crew_map: dict[str, tuple[int, ...]] = {}
    for offset in range(count):
        index = start + offset
        game_rows = pair(index, DAY0 + timedelta(days=index), **kwargs)
        rows.extend(game_rows)
        crew_map[game_rows[0].game_id] = crew
    if crews:
        crew_map.update(crews)
    return rows, crew_map


def test_hand_computed_shrinkage_floor_and_geometric_mean() -> None:
    rows: list[TeamGameEventRow] = []
    crews: dict[str, tuple[int, ...]] = {}
    # 10 high games for official 101: per team 36 ordinary FTA / 80 FGA.
    high_rows, high_crews = series(10, start=1, crew=(101, 303, 404), fta_ordinary=36)
    rows.extend(high_rows)
    crews.update(high_crews)
    # 10 low games for official 202: per team 9 ordinary FTA / 80 FGA.
    low_rows, low_crews = series(10, start=11, crew=(202, 303, 505), fta_ordinary=9)
    rows.extend(low_rows)
    crews.update(low_crews)
    target_rows = pair(21, DAY0 + timedelta(days=30), fta_ordinary=18)
    rows.extend(target_rows)
    crews[target_rows[0].game_id] = (101, 202, 606)  # 606 has no prior games

    multipliers = build_observed_multipliers(rows, crews)
    target = multipliers[target_rows[0].game_id]
    channel = target.channel("ftr_ordinary")

    league = (10 * 72 + 10 * 18) / (20 * 160)  # 0.28125
    ratio_high = ((720 + 2500 * league) / (1600 + 2500)) / league
    ratio_low = ((180 + 2500 * league) / (1600 + 2500)) / league
    geometric = math.sqrt(ratio_high * ratio_low)
    arithmetic = (ratio_high + ratio_low) / 2

    assert channel.league_rate == pytest.approx(league)
    assert channel.n_passing == 2  # 606 below floor is excluded
    assert channel.n_crew == 3
    assert not channel.fallback
    assert channel.member_ratios[0] == pytest.approx(ratio_high)
    assert channel.member_ratios[1] == pytest.approx(ratio_low)
    assert channel.geometric == pytest.approx(geometric)
    assert channel.multiplier == pytest.approx(geometric)
    assert channel.arithmetic == pytest.approx(arithmetic)
    assert channel.median == pytest.approx(arithmetic)  # median of two values
    assert channel.geometric != pytest.approx(channel.arithmetic)


def test_floor_excludes_nine_game_official() -> None:
    rows, crews = series(9, start=1, crew=(101, 202, 303), fta_ordinary=40)
    more_rows, more_crews = series(10, start=20, crew=(404, 505, 606), fta_ordinary=18)
    rows.extend(more_rows)
    crews.update(more_crews)
    target_rows = pair(40, DAY0 + timedelta(days=60), fta_ordinary=18)
    rows.extend(target_rows)
    crews[target_rows[0].game_id] = (101, 404)  # 101 has 9 games; 404 has 10

    multipliers = build_observed_multipliers(rows, crews)
    channel = multipliers[target_rows[0].game_id].channel("ftr_ordinary")
    assert channel.n_passing == 1
    assert channel.member_ratios == (channel.geometric,)
    # Only 404 contributes: its games match the league pool below exactly at
    # the prior pooled rate once both blocks are pooled.
    league = (9 * 80 + 10 * 36) / (19 * 160)
    expected_ratio = ((360 + 2500 * league) / (1600 + 2500)) / league
    assert channel.geometric == pytest.approx(expected_ratio)


def test_future_and_same_day_mutation_cannot_change_earlier_multiplier() -> None:
    rows, crews = series(10, start=1, crew=(101, 202, 303), fta_ordinary=36)
    target_day = DAY0 + timedelta(days=20)
    target_rows = pair(21, target_day, fta_ordinary=18)
    same_day_rows = pair(22, target_day, fta_ordinary=18)
    future_rows = pair(23, target_day + timedelta(days=7), fta_ordinary=18)
    rows.extend(target_rows + same_day_rows + future_rows)
    crews[target_rows[0].game_id] = (101, 202, 303)
    crews[same_day_rows[0].game_id] = (101, 777, 778)
    crews[future_rows[0].game_id] = (101, 202, 303)

    baseline = build_observed_multipliers(rows, crews)[target_rows[0].game_id]

    mutated = [
        row
        if row.game_id not in {same_day_rows[0].game_id, future_rows[0].game_id}
        else make_row(
            row.game_id,
            row.team_id,
            row.game_date,
            fta_ordinary=80,
            shooting=80,
        )
        for row in rows
    ]
    after = build_observed_multipliers(mutated, crews)[target_rows[0].game_id]
    assert after == baseline


def test_multiplier_clip_bounds() -> None:
    rows, crews = series(90, start=1, crew=(202, 303, 404), fta_ordinary=16)
    high_rows, high_crews = series(10, start=200, crew=(101, 505, 606), fta_ordinary=80)
    rows.extend(high_rows)
    crews.update(high_crews)
    target_rows = pair(300, DAY0 + timedelta(days=400), fta_ordinary=18)
    rows.extend(target_rows)
    crews[target_rows[0].game_id] = (101, 999)

    channel = build_observed_multipliers(rows, crews)[target_rows[0].game_id].channel(
        "ftr_ordinary"
    )
    assert channel.raw_geometric > 1.33
    assert channel.multiplier == 1.33
    assert channel.geometric == 1.33


def test_empty_observed_map_is_exactly_crew_blind() -> None:
    rows, _ = series(12, start=1, crew=(101, 202, 303))
    forecasts = forecast_rows(rows)
    multipliers = build_observed_multipliers(rows, {})
    assert all(
        channel.multiplier == 1.0 and channel.fallback
        for item in multipliers.values()
        for channel in item.channels
    )
    assert aware_rate(0.123, 1.0, kind="rate_per_fga") == 0.123
    assert aware_rate(0.75, 1.0, kind="probability") == 0.75

    scored = score_referee_forecasts(rows, forecasts, multipliers, draws=200)
    gold = scored["folds"]["gold_2023_24"]["channels"]["ftr_ordinary"]
    assert gold["paired_delta_mae"] == 0.0
    assert gold["mae_rate_aware"] == gold["mae_rate_blind"]
    assert gold["paired_delta_nll_per_trial"] == 0.0
    # Negative controls are scored alongside the primary channels.
    assert "tov_rate" in scored["folds"]["gold_2023_24"]["channels"]
    assert "ft_conversion" in scored["folds"]["gold_2023_24"]["channels"]


def test_two_four_id_and_anomaly_flagging() -> None:
    assert "two_ids" in game_flags((101, 202))
    assert "four_ids" in game_flags((101, 202, 303, 404))
    assert game_flags((101, 202, 303)) == ()
    assert "anomaly_id_gt_10m" in game_flags((101, 202, 11629177))
    assert is_flagged_game((101, 202))
    assert is_flagged_game((101, 202, 303, 404))
    assert is_flagged_game((101, 202, 196700040))
    assert not is_flagged_game((101, 202, 303))
    assert "missing_officials" in game_flags(())

    rows, _ = series(3, start=1, crew=(101, 202))
    rows.extend(pair(9, DAY0 + timedelta(days=10)))
    crews = {rows[0].game_id: (101, 202), rows[2].game_id: (101, 202, 303, 404)}
    # rows[4] belongs to the third paired game; its crew is intentionally absent.
    multipliers = build_observed_multipliers(rows, crews)
    flagged = multipliers[rows[0].game_id]
    assert flagged.flags == ("two_ids",)
    four = multipliers[rows[2].game_id]
    assert four.flags == ("four_ids",)


def test_exclude_flagged_sensitivity_drops_flagged_games() -> None:
    rows, crews = series(12, start=1, crew=(101, 202, 303))
    flagged_rows = pair(30, DAY0 + timedelta(days=40))
    rows.extend(flagged_rows)
    crews[flagged_rows[0].game_id] = (101, 202)  # two-ID flagged game
    forecasts = forecast_rows(rows)
    multipliers = build_observed_multipliers(rows, crews)
    scored = score_referee_forecasts(rows, forecasts, multipliers, exclude_flagged=True, draws=200)
    channel = scored["folds"]["gold_2023_24"]["channels"]["ftr_ordinary"]
    assert channel["rows_excluded_flagged"] == 2
    assert channel["games_scored"] == 12


def test_deterministic_bootstrap_equality() -> None:
    rows, crews = series(10, start=1, crew=(101, 202, 303), fta_ordinary=36)
    rows.extend(pair(20, DAY0 + timedelta(days=30), fta_ordinary=10))
    rows.extend(pair(21, DAY0 + timedelta(days=45), fta_ordinary=30))
    crews[rows[-2].game_id] = (101, 202, 303)
    crews[rows[-1].game_id] = (101, 202, 303)
    forecasts = forecast_rows(rows)
    multipliers = build_observed_multipliers(rows, crews)
    first = score_referee_forecasts(rows, forecasts, multipliers, draws=300)
    second = score_referee_forecasts(rows, forecasts, multipliers, draws=300)
    assert first == second


def test_fail_closed_none_ci_on_zero_scored_rows() -> None:
    rows, crews = series(4, start=1, crew=(101, 202, 303), fga=0)
    forecasts = forecast_rows(rows)
    multipliers = build_observed_multipliers(rows, crews)
    scored = score_referee_forecasts(rows, forecasts, multipliers, draws=100)
    channel = scored["folds"]["gold_2023_24"]["channels"]["ftr_ordinary"]
    assert channel["rows_scored"] == 0
    assert channel["paired_delta_mae_week_ci95"] is None
    assert channel["paired_delta_nll_week_ci95"] is None
    assert channel["paired_delta_mae"] is None


def test_distinct_time_basis_label() -> None:
    rows, crews = series(2, start=1, crew=(101, 202, 303))
    multipliers = build_observed_multipliers(rows, crews)
    assert TIME_BASIS == "retrospective_observed_date_proxy"
    assert TIME_BASIS != EVENTS_TIME_BASIS
    assert all(item.time_basis == TIME_BASIS for item in multipliers.values())
    assert all(item.source == "observed_postgame" for item in multipliers.values())


def test_pregame_empty_receipts_fall_back_to_blind() -> None:
    rows, _ = series(12, start=1, crew=(101, 202, 303), fta_ordinary=40)
    forecasts = forecast_rows(rows)
    crosswalk = build_identity_crosswalk(
        [(101, "Ref A"), (202, "Ref B"), (303, "Ref C")],
        available_at=datetime(2023, 1, 1, tzinfo=UTC),
        version="test-v1",
    )
    tips = {
        row.game_id: datetime.combine(row.game_date, datetime.min.time(), tzinfo=UTC)
        + timedelta(hours=23)
        for row in rows
    }
    multipliers = build_pregame_multipliers(rows, (), crosswalk, tips)
    assert multipliers
    assert all(item.time_basis == PREGAME_TIME_BASIS for item in multipliers.values())
    assert all(item.official_ids == () for item in multipliers.values())
    assert all(
        channel.multiplier == 1.0 and channel.fallback
        for item in multipliers.values()
        for channel in item.channels
    )
    scored = score_referee_forecasts(rows, forecasts, multipliers, draws=100)
    gold = scored["folds"]["gold_2023_24"]["channels"]["ftr_ordinary"]
    assert gold["paired_delta_mae"] == 0.0


def test_observed_official_rejected_on_pregame_path() -> None:
    rows, _ = series(2, start=1, crew=(101, 202, 303))
    crosswalk = build_identity_crosswalk(
        [(101, "Ref A")],
        available_at=datetime(2023, 1, 1, tzinfo=UTC),
        version="test-v1",
    )
    tips = {row.game_id: datetime(2023, 10, 25, 23, 30, tzinfo=UTC) for row in rows}
    observed = ObservedOfficialSet(rows[0].game_id, (101, 202, 303), 12, "three_ids")
    with pytest.raises(TypeError, match="AssignmentRecord receipts only"):
        build_pregame_multipliers(rows, [observed], crosswalk, tips)  # type: ignore[list-item]
    with pytest.raises(TypeError, match="AssignmentRecord receipts only"):
        build_pregame_multipliers(rows, observed, crosswalk, tips)  # type: ignore[arg-type]


def test_placebo_permutation_preserves_date_crew_sets() -> None:
    rows: list[TeamGameEventRow] = []
    crews: dict[str, tuple[int, ...]] = {}
    day = DAY0
    for index in range(1, 5):
        game_rows = pair(index, day + timedelta(days=index // 2))
        rows.extend(game_rows)
        crews[game_rows[0].game_id] = (100 + index, 200 + index, 300 + index)
    permuted = permuted_crew_by_game(rows, crews, seed=564)
    assert permuted == permuted_crew_by_game(rows, crews, seed=564)
    assert sorted(permuted.values()) == sorted(crews.values())


def _passing_scoring(time_basis: str, *, delta_mae: float = -0.001) -> dict[str, object]:
    """Synthetic scoring dict whose statistical gate passes (all deltas < 0)."""
    channel = {
        "paired_delta_mae": delta_mae,
        "paired_delta_mae_week_ci95": [-0.002, -0.0001],
        "paired_delta_nll_week_ci95": [-0.002, -0.0001],
    }
    folds = {
        fold: {"channels": {name: dict(channel) for name in PRIMARY_CHANNELS}}
        for fold in (*GATE_FOLDS, "gold_pooled")
    }
    return {"time_basis": time_basis, "folds": folds}


def test_gate_observed_basis_never_promotes_even_when_passing() -> None:
    scoring = _passing_scoring(TIME_BASIS)
    for witnessed in (0, 1, 10_000):
        gate = falsification_gate(scoring, witnessed_pregame_games=witnessed)
        assert gate["retrospective_gate_passed"] is True
        assert gate["operational_decision"] == "retain_crew_blind_untimely"
        assert gate["timely_pregame_evidence"] is False
        assert gate["time_basis"] == TIME_BASIS
        # No legacy field may be misread as promotion on observed evidence.
        assert "promote_crew_aware" not in gate
        assert "decision" not in gate


def test_gate_pregame_basis_with_witnessed_games_is_only_promotion_path() -> None:
    passing = _passing_scoring(PREGAME_TIME_BASIS)
    promoted = falsification_gate(passing, witnessed_pregame_games=1)
    assert promoted["retrospective_gate_passed"] is True
    assert promoted["timely_pregame_evidence"] is True
    assert promoted["operational_decision"] == "crew_aware"

    unwitnessed = falsification_gate(passing, witnessed_pregame_games=0)
    assert unwitnessed["retrospective_gate_passed"] is True
    assert unwitnessed["operational_decision"] == "retain_crew_blind_untimely"

    failing = falsification_gate(
        _passing_scoring(PREGAME_TIME_BASIS, delta_mae=0.001), witnessed_pregame_games=5
    )
    assert failing["retrospective_gate_passed"] is False
    assert failing["operational_decision"] == "retain_crew_blind_untimely"
