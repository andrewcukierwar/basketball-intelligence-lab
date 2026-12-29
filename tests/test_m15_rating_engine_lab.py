"""The engine lab, the recent home edge and the pruned head, on invented numbers (#1032, #1033)."""

import json
import sys
from dataclasses import replace
from pathlib import Path

import duckdb
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import m15_engine_lab as lab  # noqa: E402
import m15_head_bundle as bundle  # noqa: E402
import m15_head_cleanup as cleanup  # noqa: E402
import m15_rating_arms as arms  # noqa: E402

BLOCKS = {
    "box": (0, 44),
    "form": (44, 46),
    "role": (46, 48),
    "rookie": (48, 50),
    "tracking": (50, 52),
}
K = 52


def week(rng, rows=400):
    """Sums of one week: an intercept, teams and inputs on both sides."""
    d = rng.normal(size=(rows, lab.F + 2 * K)) * 0.2
    d[:, 0] = 1.0
    y = 3 * d[:, lab.F + 1] - 2 * d[:, lab.F + K + 45] + d[:, 20] + rng.normal(size=rows)
    return d, np.repeat(y[:, None], 3, axis=1)


def test_a_joint_prior_is_one_ridge_with_older_seasons_faded():
    rng = np.random.default_rng(0)
    d = replace(lab.joint, penalties={k: (2.0, 3.0) for k in BLOCKS}, decay=0.5, shrink=1.0)
    prior = lab.Prior(d, BLOCKS, K)
    (d1, y1), (d2, y2) = week(rng), week(rng)
    prior.learn(d1.T @ d1, d1.T @ y1, prior.refresh())
    prior.end_season()
    prior.learn(d2.T @ d2, d2.T @ y2, prior.refresh())
    at = np.r_[1 : lab.C, lab.F : lab.F + 2 * K]
    x = np.concatenate([np.sqrt(0.5) * (d1 - d1.mean(0)), d2 - d2.mean(0)])[:, at]
    y = np.concatenate([np.sqrt(0.5) * (y1 - y1.mean(0)), y2 - y2.mean(0)])
    ridge = np.r_[np.full(lab.C - 1, 10.0), np.full(K, 2.0), np.full(K, 3.0)]
    want = np.linalg.solve(x.T @ x + np.diag(ridge), x.T @ y)[lab.C - 1 :]
    assert np.allclose(prior.refresh()[0], want)


def test_team_levels_do_not_carry_into_the_next_season():
    rng = np.random.default_rng(1)
    d = replace(lab.joint, teams=5.0, decay=1.0)
    prior = lab.Prior(d, BLOCKS, K)
    x, y = week(rng)
    prior.learn(x.T @ x, x.T @ y, prior.refresh())
    before = prior.refresh()[0]
    prior.end_season()
    gram, moment = prior.done[0]
    assert not gram[lab.C : lab.F].any() and not gram[:, lab.C : lab.F].any()
    assert not moment[lab.C : lab.F].any()
    assert np.allclose(prior.refresh()[0], before)  # the inputs keep their weights


def sums(folder, weeks):
    (folder / "weeks").mkdir(parents=True)
    keys, grams, moments = [], [], []
    for i, (d, y) in enumerate(weeks):
        season, monday = 2018 + i // 2, 736000 + 7 * i + 200 * (i // 2)
        keys.append([season, monday, True])
        grams.append(d.T @ d)
        moments.append(d.T @ y)
        m = 12
        rng = np.random.default_rng(100 + i)
        own = np.concatenate([d[:, : lab.F], rng.normal(size=(len(d), 2 * m))], axis=1)
        np.savez(folder / "weeks" / f"{monday}-1.npz", who=np.arange(m) + i % 2,
                 x=rng.normal(size=(m, K)), gram=own.T @ own, moment=own.T @ y)  # fmt: skip
    np.save(folder / "gram.npy", np.stack(grams))
    np.save(folder / "moment.npy", np.stack(moments))
    (folder / "weeks.json").write_text(json.dumps({"weeks": keys, "blocks": BLOCKS}))


@pytest.mark.parametrize("name", ["today", "joint_decay", "asym_teams"])
def test_a_week_is_forecast_before_it_is_learned(tmp_path, name):
    rng = np.random.default_rng(2)
    weeks = [week(rng) for _ in range(5)]
    sums(tmp_path / "a", weeks)
    x, y = weeks[3]
    sums(tmp_path / "b", [*weeks[:3], (x, y + 50 * rng.normal(size=y.shape)), weeks[4]])
    one, two = (np.array(lab.replay(tmp_path / f, name)["rows"]) for f in "ab")
    assert np.array_equal(one[:3], two[:3])
    # The spread of the ratings is fixed before the week's results; its loss is not.
    assert np.array_equal(one[3, 5:], two[3, 5:]) and one[3, 2] != two[3, 2]
    assert not np.allclose(one[4, 2:4], two[4, 2:4])


def test_the_home_edge_knows_only_earlier_days():
    days, home = np.array([1, 1, 2, 9]), np.array([1.0, 1.0, 0.0, 1.0])
    miss = np.array([-2.0, -4.0, 50.0, 8.0])
    got = cleanup.recent_home(days, home, miss, 1e9)
    assert got[:3].tolist() == [0.0, 0.0, 0.0]
    assert got[3] == pytest.approx(-6 / (2 + cleanup.SHRINK))  # the neutral game counts for nothing
    miss[3] = -99.0
    assert np.array_equal(cleanup.recent_home(days, home, miss, 1e9), got)


def test_the_home_edge_starts_with_a_weight_of_one():
    inputs = {
        "names": ["calibration"], "x_design": np.ones((3, 2, 1)), "b0": np.zeros((2, 1)),
        "prior_sd": np.ones(1), "y": np.array([[5.0, 200.0]] * 3), "seasons": np.array([2016, 2017, 2018]),
    }  # fmt: skip
    out = bundle.with_home_edge(inputs, np.array([1, 2, 3]), np.zeros(3))
    assert out["names"] == ["calibration", "home_recent"]
    assert out["b0"].tolist() == [[0.0, 1.0], [0.0, 0.0]]
    assert out["x_design"][:2, :, 1].tolist() == [[0.0, 0.0]] * 2  # 2015-16 has no fair forecast
    assert out["x_design"][2, 0, 1] > 0 and out["x_design"][2, 1, 1] == 0


def test_pruning_leaves_no_spread_in_the_matchups():
    held = {k: np.ones((4, 9)) for k in ("off_team", "def_team", "off_player", "def_player")}
    out = cleanup.pruned(held | {"names": []}, match=True, pressure=False)
    assert all(not out[k].any() for k in held) and held["off_team"].all()


def test_a_replay_that_stops_early_keeps_every_birthday():
    with duckdb.connect() as db:
        db.execute(
            "CREATE TABLE a AS SELECT * FROM (VALUES (1, 2020), (2, 2025)) t(p, first_season)"
        )
        con = arms.EveryBirthday(db)
        sql = "SELECT p FROM a WHERE p > ? AND first_season <= ? ORDER BY p"
        assert con.execute(sql, [0, 2024]).fetchall() == [(1,), (2,)]
        assert con.execute("SELECT p FROM a WHERE first_season <= $1", [2024]).fetchall() == [(1,)]
        assert con.execute("SELECT count(*) FROM a").fetchall() == [(2,)]
