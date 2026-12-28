"""Historical injury cutoffs use the actual ET game date."""

from datetime import date
from types import SimpleNamespace

import duckdb
import pandas as pd

from bil.models.apex_upstream.minutes import _regular_and_playoff_games


def test_rescheduled_game(tmp_path):
    root = tmp_path / "data/raw"
    context = tmp_path / "context.parquet"
    mirror = root / "stats-mirror-936-v3/schedule.parquet"
    espn = root / "m12-sdv/espn/nba_schedule_2024.parquet"
    crosswalk = root / "m12-sdv/crosswalk/nba_schedule_crosswalk_2024.parquet"
    with duckdb.connect() as db:
        db.execute("set timezone='UTC'")
        db.execute("""create table fixture as select i, '002230000'||i as game_id
            from range(1,5) t(i)""")
        for path, sql in [
            (
                context,
                """select game_id,date '2024-01-12' game_date,2023 as season,
              team_id,team_id=1 designated_home from fixture cross join range(1,3) t(team_id)""",
            ),
            (crosswalk, "select game_id nba_game_id,i espn_game_id from fixture"),
            (
                espn,
                """select i game_id,case when i=1 then '2024-01-13T00:30Z'
                when i=2 then '2024-01-04T01:00Z' when i=3 then '2024-02-02T00:30Z'
                end as start_date from fixture""",
            ),
            (
                mirror,
                """select game_id,2024 season_end,case when i=3 then '2024-02-02T00:30Z'
                else '2024-01-13T01:00Z' end as tip_utc from fixture""",
            ),
        ]:
            path.parent.mkdir(parents=True, exist_ok=True)
            db.execute(f"copy ({sql}) to ? (format parquet)", [str(path)])
        games = _regular_and_playoff_games(SimpleNamespace(root=tmp_path, context=context), db)
    assert set(games.game_date.dt.date) == {date(2024, 1, 12)}
    tips = games.sort_values("game_id").tip_utc.tolist()
    assert tips[0] == pd.Timestamp("2024-01-13T00:30Z")
    assert tips[1] == tips[3] == pd.Timestamp("2024-01-13T01:00Z")
    assert pd.isna(tips[2])
