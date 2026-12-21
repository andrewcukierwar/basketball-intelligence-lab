"""Original historical workload arms for #727. No actual game lines enter projection."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Literal

from bil.data.sub13_reports import Report
from bil.models.availability_minutes import WEIGHTS, _earlier
from bil.models.team_outcomes import TEAM_MINUTES, BoxIndex, project_minutes

Arm = Literal["pure39", "out", "weighted", "return"]
ARMS: tuple[Arm, ...] = ("pure39", "out", "weighted", "return")


@dataclass(frozen=True)
class Workload:
    minutes: dict[Arm, dict[int, float]]
    reason: str
    lost: float
    largest: float
    unmatched: int


def allocate(weights: Mapping[int, float]) -> dict[int, float] | None:
    """Proportional allocation with water filling at 48. No invented substitutes."""
    if not all(math.isfinite(w) and w >= 0 for w in weights.values()):
        raise ValueError("invalid workload")
    remaining = {pid: w for pid, w in weights.items() if w > 0}
    if len(remaining) < 5:
        return None
    assigned: dict[int, float] = {}
    while remaining:
        scale = (TEAM_MINUTES - 48 * len(assigned)) / math.fsum(remaining.values())
        capped = [p for p, w in remaining.items() if w * scale > 48]
        if not capped:
            assigned.update({p: w * scale for p, w in remaining.items()})
            break
        for p in capped:
            assigned[p] = 48.0
            del remaining[p]
    if not math.isclose(math.fsum(assigned.values()), TEAM_MINUTES, abs_tol=1e-8):
        raise ValueError("minutes do not close")
    return assigned


def returning_weights(
    index: BoxIndex,
    season: int,
    team: str,
    day: date,
    base: Mapping[int, float],
    statuses: Mapping[int, str],
) -> dict[int, float]:
    """Condition recent workload on playing without doubling a known absence penalty.

    The last three and ten team games carry equal weight for participation.
    Use the named factor if present. A recent absence with an otherwise
    usable report removes the extra history penalty (amendment 1).
    Give conditional minutes 75% weight and pure39 25%. For explicitly listed
    players, apply their status multiplier once to the blend.
    """
    earlier = _earlier(index, season, team, day) or _earlier(index, season - 1, team, day)
    lines = [index.minutes.get((gid, team), {}) for _, gid in earlier]
    totals = [math.fsum(line.values()) for line in lines]
    if not totals or any(not math.isfinite(total) or total <= 0 for total in totals):
        raise ValueError("invalid prior team minutes")
    weights: dict[int, float] = {}
    for pid, baseline in base.items():
        history = [
            line.get(pid, 0.0) * TEAM_MINUTES / total
            for line, total in zip(lines, totals, strict=True)
        ]
        positive = [m for m in history if m > 0][-5:]
        if not positive:
            raise ValueError("pure39 player lacks prior minutes")
        conditional = math.fsum(positive) / len(positive)
        if pid in statuses or 0.0 in history[-3:]:
            factor = WEIGHTS[statuses[pid]] if pid in statuses else 1.0
            weights[pid] = (0.75 * conditional + 0.25 * baseline) * factor
        else:
            active = 0.5 * sum(m > 0 for m in history) / len(history) + 0.5 * sum(
                m > 0 for m in history[-3:]
            ) / len(history[-3:])
            weights[pid] = 0.75 * conditional * active + 0.25 * baseline
    return weights


def project(index: BoxIndex, season: int, team: str, day: date, report: Report | None) -> Workload:
    base = project_minutes(index, season, team, day).minutes
    if not base or not math.isclose(math.fsum(base.values()), TEAM_MINUTES, abs_tol=1e-8):
        raise ValueError("pure39 has no usable minutes")
    fallback = {a: base for a in ARMS}
    if report is None:
        return Workload(fallback, "missing_game", 0, 0, 0)
    if report.day != day:
        return Workload(fallback, "date_mismatch", 0, 0, 0)
    if report.published is not None and report.published > report.origin:
        raise ValueError("future injury report")
    statuses = report.team_statuses(team)
    unmatched = report.unmatched(team)
    if statuses is None:
        return Workload(fallback, report.reason(team), 0, 0, unmatched)
    if report.published is None:
        raise ValueError("missing report publication")
    if not statuses and unmatched:
        return Workload(fallback, "unresolved_only", 0, 0, unmatched)
    if not set(statuses.values()) <= WEIGHTS.keys():
        raise ValueError("unknown status")
    out = {p: m for p, m in base.items() if statuses.get(p) == "out"}
    lost = math.fsum(out.values())
    largest = max(out.values(), default=0.0)
    weighted = {p: m * WEIGHTS.get(statuses.get(p, ""), 1.0) for p, m in base.items()}
    adjusted = allocate(weighted)
    removed = allocate({p: m for p, m in base.items() if p not in out})
    recovery = allocate(returning_weights(index, season, team, day, base, statuses))
    if not adjusted or not removed or not recovery:
        return Workload(fallback, "insufficient_players", lost, largest, unmatched)
    return Workload(
        {"pure39": base, "out": removed, "weighted": adjusted, "return": recovery},
        "reported",
        lost,
        largest,
        unmatched,
    )
