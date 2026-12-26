"""Point-in-time, Gaussian update, and private artifact checks for #982."""

from dataclasses import replace

import numpy as np
import pyarrow.parquet as pq
import pytest

from bil.evaluation import role_982_fit as fit
from bil.models import bil_xrapm_pure as pure
from bil.models import role_982 as model

IDS = np.arange(1, 13)
START = 730000


def panel(days, seed=4):
    rng = np.random.default_rng(seed)
    n = len(days) * 40
    home = rng.integers(0, 2, n)
    sides = [np.arange(1, 7), np.arange(7, 13)]
    return {
        "context": np.c_[2 * home - 1, rng.normal(size=n), np.zeros((n, 6))],
        "known_ord": np.repeat(days, 40),
        "regular": np.ones(n, dtype=bool),
        "seg_offense": np.stack([rng.choice(sides[i], 5, replace=False) for i in home]),
        "seg_defense": np.stack([rng.choice(sides[1 - i], 5, replace=False) for i in home]),
        "seg_share": np.ones(n),
        "seg_possession": np.arange(n),
        "offense_team": pure.FIRST_TEAM_ID + home,
        "defense_team": pure.FIRST_TEAM_ID + 1 - home,
        "y_pp100": 200 * home.astype(float),
        "y_luck_pp100": 180 * home.astype(float),
    }


def box(days):
    rng = np.random.default_rng(5)
    x = rng.uniform(1, 5, size=(len(days) * len(IDS), len(pure._COLUMNS)))
    x[:, pure._C["min"]] = np.tile(np.arange(10, 34, 2), len(days))
    x[:, pure._C["poss"]] = 2 * x[:, pure._C["min"]]
    x[:, pure._C["games"]] = 1
    return pure.BoxLogs(np.tile(IDS, len(days)), np.repeat(days, len(IDS)), x)


def simulate(at=None, extra=False):
    years = {
        2009: [START, START + 2],
        2010: [START + 365, START + 367, START + 370],
        2011: [START + 730, START + 732],
    }
    logs = box([d for dates in years.values() for d in dates])
    if at is not None:
        logs.values[logs.day >= at] *= 15
    ids = np.append(IDS, 99) if extra else IDS
    estimator = model.Estimator(ids, logs)
    out = {}
    for y, days in years.items():
        z = panel(days, y)
        if at is not None:
            late = z["known_ord"] >= at
            for col in ("y_pp100", "y_luck_pp100", "context"):
                z[col][late] += 5
            z["seg_offense"][late] = np.roll(z["seg_offense"][late], 1, axis=1)
            if extra:
                z["seg_offense"][late, 0] = 99
        wanted = {d for d in days if d > START + 365}
        out.update(estimator.season(y, fit.blocks(y, z, ids), wanted))
    return out, estimator


def test_same_day_and_later_boxes_lineups_and_outcomes_cannot_move_a_rating():
    day = START + 367
    original, base = simulate()
    changed, other = simulate(day, True)
    for key, value in vars(original[day]).items():
        np.testing.assert_allclose(value, getattr(changed[day], key), atol=1e-13)
    assert changed[day].box_through == changed[day].panel_through == START + 365
    assert 99 not in changed[day].players and 99 in changed[START + 370].players
    # The mapping stays frozen all season even after the filter has updated.
    np.testing.assert_allclose(base.coefficients[2010][0], other.coefficients[2010][0])
    assert not np.allclose(base.coefficients[2011][0], other.coefficients[2011][0])
    assert 99 not in original[START + 730].players


def test_history_strict_cutoffs_and_inexperience():
    logs = box([START, START + 5])
    # Isolate experience from a concurrent change in playing time.
    logs.values[:, pure._C["min"]] = 18
    h = model.History(IDS, logs)
    before = h.before(START)
    after = h.before(START + 5)
    assert not before.career.any()
    np.testing.assert_array_equal(after.career, logs.values[:12, 0])
    assert after.speed[0] > after.speed[-1]
    assert after.x.shape == (12, model.WIDTH)
    with pytest.raises(ValueError, match="advance"):
        h.before(START)
    with pytest.raises(ValueError, match="order"):
        model.History(IDS, replace(logs, day=logs.day[::-1]))
    with pytest.raises(ValueError, match="missing"):
        model.History(IDS[:-1], logs)


def test_player_covariance_matches_a_direct_solve_and_defense_has_the_right_sign():
    (b,) = fit.blocks(2010, panel([START]), IDS)
    r = model.Residual(IDS.size, True)
    r.advance(2010, START, np.ones(IDS.size))
    r.observe(b, np.zeros((IDS.size, 2)))
    s = model.RULES
    keep = np.r_[0 : pure.CONTEXT, pure.FIXED : len(b.moment)]
    variance = np.r_[
        1e4,
        np.full(pure.CONTEXT - 1, 100.0),
        np.full(12, s.entry_offense),
        np.full(12, s.entry_defense),
    ]
    cov = np.linalg.inv(np.diag(1 / variance) + b.gram[np.ix_(keep, keep)] / s.noise)
    np.testing.assert_allclose(r.state.mean[keep], cov @ b.moment[keep] / s.noise, atol=1e-7)
    np.testing.assert_allclose(r.state.cov[np.ix_(keep, keep)], cov, atol=1e-7)
    assert not r.state.mean[pure.CONTEXT : pure.FIXED].any()
    effects = r.effects(np.arange(12))
    assert (effects[6:].mean(0) > effects[:6].mean(0)).all()
    # Net uncertainty must include covariance and the subtraction of the league mean.
    z = np.eye(12) - np.ones((12, 12)) / 12
    net = np.c_[np.zeros((12, pure.CONTEXT)), z, z]
    np.testing.assert_allclose(
        r.spread(np.arange(12))[:, 2] ** 2, np.diag(net @ cov @ net.T), atol=1e-8
    )


def test_individual_innovations_apply_to_days_and_summers():
    (b,) = fit.blocks(2010, panel([START]), IDS)
    speed = np.linspace(0.75, 2, IDS.size)
    arms = [model.Residual(IDS.size, use) for use in (True, False)]
    for r in arms:
        r.advance(2010, START, speed)
        r.observe(b, np.zeros((IDS.size, 2)))
        r.advance(2010, START + 3, speed)
    s = model.RULES

    def diff():
        return np.diag(arms[0].state.cov - arms[1].state.cov)[pure.FIXED :].reshape(2, -1)

    daily = 3 * np.array([s.day_offense, s.day_defense])[:, None] * (speed - 1)
    np.testing.assert_allclose(diff(), daily, atol=1e-12)
    for r in arms:
        r.advance(2011, START + 365, speed)
    np.testing.assert_allclose(
        diff(),
        daily * s.keep_player**2
        + np.array([s.season_offense, s.season_defense])[:, None] * (speed - 1),
    )
    with pytest.raises(ValueError, match="completed block"):
        arms[0].observe(b, np.zeros((IDS.size, 2)))


def test_private_snapshots_have_auditable_parts_and_cutoffs(tmp_path):
    snapshots, _ = simulate()
    path = tmp_path / "snapshots.parquet"
    fit.save(path, snapshots)
    t = pq.read_table(path)
    for side in ("offense", "defense"):
        np.testing.assert_allclose(
            t[side].to_numpy(), t["prior_" + side].to_numpy() + t["residual_" + side].to_numpy()
        )
    assert (t["panel_through"].to_numpy() < t["day"].to_numpy()).all()
    assert (t["box_through"].to_numpy() < t["day"].to_numpy()).all()
    for s in snapshots.values():
        np.testing.assert_allclose(s.adaptive.mean(axis=0), 0, atol=1e-10)
    last = snapshots[max(snapshots)]
    assert not np.allclose(last.fixed, last.adaptive)
    assert not np.allclose(last.basic, last.adaptive)
    with pytest.raises(ValueError, match="cutoff"):
        fit.save(path, {last.day: replace(last, box_through=last.day)})


def test_bad_lineups_and_broken_pins_fail_closed(tmp_path):
    z = panel([START])
    z["seg_share"][0] = 0.99
    with pytest.raises(ValueError, match="shares"):
        fit.blocks(2010, z, IDS)
    with pytest.raises(ValueError, match="missing"):
        fit.blocks(2010, z, IDS[:-1])
    path = tmp_path / "logs.pkl"
    path.write_bytes(b"not a trusted local box cache")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        fit.trusted(path)


def test_extra_empty_date_is_a_read_only_query():
    days = [START, START + 7, START + 10]
    b = fit.blocks(2010, panel(days), IDS)
    logs = box([*days[:1], START + 2, *days[1:]])
    standard = model.Estimator(IDS, logs).season(2010, b, set(days[1:]))
    extra = model.Estimator(IDS, logs).season(2010, b, {START + 4, *days[1:]})
    assert extra[START + 4].box_through == START + 2
    assert extra[START + 4].panel_through == START
    for d in standard:
        for key, value in vars(standard[d]).items():
            np.testing.assert_array_equal(value, getattr(extra[d], key))


def test_negative_shares_and_duplicate_players_are_rejected():
    z = panel([START])
    for key in ("seg_possession", "seg_offense", "seg_defense", "seg_share"):
        z[key] = np.concatenate([z[key], z[key][:1]])
    z["seg_share"][0], z["seg_share"][-1] = 1.1, -0.1
    with pytest.raises(ValueError, match="shares"):
        fit.blocks(2010, z, IDS)
    z = panel([START])
    z["seg_defense"][0, 0] = z["seg_offense"][0, 0]
    with pytest.raises(ValueError, match="ten distinct"):
        fit.blocks(2010, z, IDS)
    z = panel([START])
    z["seg_offense"] = np.column_stack([z["seg_offense"], z["seg_defense"][:, 0]])
    z["seg_defense"] = z["seg_defense"][:, 1:]
    with pytest.raises(ValueError, match="five players per side"):
        fit.blocks(2010, z, IDS)


def test_tenure_recent_production_and_gaps_use_only_observed_appearances():
    logs = box([START, START + 10])
    h = model.History(IDS, logs)
    initial = h.before(START).x[:, -len(model.ACTIVITY) :]
    assert not initial.any()
    first = h.before(START + 10).x[:, -len(model.ACTIVITY) :]
    col = model.ACTIVITY.index
    np.testing.assert_allclose(first[:, col("tenure")], 10 / 365.25 / 5)
    np.testing.assert_allclose(first[:, col("gap_2")], 1)
    np.testing.assert_allclose(first[:, col("gap_10")], 0)
    w = 0.5 ** (10 / 21)
    pts = logs.values[:12, pure._C["pts"]] * w
    poss = logs.values[:12, pure._C["poss"]] * w
    np.testing.assert_allclose(first[:, col("short_pts")], 10 * (pts - 0.225 * poss) / (poss + 200))
    next_day = h.before(START + 11).x[:, -len(model.ACTIVITY) :]
    np.testing.assert_allclose(next_day[:, col("gap_2")], 0)


def test_separate_prior_weights_precede_the_lineup_update():
    logs = box([START, START + 3, START + 5])
    m = model.Estimator(IDS, logs)
    m.season(2009, fit.blocks(2009, panel([START + 3, START + 5]), IDS), set())
    m.season(2010, fit.blocks(2010, panel([START + 365]), IDS), set())
    day = START + 730
    x = m.history.preview(day).x
    snap = m.season(2011, fit.blocks(2011, panel([day]), IDS), {day})[day]
    raw = x @ m.coefficients[2011][0]
    expected = (raw - raw.mean(axis=0)) * np.array([1.02, 0.85])
    np.testing.assert_allclose(snap.prior, expected, atol=1e-12)
    assert not np.allclose(snap.prior, snap.adaptive)
