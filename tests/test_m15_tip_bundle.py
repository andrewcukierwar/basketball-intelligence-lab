"""The rule of the T-0 study, on invented intervals."""

import sys
from pathlib import Path

import pytest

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
