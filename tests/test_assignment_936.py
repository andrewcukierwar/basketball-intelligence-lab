"""Assignment difficulty (#936), on synthetic matchups."""

from __future__ import annotations

import numpy as np
import pytest

from bil.evaluation import assignment_936 as a


def test_only_earlier_days_count_and_old_ones_fade() -> None:
    player, day = np.array([1, 2, 1]), np.array([100, 100, 350])
    top = np.array([[300.0], [100.0], [0.0]])  # player 1 guarded better scorers than player 2
    under = np.array([[100.0], [100.0], [0.0]])
    found = a.difficulty(
        player, day, top, under, [(1, 100), (1, 101), (2, 101), (1, 350), (9, 101)]
    )
    assert found[1, 100][0] == 0  # nothing earlier
    assert found[1, 101][0] == pytest.approx(1 / 3, abs=2e-3)
    assert found[2, 101][0] == pytest.approx(-1 / 3, abs=2e-3)
    assert found[9, 101][0] == 0  # never seen: the league average
    # 250 days later half of his 100 possessions are left, against the same 200 of padding.
    assert found[1, 350][0] == pytest.approx(50 / 250, abs=1e-9)


def test_a_season_is_scored_from_earlier_seasons_only() -> None:
    season = np.repeat([2018, 2019, 2020], 50)
    x = np.tile(np.linspace(-1, 1, 50), 3)[:, None]
    miss = x[:, 0] * 2
    changed = miss.copy()
    changed[season == 2020] = 99
    term, fits = a.add(x, miss, season, (2019, 2020))
    assert np.allclose(term[season >= 2019], miss[season >= 2019])
    assert np.allclose(a.add(x, changed, season, (2019, 2020))[0], term)
    assert fits[2020][0][0] == pytest.approx(2) and not term[season == 2018].any()
