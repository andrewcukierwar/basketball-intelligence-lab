"""The Tier 1 head bundle: the agreed changes of #1028, #1033 and #1034 judged together (#1035).

``python scripts/m15_head_bundle.py BUNDLE CREWS PICKS OUT.json [LAST [RATINGS]]``. A recent
home edge inside the head, lineup usage, and the schedule, incentive, referee and refit inputs that
passed before, with and without the nine matchup terms. RATINGS is a replay with another engine:
its arms are still scored against today's head on today's ratings. LAST 2026 is the one later look, after everything is frozen.
"""

from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from m15_absences import player_state, team_table, terms
from m15_context_bundle import CHANNELS, DECIDING, FINAL, columns, errors, fit, passes, weights
from m15_head_cleanup import bias, pruned, recent_home
from m15_rating_score import arm
from m15_schedule_features import captured

HOME_LIFE = 730.0  # days, chosen on 2018-19 to 2020-21 in the first test
HOME_SD = 0.1


def with_home_edge(inputs: dict[str, Any], days: Any, forecast: Any) -> dict[str, Any]:
    """One more input: the recent miss at home, with a starting weight of one."""
    home = inputs["x_design"][:, 0, inputs["names"].index("calibration")]
    # Forecasts from 2016-17 on were made from earlier seasons only.
    miss = np.where(inputs["seasons"] >= 2017, inputs["y"][:, 0] - forecast, np.nan)
    edge = recent_home(days, home, miss, HOME_LIFE)
    column = np.stack([edge, np.zeros(len(edge))], 1)[:, :, None]
    return inputs | {
        "names": [*inputs["names"], "home_recent"],
        "x_design": np.concatenate([inputs["x_design"], column], axis=2),
        "b0": np.concatenate([inputs["b0"], [[1.0], [0.0]]], axis=1),
        "prior_sd": np.append(inputs["prior_sd"], HOME_SD),
    }


def run(
    bundle: Path, crews: Path, picks: Path, last: int, ratings: Path | None = None
) -> dict[str, Any]:
    today, inputs = captured(bundle, last)
    base = today
    if ratings:
        base, inputs = arm(ratings, bundle, last)
        if not np.array_equal(base.game_id, today.game_id):
            raise ValueError("other games")
    truth, seasons, po = inputs["y"], inputs["seasons"], inputs["is_playoffs"]
    when = pd.DatetimeIndex(base.game_date)
    days = when.map(lambda d: d.toordinal()).to_numpy()
    months = when.year * 12 + when.month
    extra = columns(base, inputs, bundle / "game_context.parquet", crews, picks)
    early = (seasons >= 2017) & (seasons < DECIDING[0])
    extra |= terms(team_table(player_state(bundle, last)), base, early)
    old = tuple(n for k in FINAL for n in CHANNELS[k])
    plain = pruned(inputs, match=True, pressure=False)
    edge = with_home_edge(inputs, days, base.h2_margin.to_numpy())
    both = pruned(edge, match=True, pressure=False)
    arms = {
        "bundle": (both, (*old, "usage"), months),
        "home_edge": (edge, (), None),
        "refits_only": (inputs, (), months),
        "without_home_edge": (plain, (*old, "usage"), months),
        "without_usage": (both, old, months),
        "with_matchups": (edge, (*old, "usage"), months),
        "before": (inputs, old, months),
    }
    if last > DECIDING[-1]:
        arms = {"with_matchups": arms["with_matchups"]}
    judged = DECIDING if last == DECIDING[-1] else tuple(range(DECIDING[-1] + 1, last + 1))
    parts = {
        "regular": np.isin(seasons, judged) & ~po,
        "playoffs": np.isin(seasons, judged) & po,
        **{f"regular_{s}": (seasons == s) & ~po for s in judged},
    }
    with ThreadPoolExecutor(3) as pool:
        jobs = {k: pool.submit(fit, x, extra, n, m) for k, (x, n, m) in arms.items()}
        yearly = pool.submit(fit, edge, extra, (*old, "usage"))
        found = {k: j.result()[0] for k, j in jobs.items()}
        signs = weights(yearly.result()[1], extra, (*old, "usage"), judged)
    home = inputs["x_design"][:, 0, inputs["names"].index("calibration")]
    scored = {k: errors(f, today, truth, parts) for k, f in found.items()}
    return {
        "seasons": judged,
        "games": {k: int(v.sum()) for k, v in parts.items()},
        "home_bias": {k: bias(f, truth, home, parts) for k, f in {"now": today, **found}.items()},
        "arms": scored,
        "passes": {k: passes(v) for k, v in scored.items()},
        "weights": signs,
    }


if __name__ == "__main__":
    *paths, out = (Path(a) for a in sys.argv[1:5])
    said = run(
        *paths, int(sys.argv[5]) if len(sys.argv) > 5 else 2024, *(Path(a) for a in sys.argv[6:7])
    )
    with out.open("x") as handle:
        handle.write(json.dumps(said, indent=1) + "\n")
    for k_, v_ in said["arms"].items():
        print(
            k_,
            said["passes"][k_],
            v_["regular"],
            "playoffs",
            v_["playoffs"]["margin"],
            said["home_bias"][k_],
        )
    print({k: v for k, v in said["weights"].items() if not v["stable"]})
