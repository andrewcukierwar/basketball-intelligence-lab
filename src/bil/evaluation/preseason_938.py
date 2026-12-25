"""Opening-week minutes from preseason games (#938).

Protocol: docs/research/preseason-minutes-938-protocol.md.
"""

from __future__ import annotations

import argparse
import json
import pickle
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from bil.evaluation import m12_expected_minutes as em
from bil.evaluation import m12_lines as ml
from bil.evaluation.m12_strength import FloatArray
from bil.models.sub13_minutes import allocate

FIRST, OPENING = 2005, 5  # 2005-06 is the first season whose preseason files hold minutes
NO_PRESEASON = 2019
CHOOSE, LATER = (2018, 2020, 2021, 2022), (2023, 2024, 2025)
WHOLE = 235.0  # minutes of a team in a preseason game, below which some are missing
PLAIN = 11  # the inputs before the preseason ones
Key = tuple[int, str]


@dataclass
class Season:
    """Shares of team minutes by game, in playing order, for one season (start year)."""

    regular: dict[int, list[tuple[str, dict[int, float]]]] = field(default_factory=dict)
    preseason: dict[int, list[tuple[str, dict[int, float]]]] = field(default_factory=dict)
    day: dict[str, str] = field(default_factory=dict)

    def warmups(self, team: int, today: str) -> list[dict[int, float]]:
        """The team's preseason games from before ``today``."""
        return [s for g, s in self.preseason.get(team, []) if self.day[g] < today]


def load(box: Path) -> dict[int, Season]:
    """Every team's games. A preseason game that lacks some of its minutes is left out."""
    minutes: dict[tuple[int, str, int], dict[int, float]] = defaultdict(dict)
    with duckdb.connect() as db:
        rows = db.execute(
            "SELECT season_end - 1, b.game_id, team_id, player_id, played_ms / 60000 FROM "
            "read_parquet(?) b WHERE played_ms > 0 AND season_end > ? AND "
            "(b.game_id LIKE '001%' OR b.game_id LIKE '002%')",
            [str(box), FIRST - 1],
        ).fetchall()
    for season, game, team, player, m in rows:
        minutes[season, game, team][player] = float(m)
    out: dict[int, Season] = defaultdict(Season)
    for (season, game, team), played in sorted(minutes.items(), key=lambda i: i[0]):
        total = sum(played.values()) / 240
        if game.startswith("001") and total < WHOLE / 240:
            continue
        shares = {p: m / total for p, m in played.items()}
        kind = out[season].preseason if game.startswith("001") else out[season].regular
        kind.setdefault(team, []).append((game, shares))
    return dict(out)


def order(seasons: Mapping[int, Season], dates: Path, schedule: Path) -> None:
    """Games by date, which ids do not follow. The schedule fills dates that box scores lack."""
    day: dict[str, str] = {}
    for path in (schedule, dates):
        found = duckdb.execute("SELECT game_id, game_date FROM read_parquet(?)", [str(path)])
        day |= {g: d for g, d in found.fetchall() if d}
    for s in seasons.values():
        for games in [*s.regular.values(), *s.preseason.values()]:
            if missing := [g for g, _ in games if g not in day]:
                raise ValueError(f"games without a date: {missing[:3]}")
            games.sort(key=lambda g: (day[g[0]], g[0]))
            s.day.update({g[0]: day[g[0]] for g in games})


def career(season: Season | None) -> dict[int, tuple[int, list[float]]]:
    """Player to his last team and his minutes in the games he played, oldest first."""
    if season is None:
        return {}
    found: dict[int, list[tuple[str, int, float]]] = defaultdict(list)
    for team, games in season.regular.items():
        for game, shares in games:
            for p, m in shares.items():
                found[p].append((season.day[game], team, m))
    return {p: (max(v)[1], [m for *_, m in sorted(v)]) for p, v in found.items()}


def candidates(now: Season, team: int, n: int, last: Mapping[int, tuple[int, list[float]]], use_preseason: bool) -> set[int]:  # noqa: E501  # fmt: skip
    """Who may play the team's game ``n`` (from 0), from what happened before it."""
    mine = {p for _, shares in now.regular[team][:n] for p in shares}
    today = now.day[now.regular[team][n][0]]
    elsewhere = {
        p
        for t, games in now.regular.items()
        if t != team
        for game, shares in games[: 2 * OPENING]
        if now.day[game] < today
        for p in shares
    }
    if use_preseason:
        warm = {t: {p for s in now.warmups(t, today) for p in s} for t in now.preseason}
        mine |= warm.get(team, set()) - elsewhere
        elsewhere |= {p for t, players in warm.items() if t != team for p in players}
    return mine | {p for p, (t, _) in last.items() if t == team and p not in elsewhere}


def inputs(now: Season, team: int, n: int, p: int, last: Mapping[int, tuple[int, list[float]]]) -> list[float]:  # noqa: E501  # fmt: skip
    was, old = last.get(p, (0, []))
    soon = [s.get(p, 0.0) for _, s in now.regular[team][:n]]
    before = [s.get(p, 0.0) for s in now.warmups(team, now.day[now.regular[team][n][0]])]
    on, warm = [m for m in soon if m > 0], [m for m in before if m > 0]
    nan = float("nan")
    return [
        float(np.mean(old[-10:])) if old else nan, float(np.mean(old)) if old else nan,
        float(len(old)), float(was == team), float(bool(old)),
        float(np.mean(on)) if on else nan, on[-1] if on else nan, soon[-1] if soon else nan,
        float(len(on)), float(len(soon) - len(on)), float(n),
        len(warm) / len(before) if before else nan, float(np.mean(warm)) if warm else nan,
        float(np.mean(before[-2:])) if before else nan, before[-1] if before else nan,
        float(len(before)),
    ]  # fmt: skip


@dataclass
class Table:
    x: FloatArray
    y: FloatArray
    season: Any
    key: list[Key]
    player: Any


def table(seasons: Mapping[int, Season], use_preseason: bool) -> Table:
    x, y, when, key, who = [], [], [], [], []
    for s, now in sorted(seasons.items()):
        last = career(seasons.get(s - 1))
        for team, games in sorted(now.regular.items()):
            for n, (game, real) in enumerate(games[:OPENING]):
                for p in sorted(candidates(now, team, n, last, use_preseason)):
                    row = inputs(now, team, n, p, last)
                    x.append(row if use_preseason else row[:PLAIN])
                    y.append(real.get(p, 0.0))
                    when.append(s)
                    key.append((int(game), str(team)))
                    who.append(p)
    return Table(np.array(x), np.array(y), np.array(when), key, np.array(who))


def learn(t: Table, scored: Sequence[int], played_only: bool) -> FloatArray:
    """Each scored season from all earlier seasons. The season without a preseason never trains."""
    guess = np.full(t.y.size, np.nan)
    for s in scored:
        train = (t.season < s) & (t.season >= FIRST) & (t.season != NO_PRESEASON)
        if played_only:
            train &= t.y > 0
        now = t.season == s
        guess[now] = em.trees(t.x[train], t.y[train], t.x[now])
    return guess


def projected(t: Table, guess: FloatArray, out: Mapping[Key, set[int]]) -> dict[Key, dict[int, float]]:  # noqa: E501  # fmt: skip
    weights: dict[Key, dict[int, float]] = defaultdict(dict)
    for k, p, g in zip(t.key, t.player, guess, strict=True):
        if np.isfinite(g) and k in out:
            weights[k][int(p)] = 0.0 if int(p) in out[k] else max(float(g), 0.0)
    return {k: allocate(w) or w for k, w in weights.items()}


def before(season: Season, today: str) -> Season:
    """The season as it was known on the morning of ``today``. An undated game is refused."""
    held = [g for kind in (season.regular, season.preseason) for v in kind.values() for g, _ in v]
    if missing := sorted({g for g in held if g not in season.day}):
        raise ValueError(f"games without a date: {missing[:3]}")
    kept = Season(day={g: d for g, d in season.day.items() if d < today})
    for now, was in ((kept.regular, season.regular), (kept.preseason, season.preseason)):
        now.update({t: [g for g in games if g[0] in kept.day] for t, games in was.items()})
    return kept


def opening_night(seasons: Mapping[int, Season], season: int, today: str, out: Mapping[int, set[int]]) -> dict[int, dict[int, float]]:  # noqa: E501  # fmt: skip
    """Minutes of each team in ``out`` for its first game, played ``today``.

    ``out`` maps a team to the players its pregame report rules out. Only games before ``today``
    are read. A team without a preseason game or with an earlier regular-season game is refused:
    #835's minutes are as good or better there.
    """
    now = before(seasons[season], today)
    for team in out:
        if now.regular.get(team) or not now.preseason.get(team):
            raise ValueError(f"{team} has played already, or has no preseason game")
        now.regular[team] = [(f"0{team}", {})]
        now.day[f"0{team}"] = today
    past = {s: v for s, v in seasons.items() if s < season}
    t = table({**past, season: now}, True)
    ruled = {(team, str(team)): players for team, players in out.items()}
    made = projected(t, learn(t, (season,), False), ruled)
    return {int(team): minutes for (_, team), minutes in made.items()}


def misplaced(projection: Mapping[int, float], real: Mapping[int, float]) -> float:
    return sum(abs(projection.get(p, 0.0) - real.get(p, 0.0)) for p in {*projection, *real}) / 2


def gap(a: FloatArray, b: FloatArray, cluster: Any, weight: FloatArray | None = None) -> dict[str, Any]:  # noqa: E501  # fmt: skip
    """Mean of ``a`` minus mean of ``b``, resampling clusters."""
    w = np.ones(a.size) if weight is None else weight
    _, at = np.unique(cluster, return_inverse=True)
    n, total = np.bincount(at, w), np.bincount(at, (a - b) * w)
    draw = np.random.default_rng(535).integers(0, n.size, (10_000, n.size))
    moved = total[draw].sum(1) / n[draw].sum(1)
    low, high = np.quantile(moved, [0.025, 0.975])
    return {"delta": float(total.sum() / n.sum()), "ci95": [float(low), float(high)],
            "upper99": float(np.quantile(moved, 0.995))}  # fmt: skip


def line_scores(rows: ml.Rows, minutes: FloatArray, shapes: Sequence[tuple[str, str]], at: Any) -> FloatArray:  # noqa: E501  # fmt: skip
    """CRPS of every stat (columns) on the rows ``at``, as #837 scores them."""
    out = []
    for stat, (mean, shape) in enumerate(shapes):
        now = {**rows, "minutes": minutes}
        rate = rows["recent" if mean == "recent" else "kalman"][:, stat]
        mu = ml.adjusted(now, stat, rate, ml.adjustment_inputs(now, stat)[mean])
        out.append(ml.score_shape(now, stat, mu, (shape,))[shape]["crps"][at])
    return np.stack(out, axis=1)


def score(args: argparse.Namespace) -> dict[str, Any]:
    seasons = load(args.box)
    order(seasons, args.dates, args.schedule)
    scored = (*CHOOSE, NO_PRESEASON, *LATER)
    with args.kept.open("rb") as stream:
        kept = pickle.load(stream)  # noqa: S301 - the harness's own inputs, cached
    with args.known.open("rb") as stream:
        old = pickle.load(stream)["projected"]  # noqa: S301 - #835's own output
    reports = kept["kept"]["reports"]
    real = {(int(g), str(t)): (s, n, m) for s in scored for t, games in seasons[s].regular.items() for n, (g, m) in enumerate(games[:OPENING])}  # noqa: E501  # fmt: skip
    ruled = {}
    for k in real:
        if k in old["base"]:
            now = reports[k[0]].team_statuses(k[1]) if k[0] in reports else None
            ruled[k] = {p for p, status in (now or {}).items() if status == "out"}
    tables = {a: table(seasons, a == "preseason") for a in ("plain", "preseason")}
    arms = {"base": old["base"], "trees": old["trees"]}
    for a, t in tables.items():
        arms[a] = projected(t, learn(t, scored, False), ruled)
    keys = sorted(ruled)
    year = np.array([real[k][0] for k in keys])
    number = np.array([real[k][1] for k in keys])
    team = np.array([int(k[1]) for k in keys]) * 10_000 + year
    lost = {a: np.array([misplaced(v[k], real[k][2]) for k in keys]) for a, v in arms.items()}
    out: dict[str, Any] = {}
    for label, years in (("choose", CHOOSE), ("later", LATER), ("no_preseason", (NO_PRESEASON,))):
        at = np.isin(year, years)
        out[label] = {
            "team_games": int(at.sum()),
            "misplaced": {a: float(v[at].mean()) for a, v in lost.items()},
            "by_game": {
                a: [float(v[at & (number == n)].mean()) for n in range(OPENING)]
                for a, v in lost.items()
            },  # noqa: E501  # fmt: skip
            "preseason_minus": {
                a: gap(lost["preseason"][at], lost[a][at], team[at])
                for a in ("base", "trees", "plain")
            },  # noqa: E501  # fmt: skip
        }
    out["lines"] = lines(args, tables["preseason"], real, scored)
    return out


def lines(args: argparse.Namespace, t: Table, real: Mapping[Key, Any], scored: Sequence[int]) -> dict[str, Any]:  # noqa: E501  # fmt: skip
    rows = ml.load_rows(args.rows)
    with np.load(args.minutes, allow_pickle=False) as saved:
        reference = saved["played"]
    picked = json.loads(args.lines_run.read_text())["stats"]
    shapes = [(picked[s]["mean"], picked[s]["shape"]) for s in ml.STATS]
    guess = learn(t, scored, True)
    given = {(*k, int(p)): float(g) for k, p, g in zip(t.key, t.player, guess, strict=True)}
    names = list(zip(rows["game_id"].tolist(), map(str, rows["team"]), rows["player_id"].tolist(), strict=True))  # noqa: E501  # fmt: skip
    mine = np.array([given.get(k, np.nan) for k in names])
    minutes = np.where(np.isfinite(mine), np.clip(mine, 1.0, 48.0), reference)
    early = np.array([(g, team) in real for g, team, _ in names])
    at = early & rows["played"]
    a, b = (line_scores(rows, m, shapes, at) for m in (minutes, reference))
    season, cluster = rows["season"][at], rows["team"][at] * 10_000 + rows["season"][at]
    miss = {k: np.abs(m[at] - rows["actual_minutes"][at]) for k, m in (("preseason", minutes), ("played", reference))}  # noqa: E501  # fmt: skip
    out: dict[str, Any] = {}
    for label, years in (("choose", CHOOSE), ("later", LATER)):
        some = np.isin(season, years)
        level = b[some].mean(0)
        out[label] = {
            "lines": int(some.sum()),
            "minutes_mae": {k: float(v[some].mean()) for k, v in miss.items()},
            "crps_change": gap((a[some] / level).mean(1), (b[some] / level).mean(1), cluster[some]),
            "stats": {s: float(a[some, i].mean() / level[i] - 1) for i, s in enumerate(ml.STATS)},
        }
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    for flag in (
        "box",
        "dates",
        "schedule",
        "kept",
        "known",
        "rows",
        "minutes",
        "lines-run",
        "output",
    ):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    args = parser.parse_args(argv)
    result = score(args)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=1)
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
