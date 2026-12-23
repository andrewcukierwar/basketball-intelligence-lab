"""The numbers behind the site's what-if tool (#798).

A forecast depends on injuries through a few steps that are simple once the night's fits are done.
This module saves what those steps need for the day's games: each player's Return-EB-v6 weight
under every report status, JALEN's ratings, and the fitted coefficients. ``bil.site.scenario``
then repeats the arithmetic. ``build`` refuses to finish unless it gives back tonight's forecasts.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import replace
from datetime import date, datetime, timedelta
from typing import Any
from unittest.mock import patch

import numpy as np

from bil.data.sub13_reports import Report, _Block
from bil.evaluation import bil_xrapm_pure_run as weekly
from bil.evaluation import m12_frontier as fr
from bil.evaluation import m12_totals as tot
from bil.evaluation.sub13_workload import workloads
from bil.live import heads
from bil.models import bil_joint_context as context
from bil.models import bil_xrapm_pure as model
from bil.models import m12_direct_margin_v2 as v2
from bil.models import sub13_v4 as v4
from bil.models import sub13_v6 as v6
from bil.models import sub13_v7 as v7
from bil.models import sub13_v8 as v8
from bil.models import sub13_v9 as v9
from bil.models.availability_minutes import _earlier
from bil.site import scenario

FAKE = 900_000_000  # ids of the games that only ask a question
LISTED = ("available", "probable", "questionable", "doubtful")
TOLERANCE = {"margin": 1e-6, "home_win_probability": 1e-6, "total": 1e-6}
#: v10's head columns that a scenario moves, by their place in ``fit_v10_consensus_head``
COLUMNS = {
    "net": 1, "net_pace": 10, "net_reported": 11, "lost": 12, "largest": 13, "tilt": 14,
    "long_out": 15, "home_lost": 16, "tired_lost": 17, "new": 18, "net_early": 19,
    "home_dog": 22, "product": 23,
}  # fmt: skip
MOVING_TOTAL = ("offence", "defence", "mismatch", "missing_minutes")


# --- each player's weight under each status -------------------------------------------


def _asked(game: Any, report: Report | None, listed: Mapping[str, Mapping[int, str]]) -> Report:
    """``game``'s report as if it listed exactly ``listed``."""
    if report is None or report.published is None or report.day != game.day:
        noon = datetime.combine(game.day, datetime.min.time()).astimezone() + timedelta(hours=12)
        report = Report(game.day, noon, noon, (game.away_team, game.home_team), (_Block(""),) * 2)
    blocks = [_Block("reported", tuple(sorted(listed[t].items()))) for t in report.teams]
    return replace(report, _blocks=(blocks[0], blocks[1]))


def ask(day: date, real: Any, args: Sequence[Any], more: Mapping[str, Any]) -> dict[str, Any]:
    """Run the real minutes code on copies of the day's games with other reports.

    A player's weight depends only on this player's own status, so one copy per status is enough.
    """
    games, panel, reports, index, reasons, margins, events, arrivals, intraday, bio = args
    today = [g for g in games if g.day == day]
    fakes: list[Any] = []
    said, why, moved = dict(reports), dict(reasons), dict(intraday)
    about: list[tuple[int, str]] = []
    people: dict[tuple[int, str], list[int]] = {}
    long_out: list[tuple[int, str, int]] = []

    def add(game: Any, listed: Mapping[str, Mapping[int, str]]) -> None:
        fake = replace(game, game_id=FAKE + len(fakes))
        said[fake.game_id] = _asked(game, reports.get(game.game_id), listed)
        for source in (why, moved):
            source |= {
                (fake.game_id, p): v for (i, p), v in list(source.items()) if i == game.game_id
            }  # noqa: E501
        fakes.append(fake)

    for g in today:
        report = reports.get(g.game_id)
        for side, team in zip(panel[g.game_id], (g.home_team, g.away_team), strict=True):
            now = (report.team_statuses(team) if report else None) or {}
            new = {p for since, p, _ in arrivals.get(team, ())
                   if 0 < (day - since).days <= v7.V7_ARRIVAL_MAX_DAYS}  # fmt: skip
            # The model also brings back players who were out in one of the last three reports.
            earlier = _earlier(index, g.season, team, g.day) or _earlier(
                index, g.season - 1, team, g.day
            )
            old = [reports.get(int(game)) for _, game in earlier[-3:]]
            back = {p for r in old if r for p, s in (r.team_statuses(team) or {}).items()
                    if s == "out"}  # fmt: skip
            people[g.game_id, team] = sorted({*side.minutes["pure39"], *now, *new, *back})
        for status in ("none", *LISTED):
            add(g, {t: {} if status == "none" else dict.fromkeys(people[g.game_id, t], status)
                    for t in (g.home_team, g.away_team)})  # fmt: skip
            about.append((g.game_id, status))
    questions = len(fakes)
    for g in today:  # a long absence counts per player, so each gets a game of their own
        for side, team in zip(panel[g.game_id], (g.home_team, g.away_team), strict=True):
            other = g.away_team if team == g.home_team else g.home_team
            for p in people[g.game_id, team]:
                if p not in side.minutes["pure39"]:
                    add(g, {team: {p: "out"}, other: {}})
                    long_out.append((g.game_id, team, p))
    views = workloads(fakes, index, {f.game_id: said[f.game_id] for f in fakes})
    away = v6.compute_long_term_out_diff(fakes[questions:], views, said, index)
    calls: list[tuple[dict[int, float], dict[int, float], Mapping[int, float]]] = []
    allocate = v9.allocate_capacity_height

    def spy(weights: Any, missing: Any, heights: Any, **k: Any) -> Any:
        calls.append((dict(weights), dict(missing), heights))
        return allocate(weights, missing, heights, **k)

    with patch.object(v9, "allocate_capacity_height", spy):
        real([*games, *fakes[:questions]], {**panel, **views}, said, index, why, margins, events,
             arrivals, moved, bio, **more)  # fmt: skip
    calls = calls[-2 * questions :]
    weights: dict[tuple[int, str, str], tuple[dict[int, float], dict[int, float]]] = {}
    height: dict[int, float] = {}
    for k, (game, status) in enumerate(about):
        if views[fakes[k].game_id][0].reason != "reported" or len(calls) != 2 * questions:
            raise ValueError("a question about the injury report had no answer")
        for j, team in enumerate((fakes[k].home_team, fakes[k].away_team)):
            w, m, h = calls[2 * k + j]
            weights[game, team, status] = (w, m)
            height |= {p: h[p] for p in people[game, team] if h.get(p) is not None}
    gone = {
        (i, t, p): 30.0 * away[f.game_id] * (1 if t == f.away_team else -1)
        for (i, t, p), f in zip(long_out, fakes[questions:], strict=True)
    }
    return {"people": people, "weights": weights, "long_out": gone, "height": height}


@contextmanager
def recorded(day: date, found: dict[str, Any]) -> Iterator[None]:
    """While the pregame build runs, also ask what every status would do. Its result is unchanged."""  # noqa: E501
    real: Any = vars(fr)["return_eb_v6_minutes"]

    def both(*args: Any, **more: Any) -> Any:
        made = real(*args, **more)
        found.update(ask(day, real, args, more))
        return made

    with patch.object(fr, "return_eb_v6_minutes", both):
        yield


# --- coefficients ----------------------------------------------------------------------


def head(
    shared: fr.Shared, sides: Mapping[int, model.Sides]
) -> tuple[dict[int, Any], dict[str, Any]]:  # noqa: E501
    """JALEN's game head, run as always, and the coefficients of its newest week."""
    seen: dict[str, Any] = {}
    solve, fit = v4._cho_solve_691, v8.fit_het_platt_multi

    def solved(*a: Any, **k: Any) -> Any:
        seen["slopes"] = solve(*a, **k)
        return seen["slopes"]

    def fitted(*a: Any, **k: Any) -> Any:
        seen["chance"] = fit(*a, **k)
        return seen["chance"]

    net = model.side_features(sides)[0]
    scaled = weekly.scale(shared, {weekly.KALMAN: net}, {weekly.KALMAN: 1.0})
    with (
        patch.object(v4, "_cho_solve_691", solved),
        patch.object(v8, "fit_het_platt_multi", fitted),
    ):
        made = weekly.fit_head(shared, scaled, sides)
    return made, {**seen, "net": scaled, "raw": net}


def total_slopes(
    calls: Sequence[Any], day: date
) -> tuple[dict[int, dict[str, float]], dict[str, float]]:  # noqa: E501
    """#791's ``full`` head: its inputs for the day's games and what one unit of each adds."""
    games, y, base, x = calls[0]
    names = tot.ARMS["full"]
    at = [i for i, g in enumerate(games) if g.day == day]
    last = games[at[-1]]
    rows = np.vstack([x[at[-1]], x[at[-1]] + np.eye(len(names))])
    size = len(rows)
    made = tot.head(
        [*games, *[last] * size], np.r_[y, np.zeros(size)],
        np.r_[base, np.full(size, base[at[-1]])], np.vstack([x, rows]),
    )[-size:]  # fmt: skip
    slopes = dict(zip(names, (made[1:] - made[0]).tolist(), strict=True))
    return {games[i].game_id: dict(zip(names, x[i].tolist(), strict=True)) for i in at}, slopes


def usual_minutes(
    games: Sequence[Any], lines: Sequence[Any], team: str, day: date
) -> dict[int, float]:  # noqa: E501
    """Minutes per game over the team's last ten, as ``m12_totals.missing_minutes`` counts them."""
    before = [g.game_id_str for g in games if g.day < day and team in (g.home_team, g.away_team)]
    out: dict[int, float] = {}
    last = before[-tot.LAST_N :]
    for r in lines:
        if r.team_id == team and r.game_id in last and r.minutes_ms > 0:
            out[int(r.player_id)] = out.get(int(r.player_id), 0.0) + r.minutes_ms / 60000 / len(
                last
            )
    return out


# --- the file --------------------------------------------------------------------------


def build(
    day: date, shared: fr.Shared, prepared: Any, kept: Mapping[str, Any], asked: Mapping[str, Any],
    weeks: Sequence[Any], data: Any, names: Mapping[int, str], saved: Mapping[str, Sequence[float]],
    totals: Mapping[str, float],
) -> dict[str, Any]:  # fmt: skip
    minutes = {**prepared.days.minutes, **shared.minutes}
    days = replace(prepared.days, minutes=minutes)
    sides = weekly.kalman_games(days, prepared.snapshots)
    made, fitted = head(shared, sides)
    calls: list[Any] = []
    absent: list[Any] = []
    real_head, real_missing = tot.head, tot.missing_minutes

    def spy_head(games: Any, y: Any, base: Any, x: Any, *a: Any) -> Any:
        if x.shape[1] == len(tot.ARMS["full"]):
            calls.append((games, y, base, x))
        return real_head(games, y, base, x, *a)

    def spy_missing(games: Any, lines: Any, projected: Any) -> Any:
        absent.append((games, lines))
        return real_missing(games, lines, projected)

    margins = {int(k): v[0] for k, v in saved.items()}
    with patch.object(tot, "head", spy_head), patch.object(tot, "missing_minutes", spy_missing):
        env = heads.environment(shared, weeks, data, margins)
    inputs, slopes = total_slopes(calls, day)
    past = [
        i for i, g in enumerate(env.games) if margins.get(g.game_id) is not None and g.day < day
    ]
    errors = _errors(env, past, day)
    snapshot = prepared.snapshots[day.toordinal()]
    today = [g for g in shared.pool if g.day == day]
    ratio = _ratio(fitted, today)
    before = [g for g in shared.pool if g.season >= weekly.SUPPORT[0]]
    parts = context.adjustments(before, shared.minutes, prepared.spreads)
    known = _histories(before, shared.minutes, day)
    speed = {g.game_id: env.pace[i] for i, g in enumerate(env.games) if g.day == day}
    games = [
        _game(g, shared, kept, asked, snapshot, prepared.spreads[day], fitted, ratio, made, parts,
              known, weeks, speed[g.game_id], inputs[g.game_id], slopes, absent[0], names)
        for g in today
    ]  # fmt: skip
    for row in games:
        key = str(row["game_id"])
        row["rest"], row["total"]["rest"] = 0.0, 0.0
        h, a = (scenario._side(row[s], {}) for s in ("home", "away"))
        both = row["home"]["reported"] and row["away"]["reported"]
        # What stays fixed comes from the inputs the real heads used, never from the tool's own.
        # With both reports in, the tool must have the same inputs. A team without a report gets
        # the model's older minutes rule, so there the tool starts from a slightly other forecast.
        real = _margin_inputs(row["game_id"], shared, sides, fitted)
        added = {k: inputs[row["game_id"]][k] for k in MOVING_TOTAL}
        if both:
            for theirs_, mine in ((real, scenario._moving(row, h, a)),
                                  (added, scenario._total_inputs(row, h, a))):  # fmt: skip
                for k, v in theirs_.items():
                    if abs(mine[k] - v) > 1e-6:
                        raise ValueError(f"the what-if input {k} of {key} is {mine[k]} and not {v}")
        row["rest"] = made[row["game_id"]].margin - sum(
            row["slopes"][k] * v for k, v in real.items()
        )
        row["total"]["rest"] = totals[f"{row['game_id']:010d}"] - sum(
            slopes[k] * v for k, v in added.items()
        )
        got = scenario.forecast(row, errors)
        want = {"margin": saved[key][0], "home_win_probability": saved[key][1],
                "total": totals[f"{row['game_id']:010d}"]}  # fmt: skip
        for side, team in (("home", row["home"]), ("away", row["away"])):
            theirs = shared.minutes[row["game_id"], str(team["id"])]
            gap = max(abs(got[side]["minutes"].get(p, 0.0) - theirs.get(p, 0.0))
                      for p in {*theirs, *got[side]["minutes"]})  # fmt: skip
            if team["reported"] and gap > 1e-6:
                raise ValueError(f"the what-if minutes of {key} are off by {gap}")
        if both:
            for k, most in TOLERANCE.items():
                if abs(got[k] - want[k]) > most:
                    raise ValueError(f"the what-if {k} of {key} is {got[k]} and not {want[k]}")
        row["forecast"] = {k: got[k] for k in want}
    return {"day": day.isoformat(), "blowout": tot.BLOWOUT, "margin_errors": errors, "games": games}


def _margin_inputs(
    i: int, shared: fr.Shared, sides: Mapping[int, model.Sides], fitted: Mapping[str, Any]
) -> dict[str, float]:
    """The columns of v10's head that injuries move, from the head's own sources."""
    g = next(g for g in shared.pool if g.game_id == i)
    h, a = shared.panel[i]
    _, tilt, product = model.side_features({i: sides[i]})
    net = float(fitted["net"][i])
    reported = "reported" in (h.reason, a.reason)
    home, seen = 0.0 if g.neutral else 1.0, float(reported)
    return {
        "net": net, "net_pace": net * (float(g.pace_rolling) - v2.PACE_CENTER) / 100,
        "net_reported": net * seen, "lost": seen * (a.lost - h.lost) / 30,
        "largest": seen * (a.largest - h.largest) / 30, "tilt": tilt[i],
        "long_out": seen * float(shared.lt_out_diff.get(i, 0.0)),
        "home_lost": seen * home * (h.lost + a.lost - v7.V7_HCA_INJ_CENTER) / 100,
        "tired_lost": seen * (g.b2b_away * a.lost - g.b2b_home * h.lost) / 30,
        "new": seen * float(shared.new_tm_diff.get(i, 0.0)),
        "net_early": net * float(np.exp(-(float(shared.gnum_map[i]) - 1.0) / v8.V8_EARLY_TAU)),
        "home_dog": home * min(0.0, net) / 10, "product": product[i],
    }  # fmt: skip


def _errors(env: Any, past: Sequence[int], day: date) -> list[float]:
    """The margin errors that ``m12_totals.spread`` adds to a forecast this week."""
    season = max(g.season for g in env.games)
    first = min(
        g.day.toordinal() for g in env.games
        if (g.season, g.week_monday_ord)
        == next((x.season, x.week_monday_ord) for x in env.games if x.day == day)
    )  # fmt: skip
    return sorted(
        round(float(env.games[i].margin - env.margin[i]), 2) for i in past
        if env.games[i].known_ord < first and env.games[i].season > season - tot.SPREAD_SEASONS
    )  # fmt: skip


def _ratio(fitted: Mapping[str, Any], today: Sequence[Any]) -> float:
    """v10's scale matching multiplies this week's ratings by one number."""
    raw = np.array([fitted["raw"][g.game_id] for g in today])
    net = np.array([fitted["net"][g.game_id] for g in today])
    ratio = float(net @ raw / (raw @ raw))
    if np.abs(ratio * raw - net).max() > 1e-9:
        raise ValueError("the rating scale is not one number")
    return ratio


def _histories(games: Sequence[Any], minutes: Any, day: date) -> dict[int, list[tuple[int, float]]]:
    """Each player's last eight projected minutes, as ``bil_joint_context`` remembers them."""
    out: dict[int, list[tuple[int, float]]] = {}
    for g in sorted(games, key=lambda g: (g.day, g.game_id)):
        if g.known_ord < day.toordinal():
            for team in (g.home_team, g.away_team):
                for p, m in minutes[g.game_id, team].items():
                    out[p] = [*out.get(p, [])[-7:], (g.day.toordinal(), m)]
    return out


def _game(
    g: Any, shared: fr.Shared, kept: Mapping[str, Any], asked: Mapping[str, Any], snapshot: Any,
    spreads: Mapping[int, float], fitted: Mapping[str, Any], ratio: float, made: Mapping[int, Any],
    parts: Mapping[int, Any], known: Mapping[int, Sequence[tuple[int, float]]], weeks: Sequence[Any],
    speed: float, inputs: Mapping[str, float], slopes: Mapping[str, float], played: Any,
    names: Mapping[int, str],
) -> dict[str, Any]:  # fmt: skip
    i, report, index = g.game_id, kept["reports"].get(g.game_id), kept["index"]
    values = np.column_stack([snapshot.offense, snapshot.defense])
    cold = np.percentile(values, 15, axis=0)
    rated = {int(p): v for p, v in zip(snapshot.players, values, strict=True)}
    _, off, dfn, cold_off, cold_def = max(
        (w for w in weeks if w[0] <= g.day), key=lambda w: w[0]
    )[:5]  # fmt: skip
    ordinal = g.day.toordinal()
    sides = {}
    for side, team, view in zip(
        ("home", "away"), (g.home_team, g.away_team), shared.panel[i], strict=True
    ):  # noqa: E501
        listed = (report.team_statuses(team) if report else None) or {}
        usual = usual_minutes(played[0], played[1], team, g.day)
        prior: dict[int, int] = {}
        for day, game in index.team_games.get((g.season, team), ()):
            if day < g.day and game.startswith("002"):
                for p, m in index.minutes.get((game, team), {}).items():
                    prior[p] = prior.get(p, 0) + (m > 0)
        rows = []
        for p in asked["people"][i, team]:
            options = {}
            for status in ("none", *LISTED):
                w, m = asked["weights"][i, team, status]
                options[status] = [w.get(p, 0.0), m.get(p, 0.0)]
            inside = p in view.minutes["pure39"]
            options["out"] = [0.0, sum(options["doubtful"]) if inside else 0.0]
            if not options["none"][0] and p not in listed:
                continue  # left the team, or has not played for it yet
            offense, defense = rated.get(p, cold)
            past = [m for d, m in known.get(p, ()) if d >= ordinal - 365]
            rows.append({
                "id": p, "name": names.get(p), "status": listed.get(p, "none"), "options": options,
                "usual": float(view.minutes["pure39"].get(p, 0.0)),
                "long_out": asked["long_out"].get((i, team, p), 0.0),
                "height": asked["height"].get(p), "new": prior.get(p, 0) < v7.V7_NEW_TM_MAX_GAMES,
                "offense": float(offense), "defense": float(defense), "rated": p in rated,
                "weekly_offense": float(off.get(p, cold_off)),
                "weekly_defense": float(dfn.get(p, cold_def)),
                "net_sd": float(spreads.get(p, 1.8)),
                "typical": sum(past) / len(past) if past else 12.0, "recent": usual.get(p, 0.0),
            })  # fmt: skip
        shown = {r["id"] for r in rows}
        place = int(team) - model.FIRST_TEAM_ID
        sides[side] = {
            "id": int(team), "reported": view.reason == "reported",
            "offense": float(snapshot.team_offense[place]),
            "defense": float(snapshot.team_defense[place]),
            "absent_others": sum(m for p, m in usual.items() if p not in shown) / 48,
            "players": rows,
        }  # fmt: skip
    beta, (start, slope, bend) = fitted["slopes"], fitted["chance"]
    early = float(np.exp(-(float(shared.gnum_map[i]) - 1.0) / v8.V8_EARLY_TAU))
    late = max(0.0, (float(shared.gnum_map[i]) - v8.V8_LATE_START_GAME) / v8.V8_LATE_SPAN_GAMES)
    pace = float(g.pace_rolling) - v2.PACE_CENTER
    return {
        "game_id": i, **sides, "slopes": {k: float(beta[c]) for k, c in COLUMNS.items()},
        "stakes": parts[i].stakes,
        "fixed": {"scale": ratio, "home": 0.0 if g.neutral else 1.0, "pace": pace, "early": early,
                  "b2b_home": float(g.b2b_home), "b2b_away": float(g.b2b_away),
                  "home_lost_center": v7.V7_HCA_INJ_CENTER},
        "chance": {"start": float(start), "slope": float(slope), "lost": float(bend[0]),
                   "other": float(bend[1] * late + bend[2] * pace / v8.V8_PACE_SCALE + bend[3] * early),
                   "clip": v8.V8_HET_PLATT_CLIP},
        "total": {"pace": float(speed), "home_edge": 0.0 if g.neutral else tot.HOME_EDGE,
                  "slopes": {k: slopes[k] for k in MOVING_TOTAL}},
    }  # fmt: skip
