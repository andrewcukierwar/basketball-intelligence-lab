"""Fixture tests for the defensive tracking contract (issue #216). No network."""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import date

import pytest

from bil.features.defensive_tracking import (
    FEATURES,
    UNAVAILABLE_FEATURES,
    Availability,
    BoxAppearance,
    Link,
    PairRow,
    Season,
    Tier,
    aggregate_defender_games,
    join_defender_games,
    rows_as_of,
    season_total_rate,
    season_total_usable,
    sum_observed,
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


S22, S23 = Season(2022), Season(2023)


def test_season_total_rate_distinguishes_observed_zero_from_missing() -> None:
    kw = {"source": S22, "target": S23}
    assert season_total_rate(0, 100.0, **kw) == 0.0
    assert season_total_rate(5, 100.0, **kw) == pytest.approx(0.05)
    assert season_total_rate(None, 100.0, **kw) is None
    assert season_total_rate(3, 0.0, **kw) is None
    assert season_total_rate(3, None, **kw) is None
    assert season_total_rate(-1, 10.0, **kw) is None
    assert season_total_rate(math.inf, 10.0, **kw) is None


def test_season_total_rate_rejects_same_or_later_source_season() -> None:
    with pytest.raises(ValueError, match="not strictly earlier"):
        season_total_rate(5, 100.0, source=S23, target=S23)
    with pytest.raises(ValueError, match="not strictly earlier"):
        season_total_rate(5, 100.0, source=Season(2024), target=S23)
    assert season_total_usable(S22, S23)
    assert not season_total_usable(S23, S23)


def test_season_conventions_cannot_be_mixed_up() -> None:
    assert Season.from_end_year(2024) == Season.from_label("2023-24") == Season(2023)
    with pytest.raises(ValueError):
        Season.from_label("2023-25")
    with pytest.raises(ValueError):
        Season.from_label("2023")
    with pytest.raises(ValueError):
        Season(24)
    # an end-year passed as a start year makes the source one season too late
    with pytest.raises(ValueError):
        season_total_rate(1, 1.0, source=Season(2023), target=Season.from_end_year(2023))


def test_rows_as_of_requires_tier_and_visibility() -> None:
    def tagged(tier: Tier, visible: date | None) -> PairRow:
        return replace(pair(10, 20), tier=tier, visible_from=visible)

    rows = [
        tagged(Tier.CAPTURED, date(2026, 12, 1)),
        tagged(Tier.CAPTURED, date(2026, 12, 9)),
        tagged(Tier.COMMIT_DATED, date(2026, 12, 1)),
        tagged(Tier.RETROSPECTIVE, None),
        tagged(Tier.CAPTURED, None),
    ]
    strict = rows_as_of(rows, date(2026, 12, 5))
    assert strict == [rows[0]]
    loose = rows_as_of(rows, date(2026, 12, 5), frozenset({Tier.CAPTURED, Tier.COMMIT_DATED}))
    assert loose == [rows[0], rows[2]]
    assert rows_as_of(rows, date(2026, 11, 1)) == []
    # Strict cutoff: a row first visible on the origin date may hold that day's games.
    assert rows_as_of(rows, date(2026, 12, 1)) == []
    assert rows_as_of(rows, date(2026, 12, 2)) == [rows[0]]


def test_season_rejects_non_integer_years() -> None:
    with pytest.raises(ValueError):
        Season(2023.5)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        Season(True)


def test_sum_observed_ignores_unobserved_games() -> None:
    games = aggregate_defender_games(
        [
            pair(10, 20, game="g1", poss=10, fga=4, fgm=2, tov=1),
            pair(10, 20, game="g2", poss=30, fga=6, fgm=3, tov=2),
            pair(10, 20, game="g3", poss=0, fga=0, fgm=0, tov=0),
            pair(10, 20, game="g4", fga=1, fgm=2),
        ]
    )
    totals = sum_observed(games.values())
    assert totals.games == 2
    assert totals.exposure == 40.0
    assert totals.rate("matchup_opp_tov_per100") == pytest.approx(7.5)
    assert totals.rate("matchup_fg_rate") == pytest.approx(0.5)
    assert sum_observed([]).rate("matchup_fg_rate") is None


def test_invalid_join_availability_and_unknown_rate_name() -> None:
    games = aggregate_defender_games([pair(10, 20, fga=1, fgm=2)])
    (joined,) = join_defender_games([BoxAppearance("0022300001", 20, 2, 10.0)], games)
    assert joined.link is Link.LINKED
    assert joined.availability is Availability.INVALID
    observed = aggregate_defender_games([pair(10, 21)])[("0022300001", 21)]
    with pytest.raises(KeyError):
        observed.rate("nope")
    invalid = games[("0022300001", 20)]
    with pytest.raises(KeyError):
        invalid.rate("nope")


def test_non_finite_partial_possessions_are_invalid() -> None:
    for bad in (math.inf, math.nan):
        games = aggregate_defender_games([pair(10, 20, poss=bad)])
        assert games[("0022300001", 20)].status is Availability.INVALID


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
