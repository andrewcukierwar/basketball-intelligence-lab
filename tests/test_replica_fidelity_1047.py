"""The EPM replica refitted for likeness: targets, skills, features and the game layer (#1047)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import duckdb
import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import m15_epm_implied as implied  # noqa: E402
import m15_replica_fidelity as fid  # noqa: E402
import m15_replica_games27 as games  # noqa: E402
import m15_replica_mornings as mornings  # noqa: E402
import m15_replica_offseason as offseason  # noqa: E402
import m15_replica_skills27 as late  # noqa: E402
import m15_skills_stage1 as stage1  # noqa: E402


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
    assert x.shape == (40, len(fid.NAMES) - len(fid.PAST) - len(fid.EXPOSED))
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
    a, b = (fid.clocked(("steals", tmp_path / k, fid.CUT))[0] for k in "ab")
    with np.load(tmp_path / "a" / "rows.npz") as z:
        cut = z["day"][z["season"] == 2025].min() + 60
        before, after = z["day"] <= cut, z["day"] > cut + 10
    np.testing.assert_allclose(a[before], b[before])
    assert (a[after] < b[after]).all()


def test_a_cut_keeps_later_seasons_out_of_every_weight(tmp_path: Path) -> None:
    rows(tmp_path)
    r = dict(np.load(tmp_path / "rows.npz"))
    now = r["season"] == 2022
    middle = r["day"][now].min() + 60
    before = r["day"] <= middle

    def rated(cut: int) -> tuple[np.ndarray, np.ndarray]:
        return fid.clocked(("steals", tmp_path, cut))[0][before], fid.minutes_ahead(tmp_path, cut)[before]  # fmt: skip

    old, usual = rated(2022), rated(fid.CUT)
    r["n_steals"][~before] = np.where(r["player"][~before] < 4, 9.0, 0.0)
    r["m"][~before] = np.where(r["player"][~before] < 4, 45.0, 4.0)
    np.savez(tmp_path / "rows.npz", **r)
    for a, b in zip(old, rated(2022), strict=True):
        np.testing.assert_array_equal(a, b)
    for a, b in zip(usual, rated(fid.CUT), strict=True):  # what players like him do up to 2022-23
        assert not np.allclose(a, b, equal_nan=True)


def test_three_pct_of_a_cut_reads_no_later_shot(tmp_path: Path) -> None:
    rows(tmp_path)
    r = dict(np.load(tmp_path / "rows.npz"))
    rng, n = np.random.default_rng(5), len(r["day"])
    r["d_three_pct"] = rng.integers(1, 9, n).astype(float)
    r["n_three_pct"] = rng.binomial(r["d_three_pct"].astype(int), 0.36).astype(float)
    near = {"rate": {"three_rate": rng.uniform(0.02, 0.1, n), "ft_pct": rng.uniform(0.6, 0.9, n)},
            "league": {"three_rate": np.full(n, 0.05), "ft_pct": np.full(n, 0.77), "three_pct": np.full(n, 0.36)}}  # fmt: skip
    old = r["season"] < 2022

    def rated(cut: int) -> np.ndarray:
        np.savez(tmp_path / "rows.npz", **r)
        return fid.three_pct(tmp_path, near, cut)[old]

    before, usual = rated(2022), rated(fid.CUT)
    r["n_three_pct"][~old] = r["d_three_pct"][~old]  # every later three goes in
    np.testing.assert_array_equal(rated(2022), before)
    assert not np.allclose(rated(fid.CUT), usual)


@pytest.mark.parametrize("side", [0, 1])
def test_the_spm_of_a_cut_reads_no_later_label(side: int) -> None:
    asked: list[int] = []
    bench = object.__new__(fid.Bench)
    bench.box, bench.track = range(2004, 2021), range(2018, 2021)
    none = SimpleNamespace(weight=1.0, mean=np.zeros(fid.WIDE), gram=np.eye(fid.WIDE), right=np.zeros((fid.WIDE, 3)))  # fmt: skip
    bench.rows = lambda a, b, *_: (asked.extend((a, b)), none)[1]  # type: ignore[method-assign,assignment]
    for window in (0, 3):
        bench.fit(fid.Form(window=window, late_window=window), side)
    assert min(asked) == 2004 and max(asked) == 2020


def test_expected_minutes_know_earlier_games_only(tmp_path: Path) -> None:
    rows(tmp_path, 0.0)
    r = dict(np.load(tmp_path / "rows.npz"))
    old = fid.minutes_ahead(tmp_path)
    at = np.flatnonzero(r["player"] == 3)[-40]
    r["m"][at] = 44.0
    np.savez(tmp_path / "rows.npz", **r)
    new = fid.minutes_ahead(tmp_path)
    moved = np.flatnonzero(np.abs(new - old) > 1e-9)
    later = np.flatnonzero((r["player"] == 3) & (r["day"] > r["day"][at]))
    assert set(moved) <= set(later)
    assert new[at + 1] > old[at + 1] + 1 and new[at + 1] - old[at + 1] > new[at + 20] - old[at + 20]
    r["m"][at] = 0.0  # did not play: what he does when he plays is unknown, not zero
    np.savez(tmp_path / "rows.npz", **r)
    assert abs(fid.minutes_ahead(tmp_path)[at + 1] - fid.minutes_ahead(tmp_path)[at]) < 1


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
        return fid.clocked(("steals", tmp_path, fid.CUT))

    (a, league), (b, _) = value(0), value(20)
    # A big last day shows the next morning, and changes nothing known before it
    after = empty & (out["day"] == end + 1)
    np.testing.assert_allclose(a[~after], b[~after])
    assert (b[after & (out["player"] != 1)] > a[after & (out["player"] != 1)]).all()
    # Nor do empty rows change what stood before games
    np.savez(tmp_path / "rows.npz", **r)
    plain, lg = fid.clocked(("steals", tmp_path, fid.CUT))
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


def test_only_2023_24_and_this_season_set_the_structure(tmp_path: Path) -> None:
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


def test_exposure_counts_a_players_own_earlier_possessions() -> None:
    e = fid.exposure(np.array([1, 1, 1, 2, 2]), np.array([1000.0, 0, 500, 300, 100]))
    np.testing.assert_allclose(e[:, 0], np.exp([0, -1, -1, 0, -0.3]))
    np.testing.assert_allclose(e[:, 2], np.log([500, 1500, 1500, 500, 800]) - 9)


def test_too_many_minutes_are_taken_from_the_end_of_the_bench() -> None:
    minutes = [36.0, 34, 32, 30, 28, 25, 20, 18, 15, 12, 10, 10]  # 270 in all
    t = pd.DataFrame({"game": 1, "home": [True] * 12 + [False] * 8, "p_play": 1.0, "cond_min": minutes + [30.0] * 8})  # fmt: skip
    t["ahead"], t["before"] = t.cond_min, 40
    m = games.trimmed(t)
    np.testing.assert_allclose(m.groupby(t.home).sum(), 240)
    share = m[:12] / t.cond_min[:12]
    assert (np.diff(share) <= 1e-9).all()
    assert share[0] > 0.97 > 240 / 270 > share[11]
    # Someone whose own games say he plays more than the model thinks gets more; no history, no change
    np.testing.assert_allclose(games.trimmed(t.assign(ahead=np.nan)), m)
    assert games.trimmed(t.assign(ahead=t.ahead + 10.0 * (t.index == 6)))[6] > m[6]


@pytest.mark.parametrize(
    ("minutes", "top"),
    [
        ([30.0, 20, 10, 5, 1], 48.0),  # five players share the game alike
        ([48.0, 0.5, 0.4, 0.3, 0.2, 0.1], 42.0),  # needs far more than a few passes
        ([48.0, 47, 46, 1e-6, 1e-7, 1e-8, 0], 42.0),
    ],
)
def test_every_team_gets_240_minutes(minutes: list[float], top: float) -> None:
    usual = [30.0] * 8
    m = games.filled(np.array(minutes + usual), np.repeat([0, 1], [len(minutes), 8]))
    n = len(minutes)
    assert m[:n].sum() == pytest.approx(240) and m[n:].sum() == pytest.approx(240)
    assert m[:n].max() <= top + 1e-9 and (np.diff(m[:n]) <= 1e-9).all()
    np.testing.assert_allclose(m[n:], 30.0)
    assert (m[:n][np.array(minutes) == 0] == 0).all()


def test_a_team_without_five_players_is_refused() -> None:
    with pytest.raises(ValueError, match="fewer than five"):
        games.filled(np.array([30.0, 30, 30, 30, 0]), np.zeros(5, dtype=int))
    t = pd.DataFrame({"game": 1, "home": True, "p_play": 1.0, "cond_min": [30.0] * 6 + [np.nan], "ahead": np.nan, "before": 0})  # fmt: skip
    m = games.trimmed(t)  # nobody knows the last one's minutes
    assert m[6] == 0 and m.sum() == pytest.approx(240)


def test_the_other_players_cannot_move_what_is_chosen(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    k = 5 + 2 * (3 + 2 * fid.WIDE)
    rng = np.random.default_rng(6)
    player = np.tile(np.arange(100, 160), 2)
    z = np.column_stack([np.repeat([1.0, 400.0], 60), player, np.full(120, 20.0), rng.normal(size=(120, k - 3))])  # fmt: skip
    half = fid.choosers(player)
    np.testing.assert_array_equal(half[:60], half[60:])  # a player is on one side on every date
    assert 15 < half[:60].sum() < 45
    weights = rng.normal(size=fid.WIDE)
    monkeypatch.setattr(fid, "Bench", lambda *_: SimpleNamespace(fit=lambda form, i: weights * form.size))  # fmt: skip
    monkeypatch.setattr(fid, "GRIDS", {"size": (0.7, 1.0, 1.35), "tilt": (0.0,)})
    monkeypatch.setattr(fid, "both", lambda _: {v: z for v in fid.RAPMS})
    first = fid.descend((tmp_path, tmp_path, "offense", 0, (), None))
    z[~half, 3:5] += rng.normal(size=((~half).sum(), 2)) * 50
    assert fid.descend((tmp_path, tmp_path, "offense", 0, (), None)) == first
    z[half, 3:5] += rng.normal(size=(half.sum(), 2)) * 50
    assert fid.descend((tmp_path, tmp_path, "offense", 0, (), None))[0] != first[0]


def test_a_newcomer_gets_his_size_and_pick(tmp_path: Path) -> None:
    folder = tmp_path / late.NEWCOMERS
    folder.mkdir(parents=True)
    (tmp_path / stage1.ENRICH).mkdir(parents=True)

    def write(rows: dict[str, list[Any]], to: Path) -> None:
        frame = pd.DataFrame(rows)
        duckdb.sql(f"COPY (SELECT * FROM frame) TO '{to}' (FORMAT parquet)")
        assert len(frame)

    write({"player_id": [1, 7, 8, 9], "position": ["C", "C", "G", "F"], "height_in": [70, 84, 75, None]}, folder / "players.parquet")  # fmt: skip
    write({"player_id": [7], "weight": [250.0]}, folder / "combine.parquet")
    write({"player_id": [7], "overall_pick": [2]}, folder / "draft.parquet")
    write({"player_id": [1]}, tmp_path / stage1.ENRICH / "player_index.parquet")
    old = stage1.traits({"height": np.full(2, 74.0), "weight": np.array([180.0, 190.0]), "position": np.array(["G", "G"]), "pick": np.zeros(2), "exp": np.zeros(2)})  # fmt: skip
    r = {
        "player": np.array([1, 2, 7, 8, 9]),
        "season": np.array([2024, 2025, 2027, 2027, 2027]),
        "traits": np.vstack([old, np.zeros((3, old.shape[1]))]),
    }
    assert late.newcomers(r, tmp_path) == 2
    np.testing.assert_array_equal(r["traits"][:2], old)  # an indexed player keeps his own
    np.testing.assert_allclose(r["traits"][2, :3], [2.0, 4.0, 35 / 25 - 2])
    assert r["traits"][2, 3] == 1 and r["traits"][2, 6] == 0
    assert r["traits"][2, 5] == pytest.approx(np.log(61 / 2) / 2)
    assert r["traits"][3, 2] == pytest.approx(old[:, 2].mean())  # nobody weighed him
    assert not r["traits"][4].any()  # no size known
    r["season"][3] = 2026
    with pytest.raises(ValueError, match="earlier seasons"):
        late.newcomers(r, tmp_path)


def test_listed_minutes_count_most_on_opening_day() -> None:
    # A team's first, second and fourth game, and an old game that the lists give two dates
    t = pd.DataFrame({"season": 2027, "team_id": [1, 1, 1, 1, 1, 2], "game": [10, 10, 11, 12, 13, 11],
                      "gd": pd.to_datetime(["2026-10-21", "2026-10-22", "2026-10-23", "2026-10-25", "2026-10-27", "2026-10-23"])})  # fmt: skip
    assert games.opened(t).tolist() == [0, 0, 1, 2, 3, 0]
    last = t.assign(season=2024, game=t.game - 9)
    assert games.opened(pd.concat([last, t], ignore_index=True)).tolist() == [0, 0, 1, 2, 3, 0] * 2
    team = pd.DataFrame({"game": 1, "home": True, "p_play": 1.0, "cond_min": 30.0, "ahead": [40.0] + [28.0] * 7})  # fmt: skip
    share = [games.trimmed(team.assign(before=k))[0] for k in (0, 1, 3, 40)]
    assert (np.diff(share) < 0).all()
    np.testing.assert_allclose(games.trimmed(team.assign(before=0)), games.trimmed(team.assign(before=0, cond_min=1.0)))  # fmt: skip


def test_newcomers_start_as_in_their_season(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    new, newish = fid.NAMES.index("new"), fid.NAMES.index("newish")

    def fit(form: fid.Form, side: int) -> np.ndarray:
        w = np.zeros(fid.WIDE)
        w[new], w[newish] = -form.first, -form.low
        return w if side == 0 else np.zeros(fid.WIDE)

    monkeypatch.setattr(fid, "Bench", lambda *_: SimpleNamespace(fit=fit))
    form, rapm = fid.asdict(fid.Form(low=1.0)), fid.RAPMS[0]
    said = {s: {"near": [form], "rapm": rapm} for s in ("offense", "defense")}
    (tmp_path / "search.json").write_text(json.dumps(said))
    rng, player = np.random.default_rng(3), np.arange(300)
    marks = rng.uniform(size=(300, 2))
    truth = {
        "structure": (0.25, 0.5),
        "live-version": (1.0, -0.5),
    }  # what EPM takes off for each mark

    def loaded(_: Path, folder: str) -> dict[tuple[float, float, float], np.ndarray]:
        z = np.zeros((300, 5 + 2 * (3 + 2 * fid.WIDE)))
        z[:, 1], z[:, 2] = player, 20.0
        z[:, 5 + 3 + new], z[:, 5 + 3 + newish] = marks.T
        z[:, 3] = 7 - marks @ np.array(truth[folder]) + rng.normal(0, 0.01, 300)
        z[~fid.choosers(player), 3] = 99 * rng.normal(size=(~fid.choosers(player)).sum())
        return {rapm: z}

    monkeypatch.setattr(fid, "loaded", loaded)
    found = fid.newcomers(tmp_path, tmp_path)
    assert {k: (v["first"], v["low"] + 1.0) for k, v in found.items()} == truth
    for folder, (first, low) in truth.items():
        attack, defend, _ = fid.chosen(tmp_path, tmp_path, folder)
        assert (attack[new], attack[newish]) == (-first, -low) and not defend.any()
    assert fid.era(pd.Timestamp("2026-06-13")) == "structure"
    assert fid.era(pd.Timestamp("2026-10-20")) == "live-version"


def test_a_start_lowers_offense_and_raises_defense(tmp_path: Path) -> None:
    bench = object.__new__(fid.Bench)
    bench.box, bench.track = fid.SPM_SEASONS, fid.TRACK_SEASONS
    none = SimpleNamespace(weight=1.0, mean=np.zeros(fid.WIDE), gram=np.eye(fid.WIDE), right=np.zeros((fid.WIDE, 3)))  # fmt: skip
    bench.rows = lambda *_: none  # type: ignore[method-assign,assignment]
    new, newish = fid.NAMES.index("new"), fid.NAMES.index("newish")
    for side, sign in ((0, -1), (1, 1)):
        w = bench.fit(fid.Form(low=1.5, first=0.5), side)
        assert w[new] == pytest.approx(0.5 * sign) and w[newish] == pytest.approx(1.5 * sign)
        assert np.abs(np.delete(w, [new, newish])).max() < 1e-9
    seen = fid.exposure(np.zeros(3), np.array([1000.0, 4000.0, 1.0]))
    x = np.zeros((3, fid.K))
    x[:, new : new + 3] = seen  # the marks sit where the names say
    np.testing.assert_allclose(x[:, new], np.exp([0, -1, -5.0]))
    np.testing.assert_allclose(x[:, newish], np.exp([0, -0.2, -1.0]))


def test_either_rating_is_tried_on_the_same_games(tmp_path: Path) -> None:
    rng, folder = np.random.default_rng(8), tmp_path / "live-version"
    folder.mkdir()
    n, days = 420, pd.date_range("2026-10-20", periods=60)
    truth = pd.DataFrame({"nba_id": np.arange(n), "oepm": rng.normal(size=n), "depm": rng.normal(size=n)})  # fmt: skip
    truth[:20].assign(oepm=99.0).to_csv(folder / "epm-2026-10-20.csv", index=False)  # a short file
    truth.to_csv(folder / "epm-2026-10-26.csv", index=False)
    rows = [{"game": i, "gd": days[i % 60], "player_id": p, "home": k < 8, "season": games.NOW, "m": 30.0, "tonight": rng.normal()}
            for i in range(240) for k, p in enumerate(rng.choice(n, 16, replace=False))]  # fmt: skip
    t = pd.DataFrame(rows).merge(truth, left_on="player_id", right_on="nba_id")
    c = pd.DataFrame({"game": range(240), "court": 1, "rest": rng.integers(-1, 2, 240), "y": np.nan})  # fmt: skip
    right = games.games(t.assign(o=t.oepm, d=t.depm), c).set_index("game")
    said = right.o + right.d + 2 * right.court + right.tonight
    t = t.assign(o=t.oepm + rng.normal(size=len(t)), d=t.depm).drop(columns=["oepm", "depm", "nba_id"])  # fmt: skip
    got = games.first_weeks(t, c, tmp_path, said, np.array([1.0, 2, 0]))
    assert got["games"] == 240 and got["before the first full file"] == 24
    assert (
        got["EPM's ratings"]["first four weeks"]["miss"]
        < 1e-6
        < 0.5
        < got["our ratings"]["later"]["miss"]
    )
    assert got["EPM's ratings"]["later"]["spread"] == pytest.approx(1)
    # Only our offense is off here, so EPM's offense mends it and its defense does not
    assert got["EPM's offense"]["later"]["miss"] < 1e-6
    assert got["EPM's defense"]["later"] == pytest.approx(got["our ratings"]["later"])


def test_a_break_counts_for_its_share_of_days() -> None:
    days = [0, 50, 110, 250, 260]  # 60 days are no break, 140 are
    for summer, passed in ((1.0, 260), (0.5, 190), (0.0, 120)):
        r = fid.rp.sp.Mixed(2, 200.0)
        r.gram[:], r.right[:] = 1.0, 1.0
        move = offseason.shorter(fid.rp.sp.Mixed.move, summer)
        for day in days:
            move(r, day)
        np.testing.assert_allclose(r.gram, 2 ** (-passed / 200))
        np.testing.assert_allclose(r.right, 2 ** (-passed / 200))


def test_days_in_season_stay_whole_days() -> None:
    seen: list[int] = []
    move = offseason.shorter(lambda _, day: seen.append(day), 0.5)
    days = [0, 1, 132, 133, 134, 135, 270, 271, 272]  # breaks of 131 and 135 days
    for day in days:
        move(None, day)
    gaps, was = np.diff(seen), np.diff(days)
    np.testing.assert_array_equal(gaps[was == 1], 1)
    assert np.abs(gaps[was > 1] - np.array([65.5, 67.5])).max() <= 1 and sum(gaps) == 139


def test_a_process_with_another_clock_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fid.rp.sp.Mixed, "move", offseason.shorter(fid.rp.sp.Mixed.move, 0.5))
    with pytest.raises(RuntimeError, match="another pair"):
        offseason.one(("ratings", 300.0, 1.0, *[Path()] * 5))


def test_the_choosers_alone_pick_the_pull() -> None:
    row = {"side": "offense", "life": 300.0, "summer": 1.0, "thin": 0.0, "spread": 1.0}
    miss = {("choosers", 1.0): 0.5, ("choosers", 2.0): 0.4, ("others", 1.0): 0.1, ("others", 2.0): 0.9}  # fmt: skip
    rows = [{**row, "files": e, "who": w, "pull": p, "miss": m} for (w, p), m in miss.items() for e in fid.ERAS]  # fmt: skip
    got = offseason.best(pd.DataFrame(rows))
    assert got.pull.tolist() == [2.0] and got["miss structure others"].tolist() == [0.9]
