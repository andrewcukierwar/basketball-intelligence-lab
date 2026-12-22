"""The anchored simulator with constants refitted every season (#841).

Protocol: docs/research/m12-sim-refit-protocol.md.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np

from bil.evaluation import m12_anchored as an
from bil.evaluation.m12_sim_minutes import paired
from bil.evaluation.sub13_baseline import DEV
from bil.evaluation.sub13_development import digest, write
from bil.models.m12_anchored_sim import Constants

SEASONS = (2024, 2025)
GUARDS = ("total", "margin", "pra")


def before(season: int) -> tuple[int, int]:
    """The two seasons whose games set the constants for ``season``."""
    return season - 2, season - 1


def constants(path: Path, inputs: Path, seasons: Sequence[int]) -> Constants:
    record = json.loads(path.read_text())
    if record["inputs_sha256"] != digest(inputs) or record["seasons"] != list(seasons):
        raise ValueError(f"{path.name} was fitted on other inputs or seasons")
    return Constants.load(record["constants"]["anchored"])


def switch(checks: Mapping[str, Mapping[str, bool]], gaps: Mapping[str, Any]) -> bool:
    old, new = checks["fixed"], checks["refit"]
    kept = all(new[c] for c, ok in old.items() if ok)
    worse = any(gaps[g]["ci95"][0] > 0 for g in GUARDS)
    return bool(new["home_away_correlation"] and kept and not worse)


def compare(inputs: Path, fixed: Path, folder: Path) -> dict[str, Any]:
    t = an.load(inputs)
    games = an.games_of(t, SEASONS)
    r = an.real(t, games)
    refit = {s: constants(folder / f"constants-{s}.json", inputs, before(s)) for s in SEASONS}
    old = constants(fixed, inputs, DEV)
    plans = {"fixed": dict.fromkeys(SEASONS, old), "refit": refit}
    runs: dict[str, list[dict[str, Any]]] = {}
    out: dict[str, Any] = {
        "issue": 841, "tier": "retrospective_exposed", "prospective_claim": False,
        "inputs_sha256": digest(inputs), "checks": {}, "summary": {},
    }  # fmt: skip
    periods = {"all": np.ones(len(games), dtype=bool), **{str(s): r.season == s for s in SEASONS}}
    with ProcessPoolExecutor(an.WORKERS, initializer=an._start, initargs=(inputs, SEASONS)) as pool:
        for name, plan in plans.items():
            found: list[Any] = [None] * len(games)
            for s, k in plan.items():
                at = np.flatnonzero(r.season == s)
                for i, g in zip(at, an.play(pool, at, k, an.DRAWS, full=True), strict=True):
                    found[i] = g
            runs[name] = found
            out["summary"][name] = {p: an.summary(t, games, r, found, at) for p, at in periods.items()}  # noqa: E501  # fmt: skip
    for name, plan in plans.items():
        # Each season is timed with its own constants; both together count as the slower one.
        rate = {str(s): an.speed([g for g, y in zip(games, r.season, strict=True) if y == s], k) for s, k in plan.items()}  # noqa: E501  # fmt: skip
        rate["all"] = min(rate.values())
        out["checks"][name] = {p: an.checks(s, rate[p]) for p, s in out["summary"][name].items()}
    out["paired"] = {}
    for p, at in periods.items():
        pick = np.flatnonzero(at)
        a, b = ([runs[v][i] for i in pick] for v in ("refit", "fixed"))
        out["paired"][p] = paired(a, b, t, r.week[pick])
    out["switch"] = switch({v: out["checks"][v]["all"] for v in plans}, out["paired"]["all"])
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=("fit", "compare"))
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--folder", type=Path, required=True)
    parser.add_argument("--season", type=int, choices=SEASONS)
    parser.add_argument("--fixed", type=Path)
    a = parser.parse_args(argv)
    if a.step == "fit":
        if a.season is None:
            parser.error("fit needs --season")
        an.fit(a.inputs, a.folder / f"constants-{a.season}.json", before(a.season))
        return 0
    if a.fixed is None:
        parser.error("compare needs --fixed")
    result = compare(a.inputs, a.fixed, a.folder)
    write(a.folder / "results.json", result)
    print("switch", result["switch"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
