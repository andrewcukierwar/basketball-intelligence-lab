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
            day = 730_000 + 365 * s + d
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
