"""The rule of the T-0 study and its game context, on invented numbers."""

import sys
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from bil.models.apex.head import H2SeasonState
from bil.models.apex.tipoff import OFF_SK, GameFeatureFrame, score_h2_game_from_state

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import m15_tip_bundle as t  # noqa: E402

FINE = {"margin": [0, -1, 0.01], "total": [0, -1, 0.04], "log_loss": [0, -1, 0.0009]}


def found(both=None, ratio=None, minutes=(-1, -1, -1)):
    pairs = {"bundle_ratio - live": FINE | (both or {}), "ratio - live": FINE | (ratio or {})}
    seasons = {
        f"regular_{s}": {"differences": {"ratio - live": {"minutes": [m, m, m]}}}
        for s, m in zip(t.DECIDING, minutes, strict=True)
    }
    return {"regular": {"differences": pairs}} | seasons


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ({}, (True, True, True)),
        ({"both": {"log_loss": [0, -1, 0.00106]}}, (False, True, True)),
        ({"ratio": {"margin": [0, -1, 0.03]}}, (True, False, True)),
        ({"minutes": (-1, 0.1, -1)}, (True, True, False)),
    ],
)
def test_each_part_of_the_rule_is_read_alone(change, said):
    assert tuple(t.rule(found(**change)).values()) == said


def test_a_moved_context_stays_right_when_minutes_change():
    k = len(OFF_SK)
    names = ("o_shooting", "d_shooting", "star_max", "crowding", "extra_load")
    new = H2SeasonState(
        2024, names, np.array([[1.1, 0.9, 0.2, -0.1, 0.05], [0.8, 0.7, 0.1, 0.1, -0.2]]),
        np.zeros(k), np.ones(k), np.zeros(k), np.ones(k), np.full((k, 2), 0.3), 13.0, 13.5,
    )  # fmt: skip
    rng = np.random.default_rng(3)
    players = pd.DataFrame(
        {"player_id": range(16), "team_id": [1] * 8 + [2] * 8, "minutes": [30.0] * 16}
        | {c: rng.normal(size=16) for c in ("o_rating", "d_rating", "o_shooting", "d_shooting")}
        | {c: rng.normal(size=16) for c in OFF_SK}
    )
    old = GameFeatureFrame(
        "g", 2024, "2024-01-01", datetime(2024, 1, 2, tzinfo=UTC), 1, 2, False, 1.0, 2.5, 220.0,
        players,
    )  # fmt: skip
    truth = replace(old, ctx_margin_base=1.75, ctx_total_base=223.0)
    said = score_h2_game_from_state(truth, new)
    held = t.moved(old, new, said.h2_margin, said.h2_total)
    minutes = {1: {0: 40.0, 1: 40.0, 2: 40.0, 3: 40.0, 4: 40.0, 5: 40.0}}
    a, b = (score_h2_game_from_state(f, new, minutes) for f in (held, truth))
    assert (a.h2_margin, a.h2_total) == pytest.approx((b.h2_margin, b.h2_total), abs=1e-9)
    assert abs(b.h2_margin - said.h2_margin) > 0.01  # the minutes did change the forecast
