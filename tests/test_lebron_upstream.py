"""Tests for the #382 development comparison helpers."""

from __future__ import annotations

import hashlib
import inspect
import json
from pathlib import Path

import duckdb
import numpy as np
import pytest

from bil.models.lebron import penalty, rapm, upstream
from bil.models.rapm.multiseason import build_matrix


def test_with_target_replaces_one_fit_target_and_leaves_the_rest() -> None:
    off = np.array([[1, 2, 3, 4, 5]], dtype=np.int64)
    dfn = np.array([[6, 7, 8, 9, 10]], dtype=np.int64)
    rows = rapm.Rows(
        season=np.array([2020]),
        day=np.array([1]),
        y={"team:asof": np.array([100.0]), "none:asof": np.array([90.0])},
        design=build_matrix(off, dfn),
    )
    swapped = upstream.with_target(rows, "team:asof", np.array([80.0]))
    assert swapped.y["team:asof"][0] == 80.0
    assert rows.y["team:asof"][0] == 100.0  # the original rows are not modified
    assert swapped.y["none:asof"] is rows.y["none:asof"]


def test_design_is_fixed_in_advance() -> None:
    """Nothing is selected: the arms, contrasts and seasons are constants of the module."""
    assert set(upstream.PRIOR_SETS) == {
        f"{b}_{v}" for b in ("v3", "v4") for v in ("ii", "i", "iii")
    }
    for a, b in upstream.CONTRASTS:
        assert a in {*upstream.PRIOR_SETS, *upstream.LUCK_ARMS} and b in upstream.PRIOR_SETS
    for config, seasons in upstream.SEASONS.items():
        assert set(penalty.TEST) <= set(seasons)
        assert max(seasons) < rapm.DEV_END.year


def test_prior_table_variant_reads_under_the_primary_names(tmp_path: Path) -> None:
    """``PriorTable(variant=...)`` aliases ``<config>_<variant>_<side>`` to the (ii) names."""
    build = tmp_path / "processed" / "box"
    build.mkdir(parents=True)
    db = duckdb.connect()
    cols = ", ".join(
        f'{1.0 if v == "i" else 9.0} AS "{c}_{v}_{s}"'
        for c in rapm.CONFIGS
        for v in ("ii", "i")
        for s in ("off", "def")
    )
    db.execute(
        f"COPY (SELECT 2020 AS season_start_year, 7 AS player_id, {cols}) "
        f"TO '{build / 'descriptive.parquet'}' (FORMAT parquet)"
    )
    db.execute(
        f"COPY (SELECT 2020 AS season_start_year, 7 AS player_id, '0022000001' AS game_id, "
        f"DATE '2020-12-23' AS game_date, {cols}) TO '{build / 'asof.parquet'}' (FORMAT parquet)"
    )
    outputs = {
        name: hashlib.sha256((build / name).read_bytes()).hexdigest()
        for name in ("descriptive.parquet", "asof.parquet")
    }
    (build / "manifest.json").write_text(json.dumps({"outputs_sha256": outputs}))
    sha = hashlib.sha256((build / "manifest.json").read_bytes()).hexdigest()
    data_root = tmp_path / "data"
    table = rapm.PriorTable(data_root, {}, Path("processed/box"), sha, "i")
    assert table.descriptive(2020, "classic") == {7: (1.0, 1.0)}
    assert float(table.asof["2026_ii_off"][0]) == 1.0


def test_forecast_defaults_are_the_381_grids() -> None:
    defaults = inspect.signature(penalty.forecast).parameters
    assert defaults["fixed_alphas"].default == penalty.FIXED_ALPHAS
    assert defaults["scaled_lambdas"].default == penalty.SCALED_LAMBDAS


def _scored(base: float, arms: dict[str, float], games: list[str]) -> penalty.Scored:
    n = len(games)
    return penalty.Scored(
        y=[np.full(n, base)],
        game=[np.array(games)],
        day=[np.arange(n, dtype=np.int64)],
        base={k: [np.full(n, v)] for k, v in arms.items()},
        levels={"window": [np.zeros(n)]},
    )


def test_summarize_pairs_each_set_with_its_own_arm_keys() -> None:
    games = [f"g{i}" for i in range(40)]
    season_of = {g: (2020 if i < 20 else 2010) for i, g in enumerate(games)}
    scored = {
        "a": _scored(100.0, {"scaled:0.1": 99.0, "fixed:3000": 99.0, "prior": 99.0}, games),
        "b": _scored(100.0, {"scaled:0.025": 97.0, "fixed:3000": 97.0, "prior": 97.0}, games),
    }

    def arms(name: str) -> dict[str, str]:
        lam = "0.1" if name == "a" else "0.025"
        return {"frozen": f"scaled:{lam}|window", "fixed": "fixed:3000|window"}

    out = upstream.summarize(scored, "classic", season_of, [("a", "b")], base="a", arms_of=arms)
    assert out["mse"]["all"]["a"]["frozen"] == 1.0 and out["mse"]["all"]["b"]["frozen"] == 9.0
    assert out["contrasts"]["a_minus_b|frozen|all"]["delta"] == pytest.approx(-8.0)
    assert out["possessions"]["test_2020_22"] == 20
    shuffled = {**scored, "b": _scored(100.0, {"scaled:0.025": 97.0}, games[::-1])}
    with pytest.raises(ValueError, match="held-out possessions differ"):
        upstream.summarize(shuffled, "classic", season_of, [("a", "b")], base="a", arms_of=arms)
