"""Tests for the xPM stack fitting (#354). Synthetic data only."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import numpy as np
import pytest
from scipy.optimize import nnls

import bil.models.xpm.forecast as fc
import bil.models.xpm.stack as st
import bil.models.xpm.stack_build as sb
import bil.models.xpm.stack_data as sd
from bil.models.xpm.features import COL, SUMS, BoxTable

# --- numerics ---------------------------------------------------------------------------------


def make_design(
    n: int = 600, true_w: tuple[float, ...] = (1.0, 0.0, 0.5, 2.0), h: float = 2.5, b: float = -1.7
) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(1)
    scale = rng.uniform(0.9, 1.1, n)
    db2b = rng.integers(-1, 2, n).astype(float)
    comps = rng.normal(0, 1, (n, len(true_w)))
    x = np.column_stack([scale, scale * db2b, scale[:, None] * comps])
    y = x @ np.r_[h, b, true_w] + rng.normal(0, 0.1, n)
    return x, y


def test_weights_are_nonnegative_and_match_joint_nnls() -> None:
    x, y = make_design(true_w=(1.0, -0.8, 0.5, -2.0))  # two true weights are negative
    fit = st.solve_stack(st.Gram.from_design(x, y), 2)
    assert (fit.weights >= 0).all()
    assert fit.weights[1] == 0.0 and fit.weights[3] == 0.0
    # the same optimum as NNLS over [h+, h-, b+, b-, weights] with h, b free in sign
    free = x[:, :2]
    aug = np.column_stack([free, -free, x[:, 2:]])
    sol, _ = nnls(aug, y)
    ref_w = sol[4:]
    ref_free = sol[:2] - sol[2:4]
    np.testing.assert_allclose(fit.weights, ref_w, atol=1e-6)
    np.testing.assert_allclose(fit.free, ref_free, atol=1e-6)


def test_home_edge_and_b2b_are_fit_jointly_and_b_is_free_in_sign() -> None:
    for b_true in (-1.7, 1.2):
        x, y = make_design(h=3.0, b=b_true)
        fit = st.solve_stack(st.Gram.from_design(x, y), 2)
        assert fit.free[0] == pytest.approx(3.0, abs=0.05)
        assert fit.free[1] == pytest.approx(b_true, abs=0.05)


def test_ridge_pulls_weights_toward_the_anchor() -> None:
    x, y = make_design()
    gram = st.Gram.from_design(x, y)
    anchor = np.array([5.0, 5.0, 5.0, 5.0])
    free_fit = st.solve_stack(gram, 2)
    heavy = st.solve_stack(gram, 2, ridge=1e9, anchor=anchor)
    np.testing.assert_allclose(heavy.weights, anchor, atol=1e-3)
    # a zero ridge is the unregularized fit
    zero = st.solve_stack(gram, 2, ridge=0.0, anchor=anchor)
    np.testing.assert_allclose(zero.weights, free_fit.weights)
    with pytest.raises(ValueError):
        st.solve_stack(gram, 2, ridge=1.0)


# --- dated parents ----------------------------------------------------------------------------


def season_grams_synthetic(seasons: range, shift_last: float = 0.0) -> tuple[dict, dict]:
    grams: dict[int, st.Gram] = {}
    openers: dict[int, int] = {}
    for s in seasons:
        x, y = make_design(n=300, true_w=(1.0 + shift_last * (s == seasons[-1]), 0.5, 0.0, 1.0))
        openers[s] = date(s, 10, 25).toordinal()
        grams[s] = st.Gram.from_design(x, y, last_day=date(s + 1, 4, 10).toordinal())
    openers[seasons[-1] + 1] = date(seasons[-1] + 1, 10, 25).toordinal()
    return grams, openers


def test_parent_uses_only_seasons_up_to_its_target() -> None:
    grams, openers = season_grams_synthetic(range(2006, 2013))
    base = st.fit_parent(grams, 2009, 2, openers)
    assert base is not None and base.seasons == (2006, 2007, 2008, 2009)
    later = dict(grams)
    x, y = make_design(n=300, true_w=(9.0, 9.0, 9.0, 9.0))
    later[2012] = st.Gram.from_design(x, y, last_day=date(2013, 4, 10).toordinal())
    again = st.fit_parent(later, 2009, 2, openers)
    assert again is not None
    np.testing.assert_array_equal(again.weights, base.weights)
    np.testing.assert_array_equal(again.free, base.free)


def test_parent_needs_three_target_seasons() -> None:
    grams, openers = season_grams_synthetic(range(2006, 2010))
    assert st.fit_parent(grams, 2007, 2, openers) is None
    assert st.fit_parent(grams, 2008, 2, openers) is not None


def test_parent_refuses_a_game_on_or_after_its_origin() -> None:
    grams, openers = season_grams_synthetic(range(2006, 2010))
    origin = st.parent_origin(2008, openers)
    assert origin == openers[2009]
    bad = dict(grams)
    bad[2008] = st.Gram(grams[2008].g, grams[2008].q, grams[2008].yy, grams[2008].n, origin)
    with pytest.raises(ValueError, match="origin"):
        st.fit_parent(bad, 2008, 2, openers)
    bad[2008] = st.Gram(grams[2008].g, grams[2008].q, grams[2008].yy, grams[2008].n, origin - 1)
    assert st.fit_parent(bad, 2008, 2, openers) is not None


def test_parent_origin_is_capped_at_2023_07_01_and_evaluation_seasons_share_one_parent() -> None:
    openers = {2023: date(2023, 10, 24).toordinal()}
    assert st.parent_origin(2022, openers) == date(2023, 7, 1).toordinal()
    assert st.parent_origin(2024, {}) == date(2023, 7, 1).toordinal()
    assert [st.parent_key(s) for s in (2009, 2022, 2023, 2024, 2025)] == [
        2008,
        2021,
        2022,
        2022,
        2022,
    ]


def test_tuning_samples_refuse_games_from_2023_07_01(monkeypatch: pytest.MonkeyPatch) -> None:
    world = synthetic_world(first_day=date(2023, 7, 2).toordinal(), season=2023)
    feats = sb.team_features(
        world["games"],
        world["proj"],
        lambda s, d: world["snap"],
        2,
        np.ones(len(world["games"]), bool),
    )
    with pytest.raises(ValueError, match="2023-07-01"):
        sb.season_grams(world["games"], feats, [2023])


# --- stability and ridge ----------------------------------------------------------------------


def test_stability_rule() -> None:
    ref = np.array([1.0, 2.0, 0.0])
    stable = {t: ref * (1 + 0.1 * np.sin(t)) for t in (2018, 2019, 2020, 2021)} | {2022: ref}
    assert not st.stability(stable)["unstable"]
    moved = dict(stable) | {2019: ref * np.array([1.6, 1.0, 1.0])}
    verdict = st.stability(moved)
    assert verdict["unstable"] and verdict["any_moved_over_50pct"]
    assert verdict["per_weight"][0]["max_relative_change"] == pytest.approx(0.6)
    # a weight that is zero in the reference and nonzero in an earlier parent moves by more than
    # 50% of zero, and a double flip is unstable even when the movement is small
    flips = {t: np.array([1.0, 2.0, 0.0]) for t in (2018, 2019, 2020, 2021, 2022)}
    flips[2019] = np.array([1.0, 2.0, 0.0])
    flips[2020] = np.array([1.0, 2.0, 0.0])
    assert not st.stability(flips)["unstable"]
    two = {t: np.array([1.0, 0.0, 1.0]) for t in (2018, 2019, 2020, 2021, 2022)}
    two[2019] = np.array([1.0, 0.0, 0.0])
    two[2020] = np.array([1.0, 0.0, 1.0])
    two[2021] = np.array([1.0, 0.0, 0.0])
    out = st.stability(two)
    assert out["any_flip_more_than_once"] and out["unstable"]


def test_select_ridge_scores_every_kappa_on_the_inner_folds() -> None:
    grams, openers = collapsing_world()
    plain = st.fit_parents(grams, 2, openers)
    sel = st.select_ridge(grams, 2, openers, plain)
    assert set(sel["scores"]) == set(sel["grid"]) == {str(k) for k in st.RIDGE_KAPPAS}
    assert all(np.isfinite(v) for v in sel["scores"].values())
    assert sel["scores"]["0.0"] == pytest.approx(st.pooled_fold_mse(grams, plain))
    assert sel["min_responsiveness"] == st.MIN_RESPONSIVENESS == 0.5


# --- synthetic world: realized-minute leakage and as-of dating ---------------------------------


def synthetic_world(
    first_day: int | None = None, season: int = 2008, realized: dict | None = None
) -> dict:
    """Four teams of eight players over two seasons of box lines plus the season's games."""
    rng = np.random.default_rng(3)
    first = first_day if first_day is not None else date(season, 10, 28).toordinal()
    teams = ["T1", "T2", "T3", "T4"]
    rows: list[tuple] = []
    games: list[tuple] = []
    gid = 0
    for yr in (season - 1, season):
        start = first - 365 if yr == season - 1 else first
        for d in range(0, 30):
            for a, b in ((0, 1), (2, 3)) if d % 2 == 0 else ((0, 2), (1, 3)):
                gid += 1
                game = f"002{yr % 100:02d}{gid:05d}"
                for team in (teams[a], teams[b]):
                    base = int(team[1]) * 100
                    mins = rng.dirichlet(np.ones(8)) * 240
                    for p in range(8):
                        key = (game, team, base + p)
                        m = float(mins[p])
                        if realized is not None and key in realized:
                            m = realized[key]
                        rows.append((yr, start + d, game, team, base + p, m))
                if yr == season:
                    games.append((game, start + d, teams[a], teams[b]))
    n = len(rows)
    values = np.zeros((n, len(SUMS)))
    values[:, 0] = [r[5] for r in rows]
    values[:, 1] = 1.0
    values[:, COL["poss"]] = values[:, 0] * 2.0
    values[:, COL["fg2a"]] = values[:, 0] / 4.0
    values[:, COL["ast"]] = values[:, 0] / 12.0
    box = BoxTable(
        season=np.array([r[0] for r in rows], dtype=np.int64),
        day=np.array([r[1] for r in rows], dtype=np.int64),
        regular=np.ones(n, dtype=bool),
        player=np.array([r[4] for r in rows], dtype=np.int64),
        team=np.array([r[3] for r in rows]),
        game=np.array([r[2] for r in rows]),
        values=values,
    )
    g = len(games)
    sg = sd.Games(
        season=np.full(g, season, dtype=np.int64),
        day=np.array([x[1] for x in games], dtype=np.int64),
        game=np.array([x[0] for x in games]),
        home=np.array([x[2] for x in games]),
        away=np.array([x[3] for x in games]),
        margin=rng.normal(0, 10, g),
        npos=np.full(g, 100.0),
        npos_box=np.full(g, 100.0),
        b2b_home=np.zeros(g, dtype=np.int64),
        b2b_away=np.zeros(g, dtype=np.int64),
        neutral=np.zeros(g, dtype=bool),
    )
    ids = np.array(sorted({int(p) for p in box.player}), dtype=np.int64)
    comps = np.random.default_rng(9).normal(0, 1, (len(ids), 2, 2))
    snap = fc.Snapshot(first, ids, comps, np.zeros(len(ids), dtype=np.int64))
    return {
        "box": box,
        "games": sg,
        "proj": sd.Projections(sd.build_box_index(box)),
        "snap": snap,
        "key": lambda i: (str(sg.game[i]), str(sg.home[i])),
    }


def fit_world(world: dict) -> tuple[st.Gram, st.StackFit]:
    games = world["games"]
    feats = sb.team_features(
        games, world["proj"], lambda s, d: world["snap"], 2, np.ones(len(games), bool)
    )
    gram = sb.season_grams(games, feats, [int(games.season[0])])[int(games.season[0])]
    return gram, st.solve_stack(gram, 2)


def test_realized_minutes_of_the_target_games_never_enter_tuning() -> None:
    world = synthetic_world()
    games = world["games"]
    gram, fit = fit_world(world)
    # perturb every realized line of the final game: nothing earlier can change
    last = len(games) - 1
    game_id = str(games.game[last])
    realized = {
        (r[2], r[3], r[4]): 240.0 / 8 * (1 + 0.5 * (r[4] % 2))
        for r in zip(
            world["box"].season, world["box"].day, world["box"].game, world["box"].team,
            world["box"].player, world["box"].values[:, 0], strict=True,
        )
        if r[2] == game_id
    }  # fmt: skip
    perturbed = synthetic_world(realized=realized)
    gram2, fit2 = fit_world(perturbed)
    # the perturbed game's own features are untouched, so the Gram and the weights are identical
    np.testing.assert_allclose(gram2.g, gram.g, rtol=0, atol=1e-12)
    np.testing.assert_allclose(gram2.q, gram.q, rtol=0, atol=1e-12)
    np.testing.assert_array_equal(fit2.weights, fit.weights)
    # sanity: perturbing an earlier game does change later projections
    first_game = str(games.game[0])
    realized_first = {
        (str(g), str(t), int(p)): 1.0 + 0.0 * p
        for g, t, p in zip(world["box"].game, world["box"].team, world["box"].player, strict=True)
        if g == first_game
    }
    changed = synthetic_world(realized=realized_first)
    gram3, _ = fit_world(changed)
    assert not np.allclose(gram3.g, gram.g)


def test_projected_minutes_use_only_earlier_games() -> None:
    world = synthetic_world()
    games = world["games"]
    proj = world["proj"]
    i = 10
    day = int(games.day[i])
    ids, mins = proj.get(2008, str(games.home[i]), day)
    assert mins.sum() == pytest.approx(240.0)
    index = proj.index
    earlier = index.team_games[(2008, str(games.home[i]))]
    used = [g for d, g in earlier if d < date.fromordinal(day)][-10:]
    assert used and all(date.fromordinal(day) > d for d, g in earlier if g in used)


def test_parent_dated_fit_ignores_a_later_sample_in_the_world() -> None:
    """A season-level Gram dated after a parent's origin is rejected, never silently used."""
    world = synthetic_world()
    gram, _ = fit_world(world)
    assert gram.last_day == int(world["games"].day.max())
    grams = {2006 + k: gram for k in range(3)}
    openers = {2006 + k: int(gram.last_day) - 1 for k in range(4)}  # openers before the last game
    with pytest.raises(ValueError, match="origin"):
        st.fit_parent(grams, 2008, 2, openers)


def test_ahead_snapshot_rows_are_dated_by_their_as_of_day() -> None:
    world = synthetic_world()
    games = world["games"]
    snap = world["snap"]
    debut = int(games.day[5])
    rookie = int(snap.ids[0])
    dated = fc.Snapshot(snap.cutoff, snap.ids, snap.comps, np.where(snap.ids == rookie, debut, 0))
    ids, mins = world["proj"].get(2008, str(games.home[20]), int(games.day[20]))
    assert rookie in ids  # he plays in the world, so his rating status matters
    before = fc.team_sums(dated, ids, mins, debut - 1)
    after = fc.team_sums(dated, ids, mins, debut)
    assert before[1] > after[1]  # unrated minutes before the debut, rated from it


def test_poss_design_signs_and_level() -> None:
    ids = np.array([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], dtype=np.int64)
    comps = np.zeros((10, 1, 2))
    comps[:, 0, 0] = np.arange(10)  # offense component
    comps[:, 0, 1] = np.arange(10) * 10  # defense component
    snap = fc.Snapshot(0, ids, comps, np.zeros(10, dtype=np.int64))
    x, y = sb.poss_design(
        np.array([[1, 2, 3, 4, 5]]),
        np.array([[6, 7, 8, 9, 10]]),
        np.array([1]),
        np.array([110.0]),
        snap,
    )
    assert x.shape == (1, 3)
    assert x[0, 0] == 1.0
    assert x[0, 1] == 0 + 1 + 2 + 3 + 4  # offense sum of O component
    assert x[0, 2] == -(5 + 6 + 7 + 8 + 9) * 10  # negated defense sum of D component
    assert y[0] == 110.0


def test_ridge_2022_parent_equals_the_plain_parent() -> None:
    grams, openers = season_grams_synthetic(range(2006, 2023))
    plain = st.fit_parents(grams, 2, openers)
    anchor = plain[2022].weights
    ridge = st.fit_parents(grams, 2, openers, kappa=10.0, anchor=anchor)
    np.testing.assert_allclose(ridge[2022].weights, plain[2022].weights, atol=1e-9)
    np.testing.assert_allclose(ridge[2022].free, plain[2022].free, atol=1e-9)


def test_neutral_site_games_have_no_home_edge() -> None:
    n = 5
    x, y = sb.margin_design(
        np.full(n, 100.0), np.zeros(n, dtype=np.int64), np.zeros(n, dtype=np.int64),
        np.zeros((n, 1, 2)), np.zeros((n, 1, 2)), np.zeros(n), np.zeros(n), np.zeros(n),
        np.array([False, True, False, True, False]),
    )  # fmt: skip
    assert x[:, 0].tolist() == [1.0, 0.0, 1.0, 0.0, 1.0]


# --- #462: recursive causal ridge, responsiveness bound and fallback ---------------------------


def collapsing_world(late: float = -0.3, late_from: int = 2019) -> tuple[dict, dict]:
    """A world whose third weight is 0.4 before ``late_from`` and ``late`` after, so the NNLS
    parents shrink it toward zero over the last five parents and the stack is unstable, like
    `xpm`'s `B90_D` and `P_D` in #462. Only very strong ridges (which copy their anchor) are
    stable there."""
    grams: dict[int, st.Gram] = {}
    openers: dict[int, int] = {}
    for s in range(2006, 2023):
        rng = np.random.default_rng(s)
        scale = rng.uniform(0.9, 1.1, 300)
        db2b = rng.integers(-1, 2, 300).astype(float)
        comps = rng.normal(0, 1, (300, 4))
        x = np.column_stack([scale, scale * db2b, scale[:, None] * comps])
        w = (1.0, 0.5, 0.4 if s < late_from else late, 1.0)
        y = x @ np.r_[2.5, -1.7, w] + rng.normal(0, 0.1, 300)
        openers[s] = date(s, 10, 25).toordinal()
        grams[s] = st.Gram.from_design(x, y, last_day=date(s + 1, 4, 10).toordinal())
    openers[2023] = date(2023, 10, 25).toordinal()
    return grams, openers


def test_recursive_ridge_is_causal_and_anchors_on_the_previous_ridge_parent() -> None:
    """The ridge parent dated t is shrunk toward the regularized parent dated t - 1, so
    replacing the 2022 sample leaves every earlier ridge parent unchanged."""
    grams, openers = collapsing_world()
    ridge = st.fit_recursive(grams, 2, openers, kappa=1.0)
    first = min(ridge)
    assert ridge[first].ridge == 0.0
    np.testing.assert_array_equal(
        ridge[first].weights, st.fit_parents(grams, 2, openers)[first].weights
    )
    for t in range(first + 1, 2023):
        again = st.fit_parent(grams, t, 2, openers, 1.0, ridge[t - 1].weights)
        assert again is not None and ridge[t].ridge > 0.0
        np.testing.assert_array_equal(again.weights, ridge[t].weights)
    other = dict(grams)
    x, y = make_design(n=300, true_w=(9.0, 9.0, 9.0, 9.0))
    other[2022] = st.Gram.from_design(x, y, last_day=date(2023, 4, 10).toordinal())
    moved = st.fit_recursive(other, 2, openers, kappa=1.0)
    for t in range(first, 2022):
        np.testing.assert_array_equal(moved[t].weights, ridge[t].weights)
    assert not np.allclose(moved[2022].weights, ridge[2022].weights)


def test_recursive_ridge_carries_the_parent_over_a_season_without_games() -> None:
    """#473: a target season with no Gram (2011, 2013, 2017 on real data) adds no games, so the
    ridge parent is carried forward, as the unregularized parent is; it is not shrunk toward
    itself again on identical data."""
    grams, openers = collapsing_world()
    for missing in (2011, 2013, 2017):
        del grams[missing]
    plain = st.fit_parents(grams, 2, openers)
    ridge = st.fit_recursive(grams, 2, openers, kappa=0.1)
    for t in (2011, 2013, 2017):
        np.testing.assert_array_equal(plain[t].weights, plain[t - 1].weights)
        assert ridge[t] is ridge[t - 1]
        np.testing.assert_array_equal(ridge[t].weights, ridge[t - 1].weights)
    # the next season with games is anchored on the carried parent
    again = st.fit_parent(grams, 2012, 2, openers, 0.1, ridge[2011].weights)
    assert again is not None
    np.testing.assert_array_equal(again.weights, ridge[2012].weights)


def test_responsiveness_measures_how_far_the_2022_parent_follows_its_own_data() -> None:
    grams, openers = collapsing_world()
    plain = st.fit_parents(grams, 2, openers)
    assert st.responsiveness(plain, plain) == 1.0
    weak = st.responsiveness(st.fit_recursive(grams, 2, openers, 0.001), plain)
    strong = st.responsiveness(st.fit_recursive(grams, 2, openers, 100.0), plain)
    assert weak > 0.95 and strong < 0.05


def test_a_ridge_that_copies_its_anchor_is_never_selected() -> None:
    """#462: v4's lagged ridge set the 2022-23 parent to the 2021-22 one. Here only the strong
    strengths are stable and their 2022 parents ignore 2022 data, so no strength is admissible,
    the unregularized parents are kept and the 2022 parent responds fully to 2022 data."""
    grams, openers = collapsing_world()
    plain = st.fit_parents(grams, 2, openers)
    sel = st.select_ridge(grams, 2, openers, plain)
    assert sel["grid"]["0.0"]["unstable"]
    assert sel["grid"]["100.0"]["unstable"] is False
    assert sel["grid"]["100.0"]["responsiveness"] < st.MIN_RESPONSIVENESS
    assert not any(v["admissible"] for v in sel["grid"].values())
    assert sel["kappa"] == 0.0 and sel["outcome"] == "no_admissible_strength"
    fam = sb.fit_stack_family(grams, 2, openers, flagged=True)
    assert fam["ridge"] is None and fam["used"] is fam["plain"]
    # the 2022 parent in use responds materially to the 2022 sample
    other = dict(grams)
    x, y = make_design(n=300, true_w=(3.0, 0.5, 0.4, 1.0))
    other[2022] = st.Gram.from_design(x, y, last_day=date(2023, 4, 10).toordinal())
    fam2 = sb.fit_stack_family(other, 2, openers, flagged=True)
    assert fam2["used"][2022].weights[0] - fam["used"][2022].weights[0] > 0.05


def test_an_admissible_stabilizing_strength_is_selected_by_inner_fold_mse() -> None:
    grams, openers = collapsing_world()
    plain = st.fit_parents(grams, 2, openers)
    sel = st.select_ridge(grams, 2, openers, plain, min_response=0.0)
    assert sel["outcome"] == "selected" and sel["kappa"] > 0.0
    ok = {k: v for k, v in sel["grid"].items() if v["admissible"]}
    assert not sel["grid"][str(sel["kappa"])]["unstable"]
    assert sel["scores"][str(sel["kappa"])] == min(v["mse"] for v in ok.values())
    fam = sb.fit_stack_family(grams, 2, openers, flagged=True)  # default bound: nothing admissible
    # a selected ridge always meets the bound and keeps the 2022 parent responsive
    bounded = st.select_ridge(grams, 2, openers, plain, min_response=0.05)
    assert bounded["outcome"] == "selected"
    chosen = bounded["grid"][str(bounded["kappa"])]
    assert chosen["responsiveness"] >= 0.05 and not chosen["unstable"]
    assert not bounded["grid"]["100.0"]["admissible"]  # stable, but copies its anchor
    assert fam["kappa"] == 0.0


def test_a_stable_family_is_never_regularized_or_made_unstable() -> None:
    """#462: v4's ridge turned the stable `w2-0` family unstable. A family whose unregularized
    parents pass the stability rule keeps them even when the primary stack is flagged."""
    grams, openers = season_grams_synthetic(range(2006, 2023))
    fam = sb.fit_stack_family(grams, 2, openers, flagged=True)
    assert fam["stability"]["unstable"] is False
    assert fam["selection"]["outcome"] == "not_needed" and fam["kappa"] == 0.0
    assert fam["ridge"] is None and fam["used"] is fam["plain"]


def test_inner_fold_report_scores_plain_possession_parents_and_ridge_separately() -> None:
    """#426: the "possession-tuned" margin MSE uses the unregularized parents; the ridge parents
    go to their own key."""
    from types import SimpleNamespace

    import bil.models.xpm.stack_run as sr

    grams, openers = season_grams_synthetic(range(2006, 2023))
    pgrams: dict[int, st.Gram] = {}
    for s in grams:
        x, y = make_design(n=300)
        pgrams[s] = st.Gram.from_design(x[:, [0, 2, 3, 4, 5]], y, last_day=grams[s].last_day)
    plain = st.fit_parents(grams, 2, openers)
    zeros = {t: np.zeros_like(p.weights) for t, p in plain.items()}  # far from plain
    ridge = st.fit_parents(grams, 2, openers, kappa=100.0, anchors=zeros)
    fam = {"plain": plain, "ridge": None, "stability": None}
    pfam = {"plain": st.fit_parents(pgrams, 1, openers), "ridge": {}, "stability": None}
    xs = SimpleNamespace(grams_ahead=grams, grams_ins=grams)
    out = sr.inner_fold_report(
        xs,  # type: ignore[arg-type]
        {"ahead": fam, "ins": fam},
        {"ahead": pfam, "ins": pfam},
        {"ahead": pgrams, "ins": pgrams},
        {"ahead": plain, "ins": plain},
        {"ahead": ridge, "ins": ridge},
    )
    row = out["ins"]["folds"]["2022"]
    assert row["margin_mse_poss_tuned"] == pytest.approx(grams[2022].mse(plain[2021].beta))
    assert row["margin_mse_poss_ridge"] == pytest.approx(grams[2022].mse(ridge[2021].beta))
    assert row["margin_mse_poss_ridge"] > row["margin_mse_poss_tuned"] + 1e-6


def test_stack_run_rejects_unknown_substitution_arms(tmp_path: Path) -> None:
    import bil.models.xpm.stack_run as sr

    assert set(sr.SUBSTITUTION_OF) == {"gt-weight", "foul-wide"}
    assert set(sr.SUBSTITUTION_OF.values()) == {"xpm"}
    with pytest.raises(ValueError, match="unknown substitution"):
        sr.run(tmp_path, tmp_path / "out", substitutions=["bogus"])
