"""Fit and check the in-game forecast the site serves (#803).

``python -m bil.evaluation.m13_inplay --states FILE --night DIR --output DIR [--feed CSV]``.
``--states`` is #796's table of past possessions and ``--night`` a finished nightly folder: its
captured events of this season and its walk-forward forecasts from before each game.

1. **Past seasons.** For 2022-23 to 2025-26, fit on the seasons before and score the season with
   ``bil.site.inplay``, the file the web server runs.
2. **This season.** Fit on every finished season and replay this season's play-by-play one event
   at a time through ``Tracker``. This also tests reading the state, which #796 did not.
3. **The live format** (``--feed``). Read every 2025-26 game from the league's live files, and
   see what late lines cost.

The rival knows only score and clock. **Experimental**, ``retrospective_exposed``. No market input.
"""

from __future__ import annotations

import argparse
import csv
import json
import time
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray
from scipy.stats import norm  # type: ignore[import-untyped]

from bil.evaluation import m12_live as live
from bil.evaluation.m12_live_states import STATE
from bil.evaluation.m12_totals import mean_difference
from bil.evaluation.sub13_development import private_output, write
from bil.live import feed, replay
from bil.live.replay import KIND, events, finals, problem
from bil.site import inplay

FloatArray = NDArray[np.float64]
SCORED = (2022, 2023, 2024, 2025)
LATER = 2023
ARMS = {"served": "possession", "clock and score": "clock_score"}
POLL_GAMES = 4  # every fourth game is polled
PARTS = ("first_quarter", "first_half")


def solve(x: FloatArray, y: FloatArray, w: FloatArray) -> FloatArray:
    a = x * w[:, None]
    return np.asarray(np.linalg.solve(a.T @ x + live.PENALTY * np.eye(x.shape[1]), a.T @ y))


def clutch_games(t: live.Table, g: live.Games) -> live.Mask:
    """Games that were within five points at some time in the last five minutes or overtime."""
    return np.asarray(np.bincount(t["state"][live.in_clutch(t), 0].astype(int), minlength=g.season.size) > 0)  # noqa: E501  # fmt: skip


def logistic(x: FloatArray, y: FloatArray) -> FloatArray:
    beta = np.zeros(x.shape[1])
    for _ in range(30):
        p = 1 / (1 + np.exp(-x @ beta))
        beta += np.linalg.solve((x.T * (p * (1 - p))) @ x + 1e-6 * np.eye(len(beta)), x.T @ (y - p))
    return beta


def probit(x: FloatArray, y: live.Mask) -> float:
    """One coefficient for the chance that ``y`` happens, normal(b x)."""
    steps = np.linspace(0, 2, 401)
    p = np.clip(norm.cdf(np.outer(steps, x)), 1e-9, 1 - 1e-9)
    return float(steps[int(np.argmax(np.log(np.where(y, p, 1 - p)).sum(1)))])


def fit(t: live.Table, g: live.Games, seasons: Sequence[int], arm: str = "possession") -> dict[str, Any]:  # noqa: E501  # fmt: skip
    """#796's weekly fit, made once on whole seasons."""
    use = np.isin(g.season, seasons)
    s = t["state"][use[t["state"][:, 0].astype(int)]]
    part = {**t, "state": s, **{k: t[k][use[t["state"][:, 0].astype(int)]] for k in ("rating", "fouls")}}  # noqa: E501  # fmt: skip
    c = live.columns(part, g)
    now = {n: s[:, i] for i, n in enumerate(STATE)}
    game, w = now["game"].astype(int), 1.0 / (now["left"] / live.GAME + 0.01)
    slot = np.digitize(now["left"], live.EDGES) - 1
    out: dict[str, Any] = {"edges": live.EDGES.tolist()}
    for name, inputs, final in zip(("margin", "total"), (live.MARGIN_INPUTS, live.TOTAL_INPUTS), g.final, strict=True):  # noqa: E501  # fmt: skip
        x, y = np.column_stack([c[n] for n in inputs[arm]]), final[game] - now[name]
        beta = solve(x, y, w)
        e = w * (y - x @ beta) ** 2
        n = live.EDGES.size - 1
        out[name] = {"beta": dict(zip(inputs[arm], beta.tolist(), strict=True)),
                     "variance": (np.bincount(slot, e, n) / np.bincount(slot, w, n)).tolist()}  # fmt: skip
    out["periods"] = {}
    for part_, stop in zip(PARTS, (1, 2), strict=True):
        q = g.quarters[use, :stop].sum(1)
        cell = {}
        for name, y, p in (("margin", q[:, 0] - q[:, 1], g.margin[use]), ("total", q.sum(1), g.total[use])):  # noqa: E501  # fmt: skip
            share = float(p @ y / (p @ p))
            cell[name] = {"share": share, "sd": float(np.sqrt(np.mean((y - share * p) ** 2)))}
        out["periods"][part_] = cell
    close = clutch_games(t, g)
    base, gap = logistic(np.column_stack([np.ones(use.sum()), np.abs(g.margin[use]) / 10]), close[use].astype(float))  # noqa: E501  # fmt: skip
    both = use & close
    out["clutch"] = {"base": float(base), "gap": float(gap),
                     "win": probit(g.margin[both] / 10, g.final[0][both] > 0)}  # fmt: skip
    return out


def bucket(period: FloatArray, left: FloatArray) -> NDArray[np.int64]:
    """Quarter 1 to 4, or 5 for overtime."""
    return np.minimum(period, 5).astype(np.int64)


def measure(rows: Mapping[str, FloatArray], names: Sequence[str]) -> dict[str, Any]:
    """Scores of one set of states."""
    won, week = rows["final"] > 0, rows["week"].astype(np.int64)
    out: dict[str, Any] = {"states": int(won.size), "games": int(np.unique(rows["game"]).size)}
    loss = {}
    for n in names:
        p = rows[f"{n}|win"]
        loss[n] = live.log_loss(won.astype(float), p)
        out[n] = {
            "log_loss": float(loss[n].mean()), "brier": float(np.mean((p - won) ** 2)),
            "forecast": float(p.mean()), "happened": float(won.mean()),
            "margin_rmse": live.rmse(rows[f"{n}|margin"] - rows["final"]),
            "total_rmse": live.rmse(rows[f"{n}|total"] - rows["points"]),
            "margin_80": float(np.mean((rows["final"] >= rows[f"{n}|margin_low"]) & (rows["final"] <= rows[f"{n}|margin_high"]))),
            "total_80": float(np.mean((rows["points"] >= rows[f"{n}|total_low"]) & (rows["points"] <= rows[f"{n}|total_high"]))),
        }  # noqa: E501  # fmt: skip
    if len(names) == 2:
        out["difference"] = mean_difference(loss[names[0]] - loss[names[1]], week)
    return out


def report(rows: dict[str, FloatArray], names: Sequence[str]) -> dict[str, Any]:
    minute = rows["marks"] > 0
    scenes = {"all": minute, **{f"quarter_{q}": minute & (rows["period"] == q) for q in range(1, 5)},
              "last_two_minutes": minute & (rows["left"] <= 120),
              "clutch": (rows["period"] >= 4) & (rows["left"] <= inplay.CLUTCH_SECONDS)
              & (np.abs(rows["margin"]) <= inplay.CLUTCH_MARGIN),
              "overtime": rows["period"] > 4}  # fmt: skip
    out = {k: measure({n: v[m] for n, v in rows.items()}, names) for k, m in scenes.items() if m.any()}  # noqa: E501  # fmt: skip
    won = (rows["final"] > 0).astype(float)
    out["all"]["reliability"] = live.reliability(won[minute], rows[f"{names[0]}|win"][minute])
    return out


def score(
    states: Sequence[Mapping[str, float]], games: Sequence[Mapping[str, float]], fits: Mapping[str, Any]
) -> dict[str, FloatArray]:  # fmt: skip
    """Every state with every arm's forecast. ``games`` holds each state's game."""
    rows: dict[str, list[float]] = defaultdict(list)
    for s, g in zip(states, games, strict=True):
        for k in ("period", "left", "margin"):
            rows[k].append(s[k])
        for k in ("game", "week", "final", "points"):
            rows[k].append(g[k])
        for n, f in fits.items():
            for k, v in inplay.forecast(s, g["pre_margin"], g["pre_total"], f).items():
                rows[f"{n}|{k}"].append(v)
    out = {k: np.array(v, dtype=np.float64) for k, v in rows.items()}
    out["marks"] = live.minute_marks(out["game"].astype(np.int64), out["left"], out["period"]).astype(float)  # noqa: E501  # fmt: skip
    return out


def before(g: Mapping[str, FloatArray], fit_: Mapping[str, Any]) -> dict[str, Any]:
    """Scores of the forecasts made before the game: first quarter, first half, a close finish."""
    made = [
        inplay.pregame(m, t, fit_) for m, t in zip(g["pre_margin"], g["pre_total"], strict=True)
    ]
    out: dict[str, Any] = {"games": len(made)}
    for part in PARTS:
        cell = {}
        for name in ("margin", "total"):
            real = g[f"{part}_{name}"]
            mid, low, high = (np.array([m[part][k] for m in made]) for k in (name, f"{name}_low", f"{name}_high"))  # noqa: E501  # fmt: skip
            cell[name] = {"rmse": live.rmse(mid - real), "sd": float(real.std()),
                          "bias": float((mid - real).mean()), "inside_80": float(np.mean((real >= low) & (real <= high)))}  # noqa: E501  # fmt: skip
        out[part] = cell
    for key, name, at in (("clutch", "chance", np.ones(len(made), dtype=bool)), ("clutch_win", "win", g["clutch"] > 0)):  # noqa: E501  # fmt: skip
        p = np.array([m["clutch"][name] for m in made])[at]
        y = (g["clutch"] if name == "chance" else (g["final"] > 0).astype(float))[at]
        flat = np.full(len(y), y.mean())
        out[key] = {"games": len(y), "forecast": float(p.mean()), "happened": float(y.mean()),
                    "log_loss": float(live.log_loss(y, p).mean()), "log_loss_hindsight_constant": float(live.log_loss(y, flat).mean()),
                    "brier": float(np.mean((p - y) ** 2)), "reliability": live.reliability(y, p)}  # noqa: E501  # fmt: skip
    return out


def past(t: live.Table, g: live.Games) -> dict[str, Any]:
    """Season by season, each fitted on the ones before."""
    now = {n: t["state"][:, i] for i, n in enumerate(STATE)}
    game = now["game"].astype(int)
    keep = (
        live.minute_marks(game, now["left"], now["period"])
        | live.in_clutch(t)
        | (now["period"] > 4)
    )
    final, points = g.final
    found, slices = [], []
    close = clutch_games(t, g)
    for season in SCORED:
        earlier = [int(y) for y in np.unique(g.season) if y < season]
        fits = {n: fit(t, g, earlier, arm) for n, arm in ARMS.items()}
        at = np.flatnonzero(keep & (g.season[game] == season))
        states = [
            {n: float(v) for n, v in zip(STATE[1:], t["state"][i, 1:], strict=True)} for i in at
        ]
        facts = [{"game": float(j), "week": float(g.week[j]), "final": final[j], "points": points[j],
                  "pre_margin": g.margin[j], "pre_total": g.total[j]} for j in game[at]]  # fmt: skip
        found.append(score(states, facts, fits) | {"season": np.full(len(at), float(season))})
        m = g.season == season
        q = {p: g.quarters[m, :stop].sum(1) for p, stop in zip(PARTS, (1, 2), strict=True)}
        slices.append((season, before({
            "pre_margin": g.margin[m], "pre_total": g.total[m], "final": final[m], "clutch": close[m].astype(float),
            **{f"{p}_margin": v[:, 0] - v[:, 1] for p, v in q.items()}, **{f"{p}_total": v.sum(1) for p, v in q.items()},
        }, fits["served"])))  # noqa: E501  # fmt: skip
    rows = {k: np.concatenate([f[k] for f in found]) for k in found[0]}
    out = {}
    for name, m in (("development", rows["season"] < LATER), ("later", rows["season"] >= LATER)):
        out[name] = report({k: v[m] for k, v in rows.items()}, tuple(ARMS))
    return out | {"pregame": {str(y): v for y, v in slices}}


def this_season(capture: Path, night: Path, model: str, totals: str, fits: Mapping[str, Any]) -> dict[str, Any]:  # noqa: E501  # fmt: skip
    pre = json.loads((night / "joint.json").read_text())[model]
    over_under = {
        str(int(k)): v for k, v in json.loads((night / "totals.json").read_text())[totals].items()
    }
    with duckdb.connect() as db:
        days = dict(db.execute("SELECT game_id, any_value(CAST(game_date AS DATE)) FROM read_parquet(?) GROUP BY 1",
                               [str(capture / "player_logs.parquet")]).fetchall())  # noqa: E501  # fmt: skip
    states: list[dict[str, float]] = []
    facts: list[dict[str, float]] = []
    games: dict[str, list[float]] = defaultdict(list)
    right = known = told = 0
    ends, refused = finals(capture), {}
    spent = seen = 0.0
    for n, (game, sent) in enumerate(events(capture).items()):
        key = str(int(game))
        if key not in pre or key not in over_under:
            continue
        t = inplay.Tracker()
        mine: list[dict[str, float]] = []
        quarters: dict[int, tuple[int, int]] = {}
        try:
            for i, (e, real) in enumerate(sent):
                begin = time.perf_counter()
                t.add(e)
                state = t.state()
                spent += time.perf_counter() - begin
                seen += 1
                quarters[t.period] = t.score
                following = sent[i + 1] if i + 1 < len(sent) else None
                # The next event's possession shows who had the ball after this one.
                if following and following[1] is not None and following[0].period == e.period and following[0].kind not in ("jump_ball", "other") and e.kind in KIND:  # noqa: E501  # fmt: skip
                    known += 1
                    told += t.ball is not None
                    right += t.ball == following[1]
                # The last event of a moment only: that is when a viewer sees the state.
                if following is None or (following[0].left, following[0].period) != (
                    e.left,
                    e.period,
                ):
                    mine.append(state)
        except inplay.Broken as error:
            refused[game] = str(error)
            continue
        why = problem(inplay.row(t, 0.0, 220.0, fits["served"]), ends.get(game))
        if why:
            refused[game] = why
            continue
        final = t.score[0] - t.score[1]
        day = days[game]
        pre_margin, pre_total = float(pre[key][0]), float(over_under[key])
        fact = {"game": float(n), "week": float(day.toordinal() - day.weekday()), "final": float(final),
                "points": float(sum(t.score)), "pre_margin": pre_margin, "pre_total": pre_total}  # fmt: skip
        mine = [s for s in mine if not (s["left"] <= 0 and s["period"] >= 4)]
        states += mine
        facts += [fact] * len(mine)
        for k, v in (*fact.items(), ("clutch", float(any(inplay.in_clutch(s) for s in mine)))):
            games[k].append(v)
        for part, q in zip(PARTS, (1, 2), strict=True):
            games[f"{part}_margin"].append(float(quarters[q][0] - quarters[q][1]))
            games[f"{part}_total"].append(float(sum(quarters[q])))
    rows = score(states, facts, fits)
    return {
        "live": report(rows, tuple(ARMS)),
        "pregame": before({k: np.array(v) for k, v in games.items()}, fits["served"]),
        "ball": {"events": known, "known": told / known, "right": right / known},
        "games_refused": refused, "tracker_microseconds_per_event": 1e6 * spent / seen,
    }  # fmt: skip


def polled(t: live.Table, g: live.Games, archive: Path) -> dict[str, Any]:
    """2025-26 as a live feed would have sent it, from the league's own archived files.

    The archive has one last version of each line, with when it happened and when it was last
    changed. Once a minute, ``prompt`` reads the lines that had happened, and ``late`` only those
    that nobody changed after that minute. A real feed is between the two: a line that was corrected
    an hour later was there before, but wrong.
    """
    season = int(np.unique(g.season)[-1])
    fit_ = fit(t, g, [int(y) for y in np.unique(g.season) if y < season])
    place = {int(i): j for j, i in enumerate(t["game"][:, 0]) if g.season[j] == season}
    sent: dict[str, list[dict[str, Any]]] = defaultdict(list)
    with archive.open(newline="", encoding="utf-8") as handle:
        for r in csv.DictReader(handle):
            sent[r["gameId"]].append({k: None if v in ("", "NA") else v for k, v in r.items()})
    rows: dict[str, list[float]] = defaultdict(list)
    waits: list[float] = []
    count = {
        "read": 0,
        "own_final": 0,
        "games": 0,
        "right_final": 0,
        "refused_polls": 0,
        "polls": 0,
    }
    for n, (game, actions) in enumerate(sorted(sent.items())):
        actions.sort(key=lambda a: int(a["orderNumber"]))
        home, away = _teams(actions)
        whole = inplay.Tracker()
        for e in feed.events(actions, home, away):
            whole.add(e)
        count["read"] += 1
        # The end must agree with the plays, so ``over`` says that the final score was right.
        count["own_final"] += int(whole.over)
        j = place.get(int(game))
        if j is None:
            continue
        count["games"] += 1
        count["right_final"] += int(whole.score[0] - whole.score[1] == g.final[0][j])
        happened, changed = ([datetime.fromisoformat(a[k]).timestamp() for a in actions] for k in ("timeActual", "edited"))  # noqa: E501  # fmt: skip
        waits += [b - a for a, b in zip(happened, changed, strict=True)]
        if n % POLL_GAMES:
            continue
        for now in np.arange(float(min(happened)) + 60, float(max(happened)), 60.0).tolist():
            made = {}
            for name, times in (("prompt", happened), ("late", [max(v) for v in zip(happened, changed, strict=True)])):  # noqa: E501  # fmt: skip
                tracker = inplay.Tracker()
                try:
                    for e in feed.events([a for a, at in zip(actions, times, strict=True) if at <= now], home, away):  # noqa: E501  # fmt: skip
                        tracker.add(e)
                except inplay.Broken:
                    break
                made[name] = tracker
            count["polls"] += 1
            if len(made) < 2:
                count["refused_polls"] += 1
                continue
            for name, tracker in made.items():
                s = tracker.state()
                rows[f"{name}|win"].append(inplay.forecast(s, g.margin[j], g.total[j], fit_)["win"])
                rows[f"{name}|margin"].append(s["margin"])
            rows["won"].append(float(g.final[0][j] > 0))
            rows["week"].append(float(g.week[j]))
    v = {k: np.array(x) for k, x in rows.items()}
    loss = {n: live.log_loss(v["won"], v[f"{n}|win"]) for n in ("prompt", "late")}
    gap = np.abs(v["late|win"] - v["prompt|win"])
    return count | {
        "log_loss": {n: float(x.mean()) for n, x in loss.items()},
        "difference": mean_difference(loss["late"] - loss["prompt"], v["week"].astype(np.int64)),
        "win_chance_gap": {f"p{q}": float(np.percentile(gap, q)) for q in (50, 90, 99)},
        "same_margin": float(np.mean(v["late|margin"] == v["prompt|margin"])),
        "changed_after_seconds": {f"p{q}": float(np.percentile(waits, q)) for q in (50, 75, 90, 95)},
    }  # fmt: skip


def _teams(actions: Sequence[Mapping[str, Any]]) -> tuple[int, int]:
    """Home and away. The archive names neither, but the home score rises when the home team scores."""
    teams = {int(a["teamId"]) for a in actions if a["teamId"]} - {0}
    before = 0
    for a in actions:
        if int(a["scoreHome"]) > before and a["shotResult"] == "Made":
            home = int(a["teamId"])
            [away] = teams - {home}
            return home, away
        before = int(a["scoreHome"])
    raise ValueError("the home team never scored")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("states", "night", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--feed", type=Path, help="2025-26 in the league's live format, as CSV")
    a = parser.parse_args()
    private_output(a.output)
    with np.load(a.states, allow_pickle=False) as saved:
        t = {k: saved[k] for k in saved.files}
    if t["state_fields"].tolist() != list(STATE):
        raise ValueError("states were written with other fields")
    g = live.Games.load(t)
    config = json.loads((a.night / "config.json").read_text())
    everyone = sorted({int(y) for y in g.season})
    fits = {n: fit(t, g, everyone, arm) for n, arm in ARMS.items()}
    if min(replay.season(i) for i in finals(a.night / "capture")) <= everyone[-1]:
        raise ValueError("the states already hold the season to be replayed")
    out = {"past": past(t, g),
           "this_season": this_season(a.night / "capture", a.night, config["model"], config["totals"], fits)}  # fmt: skip
    if a.feed:
        out["feed"] = polled(t, g, a.feed)
    a.output.mkdir(parents=True)
    write(a.output / "results.json", out)
    write(a.output / "inplay.json", {
        "about": "Fitted by bil.evaluation.m13_inplay on #796's states (#803).",
        "made": date.today().isoformat(), "seasons": [everyone[0], everyone[-1]], **fits["served"],
    })  # fmt: skip
    for name in ("development", "later"):
        show(name, out["past"][name])
    show("this season", out["this_season"]["live"])
    print(json.dumps(out.get("feed")))
    print(json.dumps({k: v for k, v in out["this_season"].items() if k != "live"}))


def show(name: str, cell: Mapping[str, Any]) -> None:
    for scene, c in cell.items():
        print(f"{name:12} {scene:17} {c['states']:7}", *(
            f"{n}: {c[n]['log_loss']:.4f} {c[n]['brier']:.4f} {c[n]['margin_rmse']:.2f} {c[n]['margin_80']:.2f} {c[n]['total_80']:.2f}" for n in ARMS),
            c["difference"])  # noqa: E501  # fmt: skip


if __name__ == "__main__":
    main()
