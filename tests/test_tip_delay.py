"""Historical timing and shooter support checks for the first-attempt model."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest


@pytest.fixture
def model(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import tip_delay

    return tip_delay


def test_cutoff_and_shooter_profiles(model):
    d = pd.DataFrame(
        dict(
            game_id="g",
            day=pd.Timestamp("2015-04-01"),
            team=1,
            player=[2, 2, 3, 3],
            points=[0, 2, 0, 3],
            seq=range(4),
            duration=[18000, 17999, 0, 19000],
        )
    )
    prior = d.assign(day=pd.Timestamp("2014-04-01"), player=2)
    history = model.summarize(d, prior)
    assert history.late.iloc[0] == 2 and history.late_pts.iloc[0] == 3
    assert history.ability.iloc[0] == 5
    assert history.late_skill.iloc[0] == 3
    with pytest.raises(ValueError, match="overlapping"):
        model.summarize(d, d)
    with pytest.raises(ValueError, match="invalid shot"):
        model.summarize(d.assign(seq=0), prior)


def test_defense_and_no_today(model):
    g = pd.DataFrame(
        dict(
            game_id=np.arange(6).repeat(2),
            day=pd.date_range("2014-11-01", periods=6).repeat(2),
            year=2015,
            home=[True, False] * 6,
            team=[1, 2, 3, 4, 1, 3, 2, 4, 1, 2, 3, 4],
            opp=[2, 1, 4, 3, 3, 1, 4, 2, 2, 1, 4, 3],
            n=80.0,
            points=80.0,
            late=20.0,
            late_pts=10.0,
            ability=75.0,
            late_skill=15.0,
            early_skill=60.0,
        )
    )
    g = pd.concat(
        [g, g.assign(day=g.day + pd.Timedelta(days=9), game_id=g.game_id + 6)], ignore_index=True
    )
    g.loc[g.team == 4, "late"] = 40
    x, _ = model.matchup(g)
    assert np.isnan(x[0]).all()
    assert np.isnan(x[12]).all()  # Only three previous games per team.
    # In game 9, team 3 has faced team 4 three times and team 1 once.
    assert x[16, 4] == 0.25 and x[16, 9] == pytest.approx(140 / 320)
    g.loc[16:, "points"] = 130
    z, _ = model.matchup(g)
    np.testing.assert_array_equal(z[:18], x[:18])
    assert z[20, 0] != x[20, 0]
    with pytest.raises(ValueError, match="calendar"):
        model.matchup(g.assign(home=False))


def test_prior_fits_and_missing_evidence(model):
    rng = np.random.default_rng(17)
    x = rng.normal(size=(60, 15))
    y = rng.uniform(0.1, 0.9, size=(60, 4))
    years = np.repeat([2014, 2015, 2016], 20)
    x[21, :] = np.nan
    p = model.forecast(years, x, y)
    assert np.isnan(p[21]).all() and np.isfinite(p[22]).all()
    y[20:] += 0.1
    q = model.forecast(years, x, y)
    np.testing.assert_array_equal(p[:40], q[:40])
    assert not np.allclose(p[40:], q[40:])
    rate, slow, early, allshots = p[22, 1]
    assert allshots == pytest.approx(rate * slow + (1 - rate) * early)
