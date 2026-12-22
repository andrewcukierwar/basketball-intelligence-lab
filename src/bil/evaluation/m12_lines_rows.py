"""Pregame player rows for calibrated stat lines (#792). Protocol: m12-player-lines-v2-protocol.md.

Skills, recent rates and usual minutes read games before the game day. ``Return-EB-v6`` minutes
and OUT listings come from the T-30 reports. Outcomes sit in separate columns.
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict, deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.data.sub13_reports import PINS as REPORT_PINS
from bil.data.sub13_reports import load_reports
from bil.evaluation import m12_frontier as fr
from bil.evaluation.sub13_development import digest
from bil.models.plus2 import darko
from bil.models.plus2.data import Players, load_possessions
from bil.models.sub13_v4 import load_ledger_reason_buckets
from bil.models.sub13_v6 import load_sdv_reports_t30, merge_reports_with_sdv_backfill

FloatArray = NDArray[np.float64]

STATS = ("pts", "reb", "ast", "fg3m", "stl", "blk", "tov", "pf")
FIRST_SEASON = 2018
LAST_N = 10
UNCERTAIN = ("questionable", "doubtful", "probable")
SKILLS = tuple(s[0] for s in darko.STATS)


def stat_rates(skill: FloatArray) -> FloatArray:
    """Thirteen per-36 skills to the eight reported stats per 36 minutes."""
    s = {n: skill[..., i] for i, n in enumerate(SKILLS)}
    share = np.clip(s["fg3_share"], 0.0, 1.0)
    fga, fta = np.maximum(s["fga"], 0.0), np.maximum(s["fta"], 0.0)
    threes = fga * share * np.clip(s["fg3_pct"], 0.0, 1.0)
    twos = fga * (1 - share) * np.clip(s["fg2_pct"], 0.0, 1.0)
    out = np.stack(
        [
            2 * twos + 3 * threes + fta * np.clip(s["ft_pct"], 0.0, 1.0),
            s["oreb"] + s["dreb"], s["ast"], threes, s["stl"], s["blk"], s["tov"], s["pf"],
        ],
        axis=-1,
    )  # fmt: skip
    return np.asarray(np.maximum(out, 0.02), dtype=np.float64)


def saved_dynamics(record: Mapping[str, Any]) -> darko.Dynamics:
    """DARKO+ v2's fitted filter settings, exactly as its finished run recorded them."""
    saved = record["audit"]["dynamics"]["ageing=True shocks=True"]
    return darko.Dynamics(
        **{f: np.array([saved[f][n] for n in SKILLS], dtype=np.float64) for f in darko.FIELDS}
    )


def league_levels(players: Players) -> dict[int, FloatArray]:
    """The previous season's league rates that each season's skills are measured from."""
    box, c = players.box, players.box.column
    fields = {n: c(n) for n in ("fg3m", "fg3a", "ftm", "fta", "fga", "min", "ast", "tov",
                                "oreb", "dreb", "stl", "blk", "pf")}  # fmt: skip
    fields["fg2m"], fields["fg2a"] = c("fgm") - c("fg3m"), c("fga") - c("fg3a")
    out = {}
    for season in np.unique(box.season):
        known = box.season == max(int(season) - 1, int(box.season[0]))
        out[int(season)] = np.array(
            [s[3] * fields[s[1]][known].sum() / fields[s[2]][known].sum() for s in darko.STATS]
        )
    return out


@dataclass
class Recent:
    """Last-ten appearances per player and last-ten games per team, by game day."""

    player: dict[int, deque[FloatArray]]  # minutes, then the eight stats
    team: dict[str, deque[dict[int, float]]]
    league: FloatArray

    @classmethod
    def empty(cls) -> Recent:
        return cls(
            defaultdict(lambda: deque(maxlen=LAST_N)),
            defaultdict(lambda: deque(maxlen=LAST_N)),
            np.zeros(1 + len(STATS)),
        )

    def rate(self, pid: int) -> FloatArray:
        """Per-36 rates over the last ten appearances; the league's rate for a new player."""
        rows = self.player.get(pid)
        total = np.sum(rows, axis=0) if rows else self.league
        return np.asarray(36.0 * total[1:] / max(total[0], 1e-9), dtype=np.float64)

    def usual(self, team: str) -> dict[int, float]:
        """Average minutes over the team's last ten games, zero when a player was absent."""
        rows = self.team[team]
        out: dict[int, float] = defaultdict(float)
        for row in rows:
            for pid, m in row.items():
                out[pid] += m / len(rows)
        return dict(out)

    def add(self, team: str, lines: Mapping[int, FloatArray]) -> None:
        for pid, line in lines.items():
            self.player[pid].append(line)
            self.league = self.league + line
        self.team[team].append({pid: float(line[0]) for pid, line in lines.items()})


def box_lines(players: Players) -> dict[tuple[int, str], dict[int, FloatArray]]:
    """Regular-season minutes and the eight stats by game, team and player."""
    box, c = players.box, players.box.column
    cols = np.column_stack(
        [c("min"), 2 * c("fgm") + c("fg3m") + c("ftm"), c("oreb") + c("dreb"),
         *(c(n) for n in ("ast", "fg3m", "stl", "blk", "tov", "pf"))]
    )  # fmt: skip
    out: dict[tuple[int, str], dict[int, FloatArray]] = defaultdict(dict)
    for i in np.flatnonzero(~box.playoff & (box.season >= FIRST_SEASON - 1)):
        out[int(box.game[i]), str(int(box.team[i]))][int(players.ids[box.player[i]])] = cols[i]
    return out


def build_rows(
    games: Sequence[Any],
    lines: Mapping[tuple[int, str], Mapping[int, FloatArray]],
    minutes: Mapping[tuple[int, str], Mapping[int, float]],
    status: Any,
    rates_on: Any,
) -> dict[str, NDArray[Any]]:
    """One row per projected player. ``rates_on(day, ids)`` gives per-36 rates before ``day``."""
    recent = Recent.empty()
    rows: dict[str, list[Any]] = defaultdict(list)
    unprojected: dict[int, int] = defaultdict(int)  # players who appeared with no projection
    for day, batch in groupby(games, key=lambda g: g.day):
        today = list(batch)
        for g in today:
            if g.season < FIRST_SEASON:
                continue
            for team, home in ((g.home_team, True), (g.away_team, False)):
                projected = {p: m for p, m in minutes[g.game_id, team].items() if m > 0}
                listed = status(g.game_id, team)
                usual = recent.usual(team)
                out = [p for p, s in listed.items() if s == "out" and p in usual and p not in projected]  # noqa: E501  # fmt: skip
                pids = sorted(projected)
                rate = rates_on(day, pids + out)
                active, gone = rate[: len(pids)], rate[len(pids) :]
                m = np.array([projected[p] for p in pids])
                lost = np.array([usual[p] for p in out])
                vacated = (lost @ gone if out else np.zeros(len(STATS))) / (m @ active)
                played = lines.get((g.game_id, team), {})
                unprojected[g.season] += len(played.keys() - projected.keys())
                for i, pid in enumerate(pids):
                    line = played.get(pid)
                    rows["game_id"].append(g.game_id)
                    rows["season"].append(g.season)
                    rows["day"].append(day.toordinal())
                    rows["week"].append(g.week_monday_ord)
                    rows["known"].append(g.known_ord)
                    rows["team"].append(int(team))
                    rows["home"].append(home)
                    rows["player_id"].append(pid)
                    rows["minutes"].append(m[i])
                    rows["uncertain"].append(listed.get(pid) in UNCERTAIN)
                    rows["kalman"].append(active[i])
                    rows["recent"].append(np.maximum(recent.rate(pid), 0.02))
                    rows["vacated"].append(vacated)
                    rows["vacated_minutes"].append(float(lost.sum()))
                    rows["played"].append(line is not None)
                    rows["actual"].append(np.zeros(len(STATS)) if line is None else line[1:])
                    rows["actual_minutes"].append(0.0 if line is None else float(line[0]))
        for g in today:
            for team in (g.home_team, g.away_team):
                recent.add(team, lines[g.game_id, team])
    out_rows = {k: np.array(v) for k, v in rows.items()}
    out_rows["unprojected"] = np.array(sorted(unprojected.items()), dtype=np.int64).reshape(-1, 2)
    return out_rows


def build(cache: Path, data: Path, panel: Path, darko_run: Path, totals: Path, output: Path) -> None:  # noqa: E501  # fmt: skip
    if output.exists():
        raise FileExistsError(output)
    shared = fr.load_shared(cache, cache, cache, cache)
    record = json.loads((darko_run / "results.json").read_text())
    players = Players(data, load_possessions(panel))
    if any(record["audit"]["input_hashes"].get(k) != v for k, v in players.hashes.items()):
        raise ValueError("player inputs differ from the DARKO+ run")
    seen = darko.observations(players)
    state = darko.Filter(
        seen, saved_dynamics(record), darko.starting_state(players, seen), players.birth,
        darko.ageing_curves(seen, players.birth), 0,
    )  # fmt: skip
    level = league_levels(players)

    games = sorted(
        (g for g in shared.pool if g.season >= FIRST_SEASON - 1), key=lambda g: (g.day, g.game_id)
    )
    recent_games = [g for g in games if g.season >= FIRST_SEASON]
    ledger = data / fr.LEDGER
    ids = {g.game_id for g in shared.avail}
    reports = load_reports(ledger, lead_minutes=30)
    reasons = load_ledger_reason_buckets(ledger, ids, lead_minutes=30, expected_pins=REPORT_PINS)
    origins = {i: reports[i].origin for i in ids if i in reports}
    sdv, sdv_reasons, _ = load_sdv_reports_t30(
        data, recent_games, lead_minutes=30, origin_overrides=origins
    )
    merged, _, _ = merge_reports_with_sdv_backfill(recent_games, reports, reasons, sdv, sdv_reasons)
    season_of = {g.day: g.season for g in games}

    def status(game_id: int, team: str) -> dict[int, str]:
        report = merged.get(game_id)
        return (report.team_statuses(team) or {}) if report else {}

    known: dict[Any, FloatArray] = {}

    def rates_on(day: Any, pids: Sequence[int]) -> FloatArray:
        if day not in known:
            known.clear()
            mean, _ = state.skills(day.toordinal())
            known[day] = stat_rates(mean + level[season_of[day]])
        return known[day][[players.index[p] for p in pids]]

    rows = build_rows(games, box_lines(players), shared.minutes, status, rates_on)
    with (totals / "forecasts.csv").open(newline="") as stream:
        env = {
            int(r["game_id"]): [float(r["pace"]), 0.0, 0.0, float(r["p_blowout_20"])]
            for r in csv.DictReader(stream)
        }
    # Team totals come from the arm that led on earlier games, not from the final choice.
    with (totals / "weekly_choice.csv").open(newline="") as stream:
        for r in csv.DictReader(stream):
            env[int(r["game_id"])][1:3] = [float(r["home_points"]), float(r["away_points"])]
    rows["environment"] = np.array([env.get(int(i), [np.nan] * 4) for i in rows["game_id"]])
    output.parent.mkdir(parents=True, exist_ok=True)
    saved: dict[str, Any] = {
        **rows, "totals_sha256": np.array(digest(totals / "weekly_choice.csv")),
    }  # fmt: skip
    np.savez_compressed(output, **saved)
    print({k: v.shape for k, v in rows.items()})


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("cache", "data", "panel", "darko", "totals", "output"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    a = parser.parse_args(argv)
    build(a.cache, a.data, a.panel, a.darko, a.totals, a.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
