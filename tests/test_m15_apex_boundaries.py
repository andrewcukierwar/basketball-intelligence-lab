"""Historical and synthetic regression cases for #1000."""

from datetime import date

import duckdb
import numpy as np
import pytest

from bil.models.apex_upstream.features import _resolve_box_sides
from bil.models.apex_upstream.ratings import _weekly_ranges


def test_missing_friday_flushes_only_prior_week() -> None:
    wed, fri, mon, thu = [date(2019, 6, i).toordinal() for i in (5, 7, 10, 13)]
    days = np.repeat([wed, mon, thu], [195, 187, 191])
    snapshots = [wed, fri, mon, thu, thu + 7]
    boundaries = _weekly_ranges(snapshots, days)
    assert boundaries == {fri: (0, 195), thu: (195, 573)}
    seen = []
    for day in snapshots:
        if day == mon:
            assert seen == [wed] * 195
        if day in boundaries:
            seen.extend(days[slice(*boundaries[day])])
    assert seen == days.tolist()
    assert _weekly_ranges([wed, fri], days[:195]) == {fri: (0, 195)}


@pytest.mark.parametrize(
    "neutral,away,home,ok",
    [
        (True, False, None, True),
        (False, False, True, True),
        (False, False, None, False),
        (True, True, None, False),
        (True, False, False, False),
    ],
)
def test_designations(tmp_path, neutral, away, home, ok):
    ctx = tmp_path / "ctx.parquet"
    with duckdb.connect() as db:
        db.execute(
            """create table logs as select 2024 season_end,1 game_id, date '2024-01-03' game_date,
                   t team_id, if(t=1,?::bool,null::bool) as home from (values (1),(1),(2)) x(t)""",
            [home],
        )
        db.execute(
            """create table ctx as select 2023 season,game_id,game_date,team_id,
            if(team_id=1,true,?::bool) designated_home,?::bool neutral_site from logs group by all""",
            [away, neutral],
        )
        if not neutral and home:
            db.execute("update logs set home=false where team_id=2")
        db.execute("copy ctx to ? (format parquet)", [str(ctx)])
        if not ok:
            with pytest.raises(ValueError, match="Invalid player box"):
                _resolve_box_sides(db, ctx, 2024)
            return
        _resolve_box_sides(db, ctx, 2024)
        assert db.execute("select home from logs order by team_id").fetchall() == [
            (True,),
            (True,),
            (False,),
        ]
