"""Does the what-if tool give what the whole model gives on a changed injury report? (#798)

``python -m bil.evaluation.m13_whatif_parity --config FILE --night DIR --output FILE``. Each round
changes the reported status of random players in every game of the night's day, then rebuilds
minutes, margins and totals with the real code from the changed reports. ``bil.site.scenario`` gets
the same changes. Nothing is fitted to the answers. Only needs a finished night's folder.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from typing import Any
from unittest.mock import patch

import numpy as np

from bil.data import season_extension as extension
from bil.evaluation import m12_early as early
from bil.evaluation import m12_frontier as fr
from bil.evaluation import m12_live_season as live
from bil.evaluation import m12_pure_families as pure
from bil.evaluation.sub13_development import write
from bil.live import heads, joint, whatif
from bil.live.steps import Config, enter
from bil.site import scenario

CHANGED = 3  # players per team and round


def pick(rng: np.random.Generator, team: Mapping[str, Any]) -> dict[int, str]:
    """New statuses for some of the players most likely to play."""
    order = sorted(team["players"], key=lambda p: -p["options"]["none"][0])[:10]
    # Someone listed out now, or missing from recent games, takes another path in the model.
    order += [
        p for p in team["players"] if p not in order and (p["status"] != "none" or not p["usual"])
    ]
    chosen = rng.choice(len(order), CHANGED, replace=False)
    return {order[i]["id"]: str(rng.choice(["out", "questionable", "probable", "doubtful", "available", "none"]))
            for i in chosen}  # fmt: skip


def rebuild(
    a: argparse.Namespace, c: Config, day: Any, changes: Mapping[tuple[int, str], dict[int, str]]
) -> tuple[Any, Any, Any]:
    """Minutes, margins and totals of the real code on the changed reports."""
    folder = a.night / "season"
    merge: Any = vars(fr)["merge_reports_with_sdv_backfill"]

    def changed(*args: Any, **more: Any) -> Any:
        reports, reasons, about = merge(*args, **more)
        reports = dict(reports)
        for game in {g for g, _ in changes}:
            report = reports[game]
            now = {t: (report.team_statuses(t) or {}) | changes[game, t] for t in report.teams}
            for t in report.teams:
                now[t] = {p: s for p, s in now[t].items() if s != "none"}
            reports[game] = whatif._asked(
                argparse.Namespace(day=day, away_team=report.teams[0], home_team=report.teams[1]),
                report, now,
            )  # fmt: skip
        return reports, reasons, about

    with patch.object(fr, "merge_reports_with_sdv_backfill", changed):
        shared = early.build_shared(
            30, folder / "data", folder / "684/ratings.csv", folder / extension.PANEL_CACHE
        )
    made = joint.refresh(live.load(a.night / "prepared.pkl"), shared)[c.model]
    weeks = pure.load_suite(a.night / "suite.pkl").weeks
    env = heads.environment(shared, weeks, folder / "data", {k: v.margin for k, v in made.items()})
    totals = {g.game_id: float(t) for g, t in zip(env.games, env.total, strict=True)}
    return shared.minutes, made, totals


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--night", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--rounds", type=int, default=4)
    a = parser.parse_args()
    held = json.loads((a.night / "whatif.json").read_text())
    c, day = Config.load(a.config), date.fromisoformat(held["day"])
    enter(argparse.Namespace(folder=a.night))
    rng, rows = np.random.default_rng(798), []
    for number in range(a.rounds):
        said = {
            (g["game_id"], str(g[s]["id"])): pick(rng, g[s])
            for g in held["games"] for s in ("home", "away")
        }  # fmt: skip
        minutes, made, totals = rebuild(a, c, day, said)
        for g in held["games"]:
            i = g["game_id"]
            mine = {p: {"status": s} for side in ("home", "away")
                    for p, s in said[i, str(g[side]["id"])].items()}  # fmt: skip
            got = scenario.forecast(g, held["margin_errors"], mine)
            apart = max(
                abs(got[s]["minutes"].get(p, 0.0) - minutes[i, str(g[s]["id"])].get(p, 0.0))
                for s in ("home", "away")
                for p in {*got[s]["minutes"], *minutes[i, str(g[s]["id"])]}
            )  # fmt: skip
            rows.append({
                "round": number, "game_id": i, "statuses": sorted(s["status"] for s in mine.values()),
                "margin_moved": got["margin"] - g["forecast"]["margin"],
                "gap_minutes": apart, "gap_margin": abs(got["margin"] - made[i].margin),
                "gap_win": abs(got["home_win_probability"] - made[i].probability),
                "gap_total": abs(got["total"] - totals[i]),
            })  # fmt: skip
            print(rows[-1], flush=True)
    largest = {k: max(r[k] for r in rows) for k in rows[0] if k.startswith("gap_")}
    write(a.output, {"rounds": a.rounds, "largest": largest, "rows": rows})
    print(largest)
    if max(largest.values()) > 1e-6:
        raise SystemExit("the what-if tool does not give the model's forecasts")


if __name__ == "__main__":
    main()
