"""BIL-Joint: three correlated targets, one exact filter, updated daily (#863)."""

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


def test_evidence_is_the_inverse_noise_of_what_was_seen() -> None:
    f = j.evidence((0, 1, 2))
    np.testing.assert_allclose(f @ f.T, np.linalg.inv(NOISE), atol=1e-12)
    g = j.evidence((0, 1))
    want = np.zeros((3, 3))
    want[:2, :2] = np.linalg.inv(NOISE[:2, :2])
    np.testing.assert_allclose(g @ g.T, want, atol=1e-12)
    # Adding up three separate readings would claim far more than one possession tells.
    assert (1 / np.diag(NOISE)).sum() > 1.3 * np.ones(3) @ f @ f.T @ np.ones(3)


def exact(blocks: list[m.Block], prior: Any, with_shots: bool) -> tuple[Any, Any]:
    """The posterior at actual points from one direct solve over every state and target."""
    s = STILL.filter
    size = m.FIXED + 2 * N
    variance = np.r_[1e4, np.full(m.CONTEXT - 1, 100.0), np.full(2 * m.TEAMS, s.entry_team),
                     np.full(N, s.entry_offense), np.full(N, s.entry_defense)]  # fmt: skip
    start = np.vstack([np.zeros((m.FIXED, 3)), *(s.shrink * p for p in prior)])
    known = np.kron(np.diag(1 / variance), np.linalg.inv(SKILL))
    pull = known @ start.ravel()
    for b in blocks:
        seen = [0, 1, 2] if with_shots and b.regular else [0, 1]
        inverse = np.zeros((3, 3))
        inverse[np.ix_(seen, seen)] = np.linalg.inv(NOISE[np.ix_(seen, seen)])
        at = np.r_[np.arange(m.FIXED), m.FIXED + b.players, m.FIXED + N + b.players]
        gram, moment = np.zeros((size, size)), np.zeros((size, 3))
        gram[np.ix_(at, at)] = b.gram
        moment[at] = b.moment
        known += np.kron(gram, inverse)
        pull += (moment @ inverse).ravel()
    cov = np.linalg.inv(known)
    return (cov @ pull).reshape(size, 3)[:, 0], cov.reshape(size, 3, size, 3)[:, 0, :, 0]


def rated(with_shots: bool, change_shots_prior: float = 0.0) -> tuple[m.Snapshot, Any, Any]:
    """Ratings after a regular-season day and a playoff day."""
    blocks = []
    for day, regular in ((MONDAY, True), (MONDAY + 1, False)):
        z = three(2005, [day], 5 + day % 7, regular)
        blocks += j.season_blocks(2005, z, PLAYERS, shots(z) if with_shots else {})
    rng = np.random.default_rng(1)
    prior = rng.normal(size=(N, 3)), rng.normal(size=(N, 3))
    prior[0][:, 2] += change_shots_prior * np.arange(N)
    held = {d: prior for d in (MONDAY, MONDAY + 1, MONDAY + 2)}
    got = j.joint_ratings(
        blocks, held, PLAYERS, [(2005, MONDAY + 2)], [2005] if with_shots else [], STILL
    )[MONDAY + 2]
    return got, blocks, prior


@pytest.mark.parametrize("with_shots", [True, False])
def test_the_filter_equals_one_direct_solve(with_shots: bool, monkeypatch: Any) -> None:
    """Also with playoff days, which never have the third target."""
    monkeypatch.setattr(j, "_drift", lambda *_: None)
    got, blocks, prior = rated(with_shots)
    mean, cov = exact(blocks, prior, with_shots)
    o, d = np.arange(m.FIXED, m.FIXED + N), np.arange(m.FIXED + N, m.FIXED + 2 * N)
    np.testing.assert_allclose(got.offense, mean[o] - mean[o].mean(), atol=1e-6)
    np.testing.assert_allclose(got.defense, mean[d] - mean[d].mean(), atol=1e-6)
    np.testing.assert_allclose(got.team_offense, mean[9:39], atol=1e-6)
    # The variances describe the ratings as reported: averaging zero.
    center = np.eye(N) - 1 / N
    parts = [np.diag(center @ cov[np.ix_(a, b)] @ center) for a, b in ((o, o), (d, d), (o, d))]
    np.testing.assert_allclose(got.spread, np.column_stack(parts), atol=1e-6)


def test_entry_drift_trade_and_offseason_match_a_dense_filter() -> None:
    """Every transition, against a plain filter that holds all players from the start."""
    s, late, trade = j.SETTINGS.filter, PLAYERS[11], (PLAYERS[0], PLAYERS[12])
    days = [(2005, MONDAY), (2005, MONDAY + 2), (2006, MONDAY + 366), (2006, MONDAY + 367)]
    blocks = []
    for n, (season, day) in enumerate(days[:3]):
        z = three(season, [day], n)
        for side in ("seg_offense", "seg_defense"):
            if n == 0:  # one player has not debuted
                for row in z[side]:
                    spare = np.setdiff1d(PLAYERS[:12], row)
                    row[row == late] = spare[spare != late][0]
            else:  # two players have swapped teams
                old = z[side].copy()
                z[side][old == trade[0]], z[side][old == trade[1]] = trade[1], trade[0]
        blocks += j.season_blocks(season, z, PLAYERS, shots(z) if season == 2005 else {})
    rng = np.random.default_rng(4)
    prior = {d: (rng.normal(size=(N, 3)), rng.normal(size=(N, 3))) for _, d in days}
    got = j.joint_ratings(blocks, prior, PLAYERS, days[3:], [2005])[days[3][1]]

    size, o, d = m.FIXED + 2 * N, m.FIXED, m.FIXED + N
    ones, team = np.ones(m.CONTEXT - 1), np.ones(2 * m.TEAMS)
    var = np.r_[1e4, 100 * ones, s.entry_team * team, np.full(N, s.entry_offense),
                np.full(N, s.entry_defense)]  # fmt: skip
    mean, cov = np.zeros((size, 3)), np.kron(np.diag(var), SKILL)
    drift = np.r_[0.05, 0 * ones, s.day_team * team, np.full(N, s.day_offense),
                  np.full(N, s.day_defense)]  # fmt: skip
    debut = np.isin(np.arange(size), [o + 11, d + 11])
    for n, (b, (season, day)) in enumerate(zip([*blocks, None], days, strict=True)):
        if n in (1, 3):
            step = drift * np.r_[1, np.full(size - 1, day - days[n - 1][1])]  # average: one step
            cov += np.kron(np.diag(np.where(debut & (n == 1), 0, step)), SKILL)
        if n == 2:
            fade = np.r_[1, ones, s.keep_team * team, np.full(2 * N, s.keep_player)]
            grow = np.r_[25, ones, s.season_team * team, np.full(N, s.season_offense),
                         np.full(N, s.season_defense)]  # fmt: skip
            mean *= fade[:, None]
            half = np.kron(np.r_[0, fade[1:]], np.ones(3))
            cov = cov * half[:, None] * half + np.kron(np.diag(grow), SKILL)
        if b is None:
            break
        if n == 1:
            moved = np.zeros(size)
            moved[[o, o + 12]], moved[[d, d + 12]] = s.trade_offense, s.trade_defense
            cov += np.kron(np.diag(moved), SKILL)
        seen = [0, 1, 2] if season == 2005 else [0, 1]
        inverse = np.zeros((3, 3))
        inverse[np.ix_(seen, seen)] = np.linalg.inv(NOISE[np.ix_(seen, seen)])
        at = np.r_[np.arange(m.FIXED), o + b.players, d + b.players]
        gram, moment = np.zeros((size, size)), np.zeros((size, 3))
        gram[np.ix_(at, at)], moment[at] = b.gram, b.moment
        shift = np.vstack([np.zeros((m.FIXED, 3)), *(s.shrink * x for x in prior[day])])
        new = np.linalg.inv(np.linalg.inv(cov) + np.kron(gram, inverse))
        mean += (new @ ((moment - gram @ (mean + shift)) @ inverse).ravel()).reshape(size, 3)
        cov = new
    skill = mean[:, 0] + np.r_[np.zeros(m.FIXED), *(s.shrink * x[:, 0] for x in prior[day])]
    np.testing.assert_allclose(got.offense, skill[o:d] - skill[o:d].mean(), atol=1e-6)
    np.testing.assert_allclose(got.defense, skill[d:] - skill[d:].mean(), atol=1e-6)
    center, actual = np.eye(N) - 1 / N, cov[::3, ::3]
    want = [np.diag(center @ actual[a : a + N, b : b + N] @ center) for a, b in
            ((o, o), (d, d), (o, d))]  # fmt: skip
    np.testing.assert_allclose(got.spread, np.column_stack(want), atol=1e-6)


def test_the_shots_prior_does_nothing_where_shots_were_never_seen() -> None:
    np.testing.assert_allclose(rated(False)[0].offense, rated(False, 5.0)[0].offense, atol=1e-9)
    assert np.abs(rated(True)[0].offense - rated(True, 5.0)[0].offense).max() > 1e-3


def test_the_box_prior_still_accepts_no_blocks() -> None:
    table = np.ones((N, 4), dtype=np.float32)
    ((o, d),) = m.stream_box_prior([], [(2005, MONDAY, table)]).values()
    assert o.shape == d.shape == (N,) and not o.any() and not d.any()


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
        "arms": {"joint": {"win_log_loss": 0.6 + loss}} | {b: {"win_log_loss": 0.6} for b in bases},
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


def test_the_723_controls_must_be_v10s_sealed_ones(tmp_path: Path, monkeypatch: Any) -> None:
    path = tmp_path / "predictions.json"
    rows = [{"game_id": 1, "v10": 1.0, "ten": 2.0}]
    path.write_text(json.dumps({"rows": rows}))
    record = json.dumps({"predictions_sha256": run.digest(path)}).encode()
    monkeypatch.setattr(run.weekly, "committed", lambda _: record)
    assert run.control_rows(path) == rows
    path.write_text(json.dumps({"rows": [{**rows[0], "ten": 2.5}]}))  # v10 itself unchanged
    with pytest.raises(ValueError, match="sealed ones"):
        run.control_rows(path)


def test_the_model_uses_only_the_approved_linear_algebra() -> None:
    """#691: Cholesky from NumPy, triangular solves and plain products only."""
    source = Path(j.__file__).read_text()
    called = {
        ast.unparse(n.func) for n in ast.walk(ast.parse(source))
        if isinstance(n, ast.Call) and "linalg" in ast.unparse(n.func)
    }  # fmt: skip
    assert called == {"np.linalg.cholesky"}
    assert "from scipy.linalg import solve_triangular" in source
