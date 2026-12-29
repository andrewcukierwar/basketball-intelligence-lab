"""Clock, matchup and refit contracts for #1029."""

from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pytest


@pytest.fixture
def model(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import tip_assignments

    return tip_assignments


def test_three_day_lag_and_ambiguous_game(model, tmp_path):
    data = tmp_path / "matchups-v2-remediation"
    data.mkdir()
    with duckdb.connect() as db:
        db.execute(
            f"""COPY (SELECT 21900001 game_id,t team_id,3 player_id,DATE '2019-11-10' game_date,20 min_t30,2020 season_end,false is_playoffs FROM (VALUES (1),(2)) s(t)) TO '{tmp_path}/minutes_v2_2027.parquet'"""
        )
        db.execute(
            f"""COPY (SELECT 3 player_id,DATE '2019-11-10'-n game_date, n m,1 fga,2 fta,3 tov,4 ast,5 oreb,6 dreb,7 blk,2020 season_end,false is_playoffs FROM (VALUES (2),(3),(521)) s(n)) TO '{tmp_path}/logs_2027.parquet'"""
        )
        for y in (2017, 2018, 2019):
            db.execute(
                f"""COPY (SELECT 3 player_id,DATE '2019-11-10'-n game_date, n usage_pp,2 star_pp,3 center_pp,4 guard_pp,5 position_pp,6 two_fga,7 two_fgm,8 three_fga,9 tov,10 fta,11 partial_possessions,'observed' status,'0021900001' game_id FROM (VALUES (2),(3),(521)) s(n) WHERE {y}=2019) TO '{data}/{y}.parquet'"""
            )
    rows = model.history(tmp_path, tmp_path, 2020)
    assert rows.seen.tolist() == rows.played.tolist() == [3, 3]
    assert model.profiles(rows) == {}
    assert len(model.profiles(rows.iloc[:1])) == 1
    with pytest.raises(ValueError):
        model.profiles(pd.concat([rows, rows]))


def test_assignment_invariance(model):
    rng = np.random.default_rng(74)
    left, right = rng.normal(size=(2, 8, 10))
    for team in (left, right):
        team[:, 0] = rng.dirichlet(np.ones(8))
    result = model.interaction(left, right)
    assert np.any(abs(result) > 0.01)
    np.testing.assert_allclose(result, model.interaction(left[::-1], right[::-1]))
    left[:, 2] = 1
    np.testing.assert_allclose(model.interaction(left, right), 0, atol=1e-12)


def test_refits_use_previous_seasons(model):
    rng = np.random.default_rng(74)
    frame = pd.DataFrame(
        {
            "year": np.repeat(np.arange(2018, 2023), 10),
            "candidate": 0.0,
            "margin": rng.normal(size=50),
        }
    )
    features = rng.normal(size=(50, 6))
    old = model.corrections(frame, features)
    assert not np.any(old[:20])
    frame.loc[frame.year >= 2021, "margin"] += 20
    new = model.corrections(frame, features)
    np.testing.assert_array_equal(old[:40], new[:40])
    assert np.any(old[40:] != new[40:])
