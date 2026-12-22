"""Seasonal error audit and availability, lineup and role tests for frozen v10 (#782).

Each test is a walk-forward ridge correction to the v10 margin, fit on residuals of games
matured before the week, using only games before the week and the T-30 report. Four corrections
were in the protocol's first six BIL Pure changes. The oracle arm reads who actually played; it
bounds the value of confirmed lineups and is never a candidate. No market input.
"""

from __future__ import annotations

import argparse
import json
import math
from bisect import bisect_left
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from itertools import groupby
from pathlib import Path
from statistics import NormalDist
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.data.sub13_reports import Report, load_reports
from bil.evaluation import m12_frontier as fr
from bil.evaluation.m12_panels import paired_bootstrap
from bil.evaluation.sub13_baseline import DEV, STRESS, Forecast
from bil.evaluation.sub13_development import digest, write
from bil.features.box import Appearance as BoxLine
from bil.models import m12_direct_margin_v2 as v2

FloatArray = NDArray[np.float64]

PENALTIES = (100.0, 1000.0, 10000.0)
MIN_TRAIN = 200
ROTATION_MINUTES = 15.0
RECENT_GAMES = 10
PROFILE_HALF_LIFE_DAYS = 180.0
PROFILE_PRIOR_MINUTES = 500.0
STATS = ("ast", "fg3m", "blk", "stl", "pts")
UNCERTAIN = ("questionable", "probable", "doubtful")
RESTRICTION_WORDS = ("reconditioning", "return to competition")


@dataclass(frozen=True)
class TeamGame:
    day: date
    minutes: dict[int, float]
    starters: frozenset[int]


@dataclass
class Sources:
    """Everything the features read, indexed for strictly-earlier lookups."""

    reports: Mapping[int, Report]
    restricted: set[tuple[int, int]]
    team_games: dict[str, list[TeamGame]]
    actual: dict[tuple[int, str], TeamGame]


def load_sources(data: Path) -> Sources:
    import duckdb

    ledger = data / fr.LEDGER
    reports = load_reports(ledger, lead_minutes=30)
    with duckdb.connect() as db:
        rows = db.execute(
            "SELECT CAST(game_id AS BIGINT), CAST(team_id AS VARCHAR), game_date, "
            "player_id, minutes, started "
            "FROM read_parquet(?) WHERE season_end >= 2021 AND season_type = 'regular' "
            "AND minutes > 0 ORDER BY game_date, game_id",
            [str(data / "processed/appearance-670/v2/appearances.parquet")],
        ).fetchall()
        flagged = db.execute(
            "SELECT CAST(game_id AS BIGINT), CAST(team_id AS VARCHAR), "
            "TRY_CAST(player_id AS BIGINT), CAST(publication_utc AS TIMESTAMPTZ), "
            "lower(COALESCE(reason, '')) FROM read_parquet(?) "
            "WHERE TRY_CAST(player_id AS BIGINT) IS NOT NULL AND submission_status = 'reported'",
            [str(ledger / "players.parquet")],
        ).fetchall()
    restricted = restrictions(reports, flagged)
    actual: dict[tuple[int, str], tuple[date, dict[int, float], set[int]]] = {}
    for gid, team, day, pid, minutes, started in rows:
        entry = actual.setdefault((int(gid), str(team)), (day, {}, set()))
        entry[1][int(pid)] = float(minutes)
        if started:
            entry[2].add(int(pid))
    games = {k: TeamGame(d, m, frozenset(s)) for k, (d, m, s) in actual.items()}
    team_games: dict[str, list[TeamGame]] = {}
    for (_, team), game in sorted(games.items(), key=lambda kv: (kv[1].day, kv[0])):
        team_games.setdefault(team, []).append(game)
    return Sources(reports, restricted, team_games, games)


def restrictions(
    reports: Mapping[int, Report], rows: Iterable[tuple[int, str, int, datetime, str]]
) -> set[tuple[int, int]]:
    """Players with a minutes-limit reason in the one report the forecast uses."""
    out = set()
    for gid, team, pid, published, reason in rows:
        report = reports.get(gid)
        if report is None or report.published != published:
            continue
        if pid in (report.team_statuses(team) or {}) and any(
            w in reason for w in RESTRICTION_WORDS
        ):
            out.add((gid, pid))
    return out


def week_starts(games: Sequence[Any]) -> dict[int, date]:
    """Each game's information cutoff: its week's first game day, as in the weekly refits."""
    first: dict[tuple[int, int], date] = {}
    for g in games:
        key = (g.season, g.week_monday_ord)
        first[key] = min(first.get(key, g.day), g.day)
    return {g.game_id: first[g.season, g.week_monday_ord] for g in games}


def recent(sources: Sources, team: str, day: date) -> list[TeamGame]:
    """The team's last games strictly before ``day``, the forecast week's first game day."""
    games = sources.team_games.get(team, [])
    end = bisect_left(games, day, key=lambda g: g.day)
    return games[max(0, end - RECENT_GAMES) : end]


def statuses(sources: Sources, game_id: int, team: str) -> dict[int, str]:
    report = sources.reports.get(game_id)
    return (report.team_statuses(team) or {}) if report else {}


def team_context(
    sources: Sources, game_id: int, team: str, day: date, projected: Mapping[int, float]
) -> dict[str, float]:
    """Availability, starter, substitution and restriction features known at T-30."""
    listed = statuses(sources, game_id, team)
    past = recent(sources, team, day)
    usual: dict[int, float] = {}
    for game in past:
        for pid, minutes in game.minutes.items():
            usual[pid] = usual.get(pid, 0.0) + minutes / len(past)
    uncertain = [p for p, s in listed.items() if s in UNCERTAIN]
    last = past[-1].starters if past else frozenset()
    overlap = [len(a.starters & b.starters) / 5.0 for a, b in zip(past[:-1], past[1:], strict=True)]
    bench = [
        sum(m for p, m in g.minutes.items() if p not in g.starters) / sum(g.minutes.values())
        for g in past
    ]
    size = [sum(m >= 10.0 for m in g.minutes.values()) for g in past]
    out = {
        "uncertain_minutes": sum(projected.get(p, 0.0) for p in uncertain),
        "questionable_minutes": sum(
            projected.get(p, 0.0) for p in uncertain if listed[p] == "questionable"
        ),
        "uncertain_rotation": sum(usual.get(p, 0.0) >= ROTATION_MINUTES for p in uncertain),
        "lost_starters": sum(listed.get(p) in ("out", "doubtful") for p in last),
        "starter_continuity": float(np.mean(overlap)) if overlap else 0.0,
        "bench_share": float(np.mean(bench)) if bench else 0.0,
        "rotation_size": float(np.mean(size)) if size else 0.0,
        "restricted_minutes": sum(
            m for p, m in projected.items() if (game_id, p) in sources.restricted
        ),
        "out_minutes": sum(m for p, m in usual.items() if listed.get(p) == "out"),
    }
    return {k: float(v) for k, v in out.items()}


class Profiles:
    """Decayed per-36 box rates from games strictly before the week's first game day."""

    def __init__(self, lines: Sequence[BoxLine]) -> None:
        self.lines = sorted(lines, key=lambda r: (r.game_date, r.game_id, r.player_id))
        self.at = 0
        self.totals: dict[int, tuple[date, FloatArray]] = {}
        self.league = np.zeros(len(STATS) + 1)

    def advance(self, day: date) -> None:
        while self.at < len(self.lines) and self.lines[self.at].game_date < day:
            line = self.lines[self.at]
            self.at += 1
            if line.minutes_ms <= 0:
                continue
            row = np.array(
                [line.minutes_ms / 60000.0, *(float(getattr(line, s) or 0) for s in STATS)]
            )
            pid = int(line.player_id)
            when, total = self.totals.get(pid, (line.game_date, np.zeros_like(row)))
            decay = 0.5 ** ((line.game_date - when).days / PROFILE_HALF_LIFE_DAYS)
            self.totals[pid] = (line.game_date, total * decay + row)
            self.league += row

    def team(self, projected: Mapping[int, float], starters: frozenset[int]) -> dict[str, float]:
        """Minutes-weighted shrunk rates; bench is non-starter scoring from the last game."""
        base = self.league[1:] / max(self.league[0], 1.0)
        mean = np.zeros(len(STATS))
        bench = weight_total = 0.0
        for pid, minutes in projected.items():
            _, total = self.totals.get(pid, (date.min, np.zeros(len(STATS) + 1)))
            rate = (
                36.0
                * (total[1:] + PROFILE_PRIOR_MINUTES * base)
                / (total[0] + PROFILE_PRIOR_MINUTES)
            )
            mean += minutes * rate
            weight_total += minutes
            if pid not in starters:
                bench += minutes * rate[STATS.index("pts")]
        mean /= max(weight_total, 1.0)
        return {
            "creation": float(mean[0]),
            "spacing": float(mean[1]),
            "rim": float(mean[2]),
            "switching": float(mean[3]),
            "bench": bench / max(weight_total, 1.0),
        }


ROLES = ("creation", "spacing", "rim", "switching", "bench")
AVAILABILITY = ("uncertain_minutes", "questionable_minutes", "uncertain_rotation")
LINEUP = (
    "lost_starters",
    "starter_continuity",
    "bench_share",
    "rotation_size",
    "restricted_minutes",
)
# (own role, role, taken from the opponent)
INTERACTIONS = (
    ("creation", "spacing", False),
    ("spacing", "rim", True),
    ("rim", "switching", False),
    ("creation", "switching", True),
    ("bench", "creation", False),
)


def build_features(
    games: Sequence[Any], shared: fr.Shared, sources: Sources, lines: Sequence[BoxLine]
) -> dict[str, FloatArray]:
    """Home-minus-away feature blocks, one row per game in ``games`` (sorted by day)."""
    profiles = Profiles(lines)
    keys = ("availability", "lineup", "roles", "interactions", "oracle")
    blocks: dict[str, list[list[float]]] = {k: [] for k in keys}
    roles_seen: list[list[float]] = []
    starts = week_starts(games)
    for day, group in groupby(games, key=lambda g: starts[g.game_id]):
        profiles.advance(day)
        centre = np.mean(roles_seen, axis=0) if roles_seen else None
        this_week = []
        for g in group:
            sides = []
            for team in (g.home_team, g.away_team):
                projected = shared.minutes.get((g.game_id, team), {})
                past = recent(sources, team, day)
                context = team_context(sources, g.game_id, team, day, projected)
                role = profiles.team(projected, past[-1].starters if past else frozenset())
                real = sources.actual.get((g.game_id, team))
                missed = sum(m for p, m in projected.items() if real and p not in real.minutes)
                starters_out = len(past[-1].starters - real.starters) if past and real else 0
                sides.append((context, role, [missed, float(starters_out)]))
                this_week.append([role[r] for r in ROLES])
            (home, hr, ho), (away, ar, ao) = sides
            blocks["availability"].append([home[k] - away[k] for k in AVAILABILITY])
            blocks["lineup"].append([home[k] - away[k] for k in LINEUP])
            blocks["roles"].append([hr[r] - ar[r] for r in ROLES])
            blocks["oracle"].append([x - y for x, y in zip(ho, ao, strict=True)])
            mid = dict(zip(ROLES, centre, strict=True)) if centre is not None else hr
            blocks["interactions"].append(
                [
                    (hr[a] - mid[a]) * ((ar if opp else hr)[b] - mid[b])
                    - (ar[a] - mid[a]) * ((hr if opp else ar)[b] - mid[b])
                    for a, b, opp in INTERACTIONS
                ]
            )
        roles_seen.extend(this_week)
    out = {k: np.array(v, dtype=np.float64) for k, v in blocks.items()}
    out["interactions"] = np.column_stack([out["roles"], out["interactions"]])
    return out


def correct(games: Sequence[Any], base: FloatArray, x: FloatArray) -> FloatArray:
    """Walk-forward ridge on v10 residuals; the penalty is picked on earlier errors only."""
    y = np.array([g.margin for g in games], dtype=np.float64)
    known = np.array([g.known_ord for g in games])
    paths = np.repeat(base[None, :], len(PENALTIES), axis=0)
    out = base.copy()
    for _, group in groupby(range(len(games)), key=lambda i: (games[i].season, games[i].week_monday_ord)):  # noqa: E501  # fmt: skip
        idx = list(group)
        train = known < games[idx[0]].day.toordinal()
        if int(train.sum()) < MIN_TRAIN:
            continue
        scale = np.sqrt(np.mean(x[train] ** 2, axis=0))
        scale[scale == 0.0] = 1.0
        z = x / scale
        gram, moment = z[train].T @ z[train], z[train].T @ (y - base)[train]
        for j, penalty in enumerate(PENALTIES):
            w = np.linalg.solve(gram + penalty * np.eye(x.shape[1]), moment)
            paths[j, idx] = base[idx] + z[idx] @ w
        best = int(np.argmin(np.mean((paths[:, train] - y[train]) ** 2, axis=1)))
        out[idx] = paths[best, idx]
    return out


def shifted(games: Sequence[Any], base: Sequence[Forecast], margin: FloatArray) -> list[Forecast]:
    """Move each v10 probability by the margin correction in prior residual-scale units."""
    normal = NormalDist()
    y = np.array([g.margin for g in games], dtype=np.float64)
    known = np.array([g.known_ord for g in games])
    sigma = v2.FALLBACK_SIGMA
    out: list[Forecast] = []
    for _, group in groupby(range(len(games)), key=lambda i: (games[i].season, games[i].week_monday_ord)):  # noqa: E501  # fmt: skip
        idx = list(group)
        train = known < games[idx[0]].day.toordinal()
        if int(train.sum()) >= MIN_TRAIN:
            sigma = float(np.sqrt(np.mean((y[train] - margin[train]) ** 2)))
        for i in idx:
            p = min(max(base[i].probability, 1e-6), 1 - 1e-6)
            moved = normal.cdf(normal.inv_cdf(p) + (margin[i] - base[i].margin) / sigma)
            out.append(Forecast(float(margin[i]), float(moved)))
    return out


def slices(
    data: Path, games: Sequence[Any], shared: fr.Shared, sources: Sources
) -> dict[str, NDArray[np.bool_]]:
    import duckdb

    with duckdb.connect() as db:
        rows = db.execute(
            "SELECT CAST(game_id AS BIGINT), CAST(team_id AS VARCHAR), "
            "midseason_coaching_change, coach_tenure_days, eliminated_by_wins_bound "
            "FROM read_parquet(?) WHERE season >= 2021",
            [str(data / "processed/game-context-v4-coach-two-column-r3/game_context.parquet")],
        ).fetchall()
    context = {(int(g), str(t)): (c, d, e) for g, t, c, d, e in rows}
    names = (
        *(f"month_{m:02d}" for m in (10, 11, 12, 1, 2, 3, 4)),
        "out_minutes_low",
        "out_minutes_high",
        "new_teammates",
        "uncertain_none",
        "uncertain_two_plus",
        "back_to_back",
        "three_in_four_edge",
        "coach_changed_midseason",
        "coach_first_30_days",
        "eliminated_team",
        "first_10_games",
        "game_65_on",
        "blowout_30_plus",
        "no_usable_report",
        "context_missing",
        "coach_row_missing",
    )
    out = {n: np.zeros(len(games), dtype=bool) for n in names}
    out_minutes = np.zeros(len(games))
    starts = week_starts(games)
    for i, g in enumerate(games):
        sides = [
            team_context(
                sources, g.game_id, t, starts[g.game_id], shared.minutes.get((g.game_id, t), {})
            )
            for t in (g.home_team, g.away_team)
        ]
        coach = [context.get((g.game_id, t)) for t in (g.home_team, g.away_team)]
        known = [c for c in coach if c is not None]
        month = f"month_{g.day.month:02d}"
        if month in out:
            out[month][i] = True
        out_minutes[i] = sum(s["out_minutes"] for s in sides)
        uncertain = sum(s["uncertain_rotation"] for s in sides)
        out["new_teammates"][i] = abs(shared.new_tm_diff.get(g.game_id, 0.0)) >= 0.1
        out["uncertain_none"][i] = uncertain == 0
        out["uncertain_two_plus"][i] = uncertain >= 2
        out["back_to_back"][i] = bool(g.b2b_home or g.b2b_away)
        out["three_in_four_edge"][i] = shared.dens34_diff.get(g.game_id, 0.0) != 0.0
        out["coach_changed_midseason"][i] = any(c[0] for c in known)
        out["coach_first_30_days"][i] = any(c[1] is not None and c[1] <= 30 for c in known)
        out["eliminated_team"][i] = any(c[2] for c in known)
        out["first_10_games"][i] = shared.gnum_map[g.game_id] <= 10
        out["game_65_on"][i] = shared.gnum_map[g.game_id] >= 65
        out["blowout_30_plus"][i] = abs(g.margin) >= 30
        report = sources.reports.get(g.game_id)
        out["no_usable_report"][i] = report is None or any(
            report.team_statuses(t) is None for t in (g.home_team, g.away_team)
        )
        out["context_missing"][i] = not g.context_known
        out["coach_row_missing"][i] = len(known) < 2
    low, high = np.quantile(out_minutes, [1 / 3, 2 / 3])
    out["out_minutes_low"] = out_minutes <= low
    out["out_minutes_high"] = out_minutes >= high
    return out


def describe(
    games: Sequence[Any], margin: FloatArray, masks: Mapping[str, NDArray[np.bool_]]
) -> dict[str, Any]:
    """Error by season and slice; descriptive only."""
    y = np.array([g.margin for g in games], dtype=np.float64)
    season = np.array([g.season for g in games])
    error = (margin - y) ** 2
    out: dict[str, Any] = {"seasons": {}, "slices": {}}
    for s in sorted(set(season.tolist())):
        at = season == s
        top = np.sort(error[at])[::-1]
        out["seasons"][str(s)] = {
            "games": int(at.sum()),
            "rmse": float(np.sqrt(error[at].mean())),
            "margin_sd": float(y[at].std()),
            "variance_explained": float(1 - error[at].mean() / y[at].var()),
            "bias": float((margin - y)[at].mean()),
            "top_1pct_error_share": float(top[: max(1, top.size // 100)].sum() / top.sum()),
            "slice_share": {n: float(m[at].mean()) for n, m in masks.items()},
        }
    for scope, seasons in (("dev", DEV), ("stress", STRESS)):
        in_scope = np.isin(season, seasons)
        table = {}
        for name, mask in masks.items():
            at = in_scope & mask
            if not at.any():
                continue
            table[name] = {
                "games": int(at.sum()),
                "rmse": float(np.sqrt(error[at].mean())),
                "bias": float((margin - y)[at].mean()),
                "variance_explained": float(1 - error[at].mean() / y[at].var()),
            }
        out["slices"][scope] = table
    return out


def scratch_calibration(games: Sequence[Any], sources: Sources) -> dict[str, Any]:
    """How often each T-30 status actually played, by season."""
    counts: dict[tuple[int, str], list[int]] = {}
    for g in games:
        for team in (g.home_team, g.away_team):
            real = sources.actual.get((g.game_id, team))
            if real is None:
                continue
            for pid, status in statuses(sources, g.game_id, team).items():
                cell = counts.setdefault((g.season, status), [0, 0])
                cell[0] += 1
                cell[1] += pid in real.minutes
    return {
        f"{season}:{status}": {"listed": n, "played_share": played / n}
        for (season, status), (n, played) in sorted(counts.items())
    }


CANDIDATES = ("availability", "lineup", "roles", "interactions")


def run(cache: Path, data: Path, pure_dir: Path, output: Path) -> dict[str, Any]:
    if output.exists():
        raise FileExistsError(output)
    shared = fr.load_shared(cache, cache, cache, cache)
    games = sorted(shared.avail, key=lambda g: (g.day, g.game_id))
    sealed = json.loads((pure_dir / "results.json").read_text())
    if digest(pure_dir / "predictions.json") != sealed["predictions_sha256"]:
        raise ValueError("v10 predictions digest mismatch")
    v10 = json.loads((pure_dir / "predictions.json").read_text())["v10"]
    base = [Forecast(*v10[str(g.game_id)]) for g in games]
    margin = np.array([f.margin for f in base])
    sources = load_sources(data)
    _, logs, _ = v2.load_extended_games_and_logs(data, list(range(2019, STRESS[-1] + 1)))
    lines = [line for season in logs.values() for line in season]
    features = build_features(games, shared, sources, lines)
    forecasts = {"v10": {g.game_id: f for g, f in zip(games, base, strict=True)}}
    for name, x in features.items():
        fitted = shifted(games, base, correct(games, margin, x))
        forecasts[name] = {g.game_id: f for g, f in zip(games, fitted, strict=True)}
    contrasts = [(n, "v10") for n in features] + [("interactions", "roles")]
    scored = {
        period: fr.scorecard([g for g in games if g.season in seasons], forecasts, contrasts)
        for period, seasons in (("dev", DEV), ("stress", STRESS))
    }
    arms = scored["dev"]["dev"]["arms"]
    decisions = {
        name: "advance"
        if arms[name]["margin_rmse"] < arms["v10"]["margin_rmse"]
        and arms[name]["win_log_loss"] <= arms["v10"]["win_log_loss"] + 0.001
        else "retain_v10"
        for name in CANDIDATES
    }
    masks = slices(data, games, shared, sources)
    y = np.array([g.margin for g in games], dtype=np.float64)
    weeks = np.array([g.week_monday_ord for g in games], dtype=np.int64)
    season = np.array([g.season for g in games])
    paired_2024 = {
        name: dict(
            paired_bootstrap(
                y[season == 2024],
                np.array([forecasts[name][g.game_id].margin for g in games])[season == 2024],
                margin[season == 2024],
                weeks[season == 2024],
                draws=10000,
                seed=535,
            )
        )
        for name in features
    }
    record = {
        "issue": 782,
        "tier": "retrospective_exposed",
        "prospective_claim": False,
        "candidates": list(CANDIDATES),
        "oracle_is_not_a_candidate": True,
        "decisions": decisions,
        "promoted": False,
        "errors": describe(games, margin, masks),
        "late_scratch": scratch_calibration(games, sources),
        "season_2024_minus_v10": paired_2024,
        "max_abs_correction": {
            name: float(
                max(abs(forecasts[name][g.game_id].margin - margin[i]) for i, g in enumerate(games))
            )
            for name in features
        },
        "dev": scored["dev"],
        "stress": scored["stress"],
    }
    if not all(math.isfinite(f.margin) for arm in forecasts.values() for f in arm.values()):
        raise ValueError("non-finite forecast")
    output.mkdir(parents=True)
    write(
        output / "predictions.json",
        {
            name: {str(k): [f.margin, f.probability] for k, f in arm.items()}
            for name, arm in forecasts.items()
        },
    )
    record["predictions_sha256"] = digest(output / "predictions.json")
    write(output / "results.json", record)
    return record


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("cache", "data", "pure", "output"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    args = parser.parse_args(argv)
    record = run(args.cache, args.data, args.pure, args.output)
    print(record["decisions"])
    for period, scope in (("dev", "dev"), ("stress", "combined")):
        card = record[period][scope]
        print(period, {k: round(v["margin_rmse"], 4) for k, v in card["arms"].items()})
        print({k: (round(v["delta_rmse"], 4), [round(c, 4) for c in v["ci95"]]) for k, v in card["paired"].items()})  # noqa: E501  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
