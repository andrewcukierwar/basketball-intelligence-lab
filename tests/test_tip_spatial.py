"""Timing and orientation of the #1029 spatial corrections."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest


@pytest.fixture
def model(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import tip_spatial

    return tip_spatial


def test_shooting_outcomes_enter_priors_next_season_only(model):
    d = pd.DataFrame(
        dict(
            game_id=[1, 1],
            team_id=[1, 2],
            game_date=[20150202] * 2,
            shot_type=["2PT", "3PT"],
            shot_distance=[1, 23],
            action_type=["Dunk", "Pullup"],
            shot_zone_basic=["Restricted Area", "Right Corner 3"],
            minutes_remaining=[0, 1],
            seconds_remaining=[12, 34],
            player_id=[1, 2],
            shot_made_flag=[0, 0],
        )
    )
    a, b = {}, {}
    miss = model.summarize(d, a)
    make = model.summarize(d.assign(shot_made_flag=1), b)
    pd.testing.assert_frame_equal(miss[["quality", "ability"]], make[["quality", "ability"]])
    assert make.rim_over[0] - miss.rim_over[0] == pytest.approx(200)
    assert make.three_over[1] - miss.three_over[1] == pytest.approx(300)
    assert (model.summarize(d, b).quality > model.summarize(d, a).quality).all()


def test_opponent_orientation_lag_and_incomplete_pair(model):
    games = pd.DataFrame(
        dict(
            game_id=[1, 1, 2, 2, 3, 3],
            team_id=[1, 2, 1, 3, 3, 2],
            day=[1, 1, 2, 2, 3, 3],
            home=[True, False] * 3,
        )
    )
    shots = games.drop(columns="home").assign(**{k: np.arange(6.0) + 1 for k in model.FEATURES})
    x = model.history(games, shots)
    pd.testing.assert_frame_equal(x, model.history(games.iloc[::-1], shots.iloc[::-1]))
    neutral = games.astype({"home": "boolean"})
    neutral.loc[neutral.game_id == 2, "home"] = pd.NA
    with pytest.raises(ValueError):
        model.history(neutral, shots)
    np.testing.assert_equal(x.rim_over.values, [0.0, 2.0, 3.0 - 1.0])
    other = model.history(games, shots.assign(rim_over=[1, 2, 48, 90, 90, 90]))
    pd.testing.assert_frame_equal(x.iloc[:2], other.iloc[:2])
    assert other.rim_over[3] != x.rim_over[3]
    with pytest.raises(ValueError):
        model.history(games, shots.iloc[:-1])


def test_yearly_refit_ignores_current_errors(model):
    f = pd.DataFrame(
        dict(year=np.repeat([2015, 2016, 2017], 3), margin=np.arange(9.0), candidate=np.zeros(9))
    )
    x = f[["margin"]].copy()
    p = model.correction(f, x)
    f.loc[3:, "margin"] += 30
    q = model.correction(f, x)
    np.testing.assert_equal(p[:6], q[:6])
    assert not np.allclose(p[6:], q[6:])
