"""Timing and coverage audit of the pinned v10 research reference (#766).

Reads pinned inputs only and writes aggregate counts. It fits no model and uses no
market input.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

from bil.data.sub13_reports import load_reports
from bil.evaluation import sub13_baseline as baseline
from bil.evaluation.sub13_development import write
from bil.models.sub13_v6 import load_sdv_reports_t30
from bil.models.sub13_v10 import load_causal_sdv_current_impact


def quantiles(values: Sequence[float]) -> dict[str, float | int]:
    """Count, extremes and quartiles of a nonempty sample."""
    a = np.asarray(values, dtype=np.float64)
    if a.size == 0:
        return {"n": 0}
    q = np.quantile(a, [0.0, 0.1, 0.5, 0.9, 1.0])
    return {"n": int(a.size), **dict(zip(("min", "p10", "p50", "p90", "max"), q.tolist()))}


def _minutes(later: datetime, earlier: datetime) -> float:
    return (later - earlier).total_seconds() / 60.0


def audit(data: Path, ratings_csv: Path) -> dict[str, Any]:
    pool, _ = baseline.load_pool(data, ratings_csv, baseline.STRESS[-1])
    games = [g for g in pool if g.season >= baseline.DEV[0]]
    ledger = load_reports(data / "processed/injury-ledger-669/full-v6", lead_minutes=30)
    # Unclamped ESPN origins, then the clamped ones the model actually used.
    espn, _, _ = load_sdv_reports_t30(data, games, lead_minutes=30)
    used, _, _ = load_sdv_reports_t30(
        data,
        games,
        lead_minutes=30,
        origin_overrides={
            g.game_id: ledger[g.game_id].origin for g in games if g.game_id in ledger
        },
    )
    dates, _, _ = load_causal_sdv_current_impact(data, max(g.season for g in games))

    seasons: dict[str, Any] = {}
    for season in sorted({g.season for g in games}):
        rows = [g for g in games if g.season == season]
        age: list[float] = []
        clock_gap: list[float] = []
        fallbacks: dict[str, int] = {}
        for g in rows:
            report = ledger.get(g.game_id)
            if report is None:
                fallbacks["no_ledger_game"] = fallbacks.get("no_ledger_game", 0) + 2
            else:
                if report.published is not None:
                    if report.published > report.origin:
                        raise ValueError(f"report after origin at {g.game_id}")
                    age.append(_minutes(report.origin, report.published))
                for team in report.teams:
                    reason = report.reason(team)
                    fallbacks[reason] = fallbacks.get(reason, 0) + 1
                if g.game_id in espn:
                    # Positive: the ESPN tip-30 origin is later than the first printed one.
                    clock_gap.append(_minutes(espn[g.game_id].origin, report.origin))
        stale = []
        for g in rows:
            position = int(np.searchsorted(dates, g.day.toordinal(), side="right")) - 1
            if position >= 0:
                stale.append(float(g.day.toordinal() - dates[position]))
        seasons[str(season)] = {
            "games": len(rows),
            "ledger_team_reasons": dict(sorted(fallbacks.items())),
            "ledger_report_age_minutes_at_origin": quantiles(age),
            "espn_origin_minus_printed_origin_minutes": quantiles(clock_gap),
            "espn_origin_later_than_printed": int(sum(v > 0 for v in clock_gap)),
            "report_stamped_at_origin": int(sum(v == 0.0 for v in age)),
            "games_without_printed_origin": int(sum(g.game_id not in ledger for g in rows)),
            "games_with_sdv_report": int(sum(g.game_id in used for g in rows)),
            "current_impact_snapshot_age_days": quantiles(stale),
            "games_without_current_impact_snapshot": len(rows) - len(stale),
        }
    return {"issue": 766, "evidence_class": "Inferred", "lead_minutes": 30, "seasons": seasons}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--ratings", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    record = audit(args.data, args.ratings)
    write(args.output, record)
    print(json.dumps(record, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
