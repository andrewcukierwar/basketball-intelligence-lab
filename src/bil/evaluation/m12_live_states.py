"""Game states at every possession start, from reviewed event streams (#796, #794).

A state holds only what earlier events show. Protocol: docs/research/m12-live-protocol.md.
"""

from __future__ import annotations

import argparse
import csv
import json
from bisect import bisect_right
from collections import defaultdict, deque
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.evaluation.sub13_baseline import DEV, STRESS
from bil.evaluation.sub13_development import digest

FloatArray = NDArray[np.float64]
SEASONS = (*DEV, *STRESS)
LAST_N = 10
#: team fouls after which the next one sends the opponent to the line
BONUS, BONUS_OVERTIME, BONUS_LATE = 4, 3, 1
COACHES = "processed/game-context-v4-coach-two-column-r3/game_context.parquet"
COACHES_SHA256 = "b943e0d7abcdba782d2bcdf6feaf0a00efecef5d08852c3ef53d59175edfcacc"
TABLES = ("event", "event_actor", "possession", "stint", "lineup", "game_review")
STATE = (
    "game", "period", "left", "margin", "total", "home_ball", "home_fouls", "away_fouls",
    "home_late_fouls", "away_late_fouls", "seq",
)  # fmt: skip


def build_root(data: Path, panel: Path, season: int) -> Path:
    """The event build the possession panel pins for a season, after checking its manifest."""
    entry = json.loads((panel / "manifest.json").read_text())["seasons"][str(season)]
    root: Path = data / "processed" / entry["label"] / entry["inputs"]["pilot_build"]
    if digest(root / "manifest.json") != entry["inputs"]["pilot_manifest_sha256"]:
        raise ValueError(f"event build for {season} does not match its pin")
    return root


def read_tables(root: Path) -> dict[str, dict[str, list[tuple[Any, ...]]]]:
    """Accepted regular-season games' rows by table and game, checked against the manifest."""
    import duckdb

    saved = json.dumps(json.loads((root / "manifest.json").read_text()))
    wanted = {
        "event": "seq, period, remaining_ms, kind, team_id, home_delta, away_delta",
        "event_actor": "seq, slot, role, player_id, team_id",
        "possession": "possession_seq, period, start_seq, end_seq, offense_team_id, status",
        "stint": "start_seq, end_seq, home_lineup_id, away_lineup_id, period, "
                 "start_elapsed_ms, end_elapsed_ms",
        "lineup": "lineup_id, player_ids",
    }  # fmt: skip
    out: dict[str, dict[str, list[tuple[Any, ...]]]] = {}
    with duckdb.connect() as db:
        for name in TABLES:
            path = root / f"{name}.parquet"
            if digest(path) not in saved:
                raise ValueError(f"{path} does not match its manifest")
        keep = (
            f"SELECT game_id FROM read_parquet('{root}/game_review.parquet') "  # noqa: S608
            "WHERE accepted AND substr(game_id, 1, 3) = '002'"
        )
        for name, columns in wanted.items():
            rows: dict[str, list[tuple[Any, ...]]] = defaultdict(list)
            query = (
                f"SELECT game_id, {columns} FROM read_parquet('{root}/{name}.parquet') "  # noqa: S608
                f"WHERE game_id IN ({keep}) ORDER BY game_id, 2"
            )
            for row in db.execute(query).fetchall():
                rows[row[0]].append(row[1:])
            out[name] = dict(rows)
    return out


def period_left(period: int, remaining_ms: int) -> float:
    """Seconds left in regulation, or in the current overtime."""
    return remaining_ms / 1000 + 720.0 * max(4 - period, 0)


def is_offensive(events: Sequence[tuple[Any, ...]], at: int, stop: int) -> bool:
    """A foul followed, before event ``stop``, by the same team's turnover at the same clock.

    Free throws in between mean that the foul was on the defence.
    """
    _, period, remaining, _, team, _, _ = events[at]
    for seq, part, now, kind, who, _, _ in events[at + 1 :]:
        if seq >= stop or part != period or now != remaining or kind == "free_throw":
            return False
        if kind == "turnover":
            return bool(who == team)
    return False


def coaches(data: Path) -> dict[tuple[str, str], str]:
    """Assigned head coach by game and team, from the reviewed context release."""
    import duckdb

    path = data / COACHES
    if digest(path) != COACHES_SHA256:
        raise ValueError("coach file does not match its pin")
    with duckdb.connect() as db:
        rows = db.execute(
            "SELECT game_id, team_id, head_coach_id FROM read_parquet(?) "
            "WHERE head_coach_id IS NOT NULL AND season >= 2021",
            [str(path)],
        ).fetchall()
    return {(str(g), str(t)): str(c) for g, t, c in rows}


def game_states(
    home: str,
    events: Sequence[tuple[Any, ...]],
    actors: Sequence[tuple[Any, ...]],
    possessions: Sequence[tuple[Any, ...]],
    stints: Sequence[tuple[Any, ...]],
    lineups: Mapping[str, Sequence[int]],
) -> tuple[list[tuple[float, ...]], list[list[int]], list[list[int]]]:
    """State numbers, the ten on court, and each one's fouls, before every possession."""
    fouler = {a[0]: a[3] for a in actors if a[1] == 1}
    starts = [s[0] for s in stints]
    if starts != sorted(starts):
        raise ValueError("stints are out of order")
    score, fouls, late = [0, 0], [0, 0], [0, 0]
    personal: dict[int, int] = defaultdict(int)
    period, left, at = 1, 720_000, 0
    rows: list[tuple[float, ...]] = []
    court, trouble = [], []
    for number, part, first, _, offence, status in possessions:
        while at < len(events) and events[at][0] < first:
            seq, now, remaining, kind, team, up, down = events[at]
            if now != period:
                period, fouls, late = now, [0, 0], [0, 0]
            left = remaining
            score[0] += up
            score[1] += down
            if kind == "foul" and team is not None:
                if fouler.get(seq) is not None:
                    personal[int(fouler[seq])] += 1
                # An offensive foul does not count toward the bonus.
                if not is_offensive(events, at, first):
                    side = 0 if team == home else 1
                    fouls[side] += 1
                    late[side] += remaining <= 120_000
            at += 1
        if part != period:  # the period's first event belongs to this possession
            period, left, fouls, late = part, 720_000 if part <= 4 else 300_000, [0, 0], [0, 0]
        if status != "accepted" or offence is None:
            continue  # such as the stub left when a period ends
        # Until the opening tip is won, nobody has the ball.
        tip = (part == 1 or part > 4) and (at == 0 or events[at - 1][1] != part or events[at - 1][3] == "period_start")  # noqa: E501  # fmt: skip
        stint = stints[bisect_right(starts, first) - 1]
        ten = [int(p) for key in stint[2:4] for p in sorted(lineups[key])]
        rows.append(
            (float(period), period_left(period, left), float(score[0] - score[1]),
             float(sum(score)), 0.0 if tip else 1.0 if offence == home else -1.0, float(fouls[0]), float(fouls[1]),
             float(late[0]), float(late[1]), float(number))
        )  # fmt: skip
        court.append(ten)
        trouble.append([personal[p] for p in ten])
    return rows, court, trouble


def period_scores(events: Sequence[tuple[Any, ...]]) -> FloatArray:
    """Home and away points in each quarter, then all overtimes together."""
    out = np.zeros((5, 2))
    for _, period, _, _, _, up, down in events:
        out[min(period, 5) - 1] += (up, down)
    return out


def player_seconds(stints: Sequence[tuple[Any, ...]], lineups: Mapping[str, Sequence[int]]) -> dict[int, FloatArray]:  # noqa: E501  # fmt: skip
    """Seconds by player in the first quarter, the first half and the whole of regulation."""
    out: dict[int, FloatArray] = defaultdict(lambda: np.zeros(3))
    for _, _, home, away, period, begin, end in stints:
        seconds = (end - begin) / 1000
        add = np.array([seconds * (period == 1), seconds * (period <= 2), seconds * (period <= 4)])
        for key in (home, away):
            for p in lineups[key]:
                out[int(p)] += add
    return out


def build(cache: Path, suite_cache: Path, data: Path, panel: Path, totals: Path, output: Path) -> None:  # noqa: E501  # fmt: skip
    from bil.evaluation import m12_frontier as fr
    from bil.evaluation import m12_pure_families as pure

    if output.exists():
        raise FileExistsError(output)
    shared = fr.load_shared(cache, cache, cache, cache)
    weeks = pure.load_suite(suite_cache).weeks
    week_days = [w[0] for w in weeks]
    games = sorted((g for g in shared.pool if g.season in SEASONS), key=lambda g: (g.day, g.game_id))  # noqa: E501  # fmt: skip
    with (totals / "forecasts.csv").open(newline="") as stream:
        margin = {int(r["game_id"]): float(r["margin"]) for r in csv.DictReader(stream)}
    with (totals / "weekly_choice.csv").open(newline="") as stream:
        total = {int(r["game_id"]): float(r["home_points"]) + float(r["away_points"]) for r in csv.DictReader(stream)}  # noqa: E501  # fmt: skip
    with ThreadPoolExecutor(3) as pool:
        tables = dict(zip(SEASONS, pool.map(lambda s: read_tables(build_root(data, panel, s)), SEASONS), strict=True))  # noqa: E501  # fmt: skip

    starts: dict[str, deque[set[int]]] = defaultdict(lambda: deque(maxlen=LAST_N))
    shares: dict[tuple[str, str], deque[dict[int, FloatArray]]] = defaultdict(
        lambda: deque(maxlen=LAST_N)
    )
    info: list[tuple[float, ...]] = []
    quarters, states, court, trouble, ratings, fives = [], [], [], [], [], []
    missing: dict[int, int] = defaultdict(int)
    mismatched = 0
    pending: list[tuple[str, tuple[str, str], set[int], dict[int, FloatArray]]] = []
    coach, unnamed = coaches(data), 0
    today = games[0].day
    for g in games:
        if g.day != today:  # only finished days inform later games
            for team, bench, five, seconds in pending:
                starts[team].append(five)
                shares[bench].append(seconds)
            pending, today = [], g.day
        t = tables[g.season]
        if g.game_id_str not in t["event"] or g.game_id_str not in t["stint"]:
            missing[g.season] += 1
            continue
        events, stints = t["event"][g.game_id_str], t["stint"][g.game_id_str]
        lineups = {k: v for k, v in t["lineup"][g.game_id_str]}
        q = period_scores(events)
        if q[:, 0].sum() - q[:, 1].sum() != g.margin:
            mismatched += 1
            continue
        _, off, dfn, cold_off, cold_def = weeks[bisect_right(week_days, g.day) - 1][:5]

        def rate(p: int, off: Any = off, dfn: Any = dfn, cold: Any = (cold_off, cold_def)) -> tuple[float, float]:  # noqa: E501  # fmt: skip
            return off.get(p, cold[0]), dfn.get(p, cold[1])

        seconds = player_seconds(stints, lineups)
        plan = []
        for side, team in enumerate((g.home_team, g.away_team)):
            projected = {p: m for p, m in shared.minutes[g.game_id, team].items() if m > 0}
            ids = sorted(projected)
            r = np.array([rate(p) for p in ids])
            m = np.array([projected[p] for p in ids])
            full = 5 * m @ r / m.sum()  # the average five over the projected rotation
            bench = (team, coach.get((g.game_id_str, team), ""))  # a new coach starts afresh
            unnamed += not bench[1]
            often = [sum(p in s for s in starts[team]) for p in ids]
            likely = sorted(range(len(ids)), key=lambda i: (-often[i], -m[i]))[:5]
            real = {int(p) for p in lineups[stints[0][2 + side]]}
            actual = np.sum([rate(p) for p in real], axis=0)
            line = [full, r[likely].sum(0), actual]
            for part in (0, 1):  # recent share of the period, for players projected today
                past = [np.mean([s[p][part] if p in s else 0.0 for s in shares[bench]]) if shares[bench] else 0.0 for p in ids]  # noqa: E501  # fmt: skip
                w = np.array(past) if sum(past) > 0 else m
                line.append(5 * w @ r / w.sum())
            plan.append(line)
            mine = {p for s in stints for p in lineups[s[2 + side]]}
            pending.append((team, bench, real, {int(p): seconds[int(p)] for p in mine}))
        rows, ten, fouls = game_states(
            g.home_team, events, t["event_actor"].get(g.game_id_str, []),
            t["possession"][g.game_id_str], stints, lineups,
        )  # fmt: skip
        index = len(info)
        info.append((g.game_id, g.season, g.day.toordinal(), g.week_monday_ord, g.known_ord,
                     margin[g.game_id], total[g.game_id]))  # fmt: skip
        quarters.append(q)
        fives.append(plan)
        states += [(float(index), *r) for r in rows]
        court += ten
        trouble += fouls
        ratings += [[rate(p) for p in five] for five in ten]
    out: dict[str, Any] = {
        "game": np.array(info), "game_fields": np.array(["game_id", "season", "day", "week", "known", "margin", "total"]),  # noqa: E501
        "quarters": np.array(quarters), "plan": np.array(fives), "state": np.array(states),
        "state_fields": np.array(STATE), "court": np.array(court, dtype=np.int64),
        "fouls": np.array(trouble, dtype=np.int8), "rating": np.array(ratings, dtype=np.float32),
        "missing": np.array(sorted(missing.items()), dtype=np.int64), "mismatched": np.array(mismatched), "unnamed_coaches": np.array(unnamed),  # noqa: E501
    }  # fmt: skip
    output.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(output, **out)
    print({k: v.shape for k, v in out.items()}, dict(missing), mismatched, unnamed)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("cache", "suite", "data", "panel", "totals", "output"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    a = parser.parse_args(argv)
    build(a.cache, a.suite, a.data, a.panel, a.totals, a.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
