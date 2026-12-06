"""Tests for the LEBRON v2 prior-informed luck-adjusted RAPM (#317, #381, #392)."""

from __future__ import annotations

from datetime import date

import numpy as np
import pytest

from bil.models.lebron import rapm
from bil.models.rapm.multiseason import build_matrix, fit_players

START = date(2020, 10, 20).toordinal()


def _rows(
    n_days: int,
    per_day: int = 40,
    seed: int = 0,
    start: int = START,
    season: int = 2020,
    copies: int = 1,
) -> rapm.Rows:
    """Random lineups of ten from a pool of twelve players."""
    rng = np.random.default_rng(seed)
    n = n_days * per_day
    day = np.repeat(np.arange(start, start + n_days), per_day).astype(np.int64)
    # Draw row by row, so a longer history extends a shorter one with identical earlier rows.
    draws = np.empty((n, 10), dtype=np.int64)
    noise = np.empty(n)
    for i in range(n):
        draws[i] = rng.permutation(np.arange(1, 13))[:10]
        noise[i] = rng.normal(0, 30)
    offense, defense = np.sort(draws[:, :5], axis=1), np.sort(draws[:, 5:], axis=1)
    strength = {p: 0.0 for p in range(1, 13)}
    strength[2], strength[11] = 4.0, -3.0
    mean = np.array([sum(strength[p] for p in o) for o in offense])
    points = 100.0 + mean + noise
    rep = np.tile(np.arange(n), copies)  # each possession `copies` times
    y = {f"{t}:{c}": points[rep].copy() for t in rapm.TARGETS for c in ("season", "asof")}
    return rapm.Rows(
        season=np.full(n * copies, season, dtype=np.int64),
        day=day[rep],
        y=y,
        design=build_matrix(offense[rep], defense[rep]),
    )


def _keyed(rows: rapm.Rows, playoff: np.ndarray | None = None) -> rapm.KeyedRows:
    n = rows.day.size
    return rapm.KeyedRows(
        rows=rows,
        game_id=np.array([f"g{d}-{i % 4}" for i, d in enumerate(rows.day)]),
        seq=np.arange(n, dtype=np.int64),
        playoff=np.zeros(n, dtype=bool) if playoff is None else playoff,
    )


def _priors(
    rows: rapm.Rows, last_day: int, season: int = 2020, start: int = START
) -> rapm.BoxPriors:
    """Descriptive 0.5 for the previous season; as-of rows every day from ``start``."""
    table = object.__new__(rapm.BoxPriors)
    ids = np.array(rows.design.player_ids, dtype=np.int64)
    m = ids.size
    columns = [c for config in rapm.CONFIGS for c in rapm.prior_columns(config)]
    table.size = m
    table.desc_season = np.full(m, season - 1, dtype=np.int64)
    table.desc_pos = np.arange(m, dtype=np.int64)
    table.desc = {c: np.full(m, 0.5) for c in columns}
    days = np.arange(start, last_day + 1)
    table.season = np.full(days.size * m, season, dtype=np.int64)
    table.day = np.repeat(days, m).astype(np.int64)
    table.pos = np.tile(np.arange(m, dtype=np.int64), days.size)
    table.player_id = np.tile(ids, days.size)
    table.game_id = np.repeat([f"g{d}" for d in days], m)
    drift = 0.01 * np.repeat(days - start, m)
    table.values = {c: np.tile(np.linspace(-1, 1, m), days.size) + drift for c in columns}
    table._base = {}
    return table


def _prior(m: int) -> tuple[np.ndarray, np.ndarray]:
    return np.linspace(-1.5, 1.5, m), np.linspace(1.0, -1.0, m)


# --- Solver -----------------------------------------------------------------------------------


def test_huge_penalty_returns_the_prior_and_offsets_are_signed() -> None:
    rows = _rows(5)
    index = np.arange(len(rows.day), dtype=np.int64)
    po, pd = _prior(rows.design.size)
    fit = rapm.fit_window(
        rows, index, np.ones(index.size), "none:season", po, pd, 1e12, penalty="fixed"
    )
    np.testing.assert_allclose(fit.offense, po, atol=1e-5)
    np.testing.assert_allclose(fit.defense, pd, atol=1e-5)
    # Offsets: +offense prior, −defense prior.
    pred = rapm.predict_rows(rows, index[:1], po, pd, 0.0)
    o, d = rows.design.players[0].indices[:5], rows.design.players[0].indices[5:]
    assert pred[0] == pytest.approx(po[o].sum() - pd[d - rows.design.size].sum())


def test_cholesky_solve_matches_the_independent_reference_ridge() -> None:
    rows = _rows(20, seed=2)
    index = np.flatnonzero(rows.day < START + 15).astype(np.int64)
    weights = 0.5 ** ((START + 15 - rows.day[index]) / 30.0)
    po, pd = _prior(rows.design.size)
    normal = rapm.Normal(rows, index, weights)
    for alpha in (5.0, 300.0):
        fits = rapm.fit_targets(rows, normal, ["shooter:asof", "team:asof"], po, pd, alpha)
        offset = rows.design.players[index] @ np.concatenate([po, pd])
        for target, fit in fits.items():
            ref = fit_players(
                rows.design, index, rows.y[target][index] - offset, weights, alpha, alpha
            )
            m = rows.design.size
            np.testing.assert_allclose(fit.offense, po + ref.effects[:m], atol=1e-6)
            np.testing.assert_allclose(fit.defense, pd + ref.effects[m:], atol=1e-6)
            assert fit.intercept == pytest.approx(ref.intercept, abs=1e-6)


def test_fit_recovers_signal_and_centering_is_weighted() -> None:
    rows = _rows(60)
    index = np.arange(len(rows.day), dtype=np.int64)
    zero = np.zeros(rows.design.size)
    fit = rapm.fit_window(
        rows, index, np.ones(index.size), "none:season", zero, zero, 1.0, penalty="fixed"
    )
    ids = list(rows.design.player_ids)
    o = rapm.centered(fit.offense, fit.off_weight)
    assert o[ids.index(2)] > 1.5 and o[ids.index(11)] < -1.0
    assert float((o * fit.off_weight).sum()) == pytest.approx(0.0, abs=1e-8)
    assert fit.league_mean == pytest.approx(float(rows.y["none:season"].mean()))


def test_scaled_penalty_is_lambda_times_half_the_weight_and_names_are_checked() -> None:
    rows = _rows(12, seed=2)
    index = np.arange(rows.day.size, dtype=np.int64)
    weights = np.ones(index.size)
    po, pd = _prior(rows.design.size)
    scaled = rapm.fit_window(rows, index, weights, "shooter:asof", po, pd, 0.2, penalty="scaled")
    same = rapm.fit_window(
        rows, index, weights, "shooter:asof", po, pd, 0.2 * index.size / 2, penalty="fixed"
    )
    np.testing.assert_allclose(scaled.offense, same.offense, atol=1e-9)
    assert rapm.penalty_alpha("scaled:0.1", 3000.0) == pytest.approx(150.0)
    assert rapm.penalty_alpha("fixed:3000", 1.0) == 3000.0
    with pytest.raises(ValueError, match="unknown penalty"):
        rapm.fit_window(rows, index, weights, "shooter:asof", po, pd, 1.0, penalty="other")
    with pytest.raises(ValueError, match="positive"):
        rapm.Normal(rows, index, weights).solve({"y": rows.y["none:asof"][index]}, 0.0)


def test_fixed_alpha_lets_more_data_move_the_prior_and_scaled_alpha_does_not() -> None:
    once, twice = _rows(10, seed=1), _rows(10, seed=1, copies=2)
    po, pd = _prior(once.design.size)

    def movement(rows: rapm.Rows, penalty: str) -> float:
        index = np.arange(rows.day.size, dtype=np.int64)
        normal = rapm.Normal(rows, index, np.ones(index.size))
        m = rows.design.size
        alpha = rapm.penalty_alpha(penalty, normal.sumw)
        fits = rapm.fit_targets(rows, normal, ["none:asof"], po, pd, alpha)
        o = rapm.centered(fits["none:asof"].offense, normal.exposure[:m])
        d = rapm.centered(fits["none:asof"].defense, normal.exposure[m:])
        prior = rapm.centered(po, normal.exposure[:m]) + rapm.centered(pd, normal.exposure[m:])
        return float(np.abs(o + d - prior).max())

    assert movement(twice, "fixed:500") > 1.2 * movement(once, "fixed:500")
    assert movement(twice, "scaled:0.1") == pytest.approx(movement(once, "scaled:0.1"))


def test_empty_window_returns_the_prior() -> None:
    rows = _rows(3)
    po, pd = _prior(rows.design.size)
    normal = rapm.Normal(rows, np.zeros(0, dtype=np.int64), np.zeros(0))
    fit = rapm.fit_targets(rows, normal, ["none:asof"], po, pd, 100.0)["none:asof"]
    np.testing.assert_array_equal(fit.offense, po)
    assert np.isnan(fit.league_mean)


# --- Windows, level, priors -------------------------------------------------------------------


def test_decay_window_is_strictly_before_the_cutoff() -> None:
    rows = _rows(5)
    index, weights = rapm.decay(rows, START + 3, 365.0)
    assert set(rows.day[index].tolist()) == {START, START + 1, START + 2}
    assert weights[0] == pytest.approx(0.5 ** (3 / 365))
    late = START + rapm.WINDOW_DAYS + 1
    index, _ = rapm.decay(rows, late, None)
    assert rows.day[index].min() >= late - rapm.WINDOW_DAYS


def test_recent_level_is_a_decayed_mean_across_seasons() -> None:
    rows = _rows(10, per_day=5)
    rows.season[rows.day >= START + 5] = 2021
    cutoff = START + 5
    index = rapm.season_window(rows, 2021, cutoff)  # empty: first day of 2021
    early = rows.day < cutoff
    w = 0.5 ** ((cutoff - rows.day[early]) / 30.0)
    expected = float(np.average(rows.y["none:asof"][early], weights=w))
    assert rapm.level(rows, "recent:30", index, np.ones(0), cutoff) == pytest.approx(expected)
    # The v1 level of an empty window falls back to a decayed 365-day mean.
    w = 0.5 ** ((cutoff - rows.day[early]) / 365.0)
    fallback = float(np.average(rows.y["none:asof"][early], weights=w))
    assert rapm.level(rows, "window", index, np.ones(0), cutoff) == pytest.approx(fallback)


def test_box_priors_take_the_latest_row_on_or_before_the_cutoff() -> None:
    rows = _rows(4)
    table = _priors(rows, START + 3)
    off, known = table.at(START + 2, 2020, "classic_ii_off")
    np.testing.assert_allclose(off, np.linspace(-1, 1, rows.design.size) + 0.02)
    assert known.all()
    # Before the season's first as-of row: the earlier season's descriptive prior.
    off, _ = table.at(START - 1, 2020, "classic_ii_off")
    np.testing.assert_allclose(off, 0.5)
    # A missing (NaN) as-of value falls back to the previous non-missing one.
    table.values["classic_ii_off"][table.day == START + 2] = np.nan
    off, _ = table.at(START + 2, 2020, "classic_ii_off")
    np.testing.assert_allclose(off, np.linspace(-1, 1, rows.design.size) + 0.01)
    # Descriptive values: the season's own, and the latest before a season.
    own, have = table.descriptive(2019, "2026_ii_def")
    assert have.all() and np.allclose(own, 0.5)
    _, none = table.descriptive(2020, "2026_ii_def")
    assert not none.any()


# --- Development folds and selection ----------------------------------------------------------


def test_holdouts_score_each_regular_season_possession_once_after_its_cutoff() -> None:
    rows = _rows(60, per_day=10)
    playoff = rows.day >= START + 50
    cuts = rapm.cutoffs(rows, 2020)
    assert cuts[: len(rapm.EARLY_DAYS)] == [START + k for k in rapm.EARLY_DAYS]
    late = cuts[len(rapm.EARLY_DAYS) - 1 :]  # from day 14 on
    assert all(b - a == rapm.STEP_DAYS for a, b in zip(late, late[1:], strict=False))
    held = rapm.holdouts(rows, playoff, 2020)
    scored = np.concatenate([h for _, h in held])
    assert np.array_equal(np.sort(scored), np.flatnonzero(~playoff))
    for cutoff, hold in held:
        assert rows.day[hold].min() >= cutoff
        assert rapm.season_window(rows, 2020, cutoff).size == int((rows.day < cutoff).sum())


def test_holdouts_stop_at_the_development_cutoff() -> None:
    rows = _rows(30, per_day=5)
    rows.day = rows.day - START + rapm.DEV_END.toordinal() - 10
    held = rapm.holdouts(rows, np.zeros(rows.day.size, dtype=bool), 2020)
    assert all(int(rows.day[h].max()) < rapm.DEV_END.toordinal() for _, h in held)


def _two_seasons(extra: bool = False) -> rapm.Rows:
    warm = _rows(20, per_day=12, seed=6, start=date(2020, 3, 1).toordinal(), season=2019)
    first = _rows(60, per_day=12, seed=7, start=date(2020, 12, 22).toordinal(), season=2020)
    second = _rows(60, per_day=12, seed=8, start=date(2021, 10, 19).toordinal(), season=2021)
    parts = [warm, first, second]
    if extra:  # rows on and after 2023-07-01 must not change the selection
        parts.append(
            _rows(20, per_day=12, seed=9, start=date(2023, 10, 24).toordinal(), season=2023)
        )
    offense, defense = [], []
    for r in parts:
        cols = r.design.players.indices.reshape(-1, 10)
        ids = np.array(r.design.player_ids)
        offense.append(ids[cols[:, :5]])
        defense.append(ids[cols[:, 5:] - r.design.size])
    return rapm.Rows(
        season=np.concatenate([r.season for r in parts]),
        day=np.concatenate([r.day for r in parts]),
        y={k: np.concatenate([r.y[k] for r in parts]) for k in warm.y},
        design=build_matrix(np.concatenate(offense), np.concatenate(defense)),
    )


def test_select_chooses_on_selection_seasons_and_ignores_later_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(rapm, "SELECT", {"classic": (2020,), "2026": (2020,)})
    monkeypatch.setattr(rapm, "TEST", (2021,))
    monkeypatch.setattr(rapm, "FIXED_ALPHAS", (30.0, 300.0, 3000.0))
    results = []
    for extra in (False, True):
        rows = _two_seasons(extra)
        priors = _priors(rows, date(2022, 1, 1).toordinal(), season=2021, start=START)
        results.append(rapm.select(_keyed(rows), priors, log=False))
    first, second = results
    for config in rapm.CONFIGS:
        a, b = first["configs"][config], second["configs"][config]
        assert a["alpha"] in rapm.FIXED_ALPHAS and a["level"] in rapm.LEVELS
        assert a["select_mse"] == b["select_mse"]
        assert a["gate_v2_minus_v1"] == b["gate_v2_minus_v1"]
        assert a["possessions"]["test"] + a["possessions"]["development"] > 0
        assert set(a["v2_minus_without"]) == {"fixed_alpha", "recent_level", "modelrow_phat"}
    assert first["gate"]["passed"] == second["gate"]["passed"]
    assert len(first["gate"]["required"]) == 6


# --- Outputs ----------------------------------------------------------------------------------


ALPHAS = {"classic": 50.0, "2026": 50.0}
LEVELS = {"classic": "recent:30", "2026": "recent:90"}


def test_asof_uses_only_earlier_rows_and_is_append_invariant() -> None:
    short = _rows(6)
    first = rapm.asof_season(short, _priors(short, START + 5), 2020, ALPHAS, LEVELS)
    longer = _rows(9)
    second = rapm.asof_season(longer, _priors(longer, START + 8), 2020, ALPHAS, LEVELS)
    n = len(first["player_id"])
    assert len(second["player_id"]) > n
    for name, values in first.items():
        np.testing.assert_array_equal(np.asarray(second[name][:n]), np.asarray(values), name)
    # Opening day has no earlier rows: the published rating is the (pre-game) prior.
    opening = [i for i, d in enumerate(first["game_date"]) if d == date.fromordinal(START)]
    for i in opening:
        assert first["classic_A_off"][i] == first["classic_prior_off"][i]
        assert first["classic_A_off"][i] == first["classic_prior_centered_off"][i]
        assert first["2026_N_def"][i] == first["2026_prior_def"][i]
    assert first["classic_window_poss"][opening[0]] == 0.0
    later = [i for i, d in enumerate(first["game_date"]) if d == date.fromordinal(START + 2)]
    assert first["classic_window_poss"][later[1]] > 0.0
    # The level is the recent decayed mean of earlier rows.
    i = later[0]
    early = short.day < START + 2
    w = 0.5 ** ((START + 2 - short.day[early]) / 30.0)
    expected = float(np.average(short.y["none:asof"][early], weights=w))
    assert first["classic_level"][i] == pytest.approx(expected)


def test_descriptive_sides_are_centered_on_season_possessions() -> None:
    rows = _rows(20)
    out = rapm.descriptive(rows, _priors(rows, START + 19), ALPHAS)
    weight = {s: np.asarray(out[f"poss_{s}"]) for s in ("off", "def")}
    for config in rapm.CONFIGS:
        for var in rapm.VARIANTS:
            for side in ("off", "def"):
                values = np.asarray(out[f"{config}_{var}_{side}"])
                assert float((values * weight[side]).sum()) == pytest.approx(0.0, abs=1e-6)


def test_variant_a_takes_offense_from_model_row_and_defense_from_team() -> None:
    rows = _rows(40, per_day=60, seed=3)
    rng = np.random.default_rng(4)
    design = rows.design
    ids = list(design.player_ids)
    m = design.size
    players = design.players.toarray()
    on_def_11 = players[:, m + ids.index(11)] != 0
    on_off_2 = players[:, ids.index(2)] != 0
    noise = rng.normal(0, 20, size=len(rows.day))
    modelrow = 100.0 + 6.0 * on_off_2 + noise  # offense signal only
    team = 100.0 - 6.0 * on_def_11 + noise  # defense signal only: 11 allows 6 fewer
    for clock in ("season", "asof"):
        for t in rapm.TARGETS:
            rows.y[f"{t}:{clock}"] = 100.0 + noise
        rows.y[f"modelrow:{clock}"] = modelrow
        rows.y[f"team:{clock}"] = team
    out = rapm.descriptive(rows, _priors(rows, START + 39), {"classic": 1.0, "2026": 1.0})
    pid = np.asarray(out["player_id"])
    i2, i11 = int(np.flatnonzero(pid == 2)[0]), int(np.flatnonzero(pid == 11)[0])
    a_off, a_def = np.asarray(out["classic_A_off"]), np.asarray(out["classic_A_def"])
    b_def = np.asarray(out["classic_B_def"])  # defense from the model-row fit
    v1_off = np.asarray(out["classic_A_v1_off"])  # offense from the box-p̂ shooter target
    assert a_off[i2] > 3.0
    assert a_def[i11] > 3.0  # positive defense is good
    assert abs(b_def[i11]) < 2.0  # the offense-rule target carries no defensive signal
    assert abs(v1_off[i2]) < 2.0  # v1's shooter target carries no signal here
