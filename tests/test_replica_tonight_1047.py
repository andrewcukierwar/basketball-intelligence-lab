from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from scipy import sparse

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))

import m15_replica_games27 as games  # noqa: E402
import m15_replica_gaps as gaps  # noqa: E402
import m15_replica_tonight as tonight  # noqa: E402
import m15_skills_context as context  # noqa: E402

from bil.models import spm_1038 as sp  # noqa: E402


def possessions(players: int, seed: int) -> sp.Mixed:
    """Two sides of two players at a time; the last player has none."""
    rng = np.random.default_rng(seed)
    r = sp.Mixed(players, 300.0)
    x = np.zeros((400, sp.CONTEXT + 2 * players))
    x[:, 0] = 1
    for row in x:
        five = rng.choice(players - 1, 4, replace=False)
        row[sp.CONTEXT + five[:2]], row[sp.CONTEXT + players + five[2:]] = 1, -1
    r.add(sparse.csr_matrix(x), rng.uniform(1, 9, 400), rng.normal(size=(400, 3)))
    return r


@pytest.mark.parametrize(("pull", "thin"), [(300.0, 0.0), (900.0, 4.0)])
def test_a_change_goes_through_as_a_new_solution_would(pull: float, thin: float) -> None:
    r, n = possessions(9, 5), 9
    rng = np.random.default_rng(1)
    mu, change = rng.normal(size=2 * n), rng.normal(size=(2 * n, 3))
    mix = (-1.0, 1.0, 1.0)

    def solved(prior: np.ndarray) -> np.ndarray:
        return r.solve(prior, pull, pull, thin, [mix])[sp.CONTEXT :, 0]

    rating, got = tonight.settled(r, mu, change, pull, thin, mix)
    np.testing.assert_allclose(rating, solved(mu), atol=1e-7)
    for j in range(3):
        np.testing.assert_allclose(got[:, j], solved(mu + change[:, j]) - solved(mu), atol=1e-7)
    # Nobody has seen the last one, so he keeps all of it; the others keep a part
    np.testing.assert_allclose(got[[n - 1, 2 * n - 1]], change[[n - 1, 2 * n - 1]])
    seen = np.r_[: n - 1, n : 2 * n - 1]
    assert np.abs(got[seen]).sum() < 0.9 * np.abs(change[seen]).sum()
    _, more = tonight.settled(r, mu, change, 50 * pull, thin, mix)
    assert np.abs(more - change).max() < np.abs(got - change).max() / 5


def test_one_players_change_moves_others() -> None:
    r, change = possessions(9, 5), np.zeros((18, 1))
    change[0] = 1.0
    got = tonight.settled(r, np.zeros(18), change, 300.0, 0.0, (1.0, 0.0, 0.0))[1][:, 0]
    assert 0 < got[0] < 1 and np.abs(got[1:8]).max() > 1e-3


def test_surroundings_count_against_the_usual_ones(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    first, second = tmp_path / "before", tmp_path / "now"
    for folder, seasons in ((first, (2022, 2023, 2024)), (second, (2025, 2026, 2027))):
        folder.mkdir()
        for stat in ("two_pct", "turnovers"):
            said = {str(s): {"full": {"context": {"home": 0.01 * (s - 2020), "second": 0.0, "teammates": 0.5}}} for s in seasons}  # fmt: skip
            (folder / f"{stat}.json").write_text(json.dumps(said))
    n = 60
    r = {"player": np.repeat([1, 2], n), "day": np.tile(np.arange(n), 2), "m": np.full(2 * n, 30.0),
         "season": np.full(2 * n, 2024)}  # fmt: skip
    r["season"][n - 1] = 2027
    level = np.zeros((2 * n, 3))
    level[n - 1] = 0.5, 0, 0.2  # the last game of the first player is unlike all before
    level[n:, 2] = 0.2  # the second player always has such teammates
    monkeypatch.setattr(context, "against", lambda *_: np.zeros(2 * n))
    monkeypatch.setattr(context, "surroundings", lambda *_: (level, []))
    share = tonight.terms(tmp_path, (first, second), r, "two_pct")
    assert share["venue and rest"][n - 1] == pytest.approx(0.07 * 0.5)  # the slope of his season
    assert share["teammates"][n - 1] == pytest.approx(0.1)
    assert abs(share["teammates"][-1]) < 0.03 < share["teammates"][n]  # by then it is usual
    assert not share["teammates"][: n - 1].any()
    count = tonight.terms(tmp_path, (first, second), r, "turnovers")
    assert count["teammates"][n - 1] == pytest.approx(np.exp(0.1)) and count["teammates"][0] == 1


def stored(folder: Path, off: float = 0.0) -> np.ndarray:
    """A season of three games of two players and an empty morning among them."""
    folder.mkdir(exist_ok=True)
    base = np.array([0, 1, -1, 2, 3, 4, 5])
    np.savez(folder / "rows.npz", season=np.full(7, 2027), base=base)
    daily = np.arange(14.0).reshape(7, 2)
    np.save(folder / "daily-2027.npy", daily)
    row = np.flatnonzero(base >= 0)[::-1]  # the order of the file does not matter
    value = np.zeros((6, 2, 3, 2))
    value[:, 1, 0], value[:, 1, 1:] = np.column_stack([row, 10 * row]), 99.0
    rating = np.stack([daily[row] + 5, daily[row] + off], axis=1)
    np.savez(folder / "through-2027.npz", row=row, value=value, rating=rating, pulls=[0.5, 1.0])
    return np.sort(row)


def test_only_the_opponent_at_the_ratings_own_pull_is_kept(tmp_path: Path) -> None:
    row = stored(tmp_path)
    np.testing.assert_array_equal(games.kept(tmp_path, tmp_path, (2027,)), 11.0 * row)
    stored(tmp_path, off=0.01)
    with pytest.raises(ValueError, match="other ratings"):
        games.kept(tmp_path, tmp_path, (2027,))


def test_errors_are_compared_on_the_same_days() -> None:
    rng = np.random.default_rng(3)
    day = pd.Series(np.repeat(np.arange(60), 8))
    b = pd.Series(rng.normal(0, 13, 480))
    same = games.apart(b, b, day)
    assert same == {"difference": 0.0, "low": 0.0, "high": 0.0}
    worse = games.apart(1.1 * b, b, day)
    assert worse["difference"] == pytest.approx(0.1 * np.sqrt((b**2).mean()))
    assert 0 < worse["low"] < worse["difference"] < worse["high"]


def test_teams_that_repeat_a_gap_are_told_from_chance() -> None:
    rng = np.random.default_rng(4)
    home = rng.integers(0, 30, 4000)
    away = (home + rng.integers(1, 30, 4000)) % 30
    own, noise = rng.normal(0, 0.8, 30), rng.normal(0, 1, 4000)
    assert gaps.persistent(noise, home, away) < 0.05
    assert gaps.persistent(own[home] - own[away] + noise, home, away) == pytest.approx(
        own.std(ddof=1) * 30 / 29, abs=0.06
    )


def test_weights_use_only_the_chosen_games() -> None:
    rng = np.random.default_rng(5)
    x, on = rng.normal(size=(400, 2)), np.arange(400) < 300
    y = x @ [2.0, -1.0] + rng.normal(0, 0.1, 400)
    y[~on] = np.nan
    w, se = gaps.fitted(x, y, on)
    np.testing.assert_allclose(w, [2, -1], atol=5 * se.max())
    np.testing.assert_allclose(se, 0.1 / np.sqrt(300), rtol=0.2)


def two_lists() -> tuple[pd.DataFrame, dict[str, np.ndarray]]:
    """Two games on day 5: teams 1-2 and 3-4. Player 50 is on the lists of teams 1 and 3."""
    who = [(100, 1, 10, 30.0), (100, 1, 50, 6.0), (100, 2, 20, 30.0), (200, 3, 30, 30.0), (200, 3, 50, 9.0), (200, 4, 40, 30.0)]  # fmt: skip
    t = pd.DataFrame(who, columns=["game", "team_id", "player_id", "m"])
    # Player 60 appears without being on a list
    r = {"player": np.array([10, 20, 30, 40, 50, 60]), "game": np.array([100, 100, 200, 200, 200, 100]),
         "opponent": np.array([2, 1, 4, 3, 4, 2]), "day": np.full(6, 5)}  # fmt: skip
    return t, r


def test_where_a_player_then_played_does_not_matter() -> None:
    t, r = two_lists()
    like, home = tonight.faced(t, r)
    assert like[5] == -1 and not home[5]  # on no list
    np.testing.assert_array_equal(r["opponent"][like[:5]], [2, 1, 4, 3, 4])
    # He plays for his other team instead; its list has fewer minutes for him
    r["game"][4], r["opponent"][4] = 100, 2
    again, home = tonight.faced(t, r)
    np.testing.assert_array_equal(r["opponent"][again[:5]], [2, 1, 4, 3, 4])
    assert again[5] == -1 and not home[4]


def test_the_lists_say_which_game_is_a_players_own() -> None:
    t, r = two_lists()
    made = games.dated(t, r)
    assert made.day.eq(5).all()
    assert made.own.tolist() == [True, False, True, True, True, True]
    with pytest.raises(ValueError, match="no rows"):
        games.dated(t.assign(game=t.game + 1), r)


def test_repeated_gaps_show_on_other_days() -> None:
    rng = np.random.default_rng(6)
    home = rng.integers(0, 30, 2000)
    away = (home + rng.integers(1, 30, 2000)) % 30
    day, own, noise = np.repeat(np.arange(200), 10), rng.normal(0, 1, 30), rng.normal(0, 1, 2000)
    assert gaps.repeated(own[home] - own[away] + noise, home, away, day, 20) > 0.9
    assert abs(gaps.repeated(noise, home, away, day, 100)) < 0.3
