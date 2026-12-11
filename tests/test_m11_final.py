from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from bil.evaluation import m11_final as final
from bil.evaluation import m11_inputs, m11_run
from bil.evaluation.m11_ratings import DailyRatings, RatingSnapshot
from bil.models.rapm.multiseason import CONTEXT_COLUMNS

DAY = date(2023, 10, 25)


def ratings(model: str) -> DailyRatings:
    snapshot = RatingSnapshot(
        model, "frozen", DAY, 2023, np.array([1, 2]), np.array([1.0, -1.0]), np.zeros(2)
    )
    return DailyRatings(model, "frozen", {(2023, DAY): snapshot})


def test_arms_are_one_per_family_with_v1_arms_first() -> None:
    assert final.ARMS[: len(final.V1_ARMS)] == final.V1_ARMS
    assert set(final.FRONTIER) <= set(final.ARMS)
    assert len(set(final.ARMS)) == len(final.ARMS) == 10
    assert set(final.BASE) <= set(final.ARMS)
    assert {spec["arm"] for spec in final.MECHANISMS.values()} <= set(final.ARMS)


def test_blend_slope_recovers_the_optimal_weight() -> None:
    rng = np.random.default_rng(1)
    truth = rng.normal(0, 5, 4000)
    model, reference = truth + rng.normal(0, 1, 4000), rng.normal(0, 5, 4000)
    y = truth + rng.normal(0, 3, 4000)
    cluster = np.repeat(np.arange(400), 10)
    right = final.blend_slope(y, truth, reference, cluster, resamples=300)
    assert right["slope"] == pytest.approx(1.0, abs=0.05)
    assert right["weight_on_model"] == pytest.approx(1.0, abs=0.03)
    low, high = right["ci95_game"]
    assert low <= right["slope"] <= high
    wrong = final.blend_slope(y, reference, truth, cluster, resamples=300)
    assert wrong["slope"] == pytest.approx(-1.0, abs=0.05)
    even = final.blend_slope(y, truth + 1.0, truth - 1.0, cluster, resamples=100)
    assert even["slope"] == pytest.approx(0.0, abs=0.05)
    assert model.shape == y.shape
    same = final.blend_slope(y, truth, truth, cluster, resamples=10)
    assert same["slope"] is None


def test_ensemble_sets_and_weights() -> None:
    sets = final.ensembles()
    assert sets["base"] == final.BASE
    assert sets["all"] == final.ARMS
    assert set(sets["base+xpm"]) == {*final.BASE, "xpm"}
    assert "base+darko_dpm" not in sets
    assert len(sets["all-arc"]) == len(final.ARMS) - 1 and "arc" not in sets["all-arc"]
    rng = np.random.default_rng(2)
    a, b = rng.normal(size=500), rng.normal(size=500)
    target = 3.0 + 2.0 * a - 0.5 * b
    coef = final.fit_weights([a, b], target)
    assert coef == pytest.approx([3.0, 2.0, -0.5])
    assert final.apply_weights(coef, [a, b]) == pytest.approx(target)
    with pytest.raises(ValueError, match="differ in length"):
        final.apply_weights(coef, [a])


def test_ensemble_tests_cover_every_registered_contrast() -> None:
    rng = np.random.default_rng(3)
    y = rng.normal(size=300)
    predictions = {k: y + rng.normal(size=300) for k in final.ensembles()}
    clusters = {"game": np.repeat(np.arange(30), 10), "week": np.repeat(np.arange(3), 100)}
    out = final.ensemble_tests(y, predictions, clusters)
    assert set(out["increment"]) == set(final.ARMS) - set(final.BASE)
    assert set(out["unique"]) == set(final.ARMS)
    assert {"mse", "var_mse"} == set(out["gain"])
    games = final.ensemble_tests(y, predictions, clusters, var_mse=False)
    assert set(games["gain"]) == {"mse"}


def appearance(player: int, minutes: float, stocks: int, kind: str = "regular") -> Any:
    return SimpleNamespace(
        player_id=str(player),
        season_type=kind,
        minutes_ms=int(minutes * 60_000),
        stl=stocks,
        blk=None,
    )


def test_prior_profiles_use_regular_season_box_lines_only() -> None:
    logs = {
        2022: [appearance(p, 30.0 if p < 3 else 10.0, p) for p in range(10) for _ in range(40)]
        + [appearance(9, 48.0, 50, "playoffs")]
    }
    starters, specialists = final.prior_profiles(logs, 2022)
    assert starters == {0, 1, 2}
    # 40 games x 30 min = 1,200 minutes qualifies; 400 minutes does not.
    assert specialists == {2}
    assert final.prior_profiles(logs, 2021) == (set(), set())


def test_lineup_regimes_follow_the_registered_definitions() -> None:
    logs = {2022: [appearance(p, 30.0, 0) for p in range(1, 9) for _ in range(40)]}
    logs[2022] += [appearance(20, 30.0, 10) for _ in range(40)]
    column = {name: i for i, name in enumerate(CONTEXT_COLUMNS)}
    context = np.zeros((4, len(CONTEXT_COLUMNS)))
    context[0, column["period_4"]] = 1
    context[0, column["final_two_minutes"]] = 1
    context[0, column["margin_clipped"]] = -4
    context[1, column["margin_clipped"]] = 20
    context[2, column["final_two_minutes"]] = 1
    offense = np.array([[1, 2, 3, 4, 5]] * 2 + [[30, 31, 32, 33, 34]] * 2)
    defense = np.array([[6, 7, 8, 20, 40]] * 2 + [[35, 36, 37, 38, 20]] * 2)
    masks = final.lineup_regimes(np.full(4, 2023), offense, defense, context, logs)
    assert masks["starter_heavy"].tolist() == [True, True, False, False]
    assert masks["bench_heavy"].tolist() == [False, False, True, True]
    assert masks["def_specialist"].tolist() == [True, True, True, True]
    assert masks["clutch"].tolist() == [True, False, False, False]
    assert masks["blowout"].tolist() == [False, True, False, False]


def test_frozen_values_attach_cold_and_restore(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(m11_inputs, "canonical_parquet", lambda m, c, p: ratings(m))
    original = m11_run.REFERENCES
    with final.frozen_values({"bpm_bpm2": (-1.7, -0.3)}, {"xpm": -2.0}):
        assert m11_run.REFERENCES == final.ALL
        bpm = m11_inputs.canonical_parquet("bpm_bpm2", "h", Path("x"))
        xpm = m11_inputs.canonical_parquet("xpm", "h", Path("x"))
        arc = m11_inputs.canonical_parquet("arc", "h", Path("x"))
    snapshot = bpm.days[2023, DAY]
    assert snapshot.cold == (-1.7, -0.3) and snapshot.game_cold is None
    assert xpm.days[2023, DAY].cold == (0.0, 0.0) and xpm.days[2023, DAY].game_cold == -2.0
    assert arc.days[2023, DAY].game_cold is None
    assert m11_run.REFERENCES == original
    assert m11_inputs.canonical_parquet("arc", "h", Path("x")).model_id == "arc"


def test_file_drift_flags_changed_and_missing_files(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("a")
    import hashlib

    good = hashlib.sha256(b"a").hexdigest()
    assert final.file_drift({"a.py": good}, tmp_path) == []
    assert final.file_drift({"a.py": "0" * 64, "b.py": good}, tmp_path) == ["a.py", "b.py"]


def increment(mse: list[float], var: list[float], delta: float) -> dict[str, Any]:
    return {
        "mse": {"delta": delta, "ci95_game": mse},
        "var_mse": {"delta": delta, "ci95_game": var},
    }


def cohort(poss: dict[str, Any], games: dict[str, Any]) -> dict[str, Any]:
    unique = {n: increment([0.1, 1.0], [0.1, 1.0], 0.5) for n in final.ARMS}
    return {
        "ensembles": {"tests": {"increment": poss, "unique": unique}},
        "games": {"ensembles": {"tests": {"increment": games, "unique": unique}}},
    }


def test_orthogonality_and_mechanism_verdicts_apply_the_registered_rule() -> None:
    others = [n for n in final.ARMS if n not in final.BASE]
    null = increment([-1.0, 1.0], [-1.0, 1.0], -0.1)
    gold_poss = {n: null for n in others}
    gold_poss["current_pulse"] = increment([-2.0, -1.0], [-2.0, -0.5], -1.5)
    gold_poss["openrapm"] = increment([-2.0, -1.0], [-2.0, 0.5], -1.5)  # var_mse fails
    gold_games = {n: null for n in others}
    gold_games["arc"] = increment([-2.0, -0.1], [-2.0, -0.1], -1.0)
    silver_poss = {n: null for n in others}
    silver_games = {n: null for n in others}
    silver_games["arc"] = increment([-1.0, 1.0], [-1.0, 1.0], 0.2)  # Silver sign fails
    cohorts = {
        final.GOLD: cohort(gold_poss, gold_games),
        final.SILVER: cohort(silver_poss, silver_games),
    }
    signal = final.orthogonality(cohorts)
    assert (
        signal["current_pulse"]["orthogonal"] and signal["current_pulse"]["possession_orthogonal"]
    )
    assert not signal["openrapm"]["orthogonal"]
    assert not signal["arc"]["orthogonal"]
    assert not signal["darko_dpm"]["orthogonal"]
    verdicts = final.mechanism_verdicts(signal)
    assert verdicts["stint_level_kalman_filter"]["verdict"] == "promote"
    assert verdicts["full_block_covariance"]["verdict"] == "test_in_m12"
    assert verdicts["future_margin_stack_tuning"]["verdict"] == "test_in_m12"
    assert verdicts["box_adj_teammate_reallocation"]["verdict"] == "do_not_promote"
    assert verdicts["possession_scarcity_action_ev"]["verdict"] == "do_not_promote"


def test_correlation_matrix_handles_constant_series() -> None:
    x = np.array([1.0, 2.0, 3.0])
    out = final.correlation_matrix({"a": x, "b": -x, "c": np.zeros(3)})
    assert out["a"]["b"] == pytest.approx(-1.0)
    assert out["a"]["c"] is None
