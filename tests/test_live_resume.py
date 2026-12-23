"""BIL-Joint continued from a saved state must equal the whole filter (#865)."""

from __future__ import annotations

import pickle
from dataclasses import replace
from typing import Any

import numpy as np
import pytest
from test_bil_joint import shots, three
from test_bil_xrapm_pure import MONDAY, PLAYERS

from bil.live import resume
from bil.models import bil_joint as j

DAYS = [
    (2005, MONDAY), (2005, MONDAY + 2), (2006, MONDAY + 366), (2006, MONDAY + 367),
    (2006, MONDAY + 370), (2006, MONDAY + 371),
]  # fmt: skip
LATE, TRADED = PLAYERS[5], (PLAYERS[0], PLAYERS[12])


def world(nights: int, late_joins: int = 3, seed: int = 0, noise: float = 0.0) -> Any:
    """Inputs known on the morning of day ``nights``: that day has no possessions yet."""
    rng = np.random.default_rng(4)
    known = nights > late_joins  # the player index only grows when someone debuts
    who = PLAYERS if known else np.setdiff1d(PLAYERS, [LATE])
    blocks = []
    for n, (season, day) in enumerate(DAYS[:nights]):
        z = three(season, [day], n + (seed if n == 2 else 0), regular=n != 1)
        for side in ("seg_offense", "seg_defense"):
            if n < late_joins:
                for row in z[side]:
                    row[row == LATE] = np.setdiff1d(PLAYERS[:12], row)[0]
            if n >= 3:
                old = z[side].copy()
                z[side][old == TRADED[0]], z[side][old == TRADED[1]] = TRADED[1], TRADED[0]
        blocks += j.season_blocks(season, z, who, shots(z) if season == 2005 else {})
    prior = {}
    for _, day in DAYS[: nights + 1]:
        o, d = rng.normal(size=(2, PLAYERS.size, 3))
        at = np.isin(PLAYERS, who)
        prior[day] = o[at] + noise, d[at]
    return blocks, prior, who, DAYS[1 : nights + 1], [2005]  # no rating before the first possession


def close(a: Any, b: Any) -> None:
    assert a.keys() == b.keys()
    for day in a:
        x, y = a[day], b[day]
        assert (x.cutoff, x.evidence_day) == (y.cutoff, y.evidence_day)
        for k in ("players", "offense", "defense", "team_offense", "team_defense", "spread"):
            np.testing.assert_allclose(getattr(x, k), getattr(y, k), rtol=0, atol=1e-9, err_msg=k)


def night(n: int, saved: Any = None, **change: Any) -> tuple[Any, Any, int | None]:
    inputs = world(n, **change)
    made, kept, after = resume.ratings(*inputs, saved=saved)
    close(made, j.joint_ratings(*inputs))
    return made, pickle.loads(pickle.dumps(kept)), after


def test_every_night_continues_from_the_last_and_equals_the_whole_filter() -> None:
    """Across a new season, a debut that shifts every position, and a trade."""
    saved = None
    for n in range(1, len(DAYS)):
        _, saved, after = night(n, saved)
        assert after == (DAYS[n - 2][1] if n > 1 else None)
    assert [p.day for p in saved.points] == [DAYS[1][1], DAYS[4][1]]


def test_a_corrected_game_goes_back_to_the_start_of_the_season() -> None:
    saved = night(4)[1]
    assert night(5, saved)[2] == DAYS[3][1]
    _, kept, after = night(5, saved, seed=50)  # the first game of this season now reads differently
    assert after == DAYS[1][1]
    assert [p.day for p in kept.points] == [DAYS[1][1], DAYS[4][1]]


def test_a_changed_past_season_or_setting_starts_over() -> None:
    saved = night(4)[1]
    assert night(5, saved, noise=1e-3)[2] is None
    assert night(5, saved, noise=1e-13)[2] == DAYS[3][1]  # rounding error is not a change
    assert night(5, replace(saved, shot_seasons=(2005, 2006)))[2] is None
    assert night(5, replace(saved, settings=replace(j.SETTINGS, xspm=0.4)))[2] is None


def test_a_day_that_vanished_is_not_skipped_over() -> None:
    saved = night(4)[1]
    blocks, prior, who, days, shot = world(5)
    gone = DAYS[2][1]
    fewer = (
        [b for b in blocks if b.week != gone],
        prior,
        who,
        [d for d in days if d[1] != gone],
        shot,
    )
    made, _, after = resume.ratings(*fewer, saved=saved)
    assert after == DAYS[1][1]
    close(made, j.joint_ratings(*fewer))


def test_a_day_already_played_is_refused() -> None:
    blocks, prior, who, days, shot = world(4)
    with pytest.raises(ValueError, match="already has possessions"):
        resume.ratings(blocks, prior, who, days[:-1], shot)


@pytest.mark.parametrize(("change", "after"), [(0.9e-9, DAYS[3][1]), (1.1e-9, None)])
def test_one_players_prior_may_move_only_by_rounding_error(change: float, after: int | None) -> None:  # noqa: E501  # fmt: skip
    """The saved state is then reused, and stays within the same tiny distance of a full run."""
    saved = night(4)[1]
    blocks, prior, who, days, shot = world(5)
    prior = {d: (o.copy(), v) for d, (o, v) in prior.items()}
    prior[DAYS[1][1]][0][3, 0] += change / j.SETTINGS.filter.shrink
    made, _, continued = resume.ratings(blocks, prior, who, days, shot, saved)
    assert continued == after
    close(made, j.joint_ratings(blocks, prior, who, days, shot))
