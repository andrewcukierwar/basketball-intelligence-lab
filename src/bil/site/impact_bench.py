"""JALEN next to other player ratings, scored as Hoop Impact Bench scores them (#895, ADR-0114).

Hoop Impact Bench (HIB, https://hoopimpactbench.org, LUMA Basketball Research) saves public ratings
each morning and scores them on that day's games with the minutes really played. Its data is
CC BY 4.0 and its code MIT. This module fetches HIB's results and game data, and puts JALEN's own
morning ratings through the same rules on the same games: ``eval_v1.1.0.py`` and ``centered.py``,
"full forecast" view. Other makers' ratings are not published, so JALEN gets no rank.

HIB does publish one reference row's ratings, last season's RAPM. Every run scores that file too
and must match HIB's own numbers; otherwise JALEN's row is refused.

    python -m bil.site.impact_bench --live OUTPUT     # writes OUTPUT/benchmarks/impact.json

Nothing here feeds a rating or a forecast. Actual minutes are only known after a game, so these
numbers are no forecasts and are never compared with the Track Record's.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import shutil
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.data.pilot_sources import sha256_file
from bil.site import build, record, scale
from bil.site.source import Edition, rows

SITE = "https://hoopimpactbench.org/"
SEASON, OPENING = "2026-27", "2026-10-20"  # the preseason board uses ratings from before this day
#: board -> its published results; the games it scored are in the file beside it
BOARDS = {"daily": "live/results/daily.json", "preseason": "live/results/frozen_full.json"}
NAMES = {"daily": "daily", "preseason": "frozen"}  # what HIB calls them in the files
PER_GAME = "live/results/daily_games.csv"
GAMES, MINUTES = "live/data/games_2026-27.csv", "live/data/minutes_2026-27.csv"
RAPM = "live/reference/rapm_last_season_2026-27.csv"
FILES = (*BOARDS.values(), *(b.replace(".json", "_games.csv") for b in BOARDS.values()), GAMES, MINUTES, RAPM)  # noqa: E501  # fmt: skip
HARNESS = "cfde3f922e88298361c51bf293b959e8a93626fde51fe4db2c7bedc2f5d11b4a"  # eval_v1.1.0.py
UNRATED, SEED, RESAMPLES = -2.0, 7, 2000
TESTS = ("margin_r2", "winpct_r", "net_rmse", "net_rmse_centered")
MOST = 20_000_000  # bytes
FRESH = timedelta(hours=3)  # ask again after this; HIB updates once a day

Floats = NDArray[np.float64]
Ints = NDArray[np.int64]


class BenchError(ValueError):
    pass


def download(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "python-urllib"})  # noqa: S310
    with urllib.request.urlopen(request, timeout=30) as reply:  # noqa: S310 - fixed https host
        if not reply.geturl().startswith(SITE):
            raise BenchError("redirected to another site")
        body: bytes = reply.read(MOST + 1)
    if len(body) > MOST:
        raise BenchError(f"{url} is too large")
    return body


def fetch(folder: Path, now: datetime, get: Callable[[str], bytes] = download) -> None:
    """Replace the stored copy with today's, all files or none."""
    fresh = folder.with_name(f".{folder.name}.new")
    shutil.rmtree(fresh, ignore_errors=True)
    for name in FILES:
        path = fresh / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(get(SITE + name))
    (fresh / "receipt.json").write_text(json.dumps({
        "source": SITE, "license": "data CC BY 4.0, code MIT", "retrieved_at": now.isoformat(),
        "files": {n: sha256_file(fresh / n) for n in FILES},
    }, indent=1) + "\n")  # fmt: skip
    old = folder.with_name(f".{folder.name}.old")
    shutil.rmtree(old, ignore_errors=True)
    if folder.exists():
        os.replace(folder, old)
    os.replace(fresh, folder)
    shutil.rmtree(old, ignore_errors=True)


@dataclass(frozen=True)
class Season:
    """One board's games and who played in them, in HIB's order."""

    games: list[dict[str, str]]
    margin: Floats
    home: Ints
    away: Ints
    neutral: Floats
    game: Ints  # of each player-game, as are the next three
    team: Ints
    player: Ints
    minutes: Floats

    @classmethod
    def read(cls, folder: Path, board: str) -> Season:
        def table(name: str) -> list[dict[str, str]]:
            text = (folder / name).read_text(encoding="utf-8-sig")
            return [r for r in csv.DictReader(io.StringIO(text)) if r["season"] == SEASON]

        same = ("date", "home", "away", "home_pts", "away_pts")
        scored = {r["game_id"]: [r[k] for k in same]
                  for r in table(BOARDS[board].replace(".json", "_games.csv"))}  # fmt: skip
        games = sorted((g for g in table(GAMES) if g["game_id"] in scored),
                       key=lambda g: (g["date"], g["game_id"]))  # fmt: skip
        if len(games) != len(scored) or not games:
            raise BenchError(f"the {board} board scored games that the data lacks")
        if any([g[k] for k in same] != scored[g["game_id"]] for g in games):
            raise BenchError(f"the {board} board and the data disagree on a game")
        at = {g["game_id"]: i for i, g in enumerate(games)}
        names = sorted({g[s] for g in games for s in ("home", "away")})
        place = {t: i for i, t in enumerate(names)}
        played = [r for r in table(MINUTES) if r["game_id"] in at]
        made = cls(
            games, np.array([float(g["home_pts"]) - float(g["away_pts"]) for g in games]),
            np.array([place[g["home"]] for g in games]), np.array([place[g["away"]] for g in games]),
            np.array([float(g["neutral"]) for g in games]),
            np.array([at[r["game_id"]] for r in played]), np.array([place[r["team"]] for r in played]),
            np.array([int(r["nba_id"]) for r in played]), np.array([float(r["min"]) for r in played]),
        )  # fmt: skip
        sides = np.bincount(made.game * 2 + (made.team == made.home[made.game]), made.minutes, 2 * len(games))  # noqa: E501  # fmt: skip
        if not np.isfinite(made.margin).all() or (sides <= 0).any():
            raise BenchError("a game lacks its score or minutes")
        return made


def game_gap(s: Season, value: Floats) -> Floats:
    """The home team's rating less the away team's, for one rating per player-game."""
    teams, n = int(np.max(s.home)) + 1, len(s.games)
    key = s.game * teams + s.team
    of_team = np.bincount(key, s.minutes, n * teams)[key]
    side = np.where(s.team == s.home[s.game], 5.0, -5.0)
    gap: Floats = np.bincount(s.game, side * s.minutes / of_team * value, n)
    return gap


def _r(a: Floats, b: Floats) -> float:
    a, b = a - a.mean(), b - b.mean()
    size = np.sqrt((a @ a) * (b @ b))
    return float(a @ b / size) if size else 0.0


def score(s: Season, value: Floats) -> dict[str, Any]:
    """HIB's four tests for one rating per player-game, with 90% ranges from its own resamples.

    A team's rating is five times the average of its players' ratings, weighted by minutes. ``net``
    compares it with the team's margin adjusted for opponents and home court; ``centered`` first
    moves the average team to zero. ``offset`` is that move.
    """
    teams, n = int(np.max(s.home)) + 1, len(s.games)
    if teams != len(set(s.home.tolist()) | set(s.away.tolist())):
        raise BenchError("a team has no home game yet")
    design = np.zeros((n, teams + 1))
    every = np.arange(n)
    design[every, s.home], design[every, s.away], design[:, -1] = 1.0, -1.0, 1.0 - s.neutral
    strength = np.linalg.lstsq(design, s.margin, rcond=None)[0][:-1]
    target = strength - strength.mean()
    count = np.bincount(s.home, minlength=teams) + np.bincount(s.away, minlength=teams)
    share = (np.bincount(s.home, s.margin > 0, teams) + np.bincount(s.away, s.margin < 0, teams)) / count  # noqa: E501  # fmt: skip
    gap = game_gap(s, value)
    team = 5 * np.bincount(s.team, value * s.minutes, teams) / np.bincount(s.team, s.minutes, teams)
    middle = team - team.mean()

    def tests(at: Ints, rated: Ints) -> list[float]:
        return [
            _r(gap[at], s.margin[at]) ** 2, _r(team[rated], share[rated]),
            float(np.sqrt(np.mean((team - target)[rated] ** 2))),
            float(np.sqrt(np.mean((middle - target)[rated] ** 2))),
        ]  # fmt: skip

    hosted = [np.flatnonzero(s.home == t) for t in range(teams)]
    rng = np.random.default_rng(SEED)
    draws = []
    for _ in range(RESAMPLES):
        some = rng.integers(0, teams, teams)
        draws.append(tests(np.concatenate([hosted[t] for t in some]), some))
    low, high = np.quantile(draws, [0.05, 0.95], axis=0)
    wins = int(((gap > 0) == (s.margin > 0)).sum())
    return {
        "record": {"w": wins, "l": n - wins}, "offset": round(float(team.mean()), 4),
        "tests": {k: {"value": round(v, 4), "interval": [round(float(low[i]), 4), round(float(high[i]), 4)]}  # noqa: E501
                  for i, (k, v) in enumerate(zip(TESTS, tests(every, np.arange(teams)), strict=True))},
    }  # fmt: skip


def last_rapm(s: Season, folder: Path) -> Floats:
    """The one row whose ratings HIB publishes, for each player-game."""
    text = (folder / RAPM).read_text(encoding="utf-8-sig")
    rated = {int(r["nba_id"]): float(r["rating"]) for r in csv.DictReader(io.StringIO(text))
             if r["season"] == SEASON}  # fmt: skip
    if not np.isfinite(list(rated.values())).all():
        raise BenchError("a rating of last season's RAPM is not a number")
    return np.array([rated.get(int(p), UNRATED) for p in s.player])


def check(s: Season, folder: Path, published: Mapping[str, Any]) -> None:
    """HIB's own numbers for last season's RAPM must come out of this code."""
    ours = score(s, last_rapm(s, folder))
    [theirs] = [r for r in published["reference"] if r["id"] == "rapm_last_season"]
    pairs = [(ours["offset"], theirs["offset"])]
    for k in TESTS:
        pairs.append((ours["tests"][k]["value"], theirs["tests"][k]["value"]))
        pairs += zip(ours["tests"][k]["interval"], theirs["tests"][k]["interval"], strict=True)
    if not all(abs(a - b) <= 0.00021 for a, b in pairs):  # both sides are rounded to four places
        raise BenchError("this code no longer gives Hoop Impact Bench's own numbers")


Ratings = Mapping[tuple[str, int], float]  # (day, player) -> net rating before that day's games


def fitted(s: Season, value: Floats) -> Floats:
    """Expected margins as in HIB's per-game file: a line through all the season's games."""
    gap = game_gap(s, value)
    if np.ptp(gap) < 1e-9:
        raise BenchError("the ratings give every game the same margin")
    slope = float(np.cov(gap, s.margin, bias=True)[0, 1] / np.var(gap))
    made: Floats = s.margin.mean() + slope * (gap - gap.mean())
    return made


def _values(s: Season, days: Sequence[str], ratings: Ratings) -> Floats:
    """JALEN's rating of each player-game; missing ones are not a number."""
    return np.array([ratings.get((days[g], int(p)), np.nan)
                     for g, p in zip(s.game, s.player, strict=True)])  # fmt: skip


def expected(folder: Path, ratings: Ratings) -> tuple[list[dict[str, str]], dict[str, dict[str, float]]]:  # noqa: E501  # fmt: skip
    """Each rating's expected home margin in each game of the daily board, from HIB's own file, and
    JALEN's made the same way. The code must first give HIB's column for last season's RAPM."""
    published = json.loads((folder / BOARDS["daily"]).read_text())
    s = Season.read(folder, "daily")
    text = (folder / BOARDS["daily"].replace(".json", "_games.csv")).read_text(encoding="utf-8-sig")
    theirs = {r["game_id"]: r for r in csv.DictReader(io.StringIO(text)) if r["season"] == SEASON}
    ids = [g["game_id"] for g in s.games]

    def column(name: str) -> Floats:
        try:
            values = np.array([float(theirs[i][name]) for i in ids])
        except (KeyError, ValueError):
            raise BenchError(f"HIB's games lack a forecast of {name}") from None
        if not np.isfinite(values).all():
            raise BenchError(f"HIB's games lack a forecast of {name}")
        return values

    if not (np.abs(fitted(s, last_rapm(s, folder)) - column("rapm_last_season")) <= 0.0051).all():
        raise BenchError("this code no longer gives Hoop Impact Bench's own game forecasts")
    value = _values(s, [g["date"] for g in s.games], ratings)
    made = {"jalen": fitted(s, np.where(np.isnan(value), UNRATED, value))}
    made |= {m["id"]: column(m["id"]) for m in published["metrics"]}
    made["consensus"] = column("consensus")
    return s.games, {k: dict(zip(ids, v.tolist(), strict=True)) for k, v in made.items()}


def margin_windows(
    games: Sequence[Mapping[str, str]], made: Mapping[str, Mapping[str, float]],
    allowed: Callable[[set[str]], bool] = bool,
) -> dict[str, Any]:  # fmt: skip
    """Margin RMSE of every row in each window, on the games that every row has. The season comes
    first, so that ``allowed`` can keep it and refuse a shorter window."""
    days = {g["game_id"]: date.fromisoformat(g["date"]) for g in games}
    actual = {g["game_id"]: float(g["home_pts"]) - float(g["away_pts"]) for g in games}
    out = {}
    for name in reversed(record.WINDOWS):
        inside = record.within(days, name)
        both = [i for i in inside if all(i in v for v in made.values())]
        end = np.array([actual[i] for i in both])
        out[name] = {
            "games": len(both), "left_out": len(inside) - len(both),
            "first": min(days[i] for i in both).isoformat() if both else None,
            "last": max(days[i] for i in both).isoformat() if both else None,
            "rows": [
                {"id": k, "rmse": round(float(np.sqrt(np.mean((np.array([v[i] for i in both]) - end) ** 2))), 2)}  # noqa: E501
                for k, v in made.items()
            ] if both and allowed(set(both)) else [],
        }  # fmt: skip
    return {name: out[name] for name in record.WINDOWS}


def bundle(folder: Path) -> str:
    """A hash over all stored HIB files, which must be the ones that were fetched together."""
    files = json.loads((folder / "receipt.json").read_text())["files"]
    if files.keys() != set(FILES):
        raise BenchError("the receipt lists other files")
    for name, digest in files.items():
        if sha256_file(folder / name) != digest:
            raise BenchError(f"the stored {name} changed")
    return hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()


def with_pregame(e: Edition, folder: Path) -> tuple[list[dict[str, str]], dict[str, dict[str, float]]]:  # noqa: E501  # fmt: skip
    """``expected`` and the Track Record's own forecasts, which know no minutes in advance."""
    games, made = expected(folder, morning_ratings(e))
    capture = e.capture()
    done, arms = build.scored(e, build.season(capture, e.day), capture)
    ends = {g["game_id"]: float(g["home_pts"]) - float(g["away_pts"]) for g in games}
    if any(ends.get(g.game, g.margin) != g.margin for g in done):
        raise BenchError("HIB and the Track Record disagree on a final score")
    return games, {**made, "pregame": {g.game: arms["jalen"][g.game][0] for g in done}}


def board(folder: Path, name: str, ratings: Ratings) -> dict[str, Any]:
    """HIB's table and JALEN's row. The preseason board uses the ratings before opening night."""
    published = json.loads((folder / BOARDS[name]).read_text())
    if (published["season"], published["harness_sha256"]) != (SEASON, HARNESS) or published["rules"] != {"min_minutes": 0.0, "replacement": UNRATED}:  # noqa: E501  # fmt: skip
        raise BenchError(f"the {name} board changed its season, code or rules")
    if (published["board"], published["view"]) != (NAMES[name], "full"):
        raise BenchError(f"the {name} file holds another board")
    out = {
        **{k: published[k] for k in ("games", "first_game", "scored_through", "updated_utc")},
        "rows": [{
            **{k: m[k] for k in ("id", "name", "maker", "url", "label", "record", "offset")},
            "tests": {k: m["tests"][k] for k in TESTS},
        } for m in published["metrics"]],
        "reference": [{k: r[k] for k in ("id", "name", "description", "tests")}
                      for r in published["reference"]],
        "jalen": None, "why": None,
    }  # fmt: skip
    try:
        s = Season.read(folder, name)
        ends = (s.games[0]["date"], s.games[-1]["date"])
        if len(s.games) != published["games"] or ends != (published["first_game"], published["scored_through"]):  # noqa: E501  # fmt: skip
            raise BenchError("its files are from different updates")
        check(s, folder, published)
        days = [OPENING if name == "preseason" else g["date"] for g in s.games]
        known = {d for d, _ in ratings}
        if late := sorted(set(days) - known):
            raise BenchError(f"JALEN has no ratings for {late[0]}")
        value = _values(s, days, ratings)
        rated = ~np.isnan(value)
        out["jalen"] = {
            "coverage": round(float(s.minutes[rated].sum() / s.minutes.sum()), 4),
            **score(s, np.where(rated, value, UNRATED)),
        }
    except BenchError as error:
        out["why"] = str(error)
    return out


def morning_ratings(e: Edition) -> Ratings:
    """JALEN, as the site shows it, before the games of every day this season."""
    found = rows(
        "SELECT CAST(before_games_on AS VARCHAR) AS day, player_id, offense, defense "
        "FROM read_parquet(?) "
        "WHERE before_games_on >= ?",
        e.file("prepare", "ratings.parquet"), date(int(SEASON[:4]), 10, 1),
    )  # fmt: skip
    if not found:
        raise BenchError("the export has no ratings for this season")
    return {
        (r["day"], int(r["player_id"])): float(scale.net(r["offense"], r["defense"])) for r in found
    }


def make(root: Path, now: datetime, get: Callable[[str], bytes] = download) -> dict[str, Any]:
    """Fetch if the copy is old, score, and write the page's data. A failed fetch keeps the copy."""
    folder, failed = root / "benchmarks/hib", None
    receipt = folder / "receipt.json"
    held = json.loads(receipt.read_text())["retrieved_at"] if receipt.exists() else None
    if held is None or now - datetime.fromisoformat(held) > FRESH:
        try:
            fetch(folder, now, get)
        except (OSError, BenchError) as error:
            if held is None:
                raise
            failed = str(error)
    held_files = bundle(folder)
    e = Edition.open(root)
    ratings = morning_ratings(e)
    page = {
        "season": SEASON, "model": e.manifest["model"], "url": SITE, "scale": scale.PAIR,
        "retrieved_at": json.loads(receipt.read_text())["retrieved_at"], "fetch_failed": failed,
        "boards": {k: board(folder, k, ratings) for k in BOARDS},
        "edition": sha256_file(e.export / "manifest.json"), "hib_sha256": held_files,
        "margins": None, "margins_why": None,
    }  # fmt: skip
    try:
        if page["boards"]["daily"]["why"]:
            raise BenchError(page["boards"]["daily"]["why"])
        page["margins"] = margin_windows(*with_pregame(e, folder))
    except ValueError as error:  # the rest of the page can do without
        page["margins_why"] = str(error)
    path = root / "benchmarks/impact.json"
    path.with_suffix(".new").write_text(json.dumps(page, allow_nan=False, indent=1) + "\n")
    os.replace(path.with_suffix(".new"), path)
    return page


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", type=Path, required=True, help="the nightly runner's output")
    page = make(parser.parse_args(argv).live, datetime.now(UTC))
    problems = [f"{k}: {b['why']}" for k, b in page["boards"].items() if b["why"]]
    if page["margins_why"]:
        problems.append(f"margin errors: {page['margins_why']}")
    if page["fetch_failed"]:
        problems.append(f"kept the copy of {page['retrieved_at']}: {page['fetch_failed']}")
    print("; ".join(problems) or "ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
