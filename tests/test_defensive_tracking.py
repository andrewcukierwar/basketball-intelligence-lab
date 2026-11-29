"""Fixture tests for the defensive tracking contract (issue #216). No network."""

from __future__ import annotations

import math

import pytest

from bil.features.defensive_tracking import (
    FEATURES,
    UNAVAILABLE_FEATURES,
    Availability,
    BoxAppearance,
    Link,
    PairRow,
    aggregate_defender_games,
    join_defender_games,
    season_total_rate,
    season_total_usable,
)


def pair(
    off: int,
    defender: int,
    *,
    game: str = "0022300001",
    poss: float = 10.0,
    fga: float = 4.0,
    fgm: float = 2.0,
    tov: float = 1.0,
    off_team: int = 1,
    def_team: int = 2,
) -> PairRow:
    return PairRow(game, off, defender, off_team, def_team, poss, fgm, fga, tov)


def test_contract_features_have_unique_names_and_denominators() -> None:
    names = [feature.name for feature in FEATURES]
    assert len(names) == len(set(names))
    assert {feature.family for feature in FEATURES} == {"matchup", "rim", "hustle"}
    assert all(feature.denominator and feature.numerator for feature in FEATURES)
    assert "player_trajectories" in UNAVAILABLE_FEATURES


def test_aggregation_preserves_numerators_and_denominators() -> None:
    games = aggregate_defender_games(
        [pair(10, 20, poss=10, fga=4, fgm=2, tov=1), pair(11, 20, poss=30, fga=6, fgm=3, tov=2)]
    )
    row = games[("0022300001", 20)]
    assert row.status is Availability.OBSERVED
    assert (row.exposure, row.turnovers) == (40.0, 3.0)
    assert (row.field_goals_attempted, row.field_goals_made) == (10.0, 5.0)
    assert row.rate("matchup_opp_tov_per100") == pytest.approx(7.5)
    assert row.rate("matchup_fga_per100") == pytest.approx(25.0)
    assert row.rate("matchup_fg_rate") == pytest.approx(0.5)


def test_zero_exposure_and_zero_fga_are_not_rates() -> None:
    games = aggregate_defender_games([pair(10, 20, poss=0, fga=0, fgm=0, tov=0)])
    row = games[("0022300001", 20)]
    assert row.status is Availability.ZERO_EXPOSURE
    assert row.rate("matchup_opp_tov_per100") is None

    observed = aggregate_defender_games([pair(10, 21, poss=5, fga=0, fgm=0, tov=1)])
    assert observed[("0022300001", 21)].rate("matchup_fg_rate") is None
    assert observed[("0022300001", 21)].rate("matchup_opp_tov_per100") == pytest.approx(20.0)


@pytest.mark.parametrize(
    "bad",
    [
        pair(10, 20, fga=1, fgm=2),
        pair(10, 20, poss=-1),
        pair(10, 20, tov=math.nan),
        pair(10, 20, off_team=2, def_team=2),
    ],
)
def test_invalid_rows_poison_the_defender_game(bad: PairRow) -> None:
    games = aggregate_defender_games([pair(11, 20), bad])
    row = games[("0022300001", 20)]
    assert row.status is Availability.INVALID
    assert row.rate("matchup_opp_tov_per100") is None


def test_duplicate_directed_keys_and_split_teams_are_invalid() -> None:
    duplicate = aggregate_defender_games([pair(10, 20), pair(10, 20)])
    assert duplicate[("0022300001", 20)].status is Availability.INVALID
    split = aggregate_defender_games([pair(10, 20, def_team=2), pair(11, 20, def_team=3)])
    assert split[("0022300001", 20)].status is Availability.INVALID


def test_join_keeps_absent_tracking_missing_not_zero() -> None:
    games = aggregate_defender_games(
        [pair(10, 20), pair(10, 21, poss=0, fga=0, fgm=0, tov=0), pair(10, 22, def_team=9)]
    )
    box = [
        BoxAppearance("0022300001", 20, 2, 30.0),
        BoxAppearance("0022300001", 21, 2, 12.0),
        BoxAppearance("0022300001", 22, 2, 5.0),
        BoxAppearance("0022300001", 23, 2, 8.0),
        BoxAppearance("0022300001", 24, 2, 0.0),
    ]
    joined = join_defender_games(box, games)
    assert [item.box.player_id for item in joined] == [20, 21, 22, 23]
    assert [item.link for item in joined] == [
        Link.LINKED,
        Link.LINKED,
        Link.TEAM_MISMATCH,
        Link.MISSING,
    ]
    assert [item.availability for item in joined] == [
        Availability.OBSERVED,
        Availability.ZERO_EXPOSURE,
        Availability.MISSING,
        Availability.MISSING,
    ]
    assert joined[3].defender_game is None


def test_season_total_rate_distinguishes_observed_zero_from_missing() -> None:
    assert season_total_rate(0, 100.0) == 0.0
    assert season_total_rate(5, 100.0) == pytest.approx(0.05)
    assert season_total_rate(None, 100.0) is None
    assert season_total_rate(3, 0.0) is None
    assert season_total_rate(3, None) is None
    assert season_total_rate(-1, 10.0) is None
    assert season_total_rate(math.inf, 10.0) is None


def test_season_totals_only_feed_strictly_later_seasons() -> None:
    assert season_total_usable(2022, 2023)
    assert not season_total_usable(2023, 2023)
    assert not season_total_usable(2024, 2023)


def test_unlinked_participants_poison_the_defender_game() -> None:
    appearances = {("0022300001", 20): 2, ("0022300001", 10): 1, ("0022300001", 21): 2}
    games = aggregate_defender_games(
        [pair(10, 20), pair(11, 20), pair(10, 21), pair(10, 22)], appearances
    )
    assert games[("0022300001", 20)].status is Availability.INVALID  # offender 11 not in box
    assert games[("0022300001", 21)].status is Availability.OBSERVED
    assert games[("0022300001", 22)].status is Availability.INVALID  # defender 22 not in box
    wrong_team = aggregate_defender_games([pair(10, 20, off_team=2, def_team=1)], appearances)
    assert wrong_team[("0022300001", 20)].status is Availability.INVALID
