"""The EPM replica refitted for likeness: targets, skills, features and the game layer (#1047)."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import m15_epm_implied as implied  # noqa: E402
import m15_replica_fidelity as fid  # noqa: E402
import m15_replica_games27 as games  # noqa: E402
import m15_replica_mornings as mornings  # noqa: E402
import m15_replica_skills27 as late  # noqa: E402


def test_luck_is_split_into_free_throws_and_threes() -> None:
    # Two of three free throws, then a made three and a missed one, then nothing at all
    y = np.zeros((3, 7))
    y[0, [0, 1, 6]] = 200, 228, 100 * (2 - 0.484 * 3)
    y[1, [0, 1]] = 300, 213
    out = implied.lucky(y)
    np.testing.assert_allclose(out, [[200, 228, 200], [300, 300, 213], [0, 0, 0]])
    y[0, 6] = 23.0  # no whole number of free throws gives this
    with pytest.raises(ValueError, match="read back"):
        implied.lucky(y)


def test_every_mix_of_targets_keeps_the_scale_of_points() -> None:
    assert all(sum(v) == pytest.approx(1) for v in implied.TARGETS.values())


def skills(rng: np.random.Generator, n: int = 40) -> tuple[fid.Table, fid.Table]:
    names = (*fid.first.ALL, *fid.SHOT_SKILLS, "guarded_three_pct", "guarded_points", "points")
    rate = {k: rng.uniform(0.2, 0.6, n) for k in names}
    return rate, {k: np.full(n, 0.4) for k in names}


def test_features_have_a_name_each_and_are_zero_for_an_average_player() -> None:
    _, league = skills(np.random.default_rng(1))
    x = fid.described(league, league, np.full(40, 10.0), np.zeros((40, 4)))
    assert x.shape == (40, len(fid.NAMES))
    np.testing.assert_allclose(x, 0, atol=1e-12)


def test_a_neutral_opponent_changes_nothing_and_a_hard_one_lowers_points() -> None:
    rate, _ = skills(np.random.default_rng(2))
    n = len(rate["points"])
    terms = {k: np.zeros(n) if k in games.SHARES else np.ones(n) for k in fid.first.ALL}
    same = games.facing(rate, terms)
    for k, v in rate.items():
        np.testing.assert_allclose(same[k], v, atol=1e-12)
    hard = games.facing(rate, terms | {"two_pct": np.full(n, -0.05)})
    np.testing.assert_allclose(hard["points"] - rate["points"], -0.1 * rate["two_rate"])
    np.testing.assert_allclose(hard["rim_pct"], rate["rim_pct"] - 0.05)


def rows(folder: Path, change: float = 0.0) -> None:
    rng = np.random.default_rng(3)
    players, days, seasons = 12, 60, range(2020, 2026)
    player = np.repeat(np.arange(1, players + 1), days * len(seasons))
    season = np.tile(np.repeat(np.array(seasons), days), players)
    day = np.tile(np.concatenate([np.arange(days) * 2 + 365 * s for s in range(len(seasons))]), players)  # fmt: skip
    n = len(player)
    poss = rng.integers(20, 80, n).astype(float)
    made = rng.binomial(poss.astype(int), 0.05 + 0.01 * (player % 5)).astype(float)
    made[(season == 2025) & (day >= day[season == 2025].min() + 60)] += change
    np.savez(folder / "rows.npz", player=player, day=day, season=season, playoffs=np.zeros(n, bool), opponent=rng.integers(1, 9, n),
             poss=poss, age=np.full(n, 27.0), traits=rng.normal(size=(players, 12))[player - 1], n_steals=made, d_steals=poss, m=poss / 2)  # fmt: skip


def test_a_skill_does_not_know_later_games(tmp_path: Path) -> None:
    for name, change in (("a", 0.0), ("b", 5.0)):
        (tmp_path / name).mkdir()
        rows(tmp_path / name, change)
    a, b = (fid.clocked(("steals", tmp_path / k))[0] for k in "ab")
    with np.load(tmp_path / "a" / "rows.npz") as z:
        cut = z["day"][z["season"] == 2025].min() + 60
        before, after = z["day"] <= cut, z["day"] > cut + 10
    np.testing.assert_allclose(a[before], b[before])
    assert (a[after] < b[after]).all()


def test_ratings_put_both_sides_weights_on_the_carried_columns() -> None:
    k = fid.WIDE
    m = 3 + 2 * k
    z = np.random.default_rng(4).normal(size=(5, 5 + 2 * m))
    attack, defend = np.zeros(k), np.zeros(k)
    attack[2], defend[3] = 1.5, -2.0
    o, d = z[:, 5 : 5 + m], z[:, 5 + m :]
    np.testing.assert_allclose(fid.rated(z, 0, attack, defend), o[:, 0] + 1.5 * o[:, 5] - 2 * o[:, 6 + k])  # fmt: skip
    np.testing.assert_allclose(fid.rated(z, 1, attack, defend), -d[:, 0] + d[:, 1] + d[:, 2] + 1.5 * d[:, 5] - 2 * d[:, 6 + k])  # fmt: skip


def test_spm_labels_stay_in_the_documented_seasons() -> None:
    assert (fid.SPM_SEASONS[0], fid.SPM_SEASONS[-1]) == (2004, 2023)
    assert (fid.TRACK_SEASONS[0], fid.TRACK_SEASONS[-1]) == (2018, 2023)
    assert not set(games.FITTED) & {2025, 2026, games.NOW}


def test_the_rim_is_four_feet() -> None:
    np.testing.assert_array_equal(late.near_rim(np.array([0, 24, 40, 41]), np.array([40, 32, 1, 0])), [True, True, False, False])  # fmt: skip


def test_a_morning_without_a_game_knows_the_last_game_and_not_todays(tmp_path: Path) -> None:
    rows(tmp_path)
    r = dict(np.load(tmp_path / "rows.npz"))
    r |= {"min_t30": np.zeros(len(r["day"])), "game": np.arange(len(r["day"])), "home": np.zeros(len(r["day"]), bool)}  # fmt: skip
    end = int(r["day"].max())
    # Player 1 sits out the last day; on that morning only he needs an empty row
    keep = ~((r["player"] == 1) & (r["day"] == end))
    r = {k: v[keep] for k, v in r.items()}
    out = mornings.extended(r, [end, end + 1])
    empty = out["base"] < 0
    assert out["player"][empty & (out["day"] == end)].tolist() == [1]
    assert empty[out["day"] == end + 1].sum() == 12
    assert np.isnan(out["n_steals"][empty]).all() and (out["poss"][empty] == 0).all()
    for k in ("n_steals", "poss", "day"):
        np.testing.assert_array_equal(out[k][~empty], r[k])

    def value(change: float) -> tuple[np.ndarray, np.ndarray]:
        n = out["n_steals"].copy()
        n[~empty & (out["day"] == end)] += change
        np.savez(tmp_path / "rows.npz", **out | {"n_steals": n})
        return fid.clocked(("steals", tmp_path))

    (a, league), (b, _) = value(0), value(20)
    # A big last day shows the next morning, and changes nothing known before it
    after = empty & (out["day"] == end + 1)
    np.testing.assert_allclose(a[~after], b[~after])
    assert (b[after & (out["player"] != 1)] > a[after & (out["player"] != 1)]).all()
    # Nor do empty rows change what stood before games
    np.savez(tmp_path / "rows.npz", **r)
    plain, lg = fid.clocked(("steals", tmp_path))
    np.testing.assert_allclose(a[~empty], plain, rtol=1e-9)
    np.testing.assert_allclose(league[~empty], lg, rtol=1e-12)
    assert np.isfinite(league[after]).all()


@pytest.mark.parametrize(("when", "day"), [(100, 102), (100, 230), (100, 95)])
def test_the_state_of_a_morning_does_not_depend_on_the_next_game(when: int, day: int) -> None:
    life, last = 300.0, 90
    held = 5.0 * np.eye(2)

    class Play:
        rapm = SimpleNamespace(life=life, gram=held * 2.0 ** (-(day - last) / life), right=held * 2.0 ** (-(day - last) / life))  # fmt: skip
        ids = np.array([1, 2, 3])
        r = {"player": np.array([1, 1, 2])}  # noqa: RUF012
        key = np.array([100_090, 100_102, 200_100])

    spot, known, gram, right = mornings.standing(Play, when, day)
    np.testing.assert_allclose(gram, held * 2.0 ** (-(when - last) / life))
    np.testing.assert_allclose(right, gram)
    assert spot[0] == 0  # the row of day 102 is later than the file
    assert known.tolist() == [True, True, False]


def test_a_missing_rating_does_not_know_later_games() -> None:
    t = pd.DataFrame({"game": [1] * 4 + [2] * 4, "season": 2027, "gd": [1] * 4 + [2] * 4, "home": [True, True, False, False] * 2,
                      "m": 24.0, "o": [1.0, np.nan, 2, 3, 4, 5, 6, 7], "d": [0.0, np.nan, 1, 1, 0, 0, 1, 1], "tonight": 0.0})  # fmt: skip
    c = pd.DataFrame({"game": [1, 2], "court": 1, "rest": 0, "y": 0.0})
    later = t.assign(o=t.o.where(t.game == 1, t.o * 50))
    a, b = games.games(t, c), games.games(later, c)
    assert a.o[0] == b.o[0]
    assert a.o[1] != b.o[1]
    with pytest.raises(ValueError, match="no rated player"):
        games.games(t.assign(o=t.o.where(t.game == 1)), c)


def test_a_prior_can_count_more_for_who_plays_more() -> None:
    x = np.zeros((2, fid.K))
    x[:, fid.NAMES.index("minutes")] = 10 * np.log(
        [0.5, 1.5]
    )  # half and one and a half usual minutes
    x[:, fid.NAMES.index("points")] = 4.0
    np.testing.assert_allclose(fid.more(x), [-0.5, 0.5])
    wide = np.column_stack([x, fid.more(x)[:, None] * x])
    w = np.zeros(fid.WIDE)
    w[fid.NAMES.index("points")], w[fid.K + fid.NAMES.index("points")] = 1.0, 0.2
    np.testing.assert_allclose(wide @ w, [4 * 0.9, 4 * 1.1])


def test_only_the_regular_season_of_2023_24_sets_the_structure(tmp_path: Path) -> None:
    files = {"structure": ["2023-06-13", "2023-10-24", "2023-10-25", "2024-04-15", "2024-06-18", "2024-10-22"],
             "live-version": ["2026-10-20"], "held-back": ["2023-01-17"], "provenance-only": ["2026-06-13"]}  # fmt: skip
    for folder, dates in files.items():
        (tmp_path / folder).mkdir()
        for d in dates:
            (tmp_path / folder / f"epm-{d}.csv").write_text("nba_id,p_mpg,oepm,depm\n1,30,1,1\n")
    made = {str((fid.EPOCH + pd.Timedelta(k, "D")).date()): v[0] for k, v in fid.boards(tmp_path).items()}  # fmt: skip
    assert made == {"2023-10-25": "structure", "2024-04-15": "structure", "2026-10-20": "live-version"}  # fmt: skip


def test_margins_of_the_sealed_seasons_are_never_read(tmp_path: Path) -> None:
    logs = pd.DataFrame({"season_end": [2024, 2024, 2025, 2025, 2026, 2026, 2027, 2027], "game_id": [1, 1, 2, 2, 3, 3, 4, 4],
                         "team_id": [1, 2] * 4, "home": [True, False] * 4, "pts": [110, 100] * 4,
                         "game_date": pd.to_datetime(["2024-01-01", "2025-01-01", "2026-01-01", "2026-12-01"]).repeat(2)})  # fmt: skip
    logs.to_parquet(tmp_path / "logs_2027.parquet")
    (tmp_path / games.CONTEXT).parent.mkdir(parents=True)
    pd.DataFrame({"game_id": [1], "neutral_site": [False]}).to_parquet(tmp_path / games.CONTEXT)
    c = games.about(tmp_path, tmp_path).set_index("game")
    assert c.y[[1, 4]].tolist() == [10, 10]
    assert c.y[[2, 3]].isna().all()
