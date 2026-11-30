from datetime import date

from bil.features.box import Appearance
from bil.models.skill_era import league_opportunity_summary


def row(
    game: str, day: str, *, fg3a: int | None = 2, fg3m: int | None = 1, minutes: float = 36
) -> Appearance:
    return Appearance.from_record(
        {
            "game_id": game,
            "player_id": "1",
            "team_id": "10",
            "opp_team_id": "20",
            "game_date": day,
            "min": minutes,
            "fgm": 3,
            "fga": 6,
            "fg3m": fg3m,
            "fg3a": fg3a,
            "ftm": 0,
            "fta": 0,
            "pts": 7,
            "oreb": 0,
            "dreb": 1,
            "ast": 0,
            "tov": 0,
            "stl": 0,
            "blk": 0,
            "pf": 1,
        }
    )


def test_summary_is_strictly_prior_and_preserves_units_and_missingness():
    rows = [row("002240001", "2024-10-20"), row("002240002", "2024-10-21", fg3a=None)]
    summary = league_opportunity_summary(rows, date(2024, 10, 21))
    fg3 = summary["fg3_pct"]
    assert (fg3.numerator, fg3.denominator, fg3.observed) == (1, 2, 1)
    assert fg3.missing == 0
    assert summary["ast_per_36"].unit == "per_36_minutes"
    assert summary["ast_per_36"].exposure == 1.0
    assert fg3.rate == 0.5
    assert fg3.latest_observed_date == date(2024, 10, 20)
    assert league_opportunity_summary(rows, date(2024, 10, 20))["fg3_pct"].fallback == (
        "no_prior_observations"
    )


def test_missing_and_zero_exposure_are_not_fabricated_as_exposure():
    rows = [
        row("002240001", "2024-10-20", fg3a=0, fg3m=0),
        row("002240002", "2024-10-21", fg3a=None),
    ]
    fg3 = league_opportunity_summary(rows, date(2024, 10, 22))["fg3_pct"]
    assert fg3.observed == 0
    assert fg3.zero_exposure == 1
    assert fg3.missing == 1
    assert fg3.exposure == 0.0


def test_prior_date_window_filters_season_types_before_aggregation():
    rows = [
        row("002230001", "2023-10-20"),
        row("004240001", "2024-10-20"),
        row("002240001", "2024-10-20", fg3a=3, fg3m=1),
        row("002240002", "2024-10-21", fg3a=1, fg3m=1),
    ]
    cutoff = date(2024, 10, 21)
    summary = league_opportunity_summary(
        rows, cutoff, since=date(2024, 10, 20), season_type="regular"
    )
    assert summary["fg3_pct"].rate == 1 / 3
    assert summary["fg3_pct"].observed == 1
    assert summary == league_opportunity_summary(
        rows[:-1], cutoff, since=date(2024, 10, 20), season_type="regular"
    )
