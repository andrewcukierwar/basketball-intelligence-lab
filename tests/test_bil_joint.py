"""BIL-Joint: three correlated targets, one exact posterior, updated daily (#863)."""

from __future__ import annotations

import ast
import json
from dataclasses import replace
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import duckdb
import numpy as np
import pytest
from test_bil_xrapm_pure import DAYS, MONDAY, PLAYERS, N, box, panel, same

from bil.evaluation import bil_joint_run as run
from bil.evaluation import m12_strength as st
from bil.models import bil_joint as j
from bil.models import bil_xrapm_pure as m

NOISE = np.array(j.SETTINGS.noise)
SKILL = np.ones((3, 3)) + np.diag(j.SETTINGS.gap)
STILL = replace(
    j.SETTINGS,
    filter=replace(j.SETTINGS.filter, day_offense=0, day_defense=0, day_team=0, trade_offense=0,
                   trade_defense=0),
)  # fmt: skip


def three(season: int, days: list[int], seed: int, regular: bool = True) -> dict[str, Any]:
    z = panel(season, days, seed, regular)
    size = len(z["known_ord"])
    return {**z, "game_code": z["known_ord"], "possession_seq": np.arange(size)}


def shots(z: dict[str, Any], seed: int = 9) -> dict[tuple[int, int], float]:
    change = np.random.default_rng(seed).normal(0, 60, len(z["known_ord"]))
    keys = zip(z["game_code"].tolist(), z["possession_seq"].tolist(), strict=True)
    return dict(zip(keys, change.tolist(), strict=True))


def test_the_axes_make_skill_and_noise_diagonal_and_lead_back_to_actual_points() -> None:
    a = j.axes()
    np.testing.assert_allclose(a.mix.T @ SKILL @ a.mix, np.eye(3), atol=1e-9)
    np.testing.assert_allclose(a.mix.T @ NOISE @ a.mix, np.diag(a.noise), atol=1e-6)
    skill = np.random.default_rng(0).normal(size=(5, 3))
    np.testing.assert_allclose(skill @ a.mix @ a.back, skill[:, 0], atol=1e-9)


def test_missing_shot_data_never_counts_as_more_evidence_than_there_is() -> None:
    a = j.axes()
    known = np.array([[1, 0, 0], [0, 1, 0], j.STAND_IN], dtype=float)
    true = a.mix.T @ known @ NOISE @ known.T @ a.mix
    assert np.linalg.eigvalsh(np.diag(a.noise_without) - true).min() > -1e-6
    # Without the correction two readings would share most of their noise and count it twice.
    assert np.linalg.eigvalsh(np.diag(np.diag(true)) - true).min() < -100


def exact(blocks: list[m.Block], prior: Any, seen: list[int]) -> tuple[Any, Any]:
    """The posterior from one direct solve over every state and target in ``seen``."""
    s, q = STILL.filter, len(seen)
    size = m.FIXED + 2 * N
    gram, moment = np.zeros((size, size)), np.zeros((size, q))
    for b in blocks:
        at = np.r_[np.arange(m.FIXED), m.FIXED + b.players, m.FIXED + N + b.players]
        gram[np.ix_(at, at)] += b.gram
        moment[at] += b.moment[:, seen]
    inverse = np.linalg.inv(NOISE[np.ix_(seen, seen)])
    # Skill: actual points first, then whatever else is seen.
    variance = np.r_[np.full(m.FIXED - 60, 1e4), np.full(60, s.entry_team),
                     np.full(N, s.entry_offense), np.full(N, s.entry_defense)]  # fmt: skip
    variance[1:9] = 100.0
    start = np.vstack([np.zeros((m.FIXED, 3)), *(s.shrink * p for p in prior)])[:, seen]
    weight = np.kron(np.diag(1 / variance), np.linalg.inv(SKILL[np.ix_(seen, seen)]))
    cov = np.linalg.inv(np.kron(gram, inverse) + weight)
    mean = cov @ ((moment @ inverse).ravel() + weight @ start.ravel())
    return mean.reshape(size, q)[:, 0], cov.reshape(size, q, size, q)[:, 0, :, 0]


def rated(regular: bool, with_shots: bool) -> tuple[m.Snapshot, Any, Any]:
    z = three(2005, [MONDAY], 5, regular)
    blocks = j.season_blocks(2005, z, PLAYERS, shots(z) if with_shots else {})
    rng = np.random.default_rng(1)
    prior = rng.normal(size=(N, 3)), rng.normal(size=(N, 3))
    held = {d: prior for d in (MONDAY, MONDAY + 1)}
    got = j.joint_ratings(
        blocks, held, PLAYERS, [(2005, MONDAY + 1)], [2005] if with_shots else [], STILL
    )[MONDAY + 1]
    return got, blocks, prior


def test_three_filters_equal_one_joint_solve_with_correlated_targets() -> None:
    got, blocks, prior = rated(True, True)
    mean, cov = exact(blocks, prior, [0, 1, 2])
    o, d = np.arange(m.FIXED, m.FIXED + N), np.arange(m.FIXED + N, m.FIXED + 2 * N)
    np.testing.assert_allclose(got.offense, mean[o] - mean[o].mean(), atol=1e-6)
    np.testing.assert_allclose(got.defense, mean[d] - mean[d].mean(), atol=1e-6)
    np.testing.assert_allclose(got.team_offense, mean[9:39], atol=1e-6)
    np.testing.assert_allclose(got.spread, np.c_[cov[o, o], cov[d, d], cov[o, d]], atol=1e-6)


def test_uncertainty_is_not_understated_without_shot_data() -> None:
    got, blocks, prior = rated(False, False)
    _, cov = exact(blocks, prior, [0, 1])
    o, d = np.arange(m.FIXED, m.FIXED + N), np.arange(m.FIXED + N, m.FIXED + 2 * N)
    assert (got.spread[:, 0] >= cov[o, o] - 1e-9).all()
    assert (got.spread[:, 1] >= cov[d, d] - 1e-9).all()


def test_blocks_hold_three_leverage_weighted_targets() -> None:
    late = three(2005, [MONDAY], 2, regular=False)
    for z, change in ((three(2005, [MONDAY], 1), True), (late, False)):
        z["context"][:, 1] = 22.0  # a 22-point margin before the fourth quarter counts half
        extra = shots(z)
        (b,) = j.season_blocks(2005, z, PLAYERS, extra)
        third = 0.5 * (z["y_pp100"] + z["y_luck_pp100"])
        if change:
            third = z["y_pp100"] + 0.5 * np.array(list(extra.values()))
        want = [0.5 * v.sum() for v in (z["y_pp100"], z["y_luck_pp100"], third)]
        np.testing.assert_allclose(b.moment[0], want)
        assert b.gram[0, 0] == 30 and b.regular is change
        assert b.gram[0, 2] == 0.5 * 60 * 22


def test_leverage_matches_xrapm() -> None:
    context = np.zeros((4, 8))
    context[:, 1] = [0, 22, -14, 40]
    context[2, 4] = 1  # fourth quarter
    context[3, 4:6] = 1  # overtime
    np.testing.assert_allclose(j.leverage(context), [1, 0.5, 0.5, 1])


CUTOFFS = [(y, d) for y, days in DAYS.items() for d in days][1:]


def ratings(change_from: int | None = None) -> dict[int, m.Snapshot]:
    blocks = []
    for season, days in DAYS.items():
        z = three(season, days, season)
        extra = shots(z, season)
        if change_from is not None:
            late = z["known_ord"] >= change_from
            for key in ("y_pp100", "y_luck_pp100"):
                z[key] = np.where(late, 900.0, z[key])
            extra = {k: 500.0 if k[0] >= change_from else v for k, v in extra.items()}
            z["context"][late] = 7.0
            z["seg_offense"][late[z["seg_possession"]], 0] = PLAYERS[-1]
        blocks += j.season_blocks(season, z, PLAYERS, extra)
    logs = box([d for days in DAYS.values() for d in days])
    if change_from is not None:
        values = logs.values.copy()
        values[logs.day >= change_from] *= 50
        logs = replace(logs, values=values)
    days_ = sorted({(b.season, b.week) for b in blocks}, key=lambda w: w[1])
    running = m.stream_box_prior(blocks, m.stream_box_features(logs, PLAYERS, days_, {}, {}))
    return j.joint_ratings(blocks, running, PLAYERS, CUTOFFS, list(DAYS))


@pytest.mark.parametrize("day", [d for _, d in CUTOFFS])
def test_a_game_day_and_later_never_reach_that_days_ratings(day: int) -> None:
    plain, changed = ratings(), ratings(day)
    for _, c in CUTOFFS:
        assert same(plain[c], changed[c]) == (c <= day)
        assert plain[c].evidence_day < c


def test_the_two_box_priors_are_averaged_only_where_both_exist() -> None:
    a = {1: (np.ones((2, 3)), np.zeros((2, 3))), 2: (np.ones((2, 3)), np.ones((2, 3)))}
    b = {2: (np.full((2, 3), 3.0), np.full((2, 3), 5.0)), 9: a[1]}
    got = j.mixed_prior(a, b, 0.25)
    assert set(got) == {1, 2} and got[1] is a[1]
    np.testing.assert_allclose(got[2][0], 1.5)
    np.testing.assert_allclose(got[2][1], 2.0)


def test_v10s_priors_are_reordered_and_unknown_players_get_the_15th_percentile() -> None:
    pids = np.array([20, 30, 40])
    active = np.array([0, 2])
    priors = tuple((np.array([k, k + 1.0]), np.array([-k, -k - 1.0])) for k in (10.0, 20.0, 30.0))
    days = SimpleNamespace(
        pids=pids, weeks=[st.Week(2018, 500, (1,), active, priors)]
    )  # luck, actual, blend
    o, d = run.xspm_table(days, np.array([10, 20, 30, 40]))[500]  # type: ignore[arg-type]
    np.testing.assert_allclose(o[1], [20, 10, 30])
    np.testing.assert_allclose(o[3], [21, 11, 31])
    np.testing.assert_allclose(o[[0, 2]], np.tile([20.15, 10.15, 30.15], (2, 1)))
    np.testing.assert_allclose(d[3], [-21, -11, -31])


def test_a_prior_carries_forward_only_within_its_season() -> None:
    one, two = (np.ones(1), np.ones(1)), (np.zeros(1), np.zeros(1))
    days = [(2018, 5), (2018, 7), (2018, 9), (2019, 20), (2019, 25)]
    got = run.carried({7: one, 25: two}, days, {d: y for y, d in days})
    assert set(got) == {7, 9, 25}
    assert got[9] is one and got[25] is two


@pytest.mark.parametrize(
    ("delta", "high", "loss", "beats", "replaces"),
    [
        (-0.02, -0.001, 0.0, True, True),
        (0.01, 0.03, 0.001, False, True),  # every limit is inclusive
        (0.011, 0.03, 0.0, False, False),
        (0.0, 0.031, 0.0, False, False),
        (-0.02, -0.001, 0.0011, False, False),
        (-0.02, 0.0, 0.0, False, True),
    ],
)
def test_verdict(delta: float, high: float, loss: float, beats: bool, replaces: bool) -> None:
    bases = ("v10", "weekly", "daily")
    card = {
        "arms": {"joint": {"win_log_loss": loss}} | {b: {"win_log_loss": 0.0} for b in bases},
        "paired": {f"joint_minus_{b}": {"delta_rmse": delta, "ci95": [-1.0, high]} for b in bases},
    }
    for got in run.verdict({"combined": card}).values():
        assert (got["beats"], got["may_replace"]) == (beats, replaces)


def test_saved_ratings_keep_dates_and_the_uncertainty_of_the_net(tmp_path: Path) -> None:
    day = date(2022, 11, 5).toordinal()
    shot = m.Snapshot(day, day - 1, np.array([7, 8]), np.array([1.0, -1.0]), np.array([2.0, 0.5]),
                      np.zeros(30), np.zeros(30), np.array([[4.0, 9.0, -1.0], [1.0, 1.0, 0.0]]))  # fmt: skip
    path = tmp_path / "r.parquet"
    run.write_ratings({day: shot}, path)
    rows = duckdb.sql(f"SELECT * FROM '{path}'").fetchall()
    assert rows[0][0] == date(2022, 11, 5)
    assert rows[0][1:] == pytest.approx((7, 1.0, 2.0, 3.0, 2.8, 4.2, 1.4 * 11**0.5))


def test_only_862s_committed_run_is_accepted_as_the_reference(
    tmp_path: Path, monkeypatch: Any
) -> None:
    (tmp_path / "results.json").write_text(json.dumps({"stage": "dev"}))
    monkeypatch.setattr(run.weekly, "committed", lambda _: b"something else")
    with pytest.raises(ValueError, match="committed run"):
        run.references(tmp_path, "x")


def test_the_model_uses_only_the_approved_linear_algebra() -> None:
    """#691: Cholesky from NumPy and triangular solves only."""
    source = Path(j.__file__).read_text()
    called = {
        ast.unparse(n.func) for n in ast.walk(ast.parse(source))
        if isinstance(n, ast.Call) and "linalg" in ast.unparse(n.func)
    }  # fmt: skip
    assert called == {"np.linalg.cholesky", "np.linalg.eigh"}
    assert "from scipy.linalg import solve_triangular" in source
