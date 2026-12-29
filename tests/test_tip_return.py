"""#1029: return spells, list cutoffs and prior-season correction."""

from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pytest


@pytest.fixture
def model(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import tip_return

    return tip_return


def history(model, returns=True):
    with duckdb.connect() as db:
        db.execute("""create table calendar as select i as gid,1 as team,2020 as year,
             date '2020-01-01'+i::int as day,true as home from range(1,10) t(i);
          create table boxes as select * exclude(home),55 as pid,30 as m,12 as usage
             from calendar where gid<=5;
          create table names as select year,gid,team,pid,'José Singer' as player from boxes;
          create table submissions as select lpad(gid::varchar,10,'0') game_id, team as team_id,
             day as game_date,year as season_end,'reported' as state,'official_pdf' as source,
             (day + interval '4 hours 59 minutes') at time zone 'UTC' as published_at
             from calendar where gid in (6,7,8);
          insert into submissions select * replace(published_at+interval '1 minute' as published_at)
             from submissions where game_id='0000000007';
          create table players as select *,999 as player_id,'Singer, Jose' as printed_name,
             case when game_id='0000000006' then 'out' when published_at=timestamptz '2020-01-08 04:59:00+00' then 'questionable' else 'available' end as status from submissions;
          insert into submissions select * replace(published_at+interval '15 seconds' as published_at)
            from submissions where game_id='0000000008';""")
        if returns:
            db.execute(
                "insert into boxes select * exclude(home),55,40,23 from calendar where gid=8"
            )
        return model.spells(db)


def test_spells_include_today_regardless_of_return(model):
    present = history(model)
    absent = history(model, False)
    assert present.gid.tolist() == [7, 8] and absent.gid.tolist() == [7, 8, 9]
    assert present.actual.tolist() == [0, 40] and present.missed.tolist() == [1, 2]
    assert present.days.tolist() == [2, 3] and present.role.tolist() == [30, 30]
    pd.testing.assert_frame_equal(
        present.drop(columns="actual"), absent.iloc[:2].drop(columns="actual")
    )


def test_last_whole_list_before_eastern_midnight_and_prior_name(model):
    rows = history(model)
    assert rows.iloc[0].previous_status == 0 and rows.iloc[0].status == 2
    assert (
        rows.iloc[1].previous_status == 2 and rows.iloc[1].listed and np.isnan(rows.iloc[1].status)
    )


def test_outcome_lag_and_report_era_reset(model):
    ledger = pd.DataFrame(
        dict(
            gid=[1, 2, 3, 4],
            year=[2015, 2016, 2019, 2020],
            margin=[10.0, 0.0, -2.0, 1.0],
            candidate=0.0,
        )
    )
    f = pd.DataFrame(dict(gid=[1, 2, 3], duration=[2.0, 2.0, 2.0], bulletin=0.0))
    a = model.correct(ledger, f)
    b = model.correct(ledger.assign(margin=0), f)
    assert a.candidate[0] == b.candidate[0] == 1 and a.candidate[1] > b.candidate[1]
    assert a.candidate[2] == b.candidate[2] == 0.25 and a.candidate[3] == 0
    with pytest.raises(ValueError, match="overlapping dates"):
        model.predict(ledger.assign(day=1), ledger.assign(day=1), [])
