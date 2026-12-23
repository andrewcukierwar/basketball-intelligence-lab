"""Trades, contracts and rest days, from the night's ratings (#802).

The nightly ``playout`` step writes ``roster.json``; ``bil.evaluation.m13_values`` tested its two
claims: what players who changed teams did to margins, and ratings one to five years ahead. The web
server imports this file, so it uses only the standard library. No salary data comes with it:
the reader types salaries in or gives a file of their own.
"""

from __future__ import annotations

import csv
from collections.abc import Mapping, Sequence
from datetime import date
from math import erf, sqrt
from pathlib import Path
from typing import Any

SEASON = 82
WIDE = 1.2816  # standard deviations to the edge of an 80% range
MOST_MOVES = 12
#: 2026-27, in millions: pr.nba.com/2026-27-salary-cap
CAP = {"cap": 164.961, "tax": 200.428, "first_apron": 209.015, "second_apron": 221.686}
SPEND = 1.1  # caps a team pays, unless the reader says otherwise
MINIMUM = 1.358  # for a rookie, in millions
#: largest first-year salary as a share of the cap, by completed seasons in the league
LARGEST = ((0, 0.25), (7, 0.30), (10, 0.35))


class Impossible(ValueError):
    """The question names someone or something the night does not know."""


def chance(edge: float, spread: float) -> float:
    return 0.5 * (1 + erf(edge / spread / sqrt(2)))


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


def price(held: Mapping[str, Any], spend: float, growth: float, years: int) -> list[float]:
    """Millions per win each season, if all teams together pay ``spend`` caps for the wins there are.

    Everyone gets at least the minimum, so only money above it buys wins.
    """
    total = sum(max(worth(p, held)[0]["wins"], 0.0) for p in held["players"])
    money = 30 * (spend * CAP["cap"] - 14 * MINIMUM)
    return [money / total * (1 + growth) ** y for y in range(years)]


def picks(held: Mapping[str, Any]) -> list[list[float]]:
    """Average wins above replacement of first-round picks 1 to 30 in each of four seasons."""
    found = held["picks"]["points"]
    return [[round(found[str(y)][n] * held["win_per_point"], 2) for y in (1, 2, 3, 4)]
            for n in range(30)]  # fmt: skip


def payrolls(
    held: Mapping[str, Any], pay: Mapping[int, Sequence[float]], moves: Mapping[int, str]
) -> list[dict[str, Any]]:
    """This season's salaries of the teams in a trade, before and after, against the league's lines.

    Only players in ``pay`` count, so dead money and missing players are left out. A released
    player's salary stays.
    """
    team = {p["id"]: p["team"] for p in held["players"]}
    after = {**team, **{who: _team(held, to) for who, to in moves.items() if to}}
    out = []
    for t in sorted({x for who in moves for x in (team[who], after[who])}):
        sums = [sum(pay[p][0] for p, at in place.items() if at == t and pay.get(p))
                for place in (team, after)]  # fmt: skip
        over = [k for k in ("cap", "tax", "first_apron", "second_apron") if sums[1] > CAP[k]]
        out.append({"team": held["teams"][t], "before": round(sums[0], 1),
                    "after": round(sums[1], 1), "over": over[-1] if over else None})  # fmt: skip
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


def listing(held: Mapping[str, Any], pay: Mapping[int, Sequence[float]]) -> dict[str, Any]:
    """What the page shows before any question."""
    day = date.fromisoformat(held["day"])
    each = price(held, SPEND, 0.0, 1)[0]

    def fair(p: Mapping[str, Any]) -> float:
        """A salary to start from: what the player is worth, up to the largest allowed."""
        return min(MINIMUM + max(worth(p, held)[0]["wins"], 0.0) * each, largest(p["experience"]))

    return {
        "season": day.year - (day.month < 7),
        "teams": sorted(held["teams"]), "cap": CAP, "picks": picks(held),
        "drafted": {k: held["picks"][k] for k in ("drafted", "from", "to")},
        "salaries": bool(pay),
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


def trade(held: Mapping[str, Any], moves: Mapping[int, str]) -> dict[str, Any]:
    """What sending each player to a team does to every team in it. ``""`` means released.

    A team's change is the points above replacement that come in less those that go out, times what
    such changes were worth in past seasons (``held["move"]``). Minutes stay what they were.
    """
    if not 1 <= len(moves) <= MOST_MOVES:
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
            "_wide": wide[0],
        })  # fmt: skip
    for row in out:
        t = _team(held, row["team"])
        wide_ = row.pop("_wide")
        row["now"] = {
            k: round(_rest_of_season(held, points, t, d), 2)
            for k, d in (("wins", 0.0), ("low", -wide_), ("high", wide_))
        }
    return {"teams": out}


def _rest_of_season(
    held: Mapping[str, Any], points: Mapping[int, list[float]], t: int, more: float
) -> float:  # noqa: E501
    """Wins gained over the games left on the schedule."""
    gain = 0.0
    for g in held["games"]:
        if t not in (g["home"], g["away"]):
            continue
        sign = 1 if g["home"] == t else -1
        other = g["away"] if sign == 1 else g["home"]
        before = sign * g["edge"]
        after = before + points[t][0] + more - points.get(other, [0.0])[0]
        gain += chance(after, g["spread"]) - chance(before, g["spread"])
    return gain


def rest(held: Mapping[str, Any], who: int, days: int, one_night: bool) -> dict[str, Any]:
    """The games in which a player's absence costs the fewest wins.

    ``one_night`` first takes the cheaper night of every back-to-back. The cost is the drop in the
    chance to win, with replacements in the player's minutes. Any gain in health is **not** counted.
    """
    p = next((p for p in held["players"] if p["id"] == who), None)
    if p is None or p["team"] is None:
        raise Impossible(f"no such player on a team: {who}")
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
    chosen: list[int] = []
    if one_night:
        for a, b in zip(rows, rows[1:], strict=False):
            if a["first"] and b["second"] and a["game"] not in chosen:
                chosen.append(min(a, b, key=lambda r: r["cost"])["game"])
    for r in sorted(rows, key=lambda r: (r["cost"], r["date"])):
        if len(chosen) >= days:
            break
        if r["game"] not in chosen:
            chosen.append(r["game"])
    chosen = chosen if one_night else chosen[:days]
    total = sum(r["cost"] for r in rows if r["game"] in chosen)
    usual = sum(r["cost"] for r in rows) / len(rows) * len(chosen) if rows else 0.0
    # The dearest choice of as many games shows what the choice is worth.
    worst = sum(sorted((r["cost"] for r in rows), reverse=True)[: len(chosen)])
    return {
        "games": [{**r, "cost": round(r["cost"], 4), "rest": r["game"] in chosen} for r in rows],
        "rested": len(chosen), "cost": round(total, 3), "usual": round(usual, 3),
        "worst": round(worst, 3),
    }  # fmt: skip


def contracts(path: Path) -> dict[int, list[float]]:
    """The reader's own file: ``player_id`` and one column of dollars per season, this one first."""
    out: dict[int, list[float]] = {}
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        seasons = [n for n in reader.fieldnames or [] if n[:4].isdigit()]
        if "player_id" not in (reader.fieldnames or []) or not seasons:
            raise ValueError("the contracts file needs player_id and columns such as 2026-27")
        for row in reader:
            cells = [row[s].replace("$", "").replace(",", "").strip() for s in sorted(seasons)]
            pay = [float(c) / 1e6 if c else 0.0 for c in cells]
            if any(not 0 <= v < 200 for v in pay) or int(row["player_id"]) in out:
                raise ValueError(f"bad or repeated contract: player {row['player_id']}")
            while pay and pay[-1] == 0:
                pay.pop()
            out[int(row["player_id"])] = pay[:6]
    return out


def deal(
    held: Mapping[str, Any], who: int, pay: Sequence[float], spend: float, growth: float
) -> dict[str, Any]:  # noqa: E501
    """A contract against what its wins usually cost."""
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
    return {"years": rows, "surplus": round(sum(r["surplus"] for r in rows), 1),
            "largest": round(largest(p["experience"]), 1), "market": round(per[0], 2)}  # fmt: skip
