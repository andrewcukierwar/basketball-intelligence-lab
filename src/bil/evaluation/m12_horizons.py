"""Runs every part of the multi-year, rookie, rest and playoff protocol (#793)."""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

from bil.evaluation import m12_impact_horizons as impact
from bil.evaluation import m12_playoff_horizons as playoff
from bil.evaluation import m12_rest_horizons as rest
from bil.evaluation import m12_skill_horizons as skill
from bil.evaluation.m12_horizon_inputs import Inputs, load
from bil.evaluation.sub13_baseline import DEV, STRESS
from bil.evaluation.sub13_development import digest, write

SEASONS = (*DEV, *STRESS)
_state: tuple[Inputs, impact.Ratings, skill.Rates] | None = None


def _start(path: Path) -> None:
    global _state
    d = load(path)
    _state = d, impact.rate_seasons(d), skill.season_rates(d)


def _call(task: tuple[str, tuple[Any, ...]]) -> Any:
    if _state is None:
        raise RuntimeError("worker was not started")
    d, r, rates = _state
    name, args = task
    if name == "impact":
        return impact.one(d, r, rates, *args)
    if name == "spread":
        return impact.trajectory(d, r, rates, *args)
    if name == "skill":
        return skill.skill_report(d, rates, impact.HORIZONS)
    if name == "rookie":
        return skill.rookie_report(d, rates)
    if name == "missed":
        return rest.risk_report(d)
    if name == "games":
        return rest.games_report(d, rates)
    if name == "playoffs":
        return playoff.playoff_report(d)
    return impact.rookie_impact(d, r, rates, *args)


def run(inputs: Path, output: Path) -> dict[str, Any]:
    if output.exists():
        raise FileExistsError(output)
    cells = [(y, h) for y in SEASONS for h in impact.HORIZONS]
    with ProcessPoolExecutor(5, initializer=_start, initargs=(inputs,)) as pool:
        parts = ("skill", "rookie", "missed", "games", "playoffs")
        alone = {n: pool.submit(_call, (n, ())) for n in parts}
        errors = dict(zip(cells, pool.map(_call, [("impact", c) for c in cells]), strict=True))
        d = load(inputs)
        aging = impact.report(d, errors)
        arm = aging["chosen"]
        newcomer = pool.submit(_call, ("newcomer", (arm,)))
        spread = dict(zip(cells, pool.map(_call, [("spread", (*c, arm)) for c in cells]), strict=True))  # noqa: E501  # fmt: skip
        record = {
            "issue": 793, "tier": "retrospective_exposed", "prospective_claim": False,
            "promoted": False, "market_input": False, "inputs_sha256": digest(inputs),
            "impact": aging, "impact_coverage": impact.coverage(spread),
            "rookie_impact": newcomer.result(), **{n: f.result() for n, f in alone.items()},
        }  # fmt: skip
    output.mkdir(parents=True)
    write(output / "results.json", record)
    return record


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("inputs", "output"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    a = parser.parse_args(argv)
    print(json.dumps(run(a.inputs, a.output), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
