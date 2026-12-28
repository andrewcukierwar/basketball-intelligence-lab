"""Direct H2 input ablation must affect both design and attribution, never originals."""

import runpy
from pathlib import Path

import numpy as np
import pytest

m = runpy.run_path(str(Path(__file__).parents[1] / "scripts/m15_head_refits.py"))
remove = m["remove"]


@pytest.mark.parametrize("group", sorted(m["GROUPS"]))
def test_removal(group):
    names = [
        "calibration",
        *m["FACTORS"],
        *m["PRESS_SK"],
        "extra_load",
        "team_o",
        "team_d",
        "team_pace",
        "rest",
        "schedule",
        "travel",
        "altitude",
    ]
    source = {
        "names": names,
        "x_design": np.ones((2, 2, len(names))),
        "player_raw": dict.fromkeys(names),
    }
    for side in ["off", "def"]:
        for level in ["team", "player"]:
            source[side + "_" + level] = np.ones((4, 9))
    arm = remove(source, group)
    for i, name in enumerate(names):
        keep = name not in m["GROUPS"][group]
        assert (name in arm["player_raw"]) == keep
        assert (arm["x_design"][:, :, i] == int(keep)).all()
    for side in ["off", "def"]:
        for level in ["team", "player"]:
            key = side + "_" + level
            assert (source[key] == 1).all()
            for i, name in enumerate(m[side.upper() + "_SK"]):
                keep = group != "matchups" and name not in m["GROUPS"][group]
                assert (arm[key][:, i] == int(keep)).all()
    assert (source["x_design"] == 1).all()
    assert len(source["player_raw"]) == len(names)
