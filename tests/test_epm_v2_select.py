"""Stage-2 tie order, paired intervals and the K0 guardrail for EPM v2 (#438)."""

from __future__ import annotations

import numpy as np
import pytest

from bil.models.epm.v2_run import V1
from bil.models.epm.v2_select import choose, k0_guardrail, paired, tie_order


def test_ties_prefer_raw_then_decay_order_then_penalty_order() -> None:
    names = [
        "skills|W2|8000_8000",
        "raw|CAREER-H365|4000_4000",
        "raw|W5-H365|16000_8000",
        "raw|W5-H365|4000_4000",
    ]
    assert choose(dict.fromkeys(names, 1.0), names) == "raw|W5-H365|4000_4000"
    pooled = dict.fromkeys(names, 1.0) | {"skills|W2|8000_8000": 1.0 - 2e-6}
    assert choose(pooled, names) == "skills|W2|8000_8000"
    pooled = dict.fromkeys(names, 1.0) | {"skills|W2|8000_8000": 1.0 - 5e-7}
    assert choose(pooled, names) == "raw|W5-H365|4000_4000"
    assert tie_order(V1.name) == (0, 0, 1)


def test_paired_delta_uses_whole_game_and_week_clusters() -> None:
    rng = np.random.default_rng(1)
    n = 400
    game = np.repeat(np.arange(40), 10).astype(str)
    day = 738_000 + np.repeat(np.arange(40), 10)
    y = rng.choice([0.0, 100.0, 200.0], size=n)
    better = y + rng.normal(0, 10, n)
    worse = y + rng.normal(0, 50, n)
    out = paired(y, better, worse, game, day)
    assert out["delta"] < 0
    assert out["ci95_game"][1] < 0 and out["ci95_week"][1] < 0
    assert out == paired(y, better, worse, game, day)  # seeded


def test_k0_guardrail_centers_each_role_and_sums_to_total() -> None:
    rng = np.random.default_rng(2)
    players = {"2021": np.arange(60), "2022": np.arange(30, 90)}
    errors = {}
    for s, ids in players.items():
        base = rng.normal(0, 1, (ids.size, 2))
        # A constant level shift per role is removed by centering.
        errors[s] = {"cand": base + [5.0, -3.0], "ref": base}
    out = k0_guardrail(errors, players, "cand", "ref")
    assert out["rmse_delta"] == pytest.approx(0.0, abs=1e-12)
    assert out["unique_players"] == 90 and out["player_seasons"] == 120
    for s in errors:
        errors[s]["cand"] = errors[s]["ref"] * 2
    assert k0_guardrail(errors, players, "cand", "ref")["ci95_player"][0] > 0.01
