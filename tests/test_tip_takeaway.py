"""#1029: live turnover boundaries, chronology and cost signs."""

from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pytest


@pytest.fixture
def model(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import tip_takeaway

    return tip_takeaway


def test_following_possession_and_reconciliation(model, tmp_path, monkeypatch):
    monkeypatch.setattr(model, "event_folder", lambda *_: tmp_path)
    with duckdb.connect() as db:
        queries = {
            "game": "select '0021400001' game_id,date '2015-01-01' game_date,10 home_team_id,'regular' season_type",
            "possession": """select '0021400001' game_id,1 stream_revision,1 period,i possession_seq,
            i*4 start_seq,i*4+4 end_seq,if(i%2=0,10,20) offense_team_id,if(i%2=0,20,10) defense_team_id,
            if(i in (0,1),'turnover','made_shot') end_reason,'accepted' status from range(120) t(i)""",
            "event": """select '0021400001' game_id,1 stream_revision,1 period,* from (values
            (3,10,'turnover',1000,7999,0,0),(4,20,'shot',2000,7000,0,2),
            (7,20,'turnover',11000,9000,0,0),(8,10,'shot',19000,1000,2,0),
            (11,10,'free_throw',19500,500,1,0),(12,20,'shot',19600,400,2,0))
            t(seq,team_id,kind,elapsed_ms,remaining_ms,home_delta,away_delta)""",
            "event_actor": """select '0021400001' game_id,1 stream_revision,2 slot,'other' as role,* from
                        (values (3,20,200),(7,10,100)) t(seq,team_id,player_id)""",
        }
        for name, query in queries.items():
            db.sql(query).write_parquet(str(tmp_path / (name + ".parquet")))
        db.execute("""create table boxes as select '0021400001' game_id,date '2015-01-01' as day,
           2015 as year,1 stl,* from (values (10,100),(20,200)) t(team,pid)""")
        d = model.season(db, tmp_path, 2015).set_index("team")
        assert d.loc[10, "live"] == 0  # under eight seconds remaining
        assert d.loc[20, ["live", "fast", "following"]].tolist() == [1, 2, 3]
        db.execute("update boxes set stl=0 where pid=100")
        assert model.season(db, tmp_path, 2015).empty


def test_unobserved_current_labels_and_missing_games(model):
    f = pd.DataFrame(
        dict(
            day=pd.date_range("2015-01-01", periods=3).repeat(2),
            year=2015,
            team=[1, 2] * 3,
            home=[True, False] * 3,
            game_id=[1, 1, 2, 2, 3, 3],
            poss=100.0,
            losses=15.0,
            live=8.0,
            fast=7.0,
            following=11.0,
        )
    )
    x, y = model.design(f)
    assert y[0].tolist() == [15, 8, 7, 3]
    f.loc[2:3, "poss"] = np.nan
    z, _ = model.design(f)
    np.testing.assert_array_equal(x[:4], z[:4])
    assert not np.array_equal(x[4:], z[4:])
    np.testing.assert_array_equal(z[2:4], z[4:])
    f.loc[2, "team"] = 2
    with pytest.raises(ValueError, match="paired sides"):
        model.design(f)


def test_prior_season_only_and_unsupported_game_still_forecast(model):
    rng = np.random.default_rng(1029)
    year = np.repeat([2014, 2015, 2016], 50)
    x = rng.normal(size=(150, 9))
    y = rng.normal(size=(150, 4))
    a = model.fit(year, x, y)
    y[year >= 2015] += 4
    y[51] = np.nan
    b = model.fit(year, x, y)
    np.testing.assert_array_equal(a[:100], b[:100])
    assert not np.array_equal(a[100:], b[100:])
    assert np.isfinite(b).all() and b[51].any()


def test_home_turnover_hurts_and_quick_points_not_double_counted(model):
    pred = np.zeros((4, 2, 4))
    pred[0, 1] = [1, 1, 3, 2]
    pred[3, 1] = [1, 1, 0, 2]
    np.testing.assert_allclose(model.adjustment(pred), [-3.05, 3.05])
