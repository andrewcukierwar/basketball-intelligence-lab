from datetime import date, timedelta
from types import SimpleNamespace

import numpy as np
import pytest

from bil.evaluation import m12_lines as ml
from bil.evaluation import m12_lines_rows as mr


def _rows(days: int = 420, per_day: int = 40, seed: int = 0) -> dict[str, np.ndarray]:
    rng = np.random.default_rng(seed)
    n = days * per_day
    start = date(2020, 1, 6).toordinal()
    day = np.repeat(np.arange(days), per_day) + start
    minutes = rng.uniform(8, 38, n)
    rate = rng.uniform(4, 28, (n, 8))
    mean = rate * minutes[:, None] / 36
    return {
        "season": np.where(day < start + 250, 2020, 2021), "day": day, "known": day + 1,
        "week": day - (day - start) % 7, "minutes": minutes, "home": rng.random(n) < 0.5,
        "uncertain": np.zeros(n, dtype=bool), "kalman": rate, "recent": rate,
        "vacated": np.zeros((n, 8)), "vacated_minutes": np.zeros(n),
        "played": rng.random(n) < 0.9, "actual": rng.poisson(mean).astype(float),
        "environment": np.column_stack([rng.normal(100, 2, n), rng.normal(112, 5, (n, 2)), rng.uniform(0.1, 0.3, n)]),  # noqa: E501
    }  # fmt: skip


def _forecast(rows: dict[str, np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
    x = ml.adjustment_inputs(rows, 0)["redistribution"]
    mean = ml.adjusted(rows, 0, rows["kalman"][:, 0], x)
    shape = ml.score_shape(rows, 0, mean, ("recalibrated",))["recalibrated"]
    return mean, shape["cdf"]


def test_results_from_this_week_on_cannot_change_a_forecast() -> None:
    rows = _rows()
    cut = np.flatnonzero(rows["week"] == rows["week"][15000])
    mean, cdf = _forecast(rows)
    changed = {**rows, "actual": rows["actual"].copy(), "played": rows["played"].copy()}
    changed["actual"][cut[0] :] += 7.0
    changed["played"][cut[0] :] = True
    remean, recdf = _forecast(changed)
    np.testing.assert_array_equal(mean[: cut[-1] + 1], remean[: cut[-1] + 1])
    np.testing.assert_array_equal(cdf[: cut[-1] + 1], recdf[: cut[-1] + 1])
    assert not np.allclose(mean[-40:], remean[-40:])


def test_adjustment_learns_a_vacancy_boost() -> None:
    rows = _rows(seed=1)
    rng = np.random.default_rng(5)
    rows["vacated"] = np.repeat(rng.uniform(0, 0.4, (rows["day"].size, 1)), 8, axis=1)
    mean = rows["kalman"][:, 0] * rows["minutes"] / 36 * (1 + 0.5 * rows["vacated"][:, 0])
    rows["actual"][:, 0] = rng.poisson(mean)
    inputs = ml.adjustment_inputs(rows, 0)
    late = slice(-4000, None)
    gap = {
        n: np.abs(ml.adjusted(rows, 0, rows["kalman"][:, 0], inputs[n])[late] - mean[late]).mean()
        for n in ("environment", "redistribution")
    }
    assert gap["redistribution"] < 0.5 * gap["environment"]


def test_negative_binomial_matches_its_mean_variance_and_poisson_limit() -> None:
    k = np.arange(201)
    p = ml.pmf(np.array([8.0, 8.0]), np.array([0.25, 1e-6]), 200)
    assert ml.pmf(np.array([8.0]), None, 200)[0] == pytest.approx(p[1], abs=1e-5)
    assert ml.groups(np.array([17.9, 18.0, 28.0, 28.01])).tolist() == [0, 1, 1, 2]
    assert p.sum(1) == pytest.approx([1.0, 1.0])
    assert p @ k == pytest.approx([8.0, 8.0], abs=1e-3)
    assert p @ k**2 - (p @ k) ** 2 == pytest.approx([8 + 0.25 * 64, 8.0], rel=1e-3)


def test_count_scores_follow_their_definitions() -> None:
    p = np.array([[0.2, 0.3, 0.5]])
    cdf = p.cumsum(1)
    s = ml.count_scores(cdf, np.array([0.2]), np.array([0.5]), np.array([1.0]), np.array([0.3]))
    draws = np.array([0.0, 1.0, 2.0])
    exact = p[0] @ np.abs(draws - 1) - 0.5 * p[0] @ np.abs(draws[:, None] - draws[None]) @ p[0]
    assert s["crps"][0] == pytest.approx(exact)
    assert s["log_score"][0] == pytest.approx(np.log(0.3))
    assert s["quantiles"][0].tolist() == [0.0, 1.0, 1.0, 2.0, 2.0]
    assert s["pinball"][0].tolist() == pytest.approx([0.1, 0.0, 0.0, 0.25, 0.1])


def test_recalibration_fixes_a_spread_that_is_too_narrow() -> None:
    rows = _rows(seed=2)
    rng = np.random.default_rng(3)
    mean = rows["kalman"][:, 0] * rows["minutes"] / 36
    rows["actual"][:, 0] = rng.poisson(mean * rng.gamma(4, 0.25, mean.size))
    cdf = np.minimum(ml.pmf(mean, None, 90).cumsum(1), 1.0)
    y = np.minimum(rows["actual"][:, 0], 90).astype(int)
    at = np.arange(y.size)
    high, low = cdf[at, y], np.where(y > 0, cdf[at, np.maximum(y - 1, 0)], 0.0)
    fixed, lo, hi = ml.recalibrate(rows, cdf, low, high)
    assert (np.diff(fixed, axis=1) >= -1e-12).all()
    late = slice(-6000, None)
    before = ml.count_scores(cdf, low, high, rows["actual"][:, 0], high - low)["crps"][late].mean()
    after = ml.count_scores(fixed, lo, hi, rows["actual"][:, 0], hi - lo)["crps"][late].mean()
    assert after < before


def test_rows_use_earlier_games_and_only_listed_absences() -> None:
    start = date(2018, 10, 16)
    games = [
        SimpleNamespace(
            game_id=i, season=2018, day=start + timedelta(days=i), home_team="1", away_team="2",
            week_monday_ord=0, known_ord=(start + timedelta(days=i + 1)).toordinal(),
        )
        for i in range(3)
    ]  # fmt: skip

    def line(m: float, points: float) -> np.ndarray:
        return np.array([m, points, 5, 5, 1, 1, 1, 2, 2], dtype=float)

    lines = {(g.game_id, t): {10: line(36, 20), 11: line(36, 10), 12: line(12, 2)}
             for g in games for t in ("1", "2")}  # fmt: skip
    minutes = {k: {10: 36.0, 12: 30.0} for k in lines}

    def rates(_day: date, ids: list[int]) -> np.ndarray:
        return np.array([[{10: 20.0, 11: 10.0, 12: 6.0}[p]] * 8 for p in ids])

    def listed(game: int, team: str) -> dict[int, str]:
        return {11: "out"} if (game, team) == (2, "1") else {}

    rows = mr.build_rows(games, lines, minutes, listed, rates)
    first = rows["game_id"] == 0
    assert (rows["vacated_minutes"][first] == 0).all()
    hit = (rows["game_id"] == 2) & (rows["team"] == 1)
    assert rows["vacated_minutes"][hit].tolist() == [36.0, 36.0]
    share = 36 * 10 / (36 * 20 + 30 * 6)
    assert rows["vacated"][hit][:, 0] == pytest.approx([share, share])
    # Player 11 has no projection in any game, but only a T-30 listing makes him an absence.
    assert (rows["vacated_minutes"][~hit] == 0).all()
    assert rows["recent"][hit][0, 0] == pytest.approx(20.0)
    # Player 11 appeared in all six team-games without a projection.
    assert rows["unprojected"].tolist() == [[2018, 6]]
    changed = {k: ({10: line(36, 60), 12: line(12, 9)} if k[0] == 2 else v) for k, v in lines.items()}  # noqa: E501  # fmt: skip
    again = mr.build_rows(games, changed, minutes, listed, rates)
    for name in ("recent", "kalman", "vacated", "minutes"):
        np.testing.assert_array_equal(rows[name], again[name])


def test_skills_become_box_stats() -> None:
    skill = dict.fromkeys(mr.SKILLS, 0.0) | {
        "fga": 20.0, "fg3_share": 0.5, "fg3_pct": 0.4, "fg2_pct": 0.5, "fta": 5.0, "ft_pct": 0.8,
        "oreb": 2.0, "dreb": 6.0, "pf": 3.0,
    }  # fmt: skip
    got = dict(zip(mr.STATS, mr.stat_rates(np.array([skill[n] for n in mr.SKILLS])), strict=True))
    assert got["pts"] == pytest.approx(2 * 5 + 3 * 4 + 4)
    assert (got["reb"], got["fg3m"], got["pf"]) == pytest.approx((8.0, 4.0, 3.0))
