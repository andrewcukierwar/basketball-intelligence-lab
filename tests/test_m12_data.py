from datetime import date

import duckdb
import numpy as np
import pytest

from bil.data.game_context import coach_at, distance_miles, ledger
from bil.data.m12_backfill import wanted
from bil.features.defensive_tracking import Tier
from bil.features.defensive_tracking_v2 import COUNTS, build, exposure_gate
from bil.features.lagged_tracking import normalized_height, season_frame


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
                ('0022000001', 2,20,10,DATE '2020-12-01',110,220,0.45,50,0)
            ) t(game_id,player_id,team_id,opp_team_id,game_date,min,off_rating,usg_pct,pts,ast)
        """)
        db.execute("COPY box TO ?", [str(game)])
        db.execute("UPDATE box SET game_date=DATE '2020-11-01', off_rating=93, usg_pct=0.22")
        db.execute("COPY box TO ?", [str(previous)])
        values = ", ".join(f"1::DOUBLE AS {field}" for field in COUNTS.values())
        db.execute(
            f"""
            COPY (SELECT '0022000001' AS game_id, 1 AS def_person_id, 2 AS off_person_id,
                10 AS def_team_id, 20 AS off_team_id, 'G' AS off_position,
                0.5 AS percentage_defender_total_time, 8::DOUBLE AS partial_possessions,
                {values}) TO ?
        """,
            [str(source)],
        )
        cutoff = date(2020, 12, 2)
        with pytest.raises(ValueError, match="verified capture"):
            build(db, source, game, previous, cutoff, tier=Tier.CAPTURED, visible_from=cutoff)
        build(db, source, game, previous, cutoff)
        assert db.sql("""
            SELECT status, rating_weighted/rating_pp FROM defender_game ORDER BY player_id
        """).fetchall() == [("observed", 93), ("missing", None)]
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
        source="verified bulletin",
        midseason=True,
        interim=True,
        offseason_change=False,
    )
    assert coach_at([coach], date(2020, 12, 2)) is None
    context = ledger(games, {"td garden": (42.37, -71.06)}, {1610612738: [coach]})
    home = context[context.designated_home]
    assert home.pregame_wins.tolist() == [0, 1, 1]
    assert home.pregame_losses.tolist() == [0, 0, 1]
    assert home.b2b.tolist() == [False, True, True]
    assert home.iloc[-1].head_coach_id == "100"
    assert home.iloc[-1].travel_miles == 0
    assert distance_miles((0, 0), (0, 1)) == pytest.approx(69.0934, rel=0.0001)
