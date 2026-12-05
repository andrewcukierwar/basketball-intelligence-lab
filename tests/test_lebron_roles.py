"""Tests for the LEBRON offensive role proxy (#315)."""

from __future__ import annotations

from datetime import date

import duckdb
import numpy as np
import pytest

from bil.models.lebron import roles

F = len(roles.FEATURES)


def test_height_inches() -> None:
    assert roles.height_inches("6-10") == 82.0
    assert roles.height_inches("7-0") == 84.0
    for bad in (None, "", "6'10", "6-", "-10", "x-y"):
        assert roles.height_inches(bad) is None


def _clusters(seed: int, shift: float = 0.0) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    centers = np.eye(roles.K, F) * 10.0
    labels = np.repeat(np.arange(roles.K), 40)
    x = centers[labels] + shift + rng.normal(0, 0.3, (len(labels), F))
    return x, labels


def test_kmeans_is_deterministic_and_recovers_separated_clusters() -> None:
    x, truth = _clusters(1)
    c1, l1 = roles.kmeans(x, roles.K, seed=7, restarts=3)
    c2, l2 = roles.kmeans(x, roles.K, seed=7, restarts=3)
    assert np.array_equal(l1, l2) and np.array_equal(c1, c2)
    # Each true cluster maps to exactly one fitted label.
    pairs = {(int(t), int(f)) for t, f in zip(truth, l1, strict=True)}
    assert len(pairs) == roles.K


def test_refit_parent_keeps_archetype_labels() -> None:
    x, truth = _clusters(2)
    minutes = np.full(len(x), 2000.0)
    first = roles.fit_parent(2010, (2010,), x, minutes, None)
    first_labels = np.argmax(roles.soft_membership(first, x), axis=1)
    # A later window: same archetypes, new noise, rows shuffled.
    y, truth_y = _clusters(3, shift=0.2)
    order = np.random.default_rng(4).permutation(len(y))
    y, truth_y = y[order], truth_y[order]
    second = roles.fit_parent(2011, (2011,), y, minutes, first)
    second_labels = np.argmax(roles.soft_membership(second, y), axis=1)
    label_of = {int(t): int(lab) for t, lab in zip(truth, first_labels, strict=True)}
    assert all(label_of[int(t)] == int(lab) for t, lab in zip(truth_y, second_labels, strict=True))
    np.testing.assert_allclose(second.raw_centroids, first.raw_centroids, atol=0.5)


def _cuts() -> dict[str, float]:
    return {name: 0.0 for name in roles.CUT_QUANTILES}


def _row(**values: float) -> np.ndarray:
    row = np.full(F, -1.0)
    for name, value in values.items():
        row[roles.FEATURES.index(name)] = value
    return row


def test_classic_rules_order() -> None:
    big = {"oreb_pct": 3.0, "rim_share": 2.0, "height_in": 3.0, "fg3a_rate": -1.0}
    z = np.vstack(
        [
            # A big with a high AST% is Versatile even when he also shoots threes.
            _row(**{**big, "ast_pct": 1.0, "fg3a_rate": 0.5}),
            # A big shooting threes above both cuts is a Stretch Big.
            _row(**{**big, "fg3a_rate": 0.5, "ast_pct": -2.0}),
            _row(**big),  # Roll & Cut Big
            _row(ast_pct=1.0, usg_pct=-3.0),  # Primary Ball Handler (all cuts are 0)
            _row(usg_pct=2.0, unassisted_share=1.0),  # Shot Creator
            # A volume three-point shooter with finisher-like shot actions is not a finisher.
            _row(fg3a_rate=1.0, ast_rim_share=3.0, cut_share=3.0, corner3_share=1.0),
            _row(
                dunk_share=2.0, alleyoop_share=2.0, cut_share=2.0, ast_rim_share=2.0, height_in=-3.0
            ),
        ]
    )
    names = [roles.ROLES[i] for i in roles.classic_roles(z, _cuts())]
    assert names == [
        "Versatile Big",
        "Stretch Big",
        "Roll & Cut Big",
        "Primary Ball Handler",
        "Shot Creator",
        "Stationary Shooter",
        "Athletic Finisher",
    ]


def test_asof_sums_use_only_earlier_games() -> None:
    db = duckdb.connect()
    columns = ", ".join(f"{c} DOUBLE" for c in roles.SUM_COLUMNS)
    db.execute(f"CREATE TABLE pg (player_id BIGINT, game_id VARCHAR, game_date DATE, {columns})")
    for game, day, minutes in (("g1", 1, 30.0), ("g2", 3, 20.0), ("g3", 5, 10.0)):
        values = [minutes] + [1.0] * (len(roles.SUM_COLUMNS) - 1)
        marks = ", ".join("?" for _ in roles.SUM_COLUMNS)
        db.execute(f"INSERT INTO pg VALUES (7, ?, ?, {marks})", [game, date(2020, 1, day), *values])
    rows = db.execute(f"SELECT game_id, minutes, fga FROM ({roles.asof_sql('pg')})").fetchall()
    assert rows == [("g1", 0.0, 0.0), ("g2", 30.0, 1.0), ("g3", 50.0, 2.0)]
    # Appending a later game adds a row and leaves every earlier row unchanged.
    db.execute(
        f"INSERT INTO pg SELECT 7, 'g4', DATE '2020-01-09', "
        f"{', '.join('40.0' for _ in roles.SUM_COLUMNS)}"
    )
    after = db.execute(f"SELECT game_id, minutes, fga FROM ({roles.asof_sql('pg')})").fetchall()
    assert after[:3] == rows and after[3] == ("g4", 60.0, 3.0)


def test_membership_padding() -> None:
    current = np.array([[1.0, 0.0], [1.0, 0.0], [1.0, 0.0]])
    prior = np.array([[0.0, 1.0]] * 3)
    minutes = np.array([50.0, 100.0, 500.0])
    mixed = roles.pad_membership(current, prior, minutes)
    np.testing.assert_allclose(mixed[0], [0.0, 1.0])  # below the 100-minute floor
    assert mixed[1, 0] == pytest.approx(100 / 600)
    assert mixed[2, 0] == pytest.approx(0.5)
    np.testing.assert_allclose(mixed.sum(axis=1), 1.0)


def test_parent_window_uses_only_ended_seasons() -> None:
    seasons = tuple(range(2004, 2026))
    assert roles.parent_window(2004, seasons) == (2004,)  # first season: in-sample, flagged
    assert roles.parent_window(2005, seasons) == (2004,)
    assert roles.parent_window(2006, seasons) == (2004, 2005)
    assert roles.parent_window(2020, seasons) == (2017, 2018, 2019)
    # A missing season shortens the window; it never reaches forward.
    assert roles.parent_window(2020, (2017, 2019, 2020, 2021)) == (2017, 2019)


def test_cuts_and_posteriors() -> None:
    x, _ = _clusters(5)
    parent = roles.fit_parent(2010, (2010,), x, np.full(len(x), 2000.0), None)
    z = parent.standardize(x)
    assert np.all(np.abs(z) <= roles.Z_CLIP)
    roles_ = roles.classic_roles(z, parent.cuts)
    big_share = np.mean([roles.ROLES[r] in roles.ROLES[8:] for r in roles_])
    assert big_share == pytest.approx(1 - roles.CUT_QUANTILES["big"][2], abs=0.01)
    post = roles.soft_membership(parent, x)
    np.testing.assert_allclose(post.sum(axis=1), 1.0)
    assert np.all(post >= 0)


def test_rescored_window_uses_one_parent_and_the_latest_season() -> None:
    """#382: prior seasons are scored under the current parent, not their own."""
    x_old, _ = _clusters(6)
    x_new, _ = _clusters(7, shift=0.4)
    minutes = np.full(len(x_old), 2000.0)
    own = roles.fit_parent(2010, (2010,), x_old, minutes, None)  # the old season's own parent
    current = roles.fit_parent(
        2012, (2010, 2011), np.vstack([x_old, x_new]), np.r_[minutes, minutes], own
    )
    ids_old = np.arange(len(x_old), dtype=np.int64)
    ids_new = ids_old[: len(x_old) // 2]  # half the players miss 2011
    frames, latest = roles.rescore_window(
        current, [(2010, x_old, ids_old), (2011, x_new[: ids_new.size], ids_new)]
    )
    assert [int(f["season_start_year"][0]) for f in frames] == [2010, 2011]
    assert all(int(f["parent_season"][0]) == 2012 for f in frames)
    under_current = roles.soft_membership(current, x_old)
    soft_old = np.column_stack([frames[0][f"p{k:02d}"] for k in range(roles.K)])
    np.testing.assert_allclose(soft_old, under_current)
    # Players who played in 2011 take 2011; the others fall back to 2010, not to league shares.
    i, j = int(ids_new[0]), int(ids_old[-1])
    np.testing.assert_allclose(latest[i][1], roles.soft_membership(current, x_new[:1])[0])
    np.testing.assert_allclose(latest[j][1], under_current[-1])
    np.testing.assert_allclose(latest[j][0], roles.classic_onehot(current, x_old[-1:])[0])
    assert len(latest) == ids_old.size
