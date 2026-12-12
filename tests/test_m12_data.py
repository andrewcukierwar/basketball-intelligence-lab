from datetime import date
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pytest

from bil.data.game_context import _seed, distance_miles, fill_missing_venues, ledger, pregame_coach
from bil.data.m12_backfill import wanted
from bil.features.defensive_tracking import Tier
from bil.features.defensive_tracking_v2 import COUNTS, build, exposure_gate, matchup_rates
from bil.features.lagged_tracking import normalized_height, season_frame, season_standardize


def test_tracking_season_and_height_guards(tmp_path):
    with pytest.raises(ValueError, match="source_season < target_season"):
        season_frame(tmp_path, 2020, 2020)
    assert normalized_height(80, 79, 2018) == 79.425
    assert normalized_height(80, 79, 2019) == 80
    assert normalized_height(None, 79, 2018) == 79
    assert wanted("nba_stats_leaguedash", "player_tracking_catchshoot_2013.parquet")
    assert not wanted("nba_stats_leaguedash", "player_tracking_drives_2027.parquet")
    assert wanted("nba_crosswalk", "nba_schedule_crosswalk_2002.parquet")


def test_matchup_ratings_use_strictly_earlier_games(tmp_path):
    game = tmp_path / "current.parquet"
    previous = tmp_path / "previous.parquet"
    source = tmp_path / "matchups.parquet"
    with duckdb.connect() as db:
        db.execute("""
            CREATE TABLE box AS
            SELECT * FROM (VALUES
                ('0022000001', 1,10,20,DATE '2020-12-01',110,100,0.20,50,0),
                ('0022000001', 2,20,10,DATE '2020-12-01',110,220,0.45,50,0),
                ('0022000001', 3,10,20,DATE '2020-12-01',10,100,0.20,0,0),
                ('0022000001', 4,10,20,DATE '2020-12-01',10,100,0.20,0,0)
            ) t(game_id,player_id,team_id,opp_team_id,game_date,min,off_rating,usg_pct,pts,ast)
        """)
        db.execute("ALTER TABLE box ADD COLUMN fg3a INTEGER DEFAULT 10")
        db.execute("ALTER TABLE box ADD COLUMN fg3m INTEGER DEFAULT 3")
        db.execute("COPY box TO ?", [str(game)])
        db.execute("UPDATE box SET game_date=DATE '2020-11-01', off_rating=93, usg_pct=0.22")
        db.execute("COPY box TO ?", [str(previous)])
        values = ", ".join(f"1::DOUBLE AS {field}" for field in COUNTS.values())
        db.execute(
            f"""
            COPY (SELECT '0022000001' AS game_id, def_person_id, 2 AS off_person_id,
                10 AS def_team_id, 20 AS off_team_id, 'G' AS off_position,
                0.5 AS percentage_defender_total_time, partial_possessions::DOUBLE AS partial_possessions,
                {values}
                FROM (VALUES (1,8), (3,0), (4,-1)) AS pair(def_person_id,partial_possessions)) TO ?
        """,
            [str(source)],
        )
        cutoff = date(2020, 12, 2)
        with pytest.raises(ValueError, match="verified capture"):
            build(db, source, game, previous, cutoff, tier=Tier.CAPTURED, visible_from=cutoff)
        build(db, source, game, previous, cutoff)
        assert db.sql("""
            SELECT status, rating_weighted/rating_pp FROM defender_game ORDER BY player_id
        """).fetchall()[:2] == [("observed", 93), ("missing", None)]
        counts = db.sql("SELECT * FROM defender_game ORDER BY player_id").df()
        assert counts.status.tolist() == ["observed", "missing", "zero_exposure", "invalid"]
        rates = matchup_rates(counts)
        assert rates.loc[0, "expected_three_pct"] == pytest.approx((3 + 20 * 0.35) / 30)
        assert rates.loc[0, "three_fg_pct"] == 1.0
        assert np.isnan(rates.loc[1, "expected_three_pct"])
        assert np.isnan(rates.loc[3, "expected_three_pct"])
        np.testing.assert_allclose(exposure_gate(np.array([0, 500, np.nan])), [0, 0.5, 0])


def test_context_uses_only_completed_prior_dates_and_known_coach_intervals():
    games = [
        dict(
            game_id=f"002200000{i}",
            game_date=date(2020, 12, day),
            season=2020,
            home_team_id=1610612738,
            away_team_id=1610612752,
            home_pts=home,
            away_pts=away,
            espn_neutral=False,
            venue="TD Garden",
            city="Boston",
            state="MA",
            venue_id="x",
            attendance=None,
        )
        for i, day, home, away in [(1, 1, 90, 80), (2, 2, 90, 100), (3, 3, None, None)]
    ]
    coach = dict(
        effective_from="2020-12-02",
        effective_until="2020-12-04",
        known_on="2020-12-02",
        head_coach_id="100",
        identity_season_end_year=2021,
        source="verified bulletin",
        midseason=True,
        interim=True,
        offseason_change=False,
    )
    assert pregame_coach([coach], date(2020, 12, 2)) is None
    context = ledger(games, {"td garden": (42.37, -71.06)}, {1610612738: [coach]})
    home = context[context.designated_home]
    assert home.pregame_wins.tolist() == [0, 1, 1]
    assert home.pregame_losses.tolist() == [0, 0, 1]
    assert home.b2b.tolist() == [False, True, True]
    assert home.iloc[-1].head_coach_id == "100"
    assert home.iloc[-1].travel_miles == 0
    assert distance_miles((0, 0), (0, 1)) == pytest.approx(69.0934, rel=0.0001)


def test_lagged_season_standardization_preserves_unknown_and_detects_constant():
    import pandas as pd

    standardized = season_standardize(pd.DataFrame({"rate": [1.0, 3.0, np.nan], "constant": 4.0}))
    np.testing.assert_allclose(standardized["rate"], [-1.0, 1.0, np.nan])
    assert standardized["constant"].isna().all()


def test_shortened_season_elimination_uses_the_schedule_bound():
    counts = {1: [15, 50], 2: [24, 40], 3: [20, 43]}
    assert _seed(counts, [1, 2, 3], 1, 2, 66)["eliminated_by_wins_bound"]
    assert not _seed(counts, [1, 2, 3], 1, 2, 82)["eliminated_by_wins_bound"]


def test_unknown_trip_and_dst_change_are_preserved():
    def game(day, neutral):
        return dict(
            game_id=f"00221000{day.day:02d}",
            game_date=day,
            season=2021,
            home_team_id=1610612738,
            away_team_id=1610612752,
            home_pts=110,
            away_pts=100,
            espn_neutral=neutral,
            venue="TD Garden",
            city="Boston",
            state="MA",
            venue_id="venue",
            attendance=None,
        )

    games = [
        game(date(2022, 3, 12), None),
        game(date(2022, 3, 13), False),
        game(date(2022, 3, 14), False),
    ]
    context = ledger(games, {"td garden": (42.37, -71.06)}, {})
    home = context[context.designated_home]
    assert home.trip_game.isna().all()
    assert home.iloc[1].timezone_change_hours == 1.0
    assert home.iloc[2].timezone_change_hours == 0.0


def test_bubble_schedule_bound_uses_games_played_before_restart():
    games = [
        dict(
            game_id=gid,
            game_date=day,
            season=2019,
            home_team_id=1610612738,
            away_team_id=1610612752,
            home_pts=100,
            away_pts=80,
            espn_neutral=False,
            venue="TD Garden",
            city="Boston",
            state="MA",
            venue_id="x",
            attendance=None,
        )
        for gid, day in [
            ("0021900001", date(2020, 3, 7)),
            ("0021900002", date(2020, 7, 30)),
            ("0021900003", date(2020, 7, 31)),
        ]
    ]
    home = ledger(games, {}, {}).query("designated_home")
    assert home.schedule_wins_bound.tolist() == [82, 9, 9]
    assert home.playoff_cutoff_seed.tolist() == [8, 8, 8]
    assert home.elimination_cutoff_seed.tolist() == [8, 9, 9]


def test_unequal_schedule_elimination_compares_attainable_win_percentages():
    # Equal wins leave the 82-game club behind the 72-game club.
    records = {1: [34, 42], 2: [40, 30]}
    assert not _seed(records, [1, 2], 1, 1, 82)["eliminated_by_wins_bound"]
    assert _seed(records, [1, 2], 1, 1, 82, {1: 82, 2: 72})["eliminated_by_wins_bound"]


def test_venue_alias_uses_canonical_coordinates():
    games = [
        dict(
            game_id=f"002210000{i}",
            game_date=date(2021, 12, i),
            season=2021,
            home_team_id=1610612756,
            away_team_id=1610612738,
            home_pts=100,
            away_pts=80,
            espn_neutral=False,
            venue=venue,
            city=city,
            state="AZ",
            venue_id=None,
            attendance=None,
        )
        for i, (venue, city) in enumerate([("PHX Arena", "Phoenix"), ("Bercy Arena", "Paris")], 1)
    ]
    coords = {"footprint center": (33.45, -112.07), "accorhotels arena": (48.84, 2.38)}
    home = ledger(games, coords, {}).query("designated_home")
    assert home.latitude.tolist() == [33.45, 48.84]
    assert home.neutral_site.tolist() == [False, True]
    assert home.iloc[1].travel_miles == pytest.approx(distance_miles(*coords.values()))


def test_pinned_venue_overrides_resolve_only_the_intended_gaps():
    overrides = Path("docs/research/game-context-venue-overrides.csv")
    games = [
        dict(game_id=game_id, season=season, home_team_id=team, venue=venue, espn_neutral=False)
        for game_id, season, team, venue in [
            ("0020300015", 2003, 1610612760, None),
            ("0020300025", 2003, 1610612746, None),
            ("0021000914", 2010, 1610612751, None),
            ("0021000925", 2010, 1610612751, None),
            ("0020100200", 2001, 1610612759, None),
            ("0020100201", 2001, 1610612759, "Named alternate venue"),
            ("0020200202", 2002, 1610612759, None),
            ("0020100203", 2001, 1610612759, None),
        ]
    ]
    games[-1]["espn_neutral"] = True
    fill_missing_venues(games, overrides)
    assert [g["venue"] for g in games] == [
        "Saitama Super Arena",
        "Saitama Super Arena",
        "The O2 Arena",
        "The O2 Arena",
        "Alamodome",
        "Named alternate venue",
        None,
        None,
    ]
    assert [g["espn_neutral"] for g in games] == [True] * 4 + [False] * 3 + [True]
    assert all(g["venue_source"].startswith("https://") for g in games[:5])
    games[0]["home_team_id"] = 1610612746
    with pytest.raises(ValueError, match="conflicts with the schedule"):
        fill_missing_venues(games, overrides)


def test_roster_height_accepts_dated_combine_entrant_without_prior_roster(tmp_path):
    import json

    import pandas as pd

    from bil.data.mirror_capture import sha256_path
    from bil.features.lagged_tracking import ANTHRO, combine_history, roster_heights

    source, box = tmp_path / "roster.parquet", tmp_path / "box.parquet"
    combine = tmp_path / "draftcombinestats_2021.parquet"
    with duckdb.connect() as db:
        db.execute("COPY (SELECT 1 player_id,'6-8' height) TO ?", [str(source)])
        db.execute("COPY (SELECT 1 player_id,10 min,'0021900001' game_id) TO ?", [str(box)])
        measurements = ", ".join(f"79.0 AS {field}" for field in ANTHRO)
        db.execute(
            f"COPY (SELECT 2021 season, player_id, {measurements} "
            "FROM (VALUES (2), (4), (4), (5)) AS ids(player_id)) TO ?",
            [str(combine)],
        )
    (tmp_path / "manifest.json").write_text(
        json.dumps(
            {
                "assets": [
                    {
                        "kind": "roster_release",
                        "season_end_year": 2020,
                        "path": source.name,
                        "sha256": sha256_path(source),
                    }
                ]
            }
        )
    )
    (tmp_path / "nba_stats_draft_combine-manifest.json").write_text(
        json.dumps({"assets": [{"name": combine.name, "sha256": sha256_path(combine)}]})
    )
    history, quarantine = combine_history(tmp_path, {2, 4})
    assert quarantine.player_id.tolist() == [4, 4, 5]
    assert quarantine.reason.tolist() == [
        "duplicate_player_year",
        "duplicate_player_year",
        "unlinked_nba_id",
    ]
    assert history.loc[0, "source_season_end_year"] == 2021
    assert history.loc[0, "draft_year"] == 2020
    assert history.loc[0, "known_as_of"] == date(2020, 11, 18)
    future = pd.DataFrame(
        {
            "player_id": [3],
            "draft_year": [2020],
            "known_as_of": [date(2020, 12, 22)],
            "height_wo_shoes": [81.0],
            "wingspan": [86.0],
            "standing_reach": [106.0],
        }
    )
    history = pd.concat([history, future], ignore_index=True)
    actual = roster_heights(tmp_path, 2020, history, box, date(2020, 12, 22)).set_index("player_id")
    assert list(actual.index) == [1, 2]
    assert actual.loc[2, "height_barefoot_in"] == 79.0


def test_context_separates_pregame_and_game_night_coaches():
    games = [
        dict(
            game_id=f"002200000{day}",
            game_date=date(2020, 12, day),
            season=2020,
            home_team_id=1610612738,
            away_team_id=1610612752,
            home_pts=None,
            away_pts=None,
            espn_neutral=False,
            venue="TD Garden",
            city="Boston",
            state="MA",
            venue_id="x",
            attendance=None,
        )
        for day in (1, 2, 3, 4)
    ]
    acting = dict(
        coach_name="Acting Coach",
        head_coach_id="200",
        identity_season_end_year=2021,
        source="recap",
    )
    coach = dict(
        effective_from="2020-11-30",
        effective_until="2020-12-10",
        known_on="2020-11-29",
        head_coach_id="100",
        coach_name="Head Coach",
        identity_season_end_year=2021,
        source="bulletin",
        midseason=False,
        interim=False,
        offseason_change=True,
        excluded_dates={day: "absence" for day in ("2020-12-02", "2020-12-03", "2020-12-04")},
        acting_coaches={
            "2020-12-02": acting | {"known_on": "2020-12-02"},
            "2020-12-03": acting | {"known_on": "2020-12-02"},
        },
    )
    context = ledger(games, {"td garden": (42.37, -71.06)}, {1610612738: [coach]})
    home = context[context.designated_home].set_index("game_id")
    pregame = home[["head_coach_id", "coach_role", "interim_coach"]].astype(object)
    night = home[["game_night_coach_id", "game_night_coach_role"]].astype(object)
    # Game-day absence: the appointed coach is still the pregame expectation.
    assert pregame.loc["0022000002"].tolist() == ["100", "appointed", False]
    # Stand-in public the day before: pregame uses the acting coach, without tenure.
    assert pregame.loc["0022000003"].tolist() == ["200", "acting", True]
    assert (
        home.loc["0022000003", "coach_tenure_days"] != home.loc["0022000003", "coach_tenure_days"]
    )
    assert night.loc["0022000001"].tolist() == ["100", "appointed"]
    assert night.loc["0022000002"].tolist() == ["200", "acting"]
    # An absence with no recorded stand-in keeps its role but no identity.
    assert pd.isna(night.loc["0022000004", "game_night_coach_id"])
    assert night.loc["0022000004", "game_night_coach_role"] == "acting"
