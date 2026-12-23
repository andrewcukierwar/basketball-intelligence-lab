"""Do #793's one-to-five-year changes work on JALEN's ratings? (#802)

``python -m bil.evaluation.m13_values --inputs FILE --night DIR --output DIR``. ``--inputs`` is
#793's file and ``--night`` a finished nightly folder with JALEN's walk-forward ratings.

#793 learned how ratings change from its own simpler ratings, which go back to 2003. JALEN's start
in 2016, too late to learn five-year changes from. So this keeps #793's learned changes and
applies them to JALEN's rating at the end of a season. It is scored on the real line-ups one to
five seasons later, against carrying JALEN's rating forward.

It also asks what real mid-season moves were worth: did a team's margin change by as much as the
ratings and minutes of the players who came and went say? And what first-round picks became.
**Experimental**, ``retrospective_exposed``.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.data import season_extension as extension
from bil.evaluation import m12_horizon_inputs as given
from bil.evaluation import m12_impact_horizons as horizons
from bil.evaluation import m12_live_season as live
from bil.evaluation import m13_outlook as outlook
from bil.evaluation import m13_season as season
from bil.evaluation.m12_skill_horizons import season_rates
from bil.evaluation.m12_totals import mean_difference
from bil.evaluation.sub13_development import private_output, write
from bil.models import season_sim as sim

FloatArray = NDArray[np.float64]
ARM = "exposure"  # #793's choice
FIRST, LATER = 2016, 2023


def season_ends(night: Path, d: given.Inputs, last: int) -> dict[int, FloatArray]:
    """JALEN's ratings after the last game of every season: players of ``d`` x (offence, defence)."""
    held = live.load(night / "prepared.pkl").snapshots
    place = {int(p): i for i, p in enumerate(d.ids)}
    out = {}
    for year in range(FIRST, last + 1):
        ends = max(c for c in held if c < horizons.origin(year + 1))
        snap = held[ends]
        table = np.full((d.ids.size, 2), np.nan)
        for p, o, f in zip(snap.players, snap.offense, snap.defense, strict=True):
            if int(p) in place:
                table[place[int(p)]] = o, f
        out[year] = table
    return out


def coefficients(
    d: given.Inputs, r: horizons.Ratings, rates: Any, target: int, h: int, last: int
) -> FloatArray:  # noqa: E501
    """#793's fit for a forecast of ``target``, from seasons finished before it was made."""
    fit = horizons.Fit()
    for s in (s for s in horizons.training(target, h) if s <= last):
        past = d.seasons[s]
        fit.add(past, horizons.features(d, r, rates, s - h, past, ARM),
                horizons.carried(r, s - h, past))  # fmt: skip
    return fit.solve()


def moves(
    cases: Sequence[season.Case], later: Mapping[tuple[int, int], Mapping[int, int]]
) -> dict[str, Any]:  # noqa: E501
    """The worth of a point that changed teams, from the margins after four dates a season.

    Each game after a date is a row: its margin on the gap in strength and in average margin before
    the date, and on the gap in points that arrived afterwards. Minutes and ratings are the date's.
    A team's games share luck, so the standard error is over seasons, one left out at a time.
    """
    parts = []
    for c in cases:
        s = c.start
        now = np.array([later[c.season, c.place].get(int(p), sim.FIRST_TEAM + t) for p, t in
                        zip(c.names, s.team, strict=True)]) - sim.FIRST_TEAM  # fmt: skip
        points = (s.rating - sim.SPARE) * s.minutes * s.share / 48
        moved = now != s.team
        came = np.bincount(now[moved], points[moved], 30) - np.bincount(
            s.team[moved], points[moved], 30
        )  # fmt: skip
        everyone = np.ones((1, len(s.team), s.weeks + sim.PLAYOFF_WEEKS), dtype=bool)
        level = sim.strengths(s, season.UNIT, everyone)[0, :, 0]
        home, away = s.left[:, 1], s.left[:, 2]
        x = np.column_stack([v[home] - v[away] for v in (level, c.pace, came)]
                            + [c.host, c.tired])  # fmt: skip
        parts.append((c.season, x.T @ x, x.T @ c.margin, int(moved.sum())))

    def slope(use: Sequence[Any]) -> FloatArray:
        return np.asarray(np.linalg.solve(sum(p[1] for p in use), sum(p[2] for p in use)))

    years = sorted({p[0] for p in parts})
    found = {}
    for name, use in (("development", [y for y in years if y < LATER]),
                      ("later", [y for y in years if y >= LATER]), ("all", years)):  # fmt: skip
        mine = [p for p in parts if p[0] in use]
        full = slope(mine)
        without = np.array([slope([p for p in mine if p[0] != y]) for y in use])
        n = len(use)
        sd = np.sqrt((n - 1) / n * ((without - without.mean(0)) ** 2).sum(0))
        found[name] = {"worth": float(full[2]), "sd": float(sd[2]), "strength": float(full[0]),
                       "record": float(full[1]), "seasons": n,
                       "moves": sum(p[3] for p in mine)}  # fmt: skip
    return found


def picks(d: given.Inputs, r: horizons.Ratings, last: int) -> dict[str, Any]:
    """Average points above replacement a season gave for first-round picks, by year of contract.

    Smoothed over the log of the pick. A player who did not play counts as zero.
    """
    floor = np.array(horizons.NEWCOMER)
    rows: list[tuple[int, int, float]] = []
    for who, (year, pick) in d.draft.items():
        if not 1 <= pick <= 30 or not horizons.FIRST_ORIGIN <= year <= last - 3:
            continue
        for k in range(4):
            t = d.seasons[year + k]
            at = np.flatnonzero(t.players == who)
            points = 0.0
            if at.size:
                points = float(((r.value[year + k][t.players[at[0]]] - floor)
                                * t.possessions[at[0]]).sum() / 100)  # fmt: skip
            rows.append((pick, k, points))
    table = np.array(rows)
    out = {}
    for k in range(4):
        use = table[table[:, 1] == k]
        x = np.column_stack([np.ones(len(use)), np.log(use[:, 0]), np.log(use[:, 0]) ** 2])
        beta = np.linalg.lstsq(x, use[:, 2], rcond=None)[0]
        n = np.arange(1, 31)
        fitted = np.column_stack([np.ones(30), np.log(n), np.log(n) ** 2]) @ beta
        out[str(k + 1)] = [round(float(v), 1) for v in np.minimum.accumulate(fitted)]
    return {
        "points": out,
        "drafted": len(table) // 4,
        "from": horizons.FIRST_ORIGIN,
        "to": last - 3,
    }


def teams_later(
    night: Path, cases: Sequence[season.Case], last: int
) -> dict[tuple[int, int], dict[int, int]]:  # noqa: E501
    """The team of every player's last game after each date."""
    db = outlook.load(night / "season/data", last, season.FIRST)
    out = {}
    for c in cases:
        month, day = season.MOVED.get(c.season, season.DATES)[c.place]
        found = db.execute(
            "SELECT player_id, arg_max(team_id, day) FROM logs WHERE season = ? AND day >= ? "
            "GROUP BY 1", [c.season, date(c.season + (month < 9), month, day)],
        ).fetchall()  # fmt: skip
        out[c.season, c.place] = {int(p): int(t) for p, t in found}
    return out


def run(inputs: Path, night: Path, output: Path) -> dict[str, Any]:
    private_output(output)
    d = given.load(inputs)
    last = max(d.seasons)
    own, rates = horizons.rate_seasons(d), season_rates(d)
    ours = replace(own, value={**own.value, **season_ends(night, d, last)})
    cells: dict[tuple[int, int], dict[str, FloatArray]] = {}
    spread: dict[int, list[tuple[int, tuple[FloatArray, FloatArray]]]] = {}
    inside: dict[int, list[NDArray[np.bool_]]] = {}
    level: dict[int, list[FloatArray]] = {}
    for h in horizons.HORIZONS:
        for target in range(max(FIRST + h, 2019), last + 1):
            t = d.seasons[target]
            beta = coefficients(d, own, rates, target, h, last)
            start = horizons.carried(ours, target - h, t)
            forecast = start + horizons.features(d, ours, rates, target - h, t, ARM) @ beta
            before = horizons.carried(own, target - h, t)
            simple = before + horizons.features(d, own, rates, target - h, t, ARM) @ beta
            cells[target, h] = {
                n: horizons.errors(d, target, h, v)
                for n, v in (("carried", start), ("changed", forecast), ("#793", simple))
            }
            two, played = forecast.reshape(2, -1), t.possessions.reshape(2, -1)
            level.setdefault(h, []).append((two * played).sum(1) / played.sum(1))
            group = horizons.group_of(ours, target - h, t)
            known = [v for y, v in spread.setdefault(h, []) if y <= target - h]
            if known:  # the range from seasons finished before the forecast was made
                total = sum(v * c for v, c in known) / np.maximum(sum(c for _, c in known), 1)
                noise = t.square / t.rows
                mean, left = horizons.deviations(t, forecast, np.maximum(total, 0.01)[group], noise)
                sd = np.sqrt(np.maximum(total[group] - left, 1e-9))
                enough = (t.possessions >= 1000) & (group % 3 != 2)
                inside.setdefault(h, []).append(np.abs(mean[enough]) <= 1.2816 * sd[enough])
            spread[h].append((target, horizons.spreads(t, forecast, group)))
    out: dict[str, Any] = {"horizons": {}}
    settings: dict[str, Any] = {}
    for h in horizons.HORIZONS:
        found = {}
        for period, later in (("development", False), ("later", True)):
            years = [y for y, k in cells if k == h and (y >= LATER) == later]
            if not years:
                continue
            err = {n: np.concatenate([cells[y, h][n] for y in years]) for n in cells[years[0], h]}
            week = np.concatenate([d.seasons[y].week for y in years])
            found[period] = {
                "seasons": years, "rmse": {n: float(np.sqrt((e**2).mean())) for n, e in err.items()},
                "changed_minus_carried": mean_difference(err["changed"] ** 2 - err["carried"] ** 2, week),
                "changed_minus_793": mean_difference(err["changed"] ** 2 - err["#793"] ** 2, week),
            }  # fmt: skip
        total = sum(v * c for _, (v, c) in spread[h]) / np.maximum(
            sum(c for _, (_, c) in spread[h]), 1
        )
        out["horizons"][h] = found | {"inside_80": float(np.concatenate(inside[h]).mean())
                                      if h in inside else None,
                                      "ranges_scored": len(inside.get(h, []))}  # fmt: skip
        settings[str(h)] = {"beta": coefficients(d, own, rates, last + h, h, last).tolist(),
                            "sd": np.sqrt(total).tolist(),
                            # the league's average forecast, newcomers included: a zero to count from
                            "level": np.mean(level[h], axis=0).tolist()}  # fmt: skip
        print(h, json.dumps(out["horizons"][h]), flush=True)
    made = season.cases(night)[0]
    out["moves"] = moves(made, teams_later(night, made, last))
    out["picks"] = picks(d, own, last)
    print(json.dumps(out["moves"]), json.dumps(out["picks"]))
    output.mkdir(parents=True)
    write(output / "results.json", out)
    write(output / "values.json", {
        "about": "Fitted by bil.evaluation.m13_values: #793's changes for JALEN's ratings (#802).",
        "made": date.today().isoformat(), "last_season": last, "groups": list(horizons.GROUPS),
        "move": out["moves"]["all"]["worth"], "move_sd": out["moves"]["all"]["sd"],
        "picks": out["picks"],
        "horizons": settings,
    })  # fmt: skip
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("inputs", "night", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    a = parser.parse_args()
    extension.register(a.night / "season")
    run(a.inputs, a.night, a.output)


if __name__ == "__main__":
    main()
