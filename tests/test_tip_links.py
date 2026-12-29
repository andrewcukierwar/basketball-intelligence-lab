"""Test graph attribution, degree-preserving swaps and date isolation."""

from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pytest


@pytest.fixture
def model(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import tip_links

    return tip_links


def test_swaps_preserve_both_margins_and_reject_self_passes(model):
    edges = [(0, 1), (0, 1), (0, 2), (1, 0), (2, 0), (2, 3), (1, 2), (3, 0)]
    a = np.zeros((4, 4))
    expected = np.zeros_like(a)
    for i, j in edges:
        a[i, j] += 1
        for k, other in edges:
            expected[i, j if i == other or k == j else other] += 1 / len(edges)
    b = model.rewired(a)
    np.testing.assert_allclose(b, expected)
    assert not b.diagonal().any() and not np.array_equal(a, b)
    for axis in (0, 1):
        np.testing.assert_allclose(b.sum(axis), a.sum(axis))
    with pytest.raises(ValueError, match="invalid assist"):
        model.rewired(a + np.eye(4))


def test_direction_of_loss(model):
    a = np.array([[0.0, 6.0, 0.0], [0.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
    np.testing.assert_allclose(model.disruption(a, np.array([1.0, 0.0, 0.0])), [6.0, 3.0, 0.0])
    np.testing.assert_allclose(
        model.disruption(a, np.array([0.0, 1.0, 0.0])), [0.0, 0.0, 36 / 11 + 1 / 6]
    )


def test_bad_finisher_or_creator_rejects_game(model, monkeypatch, tmp_path):
    monkeypatch.setattr(model, "event_folder", lambda *_: tmp_path)
    with duckdb.connect() as db:
        db.execute("""create table boxes as select 1 gid,date '2014-12-01' as day, 10 team, 2015 as year,
            5 pid,1 fgm,1 fg3m,0 ast union all select 1,date '2014-12-01',10,2015,7,0,0,1""")
        for table, query in {
            "event": "select '1' game_id, 1 stream_revision,10 team_id, 4 seq, 'shot' kind,3 home_delta,0 away_delta",
            "game": "select '1' game_id, date '2014-12-01' game_date,'regular' season_type",
            "event_actor": "select '1' game_id,1 stream_revision,10 team_id,4 seq,5 player_id,'shooter' as role,1 slot union all select '1',1,10,4,7,'other',2",
        }.items():
            db.sql(query).write_parquet(str(tmp_path / (table + ".parquet")))
        row = model.links(db, tmp_path, 2015).iloc[0]
        assert row.creators.tolist() == [7] and row.finishers.tolist() == [5]
        db.execute("update boxes set fg3m=0")
        assert model.links(db, tmp_path, 2015).empty
        db.execute("update boxes set fg3m=fgm,ast=0")
        assert model.links(db, tmp_path, 2015).empty


def test_no_appearance_or_graph_support_gate_today(model):
    f = pd.DataFrame(
        dict(
            day=pd.date_range("2015-01-01", periods=12),
            home=True,
            ids=[np.arange(6)] * 12,
            mins=[np.full(6, 40.0)] * 12,
            creators=[np.array([0, 2])] * 12,
            finishers=[np.array([1, 3])] * 12,
            assists=2,
        )
    )
    x = model.features(f)
    f.at[10, "mins"] = np.array([0.0, 48.0, 48.0, 48.0, 48.0, 48.0])
    revised = model.features(f)
    np.testing.assert_allclose(x[:11], revised[:11])
    assert revised[11, 4] > 0
    f.at[10, "creators"] = None
    missing = model.features(f)
    assert missing[10, 0] == 1 and not missing[:10].any()
    np.testing.assert_allclose(missing, x)


def test_only_prior_seasons_in_fit(model):
    rng = np.random.default_rng(5)
    years = np.repeat([2014, 2015, 2016], 50)
    x = rng.normal(size=(150, 12))
    x[:, 0] = 1
    y = rng.normal(size=(150, 2))
    a = model.predict(years, x, y)
    y[years >= 2015] += 10
    b = model.predict(years, x, y)
    np.testing.assert_allclose(a[:100], b[:100])
    assert not np.allclose(a[100:], b[100:])
