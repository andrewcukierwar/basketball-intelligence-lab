"""How clutch play differs from other late play: the fourth quarter and overtime (#796). Description only."""

from __future__ import annotations

import argparse
from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np

from bil.evaluation.m12_live import CLUTCH_MARGIN, CLUTCH_SECONDS
from bil.evaluation.m12_live_states import SEASONS, build_root, game_states, read_tables
from bil.evaluation.sub13_development import write

COUNTS = ("possessions", "seconds", "points", "free_throws", "turnovers", "shots", "leader_shots")


def game_counts(states: Sequence[tuple[float, ...]], court: Sequence[Sequence[int]], events: Sequence[tuple[Any, ...]], actors: Sequence[tuple[Any, ...]], ends: Mapping[int, tuple[int, int]]) -> dict[str, np.ndarray[Any, Any]]:  # noqa: E501  # fmt: skip
    """Counts by regime, set by the state in which each possession began.

    ``ends`` gives each possession's first event and the first one after it. The leader is the player on court with most shots so far for the team with the ball.
    """
    shooter = {a[0]: int(a[3]) for a in actors if a[2] == "shooter" and a[3] is not None}
    taken: dict[int, int] = defaultdict(int)
    out = {"clutch": np.zeros(len(COUNTS)), "rest": np.zeros(len(COUNTS))}
    at = 0
    for i, state in enumerate(states):
        period, left, margin, _, ball = state[:5]
        first, last = ends[int(state[9])]
        five = court[i][:5] if ball > 0 else court[i][5:]
        while at < len(events) and events[at][0] < first:
            if events[at][3] == "shot" and events[at][0] in shooter:
                taken[shooter[events[at][0]]] += 1
            at += 1
        most = max(taken[p] for p in five)
        leaders = {p for p in five if taken[p] == most} if most else set()
        row = np.zeros(len(COUNTS))
        while at < len(events) and events[at][0] < last:
            seq, _, _, kind, _, up, down = events[at]
            row[2] += up + down
            row[3] += kind == "free_throw"
            row[4] += kind == "turnover"
            if kind == "shot" and seq in shooter:
                row[5] += 1
                row[6] += (shooter[seq] in leaders) / max(len(leaders), 1)
                taken[shooter[seq]] += 1
            at += 1
        if period < 4:
            continue
        after = states[i + 1] if i + 1 < len(states) and states[i + 1][0] == period else None
        row[0], row[1] = 1.0, left - (after[1] if after else 0.0)
        clutch = left <= CLUTCH_SECONDS and abs(margin) <= CLUTCH_MARGIN
        out["clutch" if clutch else "rest"] += row
    return out


def run(data: Path, panel: Path, states: Path, output: Path) -> dict[str, Any]:
    if output.exists():
        raise FileExistsError(output)
    with np.load(states, allow_pickle=False) as saved:
        week_of = {f"{int(g[0]):010d}": int(g[3]) for g in saved["game"]}
    games, weeks = [], []
    for season in SEASONS:
        t = read_tables(build_root(data, panel, season))
        for gid, events in t["event"].items():
            if gid not in week_of:
                continue
            stints, possessions = t["stint"][gid], t["possession"][gid]
            actors = t["event_actor"].get(gid, [])
            lineups = dict(t["lineup"][gid])
            home = lineups_home(stints[0][2])
            rows, court, _ = game_states(home, events, actors, possessions, stints, lineups)
            ends = {p[0]: (p[2], p[3]) for p in possessions}
            c = game_counts(rows, court, events, actors, ends)
            games.append(np.stack([c["clutch"], c["rest"]]))
            weeks.append(week_of[gid])
    total = np.array(games)
    _, at = np.unique(weeks, return_inverse=True)
    weekly = np.zeros((len(set(weeks)), *total.shape[1:]))
    np.add.at(weekly, at, total)
    pick = np.random.default_rng(535).integers(0, len(weekly), (10000, len(weekly)))
    draws = np.array([rates(weekly[p].sum(0)) for p in pick])
    value = rates(total.sum(0))
    names = ("seconds", "points", "free_throws", "turnovers", "leader_share")
    record = {
        "issue": 796, "tier": "retrospective_exposed", "games": len(total),
        "clutch_possessions": int(total[:, 0, 0].sum()), "rest_possessions": int(total[:, 1, 0].sum()),  # noqa: E501
        "per_possession": {
            n: {"clutch": value[0, i], "rest": value[1, i], "difference": value[0, i] - value[1, i],
                "ci95": np.quantile(draws[:, 0, i] - draws[:, 1, i], [0.025, 0.975]).tolist()}
            for i, n in enumerate(names)
        },
    }  # fmt: skip
    output.parent.mkdir(parents=True, exist_ok=True)
    write(output, record)
    return record


def lineups_home(lineup_id: str) -> str:
    """Lineup IDs start with the team."""
    return lineup_id.split(":", 1)[0]


def rates(total: np.ndarray[Any, Any]) -> np.ndarray[Any, Any]:
    """Seconds, points, free throws and turnovers per possession, then the leader's shot share."""
    n = total[:, 0]
    return np.stack([*(total[:, i] / n for i in (1, 2, 3, 4)), total[:, 6] / total[:, 5]], axis=1)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("data", "panel", "states", "output"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    a = parser.parse_args(argv)
    r = run(a.data, a.panel, a.states, a.output)
    print(r)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
