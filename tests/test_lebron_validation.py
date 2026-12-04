"""Tests for LEBRON chronological validation (#318)."""

from __future__ import annotations

from dataclasses import fields
from datetime import date
from pathlib import Path

import numpy as np
import pytest

from bil.models.lebron import rapm
from bil.models.lebron import validation as val
from bil.models.rapm.multiseason import build_matrix

START = date(2020, 10, 20).toordinal()


def _rows(n_days: int, per_day: int = 30, seed: int = 0) -> rapm.Rows:
    rng = np.random.default_rng(seed)
    n = n_days * per_day
    draws = np.array([rng.permutation(np.arange(1, 13))[:10] for _ in range(n)], dtype=np.int64)
    offense, defense = np.sort(draws[:, :5], axis=1), np.sort(draws[:, 5:], axis=1)
    points = 100.0 + 3.0 * (offense == 2).any(axis=1) + rng.normal(0, 30, n)
    return rapm.Rows(
        season=np.full(n, 2020, dtype=np.int64),
        day=np.repeat(np.arange(START, START + n_days), per_day).astype(np.int64),
        y={f"{t}:{c}": points.copy() for t in rapm.TARGETS for c in ("season", "asof")},
        design=build_matrix(offense, defense),
    )


def _priors(rows: rapm.Rows, columns: list[str]) -> val.Priors:
    """Two as-of rows for design player 0 (days 0 and 2) and a descriptive value for player 1."""
    p = object.__new__(val.Priors)
    p.size = rows.design.size
    p.desc_season = np.array([2019], dtype=np.int64)
    p.desc_pos = np.array([1], dtype=np.int64)
    p.desc = {c: np.array([0.7]) for c in columns}
    p.season = np.array([2020, 2020], dtype=np.int64)
    p.day = np.array([START, START + 2], dtype=np.int64)
    p.pos = np.array([0, 0], dtype=np.int64)
    p.values = {c: np.array([1.0, 2.0]) for c in columns}
    p._base = {}
    return p


def test_each_ablation_changes_one_element_of_its_primary() -> None:
    all_arms = {a.name: a for a in val.arms()}
    assert set(val.PRIMARY) <= set(all_arms)
    assert len(all_arms) == 2 * 13
    for arm in all_arms.values():
        if arm.name in val.PRIMARY:
            continue
        primary = all_arms[f"{arm.config}_A"]
        changed = {
            f.name
            for f in fields(val.Arm)
            if f.name != "name" and getattr(arm, f.name) != getattr(primary, f.name)
        }
        if (
            arm.name.endswith("_luck_B")
            or arm.name.endswith("_luck_C")
            or arm.name.endswith("_luck_N")
        ):
            assert changed <= {"off_target", "def_target"}
        else:
            assert len(changed) == 1, (arm.name, changed)


def test_priors_take_the_latest_pre_game_row_else_earlier_descriptive() -> None:
    rows = _rows(3)
    priors = _priors(rows, ["x"])
    value, known = priors.at(START + 1, 2020, "x")
    assert value[0] == 1.0 and value[1] == 0.7 and known[:2].all() and not known[2:].any()
    value, _ = priors.at(START + 2, 2020, "x")  # a game-day row is pre-game
    assert value[0] == 2.0
    value, known = priors.at(START - 1, 2020, "x")
    assert value[0] == 0.0 and not known[0]


def test_rater_box_only_opening_day_and_window_strictness() -> None:
    rows = _rows(4)
    priors = {"main": _priors(rows, ["o", "d"])}
    lambdas = {c: {t: 0.01 for t in rapm.TARGETS} for c in rapm.CONFIGS}
    rater = val.Rater(rows, priors, lambdas, 365.0)
    box = val.Arm("b", "classic", "season", "shooter", "team", ("main", "o", "d"), box_only=True)
    fit = val.Arm("f", "classic", "season", "shooter", "team", ("main", "o", "d"))
    # Opening day: no earlier season rows; the level falls back, the rating is the prior.
    r = rater.rate(fit, START, 2020)
    assert r.offense[0] == 1.0 and r.defense[1] == 0.7 and np.isnan(r.level)
    # Later: exposure-weighted centering on the window, strictly before the cutoff.
    r = rater.rate(box, START + 2, 2020)
    index, weights = rater.window("season", START + 2, 2020)
    assert rows.day[index].max() == START + 1
    exposure = np.asarray(weights @ rows.design.on_court[index]).ravel()[: rows.design.size]
    assert float((r.offense * exposure).sum()) == pytest.approx(0.0, abs=1e-9)
    assert r.level == pytest.approx(float(rows.y["none:asof"][index].mean()))


def test_opening_day_level_uses_the_earlier_history() -> None:
    rows = _rows(4)
    rows.season[rows.day >= START + 2] = 2021
    rater = val.Rater(rows, {"main": _priors(rows, ["o", "d"])}, {}, 365.0)
    arm = val.Arm("z", "classic", "season", "shooter", "team", None, box_only=True)
    r = rater.rate(arm, START + 2, 2021)
    early = rows.day < START + 2
    weights = 0.5 ** ((START + 2 - rows.day[early]) / val.FALLBACK_HALF_LIFE)
    assert r.level == pytest.approx(float(np.average(rows.y["none:asof"][early], weights=weights)))


def test_team_snapshot_rates_only_known_players() -> None:
    rows = _rows(2)
    m = rows.design.size
    known = np.zeros(m, dtype=bool)
    known[:3] = True
    rating = val.Rating(np.arange(m, dtype=float), np.ones(m), 100.0, known)
    snap = val.team_snapshot(rows.design, rating, date(2021, 1, 1), "t")
    assert set(snap.total) == set(rows.design.player_ids[:3])
    assert snap.cold == rapm.REPLACEMENT


def test_untracked_freeze_record_is_not_committed(tmp_path: Path) -> None:
    assert not val._committed(tmp_path / "freeze.json")
