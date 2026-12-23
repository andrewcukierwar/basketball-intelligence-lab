"""What a game's forecast becomes when players sit, may sit or play limited minutes (#798).

``forecast`` repeats the nightly model's arithmetic from the numbers in ``bil.live.whatif``'s file:
Return-EB-v6 shares out the minutes, JALEN's ratings turn them into strength, and the night's own
coefficients turn strength into a margin, a win probability and a total. Nothing is fitted here.
The web server imports this file, so it uses only the standard library.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

TEAM_MINUTES, CAP, HEIGHT_BETA, HEIGHT_SIGMA = 240.0, 40.0, 0.5, 3.5
BLOWOUT = 20.0
STATUSES = ("none", "available", "probable", "questionable", "doubtful", "out")
Changes = Mapping[int, Mapping[str, Any]]


class Impossible(ValueError):
    """The changes leave no forecast, such as fewer than five players."""


def _shares(weights: Mapping[int, float], room: float) -> dict[int, float]:
    """The model's water filling to ``room`` minutes, nobody above 40 unless too few are left."""
    left = {p: w for p, w in weights.items() if w > 0}
    ceiling = max(CAP, room / len(left) + 1e-6)
    done: dict[int, float] = {}
    while left:
        scale = (room - math.fsum(done.values())) / math.fsum(left.values())
        full = [p for p, w in left.items() if w * scale > ceiling]
        if not full:
            return done | {p: w * scale for p, w in left.items()}
        for p in full:
            done[p] = ceiling
            del left[p]
    return done


def _allocate(
    weights: Mapping[int, float], missing: Mapping[int, float], height: Mapping[int, float | None],
    room: float,
) -> dict[int, float]:  # fmt: skip
    """Return-EB-v6: missing minutes go to players with room and a similar height."""
    total = math.fsum(weights.values())
    gone: dict[int, float] = {q: m for q, m in missing.items() if m > 0} or {-1: 1.0}
    if total >= room:
        return _shares(weights, room)
    bonus = dict.fromkeys(weights, 0.0)
    for q, m in gone.items():
        tall = height.get(q)
        score = {}
        for p, w in weights.items():
            mine, alike = height.get(p), 1.0
            if tall is not None and mine is not None:
                alike = (
                    1 - HEIGHT_BETA + HEIGHT_BETA * math.exp(-(((mine - tall) / HEIGHT_SIGMA) ** 2))
                )
            score[p] = w * max(0.0, CAP - w) * alike
        whole = math.fsum(score.values())
        if whole > 0:
            part = (room - total) * m / math.fsum(gone.values())
            for p, s in score.items():
                bonus[p] += part * s / whole
    return _shares({p: w + bonus[p] for p, w in weights.items()}, room)


def minutes(
    weights: Mapping[int, float], missing: Mapping[int, float], height: Mapping[int, float | None],
    limits: Mapping[int, float],
) -> dict[int, float]:  # fmt: skip
    """The model's minutes. A player whose limit is lower gets the limit, and the others the rest.

    A limit above the model's minutes changes nothing.
    """
    left = {p: w for p, w in weights.items() if w > 0}
    if sum(limits.get(p, 48.0) > 0 for p in left) < 5:
        raise Impossible("fewer than five players are left")
    gone, held = dict(missing), dict[int, float]()
    while True:
        room = TEAM_MINUTES - math.fsum(held.values())
        if len(left) * 48.0 < room:
            raise Impossible("the players left cannot fill 240 minutes")
        made = _allocate(left, gone, height, room)
        over = [p for p in limits if made.get(p, 0.0) > limits[p] + 1e-9]
        if not over:
            return made | held
        for p in over:
            held[p] = limits[p]
            gone[p] = gone.get(p, 0.0) + max(0.0, left.pop(p) - held[p])
        if not left:
            raise Impossible("the players left cannot fill 240 minutes")


def _side(team: Mapping[str, Any], changes: Changes) -> dict[str, Any]:
    weights, missing, limits = {}, {}, {}
    lost, largest, long_out = 0.0, 0.0, 0.0
    people = {p["id"]: p for p in team["players"]}
    unknown = set(changes) - set(people)
    if unknown:
        raise Impossible(f"no such player in this game: {sorted(unknown)}")
    for i, p in people.items():
        change = changes.get(i, {})
        status = change.get("status") or p["status"]
        if status not in p["options"]:
            raise Impossible(f"unknown status {status!r}")
        w, m = p["options"][status]
        cap = change.get("cap")
        if cap is not None:
            if not 0 <= cap <= 48:  # also refuses NaN
                raise Impossible("a minute limit is between 0 and 48")
            limits[i] = float(cap)
        weights[i], missing[i] = w, m
        if status == "out":
            lost += p["usual"]
            largest = max(largest, p["usual"])
            long_out += p["long_out"]
    made = minutes(weights, missing, {i: p["height"] for i, p in people.items()}, limits)
    out: dict[str, Any] = {k: math.fsum(m * people[i][k] for i, m in made.items()) / 48
           for k in ("offense", "defense", "weekly_offense", "weekly_defense")}  # fmt: skip
    out |= {
        "minutes": made, "lost": lost, "largest": largest, "long_out": long_out,
        "new": math.fsum(m for i, m in made.items() if people[i]["new"]) / TEAM_MINUTES,
        "uncertainty": math.fsum(m * people[i]["net_sd"] for i, m in made.items()) / TEAM_MINUTES,
        "workload": math.fsum(m * max(0.0, m - people[i]["typical"]) for i, m in made.items())
        / TEAM_MINUTES,
        "absent": math.fsum(max(0.0, p["recent"] - made.get(i, 0.0)) for i, p in people.items())
        / 48 + team["absent_others"],
    }  # fmt: skip
    out["offense"] += team["offense"]
    out["defense"] += team["defense"]
    return out


def _moving(g: Mapping[str, Any], h: Mapping[str, Any], a: Mapping[str, Any]) -> dict[str, float]:
    """The columns of v10's head that injuries and minutes move."""
    f = g["fixed"]
    net = f["scale"] * (h["offense"] + h["defense"] - a["offense"] - a["defense"])
    gone = h["lost"] + a["lost"]
    return {
        "net": net, "net_pace": net * f["pace"] / 100, "net_reported": net,
        "lost": (a["lost"] - h["lost"]) / 30, "largest": (a["largest"] - h["largest"]) / 30,
        "tilt": (h["offense"] - a["offense"]) - (h["defense"] - a["defense"]),
        "long_out": (a["long_out"] - h["long_out"]) / 30,
        "home_lost": f["home"] * (gone - f["home_lost_center"]) / 100,
        "tired_lost": (f["b2b_away"] * a["lost"] - f["b2b_home"] * h["lost"]) / 30,
        "new": a["new"] - h["new"], "net_early": net * f["early"],
        "home_dog": f["home"] * min(0.0, net) / 10,
        "product": (h["offense"] * -a["defense"] - a["offense"] * -h["defense"]) / 10,
    }  # fmt: skip


def _chance(g: Mapping[str, Any], margin: float, gone: float) -> float:
    c = g["chance"]
    bend = c["clip"] * math.tanh((c["lost"] * gone / 100 + c["other"]) / c["clip"])
    logit = min(35.0, max(-35.0, c["start"] + c["slope"] * margin * math.exp(-bend)))
    return min(1 - 1e-6, max(1e-6, 1 / (1 + math.exp(-logit))))


def _total_inputs(
    g: Mapping[str, Any], h: Mapping[str, Any], a: Mapping[str, Any]
) -> dict[str, float]:
    """The columns of the totals head that injuries and minutes move."""
    t = g["total"]
    speed = t["pace"] / 100
    net = h["weekly_offense"] + h["weekly_defense"] - a["weekly_offense"] - a["weekly_defense"]
    return {
        "offence": (h["weekly_offense"] + a["weekly_offense"]) * speed,
        "defence": -(h["weekly_defense"] + a["weekly_defense"]) * speed,
        "mismatch": abs(net * speed + t["home_edge"]),
        "missing_minutes": h["absent"] + a["absent"],
    }  # fmt: skip


def _total(g: Mapping[str, Any], h: Mapping[str, Any], a: Mapping[str, Any]) -> float:
    t = g["total"]
    moving = _total_inputs(g, h, a)
    return float(t["rest"] + math.fsum(t["slopes"][k] * v for k, v in moving.items()))


def forecast(
    game: Mapping[str, Any], errors: Sequence[float], changes: Changes | None = None
) -> dict[str, Any]:
    """The game's forecast after ``changes``: player id -> ``status`` and/or ``cap`` (minutes).

    ``errors`` are the past margin errors behind the chance of a blowout.
    """
    changes = changes or {}
    ids = [{p["id"] for p in game[s]["players"]} for s in ("home", "away")]
    if set(changes) - ids[0] - ids[1]:
        raise Impossible(f"no such player in this game: {sorted(set(changes) - ids[0] - ids[1])}")
    h, a = (
        _side(game[s], {i: c for i, c in changes.items() if i in mine})
        for s, mine in zip(("home", "away"), ids, strict=True)
    )
    columns = _moving(game, h, a)
    margin = game["rest"] + math.fsum(game["slopes"][k] * v for k, v in columns.items())
    chance = _chance(game, margin, h["lost"] + a["lost"])
    points = (
        game["stakes"] + 6 * (a["uncertainty"] - h["uncertainty"])
        + 0.05 * (a["workload"] - h["workload"])
    )  # fmt: skip
    chance = chance / (chance + (1 - chance) * math.exp(-0.12 * points))
    margin, total = margin + points, _total(game, h, a)
    return {
        "margin": margin, "home_win_probability": chance, "total": total,
        "home_points": (total + margin) / 2, "away_points": (total - margin) / 2,
        "blowout_probability": sum(abs(margin + e) >= BLOWOUT for e in errors) / len(errors),
        "home": {k: h[k] for k in ("offense", "defense", "minutes")},
        "away": {k: a[k] for k in ("offense", "defense", "minutes")},
    }  # fmt: skip
