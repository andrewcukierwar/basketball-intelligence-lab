from dataclasses import replace
from datetime import date

import numpy as np
import pytest

from bil.evaluation.m11 import (
    ContextHead,
    align,
    daily_head,
    game_raw,
    possession_ratings,
    possession_scores,
)
from bil.evaluation.m11_ratings import DailyRatings, RatingSnapshot
from bil.models.rapm.multiseason import CONTEXT_COLUMNS, Rows, pre_possession_features
from bil.models.team_outcomes import BoxIndex, Game

DAY = date(2023, 10, 25)


def snapshots() -> tuple[RatingSnapshot, DailyRatings]:
    rating = RatingSnapshot(
        "example",
        "frozen",
        DAY,
        2023,
        np.arange(1, 11),
        np.arange(10, dtype=float),
        np.arange(10, dtype=float) / 2,
        native_level=111.0,
        native_gamma=np.zeros(len(CONTEXT_COLUMNS)),
    )
    return rating, DailyRatings("example", "frozen", {(2023, DAY): rating})


def rows() -> Rows:
    day = DAY.toordinal()
    return Rows(
        season=np.array([2023, 2023]),
        playoff=np.array([False, False]),
        day=np.array([day, day]),
        game=np.array([0, 0]),
        game_ids=("game",),
        team_game=np.array([0, 1]),
        possession_seq=np.array([1, 2]),
        period=np.array([1, 1]),
        y=np.array([200.0, 0.0]),
        offense=np.array([[1, 2, 3, 4, 5], [6, 7, 8, 9, 10]]),
        defense=np.array([[6, 7, 8, 9, 10], [1, 2, 3, 4, 11]]),
        context=pre_possession_features(
            {
                "period": np.array([1, 1]),
                "offense_home": np.array([True, False]),
                "home_before": np.array([0, 2]),
                "away_before": np.array([0, 0]),
                "elapsed_before_ms": np.array([0, 718_000]),
                "neutral": np.array([False, False]),
                "neutral_unknown": np.array([False, False]),
            }
        ),
        no_livedata=np.array([False, False]),
    )


def test_context_is_shared_and_independent_of_actual_outcome() -> None:
    rating, adapter = snapshots()
    data = rows()
    idx = np.array([0, 1])
    gamma = np.zeros(len(CONTEXT_COLUMNS))
    gamma[CONTEXT_COLUMNS.index("offense_home")] = 2
    gamma[CONTEXT_COLUMNS.index("end_of_period")] = -32
    head = ContextHead(111, gamma, date(2023, 4, 9))
    np.testing.assert_allclose(head.offset(data, idx), [2, -34])
    scored = possession_ratings(data, idx, adapter)
    altered = replace(rating, native_gamma=gamma * 4)
    other = replace(adapter, days={(2023, DAY): altered})
    changed_y = replace(data, y=np.array([0.0, 400.0]))
    both = possession_ratings(changed_y, idx, other)
    np.testing.assert_array_equal(scored.signal, both.signal)
    np.testing.assert_allclose(head.offset(changed_y, idx), head.offset(data, idx))
    assert scored.native is not None and both.native is not None
    np.testing.assert_allclose(both.native - scored.native, [8, -136])
    assert scored.fallback_offense.sum(axis=1).tolist() == [0, 0]
    assert scored.fallback_defense.sum(axis=1).tolist() == [0, 1]
    with pytest.raises(ValueError, match="overlapping"):
        replace(head, fit_through=DAY).offset(data, idx)


def test_projected_rotation_ignores_same_day_actual_minutes_and_future_rating() -> None:
    rating, adapter = snapshots()
    game = Game("game", 2023, DAY, False, "home", "away", ("home", "away"), 5)
    prior = date(2023, 10, 24)
    history = BoxIndex(
        team_games={
            (2023, "home"): [(prior, "earlier"), (DAY, "game")],
            (2023, "away"): [(prior, "earlier"), (DAY, "game")],
        },
        minutes={
            ("earlier", "home"): {1: 10},
            ("earlier", "away"): {2: 10},
            ("game", "home"): {1: 12},
            ("game", "away"): {2: 14},
        },
        player_days={1: [prior, DAY], 2: [prior, DAY], 3: [DAY]},
        player_teams={1: ["home", "home"], 2: ["away", "away"], 3: ["home"]},
    )
    before, _ = game_raw([game], history, adapter, 100, view="projected")
    actual, _ = game_raw([game], history, adapter, 100, view="actual")
    history.minutes["game", "home"] = {3: 48}
    future = date(2023, 10, 26)
    future_rating = replace(rating, as_of_date=future, o_impact=rating.o_impact + 100)
    plus_future = replace(adapter, days={**adapter.days, (2023, future): future_rating})
    after, _ = game_raw([game], history, plus_future, 100, view="projected")
    changed, _ = game_raw([game], history, plus_future, 100, view="actual")
    np.testing.assert_array_equal(before, after)
    assert changed[0] != actual[0]
    with pytest.raises(ValueError, match="clock mismatch"):
        game_raw(
            [game],
            history,
            replace(adapter, days={(2023, DAY): future_rating}),
            100,
            view="projected",
        )
    with pytest.raises(ValueError, match="before the cutoff"):
        daily_head([game, game, game], np.zeros(3))


def test_identical_unique_keys_and_paired_bootstrap() -> None:
    np.testing.assert_array_equal(align([("a", 1), ("b", 2)], [("b", 2), ("a", 1)]), [1, 0])
    with pytest.raises(ValueError, match="keys differ"):
        align(["a"], ["b"])
    with pytest.raises(ValueError, match="Duplicate"):
        align(["a", "a"], ["a", "a"])
    y = np.array([100.0, 0.0, 200.0])
    result = possession_scores(y, np.array([1, 1, 2]), {"a": y, "b": y + 2}, ("a",))
    assert result["mse"] == {"a": 0, "b": 4}
    assert result["paired"]["b_minus_a"] == {"delta": 4, "ci95_game": [4, 4]}


def test_context_builder_ignores_terminal_inputs_and_clamps_period_boundary() -> None:
    raw = {
        "period": np.array([2, 2, 2]),
        "offense_home": np.array([True, False, True]),
        "neutral": np.array([False, False, True]),
        "neutral_unknown": np.array([False, False, False]),
        "home_before": np.array([10, 10, 10]),
        "away_before": np.array([8, 8, 8]),
        "elapsed_before_ms": np.array([718_000, 1_438_000, 723_000]),
        "model_points": np.array([0, 1, 2]),
        "elapsed_after_ms": np.array([1_438_000, 1_438_000, 1_438_000]),
        "home_after": np.array([100, 100, 100]),
    }
    original = pre_possession_features(raw)
    poisoned = pre_possession_features(
        {
            **raw,
            "model_points": raw["model_points"] + 900,
            "elapsed_after_ms": raw["elapsed_after_ms"] - 250_000,
            "home_after": raw["home_after"] + 10_000,
        }
    )
    np.testing.assert_array_equal(original, poisoned)
    np.testing.assert_array_equal(original[:, CONTEXT_COLUMNS.index("end_of_period")], [0, 1, 0])
    np.testing.assert_array_equal(original[:, CONTEXT_COLUMNS.index("offense_home")], [1, -1, 0])


def test_nullable_player_uncertainty() -> None:
    rating, _ = snapshots()
    mixed = np.array([0.2, *([np.nan] * 9)])
    assert replace(rating, uncertainty_std=mixed).uncertainty_std is mixed
    mixed[0] = np.inf
    with pytest.raises(ValueError, match="uncertainty"):
        replace(rating, uncertainty_std=mixed)


def test_canonical_parquet_uses_strict_parent_clock(tmp_path) -> None:
    import duckdb

    from bil.evaluation.m11_ratings import canonical_parquet

    path = tmp_path / "ratings.parquet"
    with duckdb.connect() as db:
        db.sql("""
            SELECT 2023 season, DATE '2023-10-25' as_of_date, 1 player_id,
                   1.0 o_impact, 2.0 d_impact, 3.0 total_impact,
                   'pipm' model_id, 'digest' config_hash, 'pregame' clock_type,
                   DATE '2023-10-24' fit_through
        """).write_parquet(str(path))
        adapter = canonical_parquet("pipm", "digest", path)
        assert adapter.snapshot(2023, DAY).total_impact.tolist() == [3.0]
        future = tmp_path / "future.parquet"
        db.read_parquet(str(path)).project("* REPLACE (as_of_date AS fit_through)").write_parquet(
            str(future)
        )
        with pytest.raises(ValueError, match="chronology"):
            canonical_parquet("pipm", "digest", future)


def _asymmetric_world(days: list[date]) -> tuple[Rows, DailyRatings]:
    """Ten centered on-court players plus 30 inactive (-1.7, -0.3) replacement entries."""
    rng = np.random.default_rng(403)
    o = rng.normal(0, 2, 10)
    d = rng.normal(0, 1, 10)
    o -= o.mean()
    d -= d.mean()
    ids = np.arange(1, 41)
    o_all = np.r_[o, np.full(30, -1.7)]
    d_all = np.r_[d, np.full(30, -0.3)]
    per_day = 40
    n = per_day * len(days)
    offense = np.empty((n, 5), dtype=np.int64)
    defense = np.empty((n, 5), dtype=np.int64)
    lineup = rng.permutation(10) + 1
    for k in range(n):  # alternate the two units, so the true signal averages exactly 0
        a, b = (lineup[:5], lineup[5:]) if k % 2 == 0 else (lineup[5:], lineup[:5])
        offense[k], defense[k] = a, b
    truth = o[offense - 1].sum(axis=1) - d[defense - 1].sum(axis=1)
    day = np.repeat([x.toordinal() for x in days], per_day)
    season = np.repeat([x.year if x.month >= 7 else x.year - 1 for x in days], per_day)
    data = Rows(
        season=season,
        playoff=np.zeros(n, dtype=bool),
        day=day,
        game=np.arange(n),
        game_ids=tuple(f"g{k}" for k in range(n)),
        team_game=np.arange(n),
        possession_seq=np.ones(n, dtype=np.int64),
        period=np.ones(n, dtype=np.int64),
        y=111.0 + truth + rng.normal(0, 0.1, n),
        offense=offense,
        defense=defense,
        context=np.zeros((n, len(CONTEXT_COLUMNS))),
        no_livedata=np.zeros(n, dtype=bool),
    )
    snaps = {
        (int(s), x): RatingSnapshot("asym", "frozen", x, int(s), ids, o_all, d_all)
        for s, x in zip(season[::per_day], days, strict=True)
    }
    return data, DailyRatings("asym", "frozen", snaps)


def test_calibrated_view_removes_asymmetric_prior_level_bias() -> None:
    from bil.evaluation.m11 import (
        development_intercepts,
        development_possessions,
        fit_shared_context,
        mse_decomposition,
    )

    days = [date(2022, 11, 1), date(2023, 1, 5), date(2023, 11, 1), date(2024, 1, 5)]
    data, adapter = _asymmetric_world(days)
    head = fit_shared_context(data, date(2023, 7, 1))
    dev = development_possessions(data)
    outer = np.flatnonzero(data.day >= date(2023, 7, 1).toordinal())
    assert dev.size == outer.size == 80
    signals = {
        "asym": possession_ratings(data, dev, adapter).signal,
        "hca": np.zeros(dev.size),
    }
    alpha = development_intercepts(data, dev, head, signals)
    assert alpha["hca"] == pytest.approx(0.0, abs=1e-9)  # the OLS head already fits the level
    # Unweighted centering adds -5 (mean O - mean D) = +5.25 to every prediction.
    assert alpha["asym"] == pytest.approx(5 * (-1.7 * 0.75 + 0.3 * 0.75), abs=0.05)

    y = data.y[outer]
    matched = (
        head.level + head.offset(data, outer) + possession_ratings(data, outer, adapter).signal
    )
    bias = mse_decomposition(y, matched)
    calibrated = mse_decomposition(y, matched + alpha["asym"])
    assert bias["bias_sq"] > 25  # about 5.25 points per 100 squared
    assert calibrated["bias_sq"] < 0.01
    assert calibrated["var_mse"] == pytest.approx(bias["var_mse"])
    assert bias["mean_error"] ** 2 + bias["var_mse"] == pytest.approx(np.mean((y - matched) ** 2))


def test_development_intercepts_reject_outer_or_playoff_possessions() -> None:
    from bil.evaluation.m11 import development_intercepts, fit_shared_context

    days = [date(2022, 11, 1), date(2023, 11, 1)]
    data, _ = _asymmetric_world(days)
    head = fit_shared_context(data, date(2023, 7, 1))
    later = np.flatnonzero(data.day >= date(2023, 7, 1).toordinal())
    with pytest.raises(ValueError, match="before 2023-07-01"):
        development_intercepts(data, later, head, {"x": np.zeros(later.size)})
    early = np.flatnonzero(data.day < date(2023, 7, 1).toordinal())
    po = replace(data, playoff=np.ones(data.y.size, dtype=bool))
    with pytest.raises(ValueError, match="regular-season"):
        development_intercepts(po, early, head, {"x": np.zeros(early.size)})
    late_head = replace(head, fit_through=date(2023, 7, 1))
    with pytest.raises(ValueError, match="fit before"):
        development_intercepts(data, early, late_head, {"x": np.zeros(early.size)})


def test_possession_scores_report_bias_variance_decomposition() -> None:
    y = np.array([1.0, 3.0, 5.0])
    out = possession_scores(y, np.array([1, 1, 2]), {"a": y - 2, "b": y}, ("b",))
    assert out["decomposition"]["a"] == {"mean_error": 2.0, "bias_sq": 4.0, "var_mse": 0.0}
    assert out["decomposition"]["b"]["bias_sq"] == 0.0
