"""#794's season-to-date value for the export: hindsight, never an input to a forecast (#865).

It runs as its own program and no other module may import it, so the forecasting code cannot
reach the descriptive one. ``tests/test_m12_actual.py`` checks that.
"""

from __future__ import annotations

import argparse
from typing import Any

from bil.data import season_extension as extension
from bil.evaluation import m12_actual as actual
from bil.evaluation import m12_pure_families as pure
from bil.evaluation.sub13_development import write
from bil.live import steps


def impact(c: steps.Config, a: argparse.Namespace) -> dict[str, Any]:
    """What players' minutes were worth so far this season."""
    folder = steps.enter(a)
    weeks = pure.load_suite(a.folder / "suite.pkl").weeks
    slim = [w[:5] for w in weeks if w[0] < a.day]
    made = actual.season_impact(folder / extension.PANEL_CACHE, slim, extension.YEAR)
    rows = [actual.postgame(r) for r in made["players"]]
    write(a.folder / "impact.json", {
        "players": rows, "checks": made["checks"], "prior_day": made["prior_day"],
    })  # fmt: skip
    return dict(made["checks"])


if __name__ == "__main__":
    raise SystemExit(steps.main(known={"impact": (impact, ("impact.json",))}))
