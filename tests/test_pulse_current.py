"""Current PULSE (#360): rolling prior leakage and centering, stint aggregation, level and panel."""

from __future__ import annotations

import numpy as np
import pytest

from bil.models.pulse import current as cur
from bil.models.pulse import features as feat
from bil.models.pulse import prior as pr
from bil.models.pulse import rolling as rl
from bil.models.xpm import rapm as xrapm


class _Linear:
    """A deterministic stand-in model: a fixed linear map of the (centered) features."""

    def __init__(self, seed: int) -> None:
        self.coef = np.random.default_rng(seed).normal(0, 0.05, 50)

    def predict(self, x: np.ndarray) -> np.ndarray:
        out: np.ndarray = np.nan_to_num(x) @ self.coef
        return out


def _parents() -> rl.Parents:
    folds = {s: [{m: _Linear(10 * f + k) for k, m in enumerate(rl.COMPONENTS)}
                 for f in range(pr.FOLDS)] for s in ("o", "d")}  # fmt: skip
    models = pr.ParentModels(folds, {}, {})
    return rl.Parents(
        {p: models for p in range(2000, 2024)}, {p: (-0.3, -0.2) for p in range(2000, 2024)}
    )


def _box(seasons: int = 3, days: int = 12, seed: int = 0) -> feat.Box:
    """Four teams of 7 players, two games per day; season k starts at day 1000 + 365 k."""
    rng = np.random.default_rng(seed)
    cols: dict[str, list[object]] = {k: [] for k in ("season", "day", "player", "team", "game",
                                                     "minutes", "poss", "team_minutes", "counts")}  # fmt: skip
    for s in range(seasons):
        roster = {t: [100 * t + i + (s if i == 6 else 0) for i in range(7)] for t in range(4)}
        for d in range(days):
            day = 730_000 + 365 * s + d + d // 3  # off-days after every third game day
            pair = [(0, 1), (2, 3)] if d % 2 == 0 else [(0, 2), (1, 3)]
            for g, (a, b) in enumerate(pair):
                game = f"002{s:02d}{d:03d}{g:02d}"
                for t in (a, b):
                    mins = rng.dirichlet(np.ones(7)) * 240
                    for p, m in zip(roster[t], mins, strict=True):
                        cols["season"].append(2010 + s)
                        cols["day"].append(day)
                        cols["player"].append(p)
                        cols["team"].append(str(t))
                        cols["game"].append(game)
                        cols["minutes"].append(float(m))
                        cols["poss"].append(float(m) / 48 * 100)
                        cols["team_minutes"].append(240.0)
                        cols["counts"].append(rng.poisson(m / 4, len(feat.COUNTS)).astype(float))
    return feat.Box(
        np.array(cols["season"]), np.array(cols["day"]), np.array(cols["player"]),
        np.array(cols["team"]), np.array(cols["game"]), np.array(cols["minutes"]),
        np.array(cols["poss"]), np.array(cols["team_minutes"]), np.vstack(cols["counts"]),
    )  # fmt: skip


def _cut(box: feat.Box, keep: np.ndarray) -> feat.Box:
    return feat.Box(*(getattr(box, f)[keep] for f in feat.Box.__slots__))  # type: ignore[attr-defined]


def _first(box: feat.Box) -> dict[int, int]:
    return feat.first_seasons(box)


def test_rolling_prior_is_append_invariant() -> None:
    box = _box()
    zones: dict[tuple[str, int], np.ndarray] = {}
    full = rl.rolling_priors(box, zones, _parents(), [2012], _first(box))
    cutoff = 730_000 + 365 * 2 + 6
    part_box = _cut(box, box.day < cutoff)
    part = rl.rolling_priors(part_box, zones, _parents(), [2012], _first(box))
    reg_full = {d.day: d for d in full[2012][:-1]}
    for dp in part[2012][:-1]:  # every regular-season date up to the cutoff
        ref = reg_full[dp.day]
        np.testing.assert_array_equal(dp.players, ref.players)
        for arm in rl.CURRENT_ARMS:
            np.testing.assert_allclose(dp.o[arm], ref.o[arm], rtol=0, atol=1e-12)
            np.testing.assert_allclose(dp.d[arm], ref.d[arm], rtol=0, atol=1e-12)


def test_rolling_prior_centering_and_rookie_value() -> None:
    box = _box()
    out = rl.rolling_priors(box, {}, _parents(), [2012], _first(box))
    for dp in out[2012]:
        w = dp.weights
        if w.sum() == 0:
            continue
        for arm in rl.CURRENT_ARMS:
            assert float(np.sum(w * dp.o[arm])) == pytest.approx(0.0, abs=1e-9)
            assert float(np.sum(w * dp.d[arm])) == pytest.approx(0.0, abs=1e-9)
    # A player with no window games gets the centered rookie mean minus the second shift.
    dp = out[2012][3]
    o, d = dp.lookup("current_pulse", np.array([999_999]))
    assert o[0] == pytest.approx(dp.rookie["current_pulse"][0])


def test_opener_uses_only_earlier_seasons_and_floor() -> None:
    box = _box()
    out = rl.rolling_priors(box, {}, _parents(), [2011], _first(box))
    opener = out[2011][0]
    # The season-2011 debutant (player id 6 + 1 = 7 on team 0) has no earlier games.
    assert 7 not in opener.players.tolist()
    window = np.zeros((1, rl.WIDTH))
    window[0, rl._POSS] = 30.0
    window[0, rl._MIN] = 10.0
    window[0, rl._TMIN] = 240.0
    _, x, _ = rl.features_at(window, np.array([1.0]), rl._rates(window), 1000, 1000)
    col = feat.COLUMNS.index("log_poss")
    assert x[0, col] == pytest.approx(np.log1p(82 * 30 / rl.POSS_FLOOR))


def _rows() -> xrapm.XpmRows:
    a, b = [1, 2, 3, 4, 5], [6, 7, 8, 9, 10]
    c = [1, 2, 3, 4, 11]
    off = np.array([a, b, a, b, c, b, a])
    de = np.array([b, a, b, a, b, c, b])
    day = np.array([5, 5, 5, 5, 5, 5, 6])
    home = np.array([1.0, -1.0, 1.0, -1.0, 1.0, -1.0, 1.0])
    y = np.array([200.0, 0.0, 300.0, 100.0, 0.0, 200.0, 100.0])
    return xrapm.XpmRows(
        np.full(7, 2020), np.zeros(7, dtype=bool), day, np.zeros(7, dtype=np.int64),
        {"y_raw": y}, {"offense_home": home}, off, de,
    )  # fmt: skip


def test_directed_stints() -> None:
    obs = cur.directed_stints(_rows())
    # Stint 1 (rows 0-3): two directions; stint 2 (rows 4-5): two; stint 3 (row 6, new date): one.
    assert len(obs) == 5
    np.testing.assert_array_equal(obs.n, [2, 2, 1, 1, 1])
    np.testing.assert_allclose(obs.points, [5.0, 1.0, 0.0, 2.0, 1.0])
    np.testing.assert_array_equal(obs.home, [1, -1, 1, -1, 1])  # home offense first
    assert set(obs.offense[0].tolist()) == {1, 2, 3, 4, 5}


def test_level_uses_only_earlier_dates() -> None:
    obs = cur.directed_stints(_rows())
    mu = cur.level(obs)
    assert mu[5] == cur.FIRST_LEVEL  # nothing earlier
    assert mu[6] == pytest.approx(100.0 * 8.0 / 6.0)  # day-5 rows only


def test_states_at_is_append_invariant_on_every_calendar_day() -> None:
    """Off-days included: the as-of state never depends on a processed date at or after it."""
    from bil.models.pulse import synthetic as S

    w = S.simulate(seed=2, players=60, teams=6, seasons=2, days=12, offseason=10, directed=2000)
    p = w.panel
    keep = (p.date % 3) != 1  # drop every third date: off-days inside the seasons
    full = cur.K.Panel(p.date[keep], p.season[keep], p.batch[keep], p.offense[keep],
                       p.defense[keep], p.z[keep], p.n[keep], p.players)  # fmt: skip
    first, last = int(full.date.min()), int(full.date.max())
    cut_day = int(np.unique(full.date)[len(np.unique(full.date)) // 2])
    rows = int(np.searchsorted(full.date, cut_day))  # every row strictly before cut_day
    for arm in ("current_pulse", "kalman-diag", "drift-season"):
        a, _ = cur.run_filter(full, arm, S.TRUE_THETA)
        b, _ = cur.run_filter(full.head(rows), arm, S.TRUE_THETA)
        for day in range(first, cut_day + 1):
            season = int(full.season[min(np.searchsorted(full.date, day), len(full) - 1)])
            da, va = a.at(day, season)
            db, vb = b.at(day, season)
            np.testing.assert_array_equal(da, db)
            np.testing.assert_array_equal(va, vb)
    # An off-day carries the previous date's state forward by exactly the drift.
    st, _ = cur.run_filter(full, "current_pulse", S.TRUE_THETA)
    game_days = set(np.unique(full.date).tolist())
    off = next(d for d in range(first, last)
               if d not in game_days and {d - 1, d + 1} <= game_days)  # fmt: skip
    s = int(full.season[np.searchsorted(full.date, off)])
    d0, v0 = st.at(off, s)
    k = st.days.index(off - 1)
    np.testing.assert_array_equal(d0, st.delta[k].astype(np.float64))
    seen = np.isfinite(v0[0])
    assert seen.any()
    np.testing.assert_allclose(v0[0, seen] - st.var[k][0, seen], S.TRUE_THETA.q_o, rtol=1e-4)
    np.testing.assert_allclose(v0[1, seen] - st.var[k][1, seen], S.TRUE_THETA.q_d, rtol=1e-4)


def test_rate_day_decomposition_is_exact() -> None:
    rng = np.random.default_rng(4)
    o, d, do, dd = (rng.normal(size=9) for _ in range(4))
    w = rng.uniform(0, 3, 9)
    ro, rd, co, cd = cur.rate_day(o, d, do, dd, w)
    np.testing.assert_allclose(ro, o + (do - co), rtol=0, atol=1e-15)
    np.testing.assert_allclose(rd, d + (dd - cd), rtol=0, atol=1e-15)
    assert float(np.sum(w * ro)) == pytest.approx(0.0, abs=1e-12)
    ro0, _, co0, _ = cur.rate_day(o, d, do, dd, np.zeros(9))
    assert co0 == 0.0
    np.testing.assert_array_equal(ro0, o + do)


def test_level_carryover_skips_previous_playoffs() -> None:
    a, b = [1, 2, 3, 4, 5], [6, 7, 8, 9, 10]
    # Season 2019: regular season on day 100 (8 points / 2 poss), playoffs on day 120
    # (0 points / 2 poss). Season 2020 opens on day 300.
    off = np.array([a, b, a, b, a, b])
    de = np.array([b, a, b, a, b, a])
    day = np.array([100, 100, 120, 120, 300, 300])
    season = np.array([2019, 2019, 2019, 2019, 2020, 2020])
    playoff = np.array([False, False, True, True, False, False])
    home = np.array([1.0, -1.0, 1.0, -1.0, 1.0, -1.0])
    y = np.array([400.0, 400.0, 0.0, 0.0, 100.0, 100.0])
    rows = xrapm.XpmRows(season, playoff, day, np.arange(6, dtype=np.int64) // 2,
                         {"y_raw": y}, {"offense_home": home}, off, de)  # fmt: skip
    mu = cur.level(cur.directed_stints(rows))
    # The opener's 30-day window reaches back to day 100's regular-season rows only. Without the
    # fix, the day-120 playoff rows (closer to the end of the season) would be the carryover.
    assert mu[300] == pytest.approx(400.0)


def test_fit_checkpoint_round_trip() -> None:
    from bil.models.pulse import kalman as K
    from bil.models.pulse import synthetic as S

    f = K.ThetaFit(S.TRUE_THETA, -12.5, 40, 3, 30, True, "ok", 1.5)  # seconds kept to 0.1
    assert cur._fit_load(cur._fit_json(f)) == f


def test_off_day_prior_uses_decay_at_the_off_day() -> None:
    """An off-day's prior is evaluated at that day (same games, decay at the day), not borrowed
    from the next game day."""
    box = _box()
    out = rl.rolling_priors(box, {}, _parents(), [2012], _first(box))
    by_day = {dp.day: dp for dp in out[2012][:-1]}
    game_days = set(np.unique(box.day[box.season == 2012]).tolist())
    off = next(d for d in sorted(by_day) if d not in game_days)
    nxt = min(d for d in game_days if d > off)
    assert by_day[off].day == off
    np.testing.assert_array_equal(by_day[off].players, by_day[nxt].players)
    # Same window (no games on the off-day), different decay: log_poss and the weighted
    # minutes differ, so the predictions differ.
    assert not np.allclose(by_day[off].o["current_pulse"], by_day[nxt].o["current_pulse"])
    assert by_day[off].weighted_minutes.sum() != by_day[nxt].weighted_minutes.sum()
