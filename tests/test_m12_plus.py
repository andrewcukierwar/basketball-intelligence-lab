from datetime import date, timedelta

import numpy as np
import pytest

from bil.evaluation.m11_ratings import from_records
from bil.evaluation.m12_plus_eval import VARIANTS, select_variant
from bil.models import m12_plus as mp

OPENING = date(2021, 10, 18)
DAYS = [OPENING + timedelta(days=7 * k) for k in range(4)]


def _replica() -> object:
    records = [(2021, d, p, 0.5, -0.25, None) for d in DAYS for p in range(1, 21)]
    return from_records("replica", "0" * 64, records)


def _possessions(y_late: float = 0.0) -> mp.Possessions:
    rng = np.random.default_rng(0)
    n = 6000
    day = np.sort(rng.integers(DAYS[0].toordinal(), DAYS[3].toordinal(), n))
    lineups = np.array([rng.permutation(20)[:10] for _ in range(n)])
    y = rng.normal(110.0, 10.0, n)
    y = np.where(day >= DAYS[2].toordinal(), y + y_late, y)
    return mp.Possessions(
        day,
        np.full(n, 2021),
        lineups[:, :5],
        lineups[:, 5:],
        np.zeros(n, dtype=np.int64),
        np.ones(n, dtype=np.int64),
        y,
        y,
        np.zeros((n, 1)),
        np.arange(1, 21),
        2,
    )


def _plus(spec: mp.Spec, possessions: mp.Possessions) -> mp.PlusRatings:
    rating = mp.PlusRatings(
        "plus",
        _replica(),
        spec,
        possessions,
        None,
        [(2021, d) for d in DAYS],  # type: ignore[arg-type]
    )
    rating.fit()
    return rating


def test_default_spec_serves_the_replica_unchanged() -> None:
    snap = _plus(mp.Spec(), _possessions()).snapshot(2021, DAYS[2])
    assert np.all(snap.o_impact == 0.5) and np.all(snap.d_impact == -0.25)


def test_update_ignores_the_game_day_and_later_possessions() -> None:
    spec = mp.Spec(update=True, lam_o=100.0, lam_d=100.0)
    base = _plus(spec, _possessions()).snapshot(2021, DAYS[2])
    shifted = _plus(spec, _possessions(y_late=50.0)).snapshot(2021, DAYS[2])
    np.testing.assert_array_equal(base.o_impact, shifted.o_impact)
    np.testing.assert_array_equal(base.d_impact, shifted.d_impact)
    assert not np.all(base.o_impact == 0.5)


def test_a_huge_penalty_returns_the_prior() -> None:
    spec = mp.Spec(update=True, lam_o=1e12, lam_d=1e12, team_lam=1e12)
    snap = _plus(spec, _possessions()).snapshot(2021, DAYS[3])
    np.testing.assert_allclose(snap.o_impact, 0.5, atol=1e-6)
    np.testing.assert_allclose(snap.d_impact, -0.25, atol=1e-6)


def test_budget_and_advance_rule() -> None:
    assert len(VARIANTS) == 10 and all(len(v) == 4 for v in VARIANTS.values())
    stats = {"margin_rmse": 13.0, "win_log_loss": 0.6}
    dev = {
        "replica": stats,
        "better_but_miscalibrated": {"margin_rmse": 12.0, "win_log_loss": 0.602},
        "better": {"margin_rmse": 12.9, "win_log_loss": 0.6},
    }
    assert select_variant(dev) == "better"
    assert select_variant({"replica": stats, "worse": {**stats, "margin_rmse": 13.1}}) == "replica"


@pytest.mark.parametrize("family", sorted(VARIANTS))
def test_no_variant_is_the_unchanged_replica(family: str) -> None:
    assert all(spec != mp.Spec() for spec in VARIANTS[family].values())
