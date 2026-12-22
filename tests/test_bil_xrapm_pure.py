"""BIL xRAPM-Pure: possession Kalman, box prior and runner rules (#859)."""

from __future__ import annotations

import ast
import dataclasses
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from bil.evaluation import bil_xrapm_pure_run as run
from bil.evaluation import m12_frontier as fr
from bil.models import bil_xrapm_pure as m

MONDAY = 731_000 - (731_000 - 1) % 7
N = 24
PLAYERS = np.arange(101, 101 + N)


def panel(season: int, days: list[int], seed: int, regular: bool = True) -> dict[str, Any]:
    """Possessions between two teams of twelve, in game-day order."""
    rng = np.random.default_rng(seed)
    each = 60
    size = each * len(days)
    flip = rng.integers(0, 2, size)
    rosters = PLAYERS.reshape(2, 12)
    five = [np.array([rng.choice(rosters[t], 5, replace=False) for t in side])
            for side in (flip, 1 - flip)]  # fmt: skip
    return {
        "known_ord": np.repeat(days, each),
        "context": np.c_[rng.normal(size=(size, 2)), np.zeros((size, 6))],
        "regular": np.full(size, regular),
        "y_pp100": rng.choice([0.0, 200.0, 300.0], size),
        "y_luck_pp100": rng.normal(110, 40, size),
        "offense_team": m.FIRST_TEAM_ID + flip,
        "defense_team": m.FIRST_TEAM_ID + 1 - flip,
        "seg_possession": np.arange(size),
        "seg_share": np.ones(size),
        "seg_offense": five[0],
        "seg_defense": five[1],
    }


def box(days: list[int], seed: int = 3) -> m.BoxLogs:
    rng = np.random.default_rng(seed)
    day = np.repeat(sorted(days), N)
    values = rng.uniform(1, 20, (day.size, len(m._COLUMNS)))
    values[:, m._C["poss"]] = 60
    values[:, m._C["games"]] = 1
    return m.BoxLogs(np.tile(PLAYERS, len(days)), day, values)


# Weeks open on a Monday, a Tuesday and a Thursday; then a new season.
DAYS = {2005: [MONDAY, MONDAY + 3, MONDAY + 8, MONDAY + 12, MONDAY + 17, MONDAY + 19],
        2006: [MONDAY + 366, MONDAY + 372]}  # fmt: skip
CUTOFFS = [(2005, MONDAY + 8), (2005, MONDAY + 17), (2006, MONDAY + 366), (2006, MONDAY + 372)]


def build(change_from: int | None = None) -> dict[int, m.Snapshot]:
    """The whole rating path. Data on or after ``change_from`` is replaced by something else."""
    blocks = []
    for season, days in DAYS.items():
        z = panel(season, days, season)
        if change_from is not None:
            late = z["known_ord"] >= change_from
            z["y_pp100"] = np.where(late, 900.0, z["y_pp100"])
            z["y_luck_pp100"] = np.where(late, -500.0, z["y_luck_pp100"])
            z["context"][late] = 7.0
            late_rows = late[z["seg_possession"]]
            z["seg_offense"][late_rows] = z["seg_offense"][late_rows][:, ::-1] * 1
            z["seg_offense"][late_rows, 0] = PLAYERS[-1]
        blocks += m.season_blocks(season, z, PLAYERS)
    logs = box([d for days in DAYS.values() for d in days])
    if change_from is not None:
        values = logs.values.copy()
        values[logs.day >= change_from] *= 50
        logs = replace(logs, values=values)
    weeks = sorted({(b.season, b.week) for b in blocks} | {(s, m.monday(c)) for s, c in CUTOFFS},
                   key=lambda w: w[1])  # fmt: skip
    features = m.box_features(logs, PLAYERS, weeks, {101: MONDAY - 9000}, {102: (2005, 1)})
    prior = m.box_prior(blocks, features, weeks)
    return m.filter_ratings(blocks, prior, PLAYERS, CUTOFFS)


def same(a: m.Snapshot, b: m.Snapshot) -> bool:
    return all(
        np.array_equal(getattr(a, f.name), getattr(b, f.name)) for f in dataclasses.fields(a)
    )


def test_ratings_repeat_exactly() -> None:
    first, second = build(), build()
    assert all(same(first[c], second[c]) for _, c in CUTOFFS)


@pytest.mark.parametrize("cutoff", [c for _, c in CUTOFFS])
def test_nothing_from_the_cutoff_day_on_reaches_a_snapshot(cutoff: int) -> None:
    """Includes weeks whose first game is not on Monday, where the prototype leaked."""
    plain, changed = build(), build(change_from=cutoff)
    for _, c in CUTOFFS:
        assert same(plain[c], changed[c]) == (c <= cutoff)
    assert plain[cutoff].evidence_day < cutoff


def test_a_cutoff_inside_a_week_takes_nothing_from_that_week() -> None:
    cutoff = MONDAY + 12  # games were also played on MONDAY + 8, the same week
    z = panel(2005, DAYS[2005], 1)
    blocks = m.season_blocks(2005, z, PLAYERS)
    weeks = sorted({(b.season, b.week) for b in blocks})
    flat = {w: (np.zeros(N), np.zeros(N)) for _, w in weeks}
    got = m.filter_ratings(blocks, flat, PLAYERS, [(2005, cutoff)])[cutoff]
    assert got.evidence_day == MONDAY + 3


def test_a_late_snapshot_is_refused() -> None:
    b = m.season_blocks(2005, panel(2005, [MONDAY], 1), PLAYERS)[0]
    wrong = replace(b, last_day=MONDAY + 9)
    flat = {w: (np.zeros(N), np.zeros(N)) for w in (MONDAY, MONDAY + 7)}
    with pytest.raises(ValueError, match="own or later"):
        m.filter_ratings([wrong], flat, PLAYERS, [(2005, MONDAY + 8)])


def test_filter_matches_one_direct_solve() -> None:
    """With no time passing between blocks, sequential updates equal a single ridge solve."""
    s = replace(
        m.SETTINGS, day_offense=0, day_defense=0, day_team=0, trade_offense=0, trade_defense=0
    )
    blocks = m.season_blocks(2005, panel(2005, [MONDAY], 5), PLAYERS)
    blocks += m.season_blocks(2005, panel(2005, [MONDAY], 6, regular=False), PLAYERS)
    rng = np.random.default_rng(0)
    o, d = rng.normal(size=N), rng.normal(size=N)
    flat = {w: (o, d) for w in (MONDAY, MONDAY + 7)}
    got = m.filter_ratings(blocks, flat, PLAYERS, [(2005, MONDAY + 7)], s)[MONDAY + 7]
    size = m.FIXED + 2 * N
    gram, moment = np.zeros((size, size)), np.zeros(size)
    for b in blocks:
        at = np.r_[np.arange(m.FIXED), m.FIXED + b.players, m.FIXED + N + b.players]
        gram[np.ix_(at, at)] += b.gram
        moment[at] += b.moment
    variance = np.r_[1e4, np.full(8, 100.0), np.full(60, s.entry_team),
                     np.full(N, s.entry_offense), np.full(N, s.entry_defense)]  # fmt: skip
    prior = np.r_[np.zeros(m.FIXED), s.shrink * o, s.shrink * d]
    x = np.linalg.solve(gram / s.noise + np.diag(1 / variance),
                        moment / s.noise + prior / variance)  # fmt: skip
    offense, defense = x[m.FIXED : m.FIXED + N], x[m.FIXED + N :]
    np.testing.assert_allclose(got.offense, offense - offense.mean(), atol=1e-6)
    np.testing.assert_allclose(got.defense, defense - defense.mean(), atol=1e-6)
    np.testing.assert_allclose(got.team_offense, x[9:39], atol=1e-6)


def test_blocks_count_every_possession_and_split_playoffs() -> None:
    regular = panel(2005, [MONDAY + 1, MONDAY + 9], 1)
    late = panel(2005, [MONDAY + 9], 2, regular=False)
    z = {k: np.concatenate([regular[k], late[k]]) for k in regular}
    z["seg_possession"] = np.arange(z["known_ord"].size)
    blocks = m.season_blocks(2005, z, PLAYERS)
    assert [(b.week, b.last_day, b.gram[0, 0]) for b in blocks] == [
        (MONDAY, MONDAY + 1, 60), (MONDAY + 7, MONDAY + 9, 60), (MONDAY + 7, MONDAY + 9, 60),
    ]  # fmt: skip
    # Five players a side: offense columns sum to 5 per possession, defense to -5.
    k = blocks[0].players.size
    assert blocks[0].gram[0, m.FIXED : m.FIXED + k].sum() == 300
    assert blocks[0].gram[0, m.FIXED + k :].sum() == -300
    assert set(blocks[0].team_of.values()) <= {0, 1}


def test_a_new_season_shrinks_states_and_forgets_absent_players() -> None:
    s = m.SETTINGS
    size = m.FIXED + 4
    state = m._State(np.array([0, 1]), np.ones(size), np.eye(size))
    seen = np.array([1000, 100])
    out = m._new_season(state, 1000 + s.forget_days, seen, s)
    assert out.players.tolist() == [0]
    assert out.mean[0] == 1.0
    np.testing.assert_allclose(out.mean[m.FIXED :], s.keep_player)
    assert out.cov[0, 0] == 25.0
    assert out.cov[m.FIXED, m.FIXED] == pytest.approx(s.keep_player**2 + s.season_offense)


def test_projection_uses_minutes_team_rating_and_cold_value() -> None:
    shot = m.Snapshot(5, 4, np.array([10, 20]), np.array([1.0, -1.0]), np.array([2.0, -2.0]),
                      np.arange(30.0), np.zeros(30))  # fmt: skip
    o, d = m.project(shot, {10: 48.0, 99: 24.0}, m.FIRST_TEAM_ID + 3)
    cold = np.percentile([-1.0, 1.0], 15)
    assert (o, d) == pytest.approx((3 + 1 + 0.5 * cold, 2 + 0.5 * 2 * cold))


def test_blend_and_side_features() -> None:
    a, b = {1: (3.0, 1.0, 0.0, 2.0)}, {1: (0.0, 1.0, 3.0, 2.0)}
    mixed = m.blend(a, b, 1 / 3)
    assert mixed[1] == pytest.approx((2.0, 1.0, 1.0, 2.0))
    net, tilt, product = m.side_features(mixed)
    assert net[1] == pytest.approx(0.0)
    assert tilt[1] == pytest.approx(2.0)
    assert product[1] == pytest.approx((2 * -2 + 1 * 1) / 10)
    with pytest.raises(ValueError, match="different games"):
        m.blend(a, {2: b[1]}, 0.5)


def test_truncation_removes_later_games_everywhere() -> None:
    pool = [SimpleNamespace(game_id=i, season=y) for i, y in ((1, 2022), (2, 2023))]
    maps = {
        f.name: {1: 0.0, 2: 0.0} for f in dataclasses.fields(fr.Shared)
        if f.name not in ("pool", "avail", "minutes")
    }  # fmt: skip
    shared = fr.Shared(pool=pool, avail=pool, minutes={(1, "a"): {}, (2, "a"): {}}, **maps)  # type: ignore[arg-type]
    cut = run.truncate(shared, 2022)
    assert [g.game_id for g in cut.pool] == [g.game_id for g in cut.avail] == [1]
    assert list(cut.minutes) == [(1, "a")]
    assert all(list(getattr(cut, k)) == [1] for k in maps)


@pytest.mark.parametrize(
    ("five", "dev", "want"),
    [
        ((13.07, 13.06), (12.97, 12.97), "xrapm4_kalman"),
        ((13.07, 13.067), (12.97, 12.90), "xrapm4"),  # too little on five seasons
        ((13.07, 13.06), (12.97, 12.98), "xrapm4"),  # gives up too much on DEV
    ],
)
def test_selection_rule(five: tuple[float, float], dev: tuple[float, float], want: str) -> None:
    def card(pair: tuple[float, float]) -> dict[str, Any]:
        return {"arms": {k: {"margin_rmse": v} for k, v in zip(run.CANDIDATES, pair, strict=True)}}

    assert run.select(card(dev), card(five)) == want


@pytest.mark.parametrize(
    ("delta", "ci", "loss", "beats", "enroll"),
    [
        (-0.02, (-0.04, -0.001), 0.0, True, True),
        (0.01, (-0.02, 0.04), 0.0005, False, True),
        (0.01, (-0.02, 0.07), 0.0, False, False),
        (0.04, (0.01, 0.05), 0.0, False, False),
        (-0.02, (-0.04, -0.001), 0.002, False, False),
    ],
)
def test_verdict(
    delta: float, ci: tuple[float, float], loss: float, beats: bool, enroll: bool
) -> None:
    card = {
        "combined": {
            "arms": {"c": {"win_log_loss": 0.6 + loss}, "v10": {"win_log_loss": 0.6}},
            "paired": {"c_minus_v10": {"delta_rmse": delta, "ci95": list(ci)}},
        }
    }
    got = run.verdict(card, "c")
    assert (got["beats_v10"], got["enroll_beside_v10"]) == (beats, enroll)


def test_the_candidate_never_calls_a_core6_or_sdv_loader() -> None:
    """Only the frozen control may name those inputs."""
    banned = {"compute_arm_slot_diffs", "_load_m11_adapters", "load_causal_sdv_current_impact",
              "compute_sdv_ci_slot_and_od", "blend_warm_v10_with_ci", "CORE6_ARMS", "load_suite",
              "ci_slots", "ci_by_date", "signal", "v10_head"}  # fmt: skip

    def names(node: ast.AST) -> set[str]:
        found = {n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute)}
        return found | {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}

    assert not names(ast.parse(Path(m.__file__).read_text())) & banned
    tree = ast.parse(Path(run.__file__).read_text())
    functions = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    for name in ("capture", "xrapm_games", "kalman_games", "forecast", "candidates"):
        assert not names(functions[name]) & banned, name
    assert names(functions["control"]) & banned
