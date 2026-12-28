"""Historical H2 direct-input ablations. Run as a standalone offline process."""

import json
import sys
import time
from pathlib import Path
from typing import Any
from unittest.mock import patch

import duckdb
import numpy as np

from bil.models.apex import runner
from bil.models.apex.head import fit_h2_head_with_states
from bil.models.apex.tipoff import DEF_SK, FACTORS, OFF_SK, PRESS_SK

GROUPS = {
    "factors": set(FACTORS),
    "matchups": set(),
    "hustle": {"shot_pressure_screens", "deflections"},
    "team": {"team_o", "team_d", "team_pace"},
    "schedule": {"schedule", "rest", "travel", "altitude"},
    "pressure": set(PRESS_SK) | {"extra_load"},
}


def remove(inputs: dict[str, Any], group: str) -> dict[str, Any]:
    """Remove direct columns and their ledger entries before fitting either stage."""
    out = inputs.copy()
    cols = GROUPS[group]
    names = inputs["names"]
    known = set(names) | set(OFF_SK) | set(DEF_SK)
    if not cols <= known:
        raise ValueError("unknown input")
    out["x_design"] = inputs["x_design"].copy()
    out["player_raw"] = inputs["player_raw"].copy()
    for name in cols.intersection(names):
        out["x_design"][:, :, names.index(name)] = 0
        out["player_raw"].pop(name, None)
    for side, skills in (("off", OFF_SK), ("def", DEF_SK)):
        mask = [group == "matchups" or name in cols for name in skills]
        for level in ("team", "player"):
            key = f"{side}_{level}"
            out[key] = inputs[key].copy()
            out[key][:, mask] = 0
    return out


def run(root: Path) -> dict[str, Any]:
    archive = Path(str(root) + "-replay")
    with duckdb.connect() as db:
        cal = db.execute(
            "select * from read_parquet(?) where s between 2014 and 2024 order by d,g,hm desc",
            [str(archive / "apex_v3_calendar_2027.parquet")],
        ).fetchdf()
        saved = db.execute(
            """select game_id,h2_margin,h2_total from read_parquet(?)
            where season_end between 2016 and 2024 order by game_id""",
            [str(archive / "apex_v3_forecasts_2027.parquet")],
        ).fetchdf()
    inputs: dict[str, Any] = {}

    def capture(**kwargs: Any) -> Any:
        inputs.update(kwargs)
        return fit_h2_head_with_states(**kwargs)

    # Capture the unmodified runner's design once. Do not edit pinned modules.
    paths = runner.RunnerPaths(Path.cwd(), root, archive)
    started = time.perf_counter()
    with patch.object(runner, "fit_h2_head_with_states", capture):
        baseline = runner.run_h2_with_frames(paths, cal, max_season_end=2024)[0]
    fields = ["h2_margin", "h2_total"]
    rebuilt = baseline.sort_values("game_id")
    if not np.array_equal(rebuilt.game_id, saved.game_id) or not np.allclose(
        rebuilt[fields], saved[fields], rtol=0, atol=1e-7
    ):
        raise ValueError("archived baseline mismatch")
    if baseline.game_id.duplicated().any() or baseline.is_standin.any():
        raise ValueError("unexpected sample")
    result = {}
    for arm in ["baseline", *GROUPS]:
        if arm == "baseline":
            df = baseline
        else:
            started = time.perf_counter()
            df = fit_h2_head_with_states(**remove(inputs, arm))[0]
        if not np.array_equal(df.game_id, baseline.game_id):
            raise ValueError("changed games")
        err = df[fields].to_numpy() - inputs["y"]
        if not np.isfinite(err).all():
            raise ValueError("missing forecast or result")
        row: dict[str, Any] = {"seconds": time.perf_counter() - started}
        for phase, n in [(False, 3690), (True, 253)]:
            mask = (inputs["seasons"] >= 2022) & (inputs["is_playoffs"] == phase)
            if mask.sum() != n:
                raise ValueError("unexpected coverage")
            row["PO" if phase else "RS"] = np.sqrt(np.mean(err[mask] ** 2, axis=0)).tolist()
        result[arm] = row
    return result


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1])), indent=2))
