"""Tests for the LEBRON role-padded box prior (#316)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import numpy as np
import pytest

from bil.models.lebron import box_prior as bp

K = bp.K
J = len(bp.STATS)


def test_padding_formula() -> None:
    # S7: 40 made of 100 threes, padded with X = 242.61 toward 36%.
    rate = bp.padded_rates(np.array([40.0]), np.array([100.0]), np.array(242.61), np.array(0.36))
    assert rate[0] == pytest.approx((40 + 242.61 * 0.36) / 342.61)
    # No attempts: the padded rate is the mean.
    assert bp.padded_rates(np.array([0.0]), np.array([0.0]), np.array(5.0), np.array(0.3))[0] == 0.3


def test_archetype_mu_is_a_weighted_ratio_of_sums() -> None:
    num = np.array([[10.0], [30.0], [5.0]])
    den = np.array([[100.0], [100.0], [0.0]])
    member = np.zeros((3, K))
    member[0, 0], member[1, 0], member[1, 1], member[2, 2] = 1.0, 0.5, 0.5, 1.0
    mu = bp.archetype_mu(num, den, member)
    assert mu[0, 0] == pytest.approx((10 + 15) / (100 + 50))
    assert mu[1, 0] == pytest.approx(0.3)
    assert mu[3, 0] == pytest.approx(45 / 200)  # empty archetype: league rate


def test_rebuilt_points_and_classic_coefficients() -> None:
    rates = np.zeros((1, J))
    rates[0, bp.STATS.index("fg2a")] = 0.2
    rates[0, bp.STATS.index("fg2_pct")] = 0.5
    rates[0, bp.STATS.index("fg3a")] = 0.1
    rates[0, bp.STATS.index("fg3_pct")] = 0.4
    rates[0, bp.STATS.index("fta")] = 0.1
    rates[0, bp.STATS.index("ft_pct")] = 0.8
    inputs = bp.box_inputs(rates, np.array([1.0]), per36=10.0)
    assert inputs[0, bp.INPUTS.index("pts")] == pytest.approx((0.2 + 0.12 + 0.08) * 10)
    assert inputs[0, bp.INPUTS.index("gs2")] == 1.0
    off, dfn = bp.classic_box(np.zeros((1, len(bp.INPUTS))))
    assert (off[0], dfn[0]) == bp.BOX_PIPM_INTERCEPT
    one = np.zeros((1, len(bp.INPUTS)))
    one[0, bp.INPUTS.index("stl")] = 1.0
    off, dfn = bp.classic_box(one)
    assert off[0] == pytest.approx(-5.621 + 0.597) and dfn[0] == pytest.approx(-3.521 + 1.694)


def test_rest_of_season_x_tracks_signal_to_noise() -> None:
    """Less between-player spread (relative to noise) means more padding."""
    rng = np.random.default_rng(3)

    def fitted(spread: float) -> float:
        n_players, games, attempts = 300, 40, 5
        true = np.clip(0.36 + rng.normal(0, spread, n_players), 0.01, 0.99)
        made = rng.binomial(attempts, np.repeat(true, games)).astype(float)
        att = np.full(len(made), float(attempts))
        num = np.zeros((len(made), J))
        den = np.zeros((len(made), J))
        j = bp.STATS.index("fg3_pct")
        num[:, j], den[:, j] = made, att
        player = np.repeat(np.arange(n_players), games)
        season = bp.Season(
            year=2000,
            player=player,
            game=np.array([f"g{i}" for i in range(len(made))]),
            day=np.zeros(len(made), dtype="datetime64[D]"),
            team=np.array(["t"] * len(made)),
            minutes=np.ones(len(made)),
            poss=np.ones(len(made)),
            started=np.full(len(made), np.nan),
            counts=np.zeros((len(made), len(bp.COUNTS))),
            team_games={},
        )
        season.counts[:, bp.COUNTS.index("fg3m")] = made
        season.counts[:, bp.COUNTS.index("fg3a")] = att
        bn, bd, rn, rd = bp.cutoff_rows(season)
        member = np.zeros((len(made), K))
        member[:, 0] = 1.0
        mu = np.full((K, J), 0.36)
        return float(bp.fit_archetype_x([(bn, bd, rn, rd, member, mu)])[0, j])

    tight, wide = fitted(0.01), fitted(0.08)
    assert tight > wide
    # Beta-binomial optimum: X ≈ μ(1−μ)/τ² − 1 ≈ 35 for τ = 0.08.
    assert 15 < wide < 80


def test_cutoff_rows_split_before_and_rest() -> None:
    season = bp.Season(
        year=2000,
        player=np.array([1, 1, 1, 2]),
        game=np.array(["a", "b", "c", "a"]),
        day=np.zeros(4, dtype="datetime64[D]"),
        team=np.array(["t"] * 4),
        minutes=np.ones(4),
        poss=np.array([10.0, 20.0, 30.0, 5.0]),
        started=np.full(4, np.nan),
        counts=np.zeros((4, len(bp.COUNTS))),
        team_games={},
    )
    bn, bd, rn, rd = bp.cutoff_rows(season)
    j = bp.STATS.index("ast")  # denominator: possessions
    assert bd[:, j].tolist() == [0.0, 10.0, 30.0, 0.0]
    assert rd[:, j].tolist() == [60.0, 50.0, 30.0, 5.0]


def test_ridge_recovers_a_linear_rule() -> None:
    rng = np.random.default_rng(0)
    x = rng.normal(size=(200, len(bp.INPUTS)))
    cols = [bp.INPUTS.index(c) for c in bp.SIDE_INPUTS["def"]]
    truth = np.arange(1, len(cols) + 1, dtype=float)
    y = 0.5 + x[:, cols] @ truth
    model = bp.fit_ridge("def", x, y, np.ones(200), alpha=0.0)
    np.testing.assert_allclose(model.predict(x), y, atol=1e-8)


def test_origin_choice_never_reaches_forward() -> None:
    closes = {"extended@2008": 2007, "extended@2016": 2015, "contiguous@2019": 2018}
    assert bp._origin(closes, "extended", 2004) is None
    assert bp._origin(closes, "extended", 2012) == "extended@2008"
    assert bp._origin(closes, "extended", 2015) == "extended@2016"
    assert bp._origin(closes, "contiguous", 2017) is None


def test_centering_and_team_adjustment() -> None:
    values = np.array([1.0, 3.0, np.nan])
    weight = np.array([1.0, 3.0, 0.0])
    centered = bp._center(values, weight)
    assert float(np.nansum(centered * weight)) == pytest.approx(0.0)
    state = bp.State(
        num=np.zeros((2, J)),
        den=np.zeros((2, J)),
        poss=np.ones(2),
        gs=np.zeros(2),
        per36=1.0,
        member={},
        mu={},
        league_mu=np.zeros(J),
        x={},
        team_minutes=np.array([[30.0], [10.0]]),
        team_rating=np.array([[2.0, 0.0]]),
    )
    adjusted = bp._team_adjust(np.array([1.0, -1.0]), state, 0)
    implied = 5 * (adjusted * state.team_minutes[:, 0]).sum() / state.team_minutes.sum()
    assert implied == pytest.approx(2.0)


def _season(year: int, rows: list[tuple[int, str, date, float]]) -> bp.Season:
    counts = np.zeros((len(rows), len(bp.COUNTS)))
    counts[:, bp.COUNTS.index("ast")] = [r[3] for r in rows]
    games = sorted({(r[1], r[2]) for r in rows})
    return bp.Season(
        year=year,
        player=np.array([r[0] for r in rows], dtype=np.int64),
        game=np.array([r[1] for r in rows]),
        day=np.array([r[2] for r in rows], dtype="datetime64[D]"),
        team=np.array(["T1"] * len(rows)),
        minutes=np.full(len(rows), 30.0),
        poss=np.full(len(rows), 60.0),
        started=np.ones(len(rows)),
        counts=counts,
        team_games={
            "game": np.array([g for g, _ in games]),
            "day": np.array([d for _, d in games], dtype="datetime64[D]"),
            "team": np.array(["T1"] * len(games)),
            "pts": np.full(len(games), 100.0),
            "opp_pts": np.full(len(games), 95.0),
            "poss": np.full(len(games), 100.0),
        },
    )


def test_asof_rows_use_only_earlier_games() -> None:
    prev = _season(2009, [(1, "p1", date(2010, 1, 1), 4.0), (2, "p1", date(2010, 1, 1), 2.0)])
    rows = [
        (1, "g1", date(2011, 1, 1), 10.0),
        (2, "g1", date(2011, 1, 1), 0.0),
        (1, "g2", date(2011, 1, 3), 20.0),
        (2, "g2", date(2011, 1, 3), 0.0),
    ]
    uniform = {cfg: np.full(K, 1.0 / K) for cfg in bp.CONFIGS}
    members = {(p, g): uniform for p, g, _, _ in rows}
    x = {cfg: np.tile(bp.S7_X, (K, 1)) for cfg in bp.CONFIGS}
    first, _ = bp.asof_season(_season(2010, rows), prev, {1: uniform, 2: uniform}, members, x, None)
    later = [*rows, (1, "g3", date(2011, 1, 5), 99.0), (2, "g3", date(2011, 1, 5), 99.0)]
    members.update({(p, "g3"): uniform for p in (1, 2)})
    second, _ = bp.asof_season(
        _season(2010, later), prev, {1: uniform, 2: uniform}, members, x, None
    )
    assert first["poss_before"] == [0.0, 0.0, 60.0, 60.0]
    for name, values in first.items():
        np.testing.assert_array_equal(np.asarray(second[name][:4]), np.asarray(values))
    # The first game's prior is the prior-season-informed mean, not the game's own 10 assists.
    assert first["classic_ii_in_ast"][0] == first["classic_ii_in_ast"][1]
    assert first["classic_ii_in_ast"][2] > first["classic_ii_in_ast"][3]


def test_opening_day_is_centered_and_same_day_games_are_isolated() -> None:
    prev = _season(2009, [(1, "p1", date(2010, 1, 1), 4.0), (2, "p1", date(2010, 1, 1), 2.0)])
    rows = [
        (1, "g1", date(2011, 1, 1), 10.0),
        (2, "g2", date(2011, 1, 1), 0.0),  # another game, same date
        (1, "g3", date(2011, 1, 3), 5.0),
        (2, "g3", date(2011, 1, 3), 1.0),
    ]
    uniform = {cfg: np.full(K, 1.0 / K) for cfg in bp.CONFIGS}
    members = {(p, g): uniform for p, g, _, _ in rows}
    x = {cfg: np.tile(bp.S7_X, (K, 1)) for cfg in bp.CONFIGS}
    out, mus = bp.asof_season(_season(2010, rows), prev, {1: uniform, 2: uniform}, members, x, None)
    # Neither same-date game sees the other.
    assert out["poss_before"][:2] == [0.0, 0.0]
    # Opening day: centered with the previous season's possessions (60 each), not left raw.
    for col in ("classic_ii_off", "classic_ii_def"):
        assert np.mean(out[col][:2]) == pytest.approx(0.0, abs=1e-9)
        assert out[col][0] != out[col + "_raw"][0]
    assert any(m[2] == "league" and m[3] == -1 for m in mus)
    # A player who first appears later (or only in the playoffs) does not change opening day.
    # Player 4 played last season and returns only later this season.
    prev4 = _season(
        2009, [(p, "p1", date(2010, 1, 1), v) for p, v in ((1, 4.0), (2, 2.0), (4, 9.0))]
    )
    known = {1: uniform, 2: uniform, 4: uniform}
    base, _ = bp.asof_season(_season(2010, rows), prev4, known, members, x, None)
    later = [*rows, (4, "g4", date(2011, 1, 9), 7.0)]
    members[(4, "g4")] = uniform
    out2, _ = bp.asof_season(_season(2010, later), prev4, known, members, x, None)
    out = base
    for col in ("classic_ii_off", "classic_ii_def", "2026_ii_off"):
        np.testing.assert_array_equal(np.asarray(out2[col][:2]), np.asarray(out[col][:2]))


def test_harden_is_one_hot_at_the_first_maximum() -> None:
    np.testing.assert_array_equal(bp.harden(np.array([0.2, 0.5, 0.3])), [0.0, 1.0, 0.0])
    np.testing.assert_array_equal(bp.harden(np.array([0.4, 0.4, 0.2])), [1.0, 0.0, 0.0])


def test_ridge_with_penalty_and_uneven_weights_matches_closed_form() -> None:
    rng = np.random.default_rng(1)
    x = rng.normal(size=(120, len(bp.INPUTS)))
    cols = [bp.INPUTS.index(c) for c in bp.SIDE_INPUTS["off"]]
    y = 1.0 + x[:, cols] @ rng.normal(size=len(cols)) + rng.normal(size=120)
    w = rng.uniform(0.2, 5.0, size=120)
    model = bp.fit_ridge("off", x, y, w, alpha=25.0)
    # Independent closed form: weights normalized to mean 1, standardized inputs,
    # unpenalized intercept.
    wn = w / w.mean()
    mean = wn @ x[:, cols] / wn.sum()
    sd = np.sqrt(wn @ (x[:, cols] - mean) ** 2 / wn.sum())
    z = (x[:, cols] - mean) / sd
    ybar = float(wn @ y / wn.sum())
    beta = np.linalg.solve(
        z.T @ (wn[:, None] * z) + 25.0 * np.eye(len(cols)), z.T @ (wn * (y - ybar))
    )
    np.testing.assert_allclose(model.beta, beta, rtol=1e-10)
    assert model.intercept == pytest.approx(ybar)
    # Rescaling every weight leaves the fit unchanged; a larger penalty shrinks it.
    np.testing.assert_allclose(bp.fit_ridge("off", x, y, 7.0 * w, 25.0).beta, beta, rtol=1e-10)
    assert np.linalg.norm(bp.fit_ridge("off", x, y, w, 250.0).beta) < np.linalg.norm(beta)


def _state(poss: list[float]) -> bp.State:
    rng = np.random.default_rng(2)
    n = len(poss)
    den = rng.uniform(50, 200, size=(n, J))
    den[np.asarray(poss) <= 0] = 0.0
    member = {cfg: np.tile(np.eye(K)[0], (n, 1)) for cfg in bp.CONFIGS}
    return bp.State(
        num=den * rng.uniform(0.2, 0.6, size=(n, J)),
        den=den,
        poss=np.asarray(poss),
        gs=np.full(n, 0.5),
        per36=1.0,
        member=member,
        mu={cfg: np.full((K, J), 0.4) for cfg in bp.CONFIGS},
        league_mu=np.full(J, 0.4),
        x={cfg: np.tile(bp.S7_X, (K, 1)) for cfg in bp.CONFIGS},
        team_minutes=np.ones((n, 1)),
        team_rating=np.zeros((1, 2)),
    )


def test_evaluate_uses_fitted_models_and_padding_iv_leaves_unplayed_players_blank() -> None:
    state = _state([100.0, 300.0, 0.0])
    rng = np.random.default_rng(3)
    x = rng.normal(size=(50, len(bp.INPUTS)))
    models = {
        var: {side: bp.fit_ridge(side, x, rng.normal(size=50), np.ones(50), 1.0)
              for side in ("off", "def")}
        for var in bp.VARIANTS
    }  # fmt: skip
    cols, feats = bp.evaluate(state, models)
    for var in bp.VARIANTS:
        raw = models[var]["off"].predict(feats[("2026", var)])
        np.testing.assert_array_equal(cols[f"2026_{var}_off_raw"], raw)
        centered = cols[f"2026_{var}_off"]
        ok = np.isfinite(centered) & (state.poss > 0)
        assert float((centered[ok] * state.poss[ok]).sum()) == pytest.approx(0.0, abs=1e-9)
    # (iv) uses the player's own rates only: none at all for a player with no possessions.
    assert np.isnan(cols["classic_iv_off"][2]) and np.isnan(cols["2026_iv_def"][2])
    assert np.isfinite(cols["classic_ii_off"][2])  # padding fills the same player in (ii)
    # Without models, 2026 is blank and classic still evaluates.
    blank, _ = bp.evaluate(state, None)
    assert np.isnan(blank["2026_ii_off"]).all() and np.isfinite(blank["classic_ii_off"]).all()


def test_aligned_ridge_penalty_does_not_fade_with_more_rows() -> None:
    """#382: with weights summing to 1, duplicating every row leaves the fit unchanged."""
    rng = np.random.default_rng(3)
    x = rng.normal(size=(80, len(bp.INPUTS)))
    cols = [bp.INPUTS.index(c) for c in bp.SIDE_INPUTS["def"]]
    y = x[:, cols] @ rng.normal(size=len(cols)) + rng.normal(size=80)
    w = rng.uniform(0.5, 3.0, size=80)
    x2, y2, w2 = np.vstack([x, x]), np.r_[y, y], np.r_[w, w]
    once = bp.fit_ridge("def", x, y, w, 0.1, aligned=True)
    twice = bp.fit_ridge("def", x2, y2, w2, 0.1, aligned=True)
    np.testing.assert_allclose(once.beta, twice.beta, rtol=1e-10)
    # The reference normalization (mean 1) lets the same α shrink less as rows grow.
    ref_once, ref_twice = bp.fit_ridge("def", x, y, w, 10.0), bp.fit_ridge("def", x2, y2, w2, 10.0)
    assert np.linalg.norm(ref_twice.beta) > np.linalg.norm(ref_once.beta)
    assert 0.0 not in bp.ALIGNED_RIDGE_ALPHAS


def test_aligned_early_season_centering_and_pace_are_padded() -> None:
    """#382: day 2 is not centered on opening night's players alone, and per-36 is padded."""
    prev = _season(
        2009, [(p, "p1", date(2010, 1, 1), v) for p, v in ((1, 4.0), (2, 2.0), (3, 6.0))]
    )
    prev.minutes = prev.minutes * 2  # a slower previous season, so padded pace differs
    rows = [
        (1, "g1", date(2011, 1, 1), 10.0),
        (1, "g2", date(2011, 1, 2), 3.0),
        (2, "g2", date(2011, 1, 2), 1.0),
        (3, "g3", date(2011, 1, 2), 5.0),
    ]
    uniform = {cfg: np.full(K, 1.0 / K) for cfg in bp.CONFIGS}
    members = {(p, g): uniform for p, g, _, _ in rows}
    known = {p: uniform for p in (1, 2, 3)}
    x = {cfg: np.tile(bp.S7_X, (K, 1)) for cfg in bp.CONFIGS}
    ref, _ = bp.asof_season(_season(2010, rows), prev, known, members, x, None)
    out, _ = bp.asof_season(_season(2010, rows), prev, known, members, x, None, aligned=True)
    # Opening day (one player) is centered either way.
    assert out["classic_ii_off"][0] == pytest.approx(0.0, abs=1e-9)
    # Day 2: the reference weights only player 1's 60 possessions, so he alone sits at 0.
    # The aligned weights include the pseudo-possessions of all of today's players.
    day2 = slice(1, 4)
    assert ref["classic_ii_off"][1] == pytest.approx(0.0, abs=1e-9)
    assert out["classic_ii_off"][1] != pytest.approx(0.0, abs=1e-6)
    raw = np.asarray(out["classic_ii_off_raw"][day2])
    prior = np.array([60.0, 60.0, 60.0])  # each played 60 possessions last season
    weight = np.array([60.0, 0.0, 0.0]) + bp.CENTER_PAD_POSS * prior / prior.sum()
    np.testing.assert_allclose(
        np.asarray(out["classic_ii_off"][day2]), raw - (raw * weight).sum() / weight.sum()
    )
    # Opening night uses last season's pace either way; after it the aligned pace is padded.
    assert out["classic_ii_in_ast"][0] == pytest.approx(ref["classic_ii_in_ast"][0])
    assert out["classic_ii_in_ast"][1] != ref["classic_ii_in_ast"][1]


def test_aligned_offense_ridge_drops_rebuilt_points() -> None:
    """#382: ``pts`` is rebuilt from the shooting inputs, so the aligned offense fit omits it."""
    rng = np.random.default_rng(5)
    x = rng.normal(size=(60, len(bp.INPUTS)))
    y = rng.normal(size=60)
    w = np.ones(60)
    aligned = bp.fit_ridge("off", x, y, w, 0.01, aligned=True)
    assert bp.INPUTS.index("pts") not in aligned.columns
    assert [bp.INPUTS[c] for c in aligned.columns] == list(bp.ALIGNED_SIDE_INPUTS["off"])
    assert bp.INPUTS.index("pts") in bp.fit_ridge("off", x, y, w, 1.0).columns
    assert bp.ALIGNED_SIDE_INPUTS["def"] == bp.SIDE_INPUTS["def"]


def test_smoothed_offense_ridge_keeps_points_and_attempts_but_drops_percentages() -> None:
    """#392: the candidate offense ridge keeps ``pts`` (never dropped) and the attempts, drops
    the redundant shooting percentages, and keeps the reference mean-1 weights."""
    rng = np.random.default_rng(6)
    x = rng.normal(size=(60, len(bp.INPUTS)))
    y = rng.normal(size=60)
    w = rng.uniform(0.5, 2.0, size=60)
    fit = bp.fit_ridge("off", x, y, w, 1.0, smoothed=True)
    names = [bp.INPUTS[c] for c in fit.columns]
    assert names == list(bp.SMOOTHED_SIDE_INPUTS["off"])
    assert {"pts", "fg2a", "fg3a", "fta"} <= set(names)
    assert not any(n.endswith("_pct") for n in names)
    assert bp.SMOOTHED_SIDE_INPUTS["def"] == bp.SIDE_INPUTS["def"]
    # Mean-1 weights: rescaling the weights leaves the fit unchanged.
    np.testing.assert_allclose(
        fit.beta, bp.fit_ridge("off", x, y, 7.0 * w, 1.0, smoothed=True).beta, rtol=1e-10
    )
    with pytest.raises(ValueError, match="separate builds"):
        bp.run(Path("data"), Path("/nonexistent/out"), aligned=True, smoothed=True)
    with pytest.raises(ValueError, match="separate builds"):
        bp.run(Path("data"), Path("/nonexistent/out"), smoothed=True, smoothing_only=True)
