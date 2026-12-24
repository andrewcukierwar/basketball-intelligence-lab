"""Trades, contracts and rest days, from the night's ratings (#802).

The nightly ``playout`` step writes ``roster.json``; ``bil.evaluation.m13_values`` tested its two
claims: what players who changed teams did to margins, and ratings one to five years ahead. The web
server imports this file, so it uses only the standard library. Salaries come from
``bil.data.contracts_802`` (ADR-0113), from a file of the reader's own, or from what they type.
No rating or forecast reads them.
"""

from __future__ import annotations

import csv
from collections.abc import Mapping, Sequence
from datetime import date
from math import erf, sqrt
from pathlib import Path
from typing import Any

from bil.site.scale import model as in_model_points

SEASON = 82
WIDE = 1.2816  # standard deviations to the edge of an 80% range
MOST_MOVES = 12
#: 2026-27, in millions: pr.nba.com/2026-27-salary-cap
CAP = {"cap": 164.961, "tax": 200.428, "first_apron": 209.015, "second_apron": 221.686}
SPEND = 1.1  # caps a team pays, unless the reader says otherwise
MINIMUM = 1.358  # for a rookie, in millions
#: largest first-year salary as a share of the cap, by completed seasons in the league
LARGEST = ((0, 0.25), (7, 0.30), (10, 0.35))
RAISE = 0.08  # largest yearly raise with the own team, as a share of the first salary
#: what first-round picks 1 to 30 of 2026 may earn in their four seasons, in millions: 120% of the
#: scale, which nearly all sign for. hoopsrumors.com/2026/07 has the table.
ROOKIES = (
    (14.748, 15.486, 16.223, 20.457),
    (13.195, 13.855, 14.515, 18.318),
    (11.850, 12.442, 13.035, 16.476),
    (10.684, 11.218, 11.752, 14.867),
    (9.675, 10.158, 10.642, 13.483),
    (8.787, 9.226, 9.666, 12.256),
    (8.022, 8.423, 8.824, 11.206),
    (7.349, 7.716, 8.084, 10.282),
    (6.755, 7.093, 7.431, 9.467),
    (6.417, 6.738, 7.059, 9.000),
    (6.096, 6.401, 6.706, 8.899),
    (5.792, 6.081, 6.371, 8.779),
    (5.502, 5.777, 6.052, 8.649),
    (5.227, 5.489, 5.750, 8.516),
    (4.965, 5.214, 5.462, 8.373),
    (4.717, 4.953, 5.189, 7.961),
    (4.481, 4.705, 4.929, 7.571),
    (4.257, 4.470, 4.683, 7.203),
    (4.066, 4.269, 4.473, 6.888),
    (3.903, 4.098, 4.293, 6.620),
    (3.747, 3.934, 4.122, 6.566),
    (3.597, 3.777, 3.957, 6.509),
    (3.453, 3.626, 3.798, 6.446),
    (3.315, 3.481, 3.647, 6.378),
    (3.182, 3.341, 3.501, 6.305),
    (3.077, 3.231, 3.384, 6.102),
    (2.988, 3.138, 3.287, 5.930),
    (2.970, 3.119, 3.267, 5.897),
    (2.948, 3.096, 3.243, 5.854),
    (2.927, 3.073, 3.220, 5.812),
)
LINES = ("cap", "tax", "first_apron", "second_apron")
NEW_SHARE, NEW_SD = 0.8, 2.0  # share of games of a player typed in, and doubt about the rating


class Impossible(ValueError):
    """The question names someone or something the night does not know."""


def chance(edge: float, spread: float) -> float:
    return 0.5 * (1 + erf(edge / spread / sqrt(2)))


def season(held: Mapping[str, Any]) -> int:
    """The year in which the season began."""
    day = date.fromisoformat(held["day"])
    return day.year - (day.month < 7)


def value(p: Mapping[str, Any], year: int, spare: float) -> float:
    """Points a game above the replacement who would play instead. Year 0 is this season."""
    return float((p["net"][year] - spare) * p["minutes"] / 48 * p["share"])


def wins(points: float, held: Mapping[str, Any]) -> float:
    """Wins in 82 games for ``points`` a game, for a team near .500."""
    return float(points * SEASON * held["win_per_point"])


def worth(p: Mapping[str, Any], held: Mapping[str, Any]) -> list[dict[str, float]]:
    """Wins above replacement in a full season, this one and the next five, with 80% ranges."""
    out: list[dict[str, float]] = []
    for year in range(len(p["net"])):
        mid = wins(value(p, year, held["spare"]), held)
        wide = WIDE * wins(p["sd"][year] * p["minutes"] / 48 * p["share"], held)
        out.append(
            {"wins": round(mid, 2), "low": round(mid - wide, 2), "high": round(mid + wide, 2)}
        )
    return out


def average(held: Mapping[str, Any]) -> float:
    """How far the league's average minute is above a replacement's, per 100 possessions."""
    size = [p["minutes"] * p["share"] for p in held["players"]]
    return float(sum(p["net"][0] * m for p, m in zip(held["players"], size, strict=True))
                 / sum(size) - held["spare"])  # fmt: skip


def so_far(points: float, possessions: float, held: Mapping[str, Any]) -> float:
    """Wins above the same replacement in games already played, for ``points`` above average."""
    return float((points + average(held) * possessions / 100) * held["win_per_point"])


def price(held: Mapping[str, Any], spend: float, growth: float, years: int) -> list[float]:
    """Millions per win each season, if all teams together pay ``spend`` caps for the wins there are.

    Everyone gets at least the minimum, so only money above it buys wins.
    """
    total = sum(max(worth(p, held)[0]["wins"], 0.0) for p in held["players"])
    money = 30 * (spend * CAP["cap"] - 14 * MINIMUM)
    return [money / total * (1 + growth) ** y for y in range(years)]


def picks(held: Mapping[str, Any]) -> list[dict[str, Any]]:
    """First-round picks 1 to 30: average wins above replacement in each of four seasons, against
    the rookie scale. Money is in this season's prices."""
    found, each = held["picks"]["points"], price(held, SPEND, 0.0, 1)[0]
    out = []
    for n, pay in enumerate(ROOKIES):
        w = [max(found[str(y)][n], 0.0) * held["win_per_point"] for y in (1, 2, 3, 4)]
        worth_ = 4 * MINIMUM + sum(w) * each
        out.append({"pick": n + 1, "wins": [round(v, 2) for v in w], "salary": round(sum(pay), 1),
                    "worth": round(worth_, 1), "surplus": round(worth_ - sum(pay), 1)})  # fmt: skip
    return out


def line(payroll: float) -> str | None:
    """The highest of the league's lines that a payroll is over."""
    over = [k for k in LINES if payroll > CAP[k]]
    return over[-1] if over else None


def _fits(got: Sequence[float], sent: Sequence[float]) -> bool:
    """Whether the salaries that came each fit within one that left, without adding up any that left."""
    if not got:
        return True
    big, *others = sorted(got, reverse=True)
    return any(
        big <= room + 1e-9 and _fits(others, [*sent[:i], room - big, *sent[i + 1 :]])
        for i, room in enumerate(sent) if room not in sent[:i]
    )  # fmt: skip


def payrolls(
    held: Mapping[str, Any], pay: Mapping[int, Sequence[float]], moves: Mapping[int, str],
    others: Mapping[str, float] | None = None,
) -> list[dict[str, Any]]:  # fmt: skip
    """This season's salaries of the teams in a trade, before and after, against the league's lines.

    ``others`` is what a team pays people who are not in the night's list. Without it only players in
    ``pay`` count. A released player's salary stays. ``rule`` names an apron rule that the trade breaks.
    """
    team = {p["id"]: p["team"] for p in held["players"]}
    after = {**team, **{who: _team(held, to) for who, to in moves.items() if to}}
    out = []
    for t in sorted({x for who in moves for x in (team[who], after[who])}):
        sums = [sum(pay[p][0] for p, at in place.items() if at == t and pay.get(p))
                for place in (team, after)]  # fmt: skip
        sums = [s + (others or {}).get(held["teams"][t], 0.0) for s in sums]
        over = line(sums[1])
        sent = [pay[p][0] for p, to in after.items() if team[p] == t and to != t and pay.get(p)]
        got = [pay[p][0] for p, to in after.items() if team[p] != t and to == t and pay.get(p)]
        rule = None
        if over in ("first_apron", "second_apron") and sum(got) > sum(sent):
            rule = "more salary back"
        elif over == "second_apron" and not _fits(got, sent):
            rule = "salaries combined"
        out.append({"team": held["teams"][t], "before": round(sums[0], 1),
                    "after": round(sums[1], 1), "over": over, "rule": rule})  # fmt: skip
    return out


def page(
    held: dict[str, Any], day: str, listed: Sequence[Mapping[str, Any]], names: Sequence[str]
) -> dict[str, Any]:
    """The night's file with names. ``names`` are team abbreviations by place."""
    if held["day"] != day:
        raise ValueError("the rosters are of another day")
    known = {p["id"]: p["name"] for p in listed}
    return {**held, "teams": list(names),
            "players": [{**p, "name": known[p["id"]]} for p in held["players"] if p["id"] in known]}  # fmt: skip


def salaries(
    file: Mapping[str, Any], held: Mapping[str, Any]
) -> tuple[dict[int, list[float]], dict[str, float]]:
    """Contracts of the night's players, and what each team pays everyone else.

    The file is older than the night, so a player's salary counts for the team they are on now.
    Players who are not in the night's list, mostly out for the season, count for the file's team.
    """
    if file["season"] != season(held):
        return {}, {}
    here = {p["id"] for p in held["players"]}
    pay = {int(who): c["pay"] for who, c in file["players"].items() if int(who) in here}
    others = dict.fromkeys(held["teams"], 0.0) | file["fixed"]
    for who, c in file["players"].items():
        if int(who) not in here and c["pay"]:
            others[c["team"]] += c["pay"][0]
    return pay, others


def listing(
    held: Mapping[str, Any], pay: Mapping[int, Sequence[float]],
    others: Mapping[str, float] | None = None, source: str | None = None,
) -> dict[str, Any]:  # fmt: skip
    """What the page shows before any question. Team totals need ``others``, so that they are whole."""
    each = price(held, SPEND, 0.0, 1)[0]

    def fair(p: Mapping[str, Any]) -> float:
        """A salary to start from: what the player is worth, up to the largest allowed."""
        return min(MINIMUM + max(worth(p, held)[0]["wins"], 0.0) * each, largest(p["experience"]))

    return {
        "season": season(held),
        "teams": sorted(held["teams"]), "cap": CAP, "picks": picks(held),
        "drafted": {k: held["picks"][k] for k in ("drafted", "from", "to")},
        "salaries": source if pay else None,
        "payrolls": {
            t: round(others[t] + sum(
                pay[p["id"]][0] for p in held["players"] if p["team"] == i and pay.get(p["id"])), 3)
            for i, t in enumerate(held["teams"])
        } if pay and others else {},
        "players": [
            {"id": p["id"], "name": p["name"], "team": held["teams"][p["team"]],
             "minutes": p["minutes"], "share": p["share"], "worth": worth(p, held),
             "fair": round(fair(p), 1), "pay": list(pay.get(p["id"], []))}
            for p in sorted(held["players"], key=lambda p: -value(p, 0, held["spare"]))
        ],
    }  # fmt: skip


def largest(experience: int) -> float:
    """The largest first-year salary for a new contract, in millions, at today's cap."""
    return CAP["cap"] * next(s for n, s in reversed(LARGEST) if experience >= n)


def _team(held: Mapping[str, Any], name: str) -> int:
    if name not in held["teams"]:
        raise Impossible(f"no such team: {name}")
    return int(held["teams"].index(name))


def trade(
    held: Mapping[str, Any], moves: Mapping[int, str],
    signed: Sequence[tuple[str, float, float]] = (),
) -> dict[str, Any]:  # fmt: skip
    """What sending each player to a team does to every team in it. ``""`` means released.

    A team's change is the points above replacement that come in less those that go out, times what
    such changes were worth in past seasons (``held["move"]``). Minutes stay what they were.
    ``signed`` are players on no team: where they go, their rating and their minutes, which stay the
    same in later seasons. Ratings come in as shown; the sums use the model's own.
    """
    typed = sum(held["scales"]) / 2 if "scales" in held else 1.0
    held = in_model_points(held)
    if not 1 <= len(moves) + len(signed) <= MOST_MOVES:
        raise Impossible(f"move 1 to {MOST_MOVES} players")
    players = {p["id"]: p for p in held["players"]}
    change: dict[int, list[tuple[int, Mapping[str, Any]]]] = {}
    for who, to in moves.items():
        if who not in players:
            raise Impossible(f"no such player: {who}")
        p = players[who]
        goal = _team(held, to) if to else None
        if goal == p["team"]:
            raise Impossible(f"{p['name']} already plays for {to or 'nobody'}")
        if goal is not None:
            change.setdefault(goal, []).append((1, p))
        if p["team"] is not None:
            change.setdefault(p["team"], []).append((-1, p))
    years = len(held["players"][0]["net"])
    for to, net, minutes in signed:
        if not -15 <= net <= 15 or not 1 <= minutes <= 44:
            raise Impossible("a rating is -15 to 15 and minutes are 1 to 44")
        net /= typed
        new = {"net": [net] * years, "offense": [net / 2] * years, "defense": [net / 2] * years,
               "sd": [NEW_SD] * years, "minutes": minutes, "share": NEW_SHARE}  # fmt: skip
        change.setdefault(_team(held, to), []).append((1, new))
    points: dict[int, list[float]] = {}
    out = []
    for t, parts in sorted(change.items()):
        mid = [
            held["move"] * sum(s * value(p, y, held["spare"]) for s, p in parts)
            for y in range(years)
        ]
        # The players' own ranges, and how sure the worth of a move is.
        wide = [WIDE * sqrt(sum((held["move"] * p["sd"][y] * p["minutes"] / 48 * p["share"]) ** 2 for _, p in parts)
                            + (mid[y] / held["move"] * held["move_sd"]) ** 2) for y in range(years)]  # fmt: skip
        points[t] = mid
        sides = {
            side: [round(held["move"] * sum(
                s * (p[side][y] - held["spare"] / 2) * p["minutes"] / 48 * p["share"] for s, p in parts), 2)
                for y in range(years)]
            for side in ("offense", "defense")
        }  # fmt: skip
        out.append({
            "team": held["teams"][t], "points": round(mid[0], 2),
            "points_low": round(mid[0] - wide[0], 2), "points_high": round(mid[0] + wide[0], 2),
            **{k: v[0] for k, v in sides.items()},
            "years": [{"wins": round(wins(mid[y], held), 1), "low": round(wins(mid[y] - wide[y], held), 1),
                       "high": round(wins(mid[y] + wide[y], held), 1),
                       **{k: v[y] for k, v in sides.items()}} for y in range(1, years)],
        })  # fmt: skip
    for row in out:
        t = _team(held, row["team"])
        mid_ = _rest_of_season(held, points, t)
        # One doubt at a time moves every team it touches: a player worth less to one team was also
        # worth less to the other, which counts twice when they meet.
        gaps = [{k: v[0] * held["move_sd"] / held["move"] for k, v in points.items()}]
        for p in {id(p): p for parts in change.values() for _, p in parts}.values():
            size = held["move"] * p["sd"][0] * p["minutes"] / 48 * p["share"]
            gaps.append(
                {k: size * sum(s for s, q in parts if q is p) for k, parts in change.items()}
            )
        doubt = sqrt(sum((_rest_of_season(held, points, t, gap) - mid_) ** 2 for gap in gaps))
        row["now"] = {
            "wins": round(mid_, 2), "low": round(mid_ - WIDE * doubt, 2),
            "high": round(mid_ + WIDE * doubt, 2),
        }  # fmt: skip
    return {"teams": out}


def _rest_of_season(
    held: Mapping[str, Any], points: Mapping[int, list[float]], t: int,
    more: Mapping[int, float] | None = None,
) -> float:  # fmt: skip
    """Wins gained over the games left on the schedule. ``more`` is added to ``points``."""
    gain_of = {k: v[0] + (more or {}).get(k, 0.0) for k, v in points.items()}
    gain = 0.0
    for g in held["games"]:
        if t not in (g["home"], g["away"]):
            continue
        sign = 1 if g["home"] == t else -1
        other = g["away"] if sign == 1 else g["home"]
        before = sign * g["edge"]
        after = before + gain_of[t] - gain_of.get(other, 0.0)
        gain += chance(after, g["spread"]) - chance(before, g["spread"])
    return gain


def _cheapest(costs: Sequence[float], spans: Sequence[tuple[int, int]], count: int) -> list[int]:
    """The cheapest ``count`` games with at least one in every span, or as few more as that takes."""
    n = len(costs)
    # After game ``j`` is chosen, the next choice must come by ``limit[j + 1]``; ``n`` is the end.
    limit = [min((b for a, b in spans if a > j), default=n) for j in range(-1, n)]
    paths: dict[int, tuple[float, list[int]]] = {-1: (0.0, [])}
    for size in range(n + 1):
        done = [path for j, path in paths.items() if limit[j + 1] == n]
        if size >= count and done:
            return min(done)[1]
        longer: dict[int, tuple[float, list[int]]] = {}
        for i in range(n):
            before = [path for j, path in paths.items() if j < i <= limit[j + 1]]
            if before:
                spent, chosen = min(before)
                longer[i] = (spent + costs[i], [*chosen, i])
        paths = longer
    return list(range(n))


def rest(held: Mapping[str, Any], who: int, days: int, first: str = "") -> dict[str, Any]:
    """The games in which a player's absence costs the fewest wins.

    ``first`` may be ``pairs`` or ``dense``. Those plans include a night of every back-to-back, or a
    game of every four in six days, even if that takes more than ``days``. The cost is the drop in the
    chance to win, with replacements in the player's minutes. Any gain in health is **not** counted.
    """
    held = in_model_points(held)
    p = next((p for p in held["players"] if p["id"] == who), None)
    if p is None or p["team"] is None:
        raise Impossible(f"no such player on a team: {who}")
    if first not in ("", "pairs", "dense"):
        raise Impossible("begin with pairs or dense, or nothing")
    if not 0 <= days <= SEASON:
        raise Impossible("rest between 0 and 82 games")
    lost = held["move"] * (p["net"][0] - held["spare"]) * p["minutes"] / 48
    mine = [g for g in held["games"] if p["team"] in (g["home"], g["away"]) and g["date"]]
    dates = [date.fromisoformat(g["date"]) for g in mine]
    rows = []
    for i, (g, d) in enumerate(zip(mine, dates, strict=True)):
        home = g["home"] == p["team"]
        edge = g["edge"] if home else -g["edge"]
        near = [(e - d).days for e in dates]
        # Every run of six days with this game in it
        run = max(sum(k - 5 <= n <= k for n in near) for k in range(6))
        rows.append({
            "game": i, "date": g["date"], "home": home,
            "opponent": held["teams"][g["away"] if home else g["home"]],
            "win": round(chance(edge, g["spread"]), 3),
            "cost": chance(edge, g["spread"]) - chance(edge - lost, g["spread"]),
            "second": -1 in near, "first": 1 in near, "dense": run >= 4,
        })  # fmt: skip
    size, within = {"": (0, 0), "pairs": (2, 1), "dense": (4, 5)}[first]
    spans = [(i, i + size - 1) for i in range(len(rows) - size + 1)
             if size and (dates[i + size - 1] - dates[i]).days <= within]  # fmt: skip
    chosen = _cheapest([r["cost"] for r in rows], spans, days)
    total = sum(r["cost"] for r in rows if r["game"] in chosen)
    usual = sum(r["cost"] for r in rows) / len(rows) * len(chosen) if rows else 0.0
    # The dearest choice of as many games shows what the choice is worth.
    worst = sum(sorted((r["cost"] for r in rows), reverse=True)[: len(chosen)])
    return {
        "games": [{**r, "cost": round(r["cost"], 4), "rest": r["game"] in chosen} for r in rows],
        "rested": len(chosen), "cost": round(total, 3), "usual": round(usual, 3),
        "worst": round(worst, 3),
    }  # fmt: skip


def contracts(path: Path, season: int) -> dict[int, list[float]]:
    """The reader's own file: ``player_id`` and one column of dollars per season, such as 2026-27."""
    out: dict[int, list[float]] = {}
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        wanted = [f"{y}-{(y + 1) % 100:02d}" for y in range(season, season + 6)]
        have = reader.fieldnames or []
        if "player_id" not in have or wanted[0] not in have:
            raise ValueError(f"the contracts file needs the columns player_id and {wanted[0]}")
        for row in reader:
            cells = [(row.get(s) or "").replace("$", "").replace(",", "").strip() for s in wanted]
            pay = [float(c) / 1e6 if c else 0.0 for c in cells]
            if any(not 0 <= v < 200 for v in pay) or int(row["player_id"]) in out:
                raise ValueError(f"bad or repeated contract: player {row['player_id']}")
            while pay and pay[-1] == 0:
                pay.pop()
            out[int(row["player_id"])] = pay
    return out


def deal(
    held: Mapping[str, Any], who: int, pay: Sequence[float], spend: float, growth: float,
    others: float | None = None,
) -> dict[str, Any]:  # fmt: skip
    """A contract against what its wins usually cost, and what stands in the way of a new one.

    ``others`` is what the team pays everyone else this season, in millions.
    """
    p = next((p for p in held["players"] if p["id"] == who), None)
    if p is None:
        raise Impossible(f"no such player: {who}")
    if not 1 <= len(pay) <= len(p["net"]) or any(not 0 <= v < 200 for v in pay):
        raise Impossible(f"give 1 to {len(p['net'])} salaries in millions")
    if not 0.5 <= spend <= 2 or not 0 <= growth <= 0.1:
        raise Impossible("spending is 0.5 to 2 caps and growth 0 to 10%")
    per = price(held, spend, growth, len(pay))
    rows: list[dict[str, Any]] = []
    for year, (w, cost, each) in enumerate(zip(worth(p, held), pay, per, strict=False)):
        fair = [
            MINIMUM * (1 + growth) ** year + max(w[k], 0.0) * each for k in ("wins", "low", "high")
        ]
        rows.append({
            "year": year, **w, "salary": cost, "fair": round(fair[0], 1),
            "surplus": round(fair[0] - cost, 1), "surplus_low": round(fair[1] - cost, 1),
            "surplus_high": round(fair[2] - cost, 1),
            "per_win": round(cost / w["wins"], 1) if w["wins"] >= 0.5 else None,
            "of_cap": round(cost / (CAP["cap"] * (1 + growth) ** year), 3),
        })  # fmt: skip
    if others is not None and not 0 <= others < 1000:
        raise Impossible("the other salaries are 0 to 1000 million")
    top = largest(p["experience"])
    broken = []
    if pay[0] > top + 0.05:
        broken.append("maximum")
    if any(b - a > RAISE * pay[0] + 0.05 for a, b in zip(pay, pay[1:], strict=False)):
        broken.append("raises")
    if others is not None and others + pay[0] > CAP["second_apron"]:
        broken.append("second_apron")
    return {"broken": broken, "over": None if others is None else line(others + pay[0]), "surplus": round(sum(r["surplus"] for r in rows), 1), "years": rows,
            "largest": round(largest(p["experience"]), 1), "market": round(per[0], 2)}  # fmt: skip
