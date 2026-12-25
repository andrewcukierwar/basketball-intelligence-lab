"""Absence reasons, injury severity and a separate availability model for minutes (#937).

Protocol: docs/research/absence-reasons-937-protocol.md.
"""

from __future__ import annotations

import argparse
import bisect
import json
import pickle
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from bil.evaluation import m12_early as early
from bil.evaluation import m12_expected_minutes as em
from bil.evaluation import m12_frontier as fr
from bil.evaluation import m12_strength_run as run
from bil.evaluation.m12_strength import CHOOSE, FloatArray
from bil.evaluation.sub13_baseline import STRESS
from bil.models.sub13_minutes import allocate

LEDGER = "processed/injury-unified-v1/players.parquet"
MIRROR = "raw/stats-mirror-936-v2"
TIERS = (
    "minor_soft_tissue", "major_surgery_return", "rest_load_mgmt", "illness", "g_league_two_way",
    "personal_suspension", "unknown",
)  # fmt: skip
PLAYED, COACH, INJURED, INACTIVE, OTHER = range(5)
NOT_MEDICAL = ("PERSONAL", "SUSPEN", "TRADE", "NOT WITH TEAM", "ELIGIB", "G LEAGUE")
LONG_FIRST = 2013
ARMS = ("trees", "severity", "reasons", "both", "split_short", "split_long")
States = Mapping[tuple[str, str], Mapping[int, int]]


def state(comment: str, played: bool) -> int:
    """What a box score comment says about one player's game."""
    if played:
        return PLAYED
    text = " ".join(comment.upper().replace("_", " ").replace("-", " ").split())
    if text in ("", "DNP", "NWT") or any(w in text for w in NOT_MEDICAL):
        return OTHER
    if "COACH" in text:
        return COACH
    return INACTIVE if text.startswith("INACTIVE") else INJURED


def load_states(data: Path) -> dict[tuple[str, str], dict[int, int]]:
    """(game, team) to every listed player's state in that game."""
    found: dict[tuple[str, str], dict[int, int]] = defaultdict(dict)
    with duckdb.connect() as db:
        for game, team, player in db.execute(
            "SELECT game_id, team_id::VARCHAR, player_id FROM read_parquet(?) WHERE season_end <= ?",
            [str(data / MIRROR / "inactive.parquet"), max(STRESS) + 1],
        ).fetchall():
            found[game, team][player] = INACTIVE
        for game, team, player, comment, played in db.execute(
            "SELECT game_id, team_id::VARCHAR, player_id, coalesce(comment, ''), "
            "coalesce(played_ms, 0) > 0 FROM read_parquet(?) WHERE season_end <= ?",
            [str(data / MIRROR / "box.parquet"), max(STRESS) + 1],
        ).fetchall():
            found[game, team][player] = state(comment, played)
    return dict(found)


def load_tiers(data: Path) -> dict[tuple[Any, date, str], dict[int, str]]:
    """(publication, game day, team) to the ADR-0094 tier of every listed player."""
    found: dict[tuple[Any, date, str], dict[int, str]] = defaultdict(dict)
    with duckdb.connect() as db:
        db.execute("SET TimeZone = 'UTC'")
        for at, day, team, player, tier in db.execute(
            "SELECT published_at, game_date, team_id::VARCHAR, player_id, severity "
            "FROM read_parquet(?) WHERE player_id IS NOT NULL",
            [str(data / LEDGER)],
        ).fetchall():
            found[at, day, team][player] = tier
    return dict(found)


def past_games(index: Any, season: int, team: str, day: date, late: int) -> list[tuple[date, str]]:
    """The team's last ten games, ending at least ``late`` days before ``day``."""
    now = index.team_games.get((season, team), [])
    known = date.fromordinal(day.toordinal() - late + 1)
    before = now[: bisect.bisect_left(now, (known, ""))]
    return [*index.team_games.get((season - 1, team), []), *before][-10:]


def reason_row(seen: Sequence[int], out: bool) -> list[float]:
    """Inputs from a player's states in his team's earlier games, oldest first."""
    last = seen[-1] if seen else OTHER
    away = [s in (INJURED, INACTIVE) for s in seen]
    end = next((i for i in range(len(away) - 1, -1, -1) if away[i]), None)
    length = 0
    if end is not None:
        length = next((i for i in range(end + 1) if not away[end - i]), end + 1)
    since = sum(s == PLAYED for s in seen[end + 1 :]) if end is not None else 10
    return [
        *(float(last == s) for s in (COACH, INJURED, INACTIVE, OTHER)),
        *(float(sum(s == k for s in seen)) for k in (COACH, INJURED, INACTIVE)),
        float(length), float(since), float(bool(away) and away[-1] and not out),
    ]  # fmt: skip


def extra(shared: fr.Shared, r: em.Rows, reports: Mapping[int, Any], index: Any, states: States, tiers: Mapping[Any, Mapping[int, str]], late: int) -> tuple[FloatArray, FloatArray]:  # noqa: E501  # fmt: skip
    """``reasons`` and ``severity`` inputs, one row for each row of ``r``."""
    games = {g.game_id: g for g in shared.pool}
    past, tier = [], []
    for game, name in r.keys:
        g = games[game]
        past.append(
            [states.get((i, name), {}) for _, i in past_games(index, g.season, name, g.day, late)]
        )
        report = reports.get(game)
        tier.append(tiers.get((report.published, g.day, name), {}) if report else {})
    why = [
        reason_row([s.get(int(p), OTHER) for s in past[t]], bool(o))
        for t, p, o in zip(r.team, r.player, r.out, strict=True)
    ]
    bad = [
        [float(tier[t].get(int(p)) == k) for k in TIERS]
        for t, p in zip(r.team, r.player, strict=True)
    ]
    return np.array(why), np.array(bad)


def usual(lines: Sequence[Mapping[int, float]]) -> dict[int, list[float]]:
    """Each player's share of his team's minutes in its earlier games, oldest first."""
    totals = [sum(v.values()) / 240 for v in lines]
    players = {p for v in lines for p, m in v.items() if m > 0}
    return {
        p: [v.get(p, 0.0) / t if t else 0.0 for v, t in zip(lines, totals, strict=True)]
        for p in players
    }


def rotation_row(m: Sequence[float], since: float, missing: float, schedule: Sequence[float]) -> list[float]:  # noqa: E501  # fmt: skip
    """Model B's inputs. ``missing`` is the usual minutes of teammates who do not play."""
    on = [v for v in m if v > 0]
    return [
        m[-1] if m else 0.0, float(np.mean(m[-3:])) if m else 0.0, float(np.mean(m)) if m else 0.0,
        float(np.mean(on)) if on else 0.0, on[-1] if on else 0.0, float(len(on)), since, missing,
        *schedule,
    ]  # fmt: skip


def when_on(m: Sequence[float]) -> float:
    on = [v for v in m if v > 0]
    return float(np.mean(on)) if on else 0.0


def context(index: Any, season: int, team: str, day: date, late: int) -> tuple[dict[int, list[float]], list[float]]:  # noqa: E501  # fmt: skip
    past = past_games(index, season, team, day, late)
    lines = [index.minutes.get((game, team), {}) for _, game in past]
    now = index.team_games.get((season, team), [])
    # The schedule is known in advance, so last night's game counts here even at 24 hours.
    before = [d.toordinal() for d, _ in now[: bisect.bisect_left(now, (day, ""))]]
    at = day.toordinal()
    schedule = [
        float(bool(before) and at - before[-1] == 1),
        float(sum(at - d <= 3 for d in before)),
        float(min(len(before), 82)),
    ]
    return usual(lines), schedule


def days_since(index: Any, player: int, day: date, late: int) -> float:
    played = index.player_days.get(player, [])
    i = bisect.bisect_left(played, date.fromordinal(day.toordinal() - late + 1))
    return float(min(day.toordinal() - played[i - 1].toordinal(), 60)) if i else 60.0


def rotation_history(index: Any, last: int, late: int) -> tuple[FloatArray, FloatArray, FloatArray, FloatArray]:  # noqa: E501  # fmt: skip
    """Model B's training rows: everyone who played, with the teammates who did not."""
    x, y, days, seasons = [], [], [], []
    for (season, team), games in sorted(index.team_games.items()):
        if not LONG_FIRST <= season <= last:
            continue
        for day, game in games:
            real = index.minutes.get((game, team), {})
            if not sum(real.values()):
                continue
            scale = 240 / sum(real.values())
            shares, schedule = context(index, season, team, day, late)
            missing = sum(when_on(m) for p, m in shares.items() if real.get(p, 0.0) <= 0)
            for p, m in real.items():
                if m > 0:
                    x.append(rotation_row(shares.get(p, []), days_since(index, p, day, late), missing, schedule))  # noqa: E501  # fmt: skip
                    y.append(m * scale)
                    days.append(day.toordinal())
                    seasons.append(season)
    return np.array(x), np.array(y), np.array(days), np.array(seasons)


def classify(x: FloatArray, y: FloatArray, now: FloatArray) -> FloatArray:
    import lightgbm as lgb  # type: ignore[import-not-found,import-untyped,unused-ignore]

    data = lgb.Dataset(x, y, free_raw_data=False)
    settings = {**em.TREES, "objective": "binary"}
    made = [lgb.train({**settings, "seed": s}, data, 200).predict(now) for s in range(3)]
    return np.asarray(np.mean(made, axis=0), dtype=np.float64)


def monthly(r: em.Rows, x: FloatArray, y: FloatArray, learner: Callable[..., FloatArray]) -> FloatArray:  # noqa: E501  # fmt: skip
    """#835's monthly refits on earlier games. NaN until it has enough of them."""
    guess = np.full(y.size, np.nan)
    month = months(r.day)
    for m in np.unique(month):
        now = month == m
        train = (r.known < int(np.min(r.day[now]))) & np.isfinite(y)
        if np.unique(r.team[train]).size >= em.FIRST_TEAM_GAMES:
            guess[now] = learner(x[train], y[train], x[now])
    return guess


def months(day: Any) -> Any:
    when = [date.fromordinal(int(d)) for d in day]
    return np.array([d.year * 12 + d.month for d in when])


def rotation(shared: fr.Shared, r: em.Rows, plays: FloatArray, index: Any, history: Sequence[FloatArray], first: int, late: int) -> FloatArray:  # noqa: E501  # fmt: skip
    """Model B's minutes for every projected player, given Model A's chances."""
    games = {g.game_id: g for g in shared.pool}
    chance: list[dict[int, float]] = [{} for _ in r.keys]
    for t, p, c in zip(r.team, r.player, plays, strict=True):
        chance[t][int(p)] = float(c)
    known = {}
    for t, (game, name) in enumerate(r.keys):
        g = games[game]
        known[t] = (g.day, *context(index, g.season, name, g.day, late))
    x = []
    for t, p in zip(r.team, r.player, strict=True):
        day, shares, schedule = known[int(t)]
        missing = sum(when_on(m) * (1 - chance[t].get(q, 0.0)) for q, m in shares.items() if q != p)
        x.append(rotation_row(shares.get(int(p), []), days_since(index, int(p), day, late), missing, schedule))  # noqa: E501  # fmt: skip
    now, guess, month = np.array(x), np.full(r.actual.size, np.nan), months(r.day)
    hx, hy, hday, hseason = history
    for m in np.unique(month):
        at = (month == m) & np.isfinite(plays)
        if at.any():
            # A game counts as finished the day after it, as in ``known``.
            train = (hday + 1 < int(np.min(r.day[month == m]))) & (hseason >= first)
            guess[at] = em.trees(hx[train], hy[train], now[at])
    return guess


def close(r: em.Rows, base: Mapping[em.Key, Mapping[int, float]], guess: FloatArray) -> dict[em.Key, dict[int, float]]:  # noqa: E501  # fmt: skip
    """Zero for players ruled out, and 240 minutes a team, as #835 does.

    A team with too few players left to fill a game keeps v10's minutes, ruled out or not.
    """
    guess = np.where(r.out, 0.0, guess)
    made: dict[em.Key, dict[int, float]] = {k: dict(v) for k, v in base.items()}
    edges = np.flatnonzero(np.r_[True, r.team[1:] != r.team[:-1], True])
    for a, b in zip(edges[:-1], edges[1:], strict=True):
        if np.isnan(guess[a:b]).any():
            continue
        minutes = allocate({int(p): max(float(v), 0.0) for p, v in zip(r.player[a:b], guess[a:b], strict=True)})  # noqa: E501  # fmt: skip
        if minutes is not None:
            made[r.keys[int(r.team[a])]] = minutes
    return made


def forecast(lead: int, args: argparse.Namespace) -> None:
    kept: dict[str, Any] = {}
    shared = early.build_shared(lead, args.data, args.ratings, args.panel, kept)
    index, late = kept["index"], 2 if lead >= 1440 else 1
    r = em.rows(shared, kept["reports"], index)
    why, bad = extra(shared, r, kept["reports"], index, load_states(args.data), load_tiers(args.data), late)  # noqa: E501  # fmt: skip
    inputs = {
        "trees": r.x, "severity": np.hstack([r.x, bad]), "reasons": np.hstack([r.x, why]),
        "both": np.hstack([r.x, why, bad]),
    }  # fmt: skip
    print(lead, "rows", r.actual.size, why.mean(0).round(3), bad.mean(0).round(3), flush=True)
    guesses = {arm: monthly(r, x, r.actual, em.trees) for arm, x in inputs.items()}
    played = np.where(np.isfinite(r.actual), r.actual > 0, np.nan)
    plays = {arm: monthly(r, x, played, classify) for arm, x in inputs.items()}
    chance = np.where(r.out, 0.0, plays["both"])
    history = rotation_history(index, max(STRESS), late)
    given = {
        arm: rotation(shared, r, chance, index, history, first, late)
        for arm, first in (("split_short", min(CHOOSE)), ("split_long", LONG_FIRST))
    }
    guesses |= {arm: chance * minutes for arm, minutes in given.items()}
    print(lead, "learned", flush=True)
    projected = {"base": shared.minutes, **{a: close(r, shared.minutes, g) for a, g in guesses.items()}}  # noqa: E501  # fmt: skip
    refit = early.Refit(shared, kept, args)
    margins = {}
    for arm, minutes in projected.items():
        margins[arm] = refit.margins(minutes)
        print(lead, arm, "margins", flush=True)
    args.output.mkdir(parents=True, exist_ok=True)
    with (args.output / f"lead-{lead}.pkl").open("xb") as stream:
        pickle.dump({"margins": margins, "projected": projected, "rows": r, "plays": plays, "given": given}, stream)  # noqa: E501  # fmt: skip


def weekly_gap(a: FloatArray, b: FloatArray, week: Any) -> dict[str, Any]:
    """Mean of ``a`` minus mean of ``b``, resampling weeks."""
    _, at = np.unique(week, return_inverse=True)
    n, total = np.bincount(at).astype(np.float64), np.bincount(at, a - b)
    draw = np.random.default_rng(535).integers(0, n.size, (10_000, n.size))
    moved = total[draw].sum(1) / n[draw].sum(1)
    low, high = np.quantile(moved, [0.025, 0.975])
    return {
        "delta": float(total.sum() / n.sum()), "ci95": [float(low), float(high)],
        "upper999": float(np.quantile(moved, 0.999)),
    }  # fmt: skip


def log_loss(p: FloatArray, y: FloatArray) -> FloatArray:
    p = np.clip(p, 1e-4, 1 - 1e-4)
    return -np.where(y > 0, np.log(p), np.log(1 - p))


def score(args: argparse.Namespace) -> dict[str, Any]:
    shared = fr.load_shared(args.shared, args.shared, args.shared, args.shared)
    d = design(shared)
    season = {g.game_id: g.season for g in shared.pool}
    week = {g.game_id: g.week_monday_ord for g in shared.pool}
    out: dict[str, Any] = {}
    for lead in (1440, 30):
        with (args.output / f"lead-{lead}.pkl").open("rb") as stream:
            saved = pickle.load(stream)  # noqa: S301 - written by ``forecast``
        with (args.known / f"lead-{lead}.pkl").open("rb") as stream:
            known = pickle.load(stream)["margins"]  # noqa: S301 - #835's own output
        m, r = saved["margins"], saved["rows"]
        for arm in ("base", "trees"):
            if np.abs(m[arm] - known[arm]).max() > 1e-9:
                raise ValueError(f"{arm} does not reproduce #835")
        ok = np.isfinite(r.actual)
        year = np.array([season[r.keys[t][0]] for t in r.team])
        weeks = np.array([week[r.keys[t][0]] for t in r.team])
        error = {
            a: np.abs(
                np.array(
                    [v[r.keys[t]].get(int(p), 0.0) for t, p in zip(r.team, r.player, strict=True)]
                )
                - r.actual
            )  # noqa: E501  # fmt: skip
            for a, v in saved["projected"].items()
        }
        some: dict[str, Any] = {}
        for label, seasons in (("choose", CHOOSE), ("later", STRESS)):
            at = ok & np.isin(year, seasons)
            tried = at & np.isfinite(saved["plays"]["trees"]) & ~r.out
            on = tried & (r.actual > 0)
            some[label] = {
                "minutes_mae": {a: float(e[at].mean()) for a, e in error.items()},
                "minutes_gap": {
                    a: weekly_gap(error[a][at], error["trees"][at], weeks[at])
                    for a in (*ARMS[1:], "base")
                },  # noqa: E501  # fmt: skip
                "margin_rmse": {a: run.rmse(d, m[a], seasons) for a in m},
                "margin_vs_base": {a: run.gap(d, m[a], m["base"], seasons) for a in ARMS},
                "margin_vs_trees": {a: run.gap(d, m[a], m["trees"], seasons) for a in ARMS[1:]},
                "plays": {
                    a: {
                        "loss": float(log_loss(p[tried], r.actual[tried]).mean()),
                        "gap": weekly_gap(
                            log_loss(p[tried], r.actual[tried]),
                            log_loss(saved["plays"]["trees"][tried], r.actual[tried]),
                            weeks[tried],
                        ),
                    }
                    for a, p in saved["plays"].items()
                },  # noqa: E501  # fmt: skip
                "given_plays_mae": {
                    a: float(np.abs(g[on] - r.actual[on]).mean()) for a, g in saved["given"].items()
                },  # noqa: E501  # fmt: skip
                "given_gap": weekly_gap(
                    np.abs(saved["given"]["split_long"][on] - r.actual[on]),
                    np.abs(saved["given"]["split_short"][on] - r.actual[on]),
                    weeks[on],
                ),  # noqa: E501  # fmt: skip
                "rows": [int(at.sum()), int(tried.sum()), int(on.sum())],
            }
        some["seasons"] = {
            a: {int(s): float(e[ok & (year == s)].mean()) for s in np.unique(year)}
            for a, e in error.items()
        }
        gaps = some["choose"]["minutes_gap"]
        some["passing_minutes"] = [a for a in ARMS[1:] if gaps[a]["upper999"] < 0]
        some["passing_margin"] = [a for a in ARMS if some["choose"]["margin_vs_base"][a]["upper99"] < 0]  # noqa: E501  # fmt: skip
        out[f"lead_{lead}"] = some
    return out


def design(shared: fr.Shared) -> Any:
    from bil.evaluation import m12_strength as st

    n = len(shared.pool)
    return st.Design(np.zeros((n, 1)), np.zeros((n, 1)), np.zeros(1), np.zeros(n),
                     np.array([g.margin for g in shared.pool], dtype=np.float64),
                     np.array([g.known_ord for g in shared.pool]), np.array([g.day.toordinal() for g in shared.pool]),
                     np.array([g.season for g in shared.pool]), np.array([g.week_monday_ord for g in shared.pool]))  # noqa: E501  # fmt: skip


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("command", choices=("forecast", "score"))
    parser.add_argument("--lead", type=int, choices=(1440, 30))
    for flag in ("data", "ratings", "panel", "fixture", "shared", "suite", "solver", "known", "output"):  # noqa: E501  # fmt: skip
        parser.add_argument(f"--{flag}", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "forecast":
        if args.lead is None:
            parser.error("forecast needs --lead")
        forecast(args.lead, args)
        return 0
    with (args.output / "results.json").open("x", encoding="utf-8") as stream:
        json.dump(score(args), stream, indent=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
