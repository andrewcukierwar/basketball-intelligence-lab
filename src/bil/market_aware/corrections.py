"""Bayesian day-by-day corrections to v10 from past results, past lines, or both (#786).

Each team carries two hidden numbers: ``lean``, how far v10 is off on that team, and ``taste``,
how far the market's view differs from v10 for reasons that never reach the scoreboard. A
result shows lean plus a lot of noise. A line shows lean plus taste plus a little noise. Only lean
moves the forecast, so a market habit that results do not support is learned as taste.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import date, timedelta
from hashlib import sha256
from itertools import product
from pathlib import Path
from statistics import NormalDist
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.market_aware import contract as c
from bil.market_aware import importer
from bil.market_aware.study import (
    DECIDING,
    GAMES_SHA256,
    LATER,
    PURE_MODEL,
    load_games,
    metrics,
    paired,
    pure_rows,
    refresh,
    schedule,
)

FloatArray = NDArray[np.float64]
ARMS = {"results": (True, False), "market": (False, True), "joint": (True, True)}
HALF_LIVES = (10.0, 30.0, 90.0)  # days
# (lean size, half-life, taste size over lean size). One grid for every arm, so with no lines the
# joint arm is exactly the results arm.
GRID = tuple(product((0.25, 0.75, 1.5, 3.0), HALF_LIVES, (0.5, 2.0)))
START = 2  # smallest lean, 30 days
BIG_NEWS = 4.0  # points of lineup change, home minus away
MIN_GAMES = 200
HOME_SD, NEWS_SD = 0.5, 0.1
CODE = ("contract.py", "importer.py", "study.py", "corrections.py")


@dataclass(frozen=True)
class Assumptions:
    """Fixed in advance. ``shared`` is the correlation of a line's and a result's surprises."""

    result_sd: float = 13.0
    line_sd: float = 2.0
    shared: float = 0.1
    home: bool = True
    roster_reset: bool = True
    half_life: float | None = None  # fix it instead of choosing


SENSITIVITY: dict[str, Assumptions] = {
    "shared_0": Assumptions(shared=0.0),
    "shared_0.2": Assumptions(shared=0.2),
    "line_sd_1": Assumptions(line_sd=1.0),
    "line_sd_4": Assumptions(line_sd=4.0),
    "no_home_bias": Assumptions(home=False),
    "no_roster_reset": Assumptions(roster_reset=False),
    "half_life_10": Assumptions(half_life=10.0),
    "half_life_90": Assumptions(half_life=90.0),
}


class Bank:
    """One filter per setting, updated together."""

    def __init__(
        self,
        teams: Sequence[str],
        grid: Sequence[tuple[float, float, float]],
        assume: Assumptions,
    ) -> None:
        self.teams = {t: i for i, t in enumerate(sorted(teams))}
        self.assume = assume
        n, b = len(self.teams), len(grid)
        self.n = n
        g = np.array(grid, dtype=np.float64)
        self.half_life = g[:, 1] if assume.half_life is None else np.full(b, assume.half_life)
        self.still = np.concatenate(
            [np.repeat(g[:, :1] ** 2, n, axis=1), np.repeat((g[:, :1] * g[:, 2:]) ** 2, n, axis=1)],
            axis=1,
        )
        home = HOME_SD if assume.home else 0.0
        fixed = np.square([home, home, NEWS_SD, NEWS_SD])
        self.mean = np.zeros((b, 2 * n + 4))
        self.cov = np.zeros((b, 2 * n + 4, 2 * n + 4))
        self.cov[:, range(2 * n), range(2 * n)] = self.still
        self.cov[:, range(2 * n, 2 * n + 4), range(2 * n, 2 * n + 4)] = fixed
        self.day: int | None = None
        self.season: int | None = None

    def _keep(self, keep: FloatArray) -> None:
        """Shrink each team value by ``keep`` and top its variance back up to the usual size."""
        m = 2 * self.n
        self.mean[:, :m] *= keep
        self.cov[:, :m, :] *= keep[:, :, None]
        self.cov[:, :, :m] *= keep[:, None, :]
        self.cov[:, range(m), range(m)] += (1.0 - keep**2) * self.still

    def advance(self, day: int, season: int) -> None:
        if self.day is not None and day < self.day:
            raise ValueError("days must not go backwards")
        if self.season is not None and season != self.season:
            self._keep(np.zeros_like(self.still))
        elif self.day is not None and day > self.day:
            decay = 0.5 ** ((day - self.day) / self.half_life)
            self._keep(np.repeat(decay[:, None], 2 * self.n, axis=1))
        self.day, self.season = day, season

    def _rows(self, game: Mapping[str, Any]) -> tuple[FloatArray, FloatArray]:
        n = self.n
        result, line = np.zeros(2 * n + 4), np.zeros(2 * n + 4)
        for team, sign in ((self.teams[game["home"]], 1.0), (self.teams[game["away"]], -1.0)):
            result[team] = line[team] = sign
            line[n + team] = sign
        result[2 * n], line[2 * n + 1] = game["home_court"], game["home_court"]
        result[2 * n + 2], line[2 * n + 3] = game["news"], game["news"]
        return result, line

    def predict(self, game: Mapping[str, Any]) -> tuple[FloatArray, FloatArray]:
        """Each setting's expected v10 miss and its standard deviation."""
        x = self._rows(game)[0]
        variance = np.einsum("i,bij,j->b", x, self.cov, x)
        return self.mean @ x, np.sqrt(np.maximum(variance, 0.0))

    def roster(self, game: Mapping[str, Any]) -> None:
        """New players' share of minutes is the share of a team's history that no longer counts."""
        if not self.assume.roster_reset or not (game["home_new"] or game["away_new"]):
            return
        keep = np.ones_like(self.still)
        for side in ("home", "away"):
            team = self.teams[game[side]]
            keep[:, [team, self.n + team]] = 1.0 - min(game[f"{side}_new"], 1.0)
        self._keep(keep)

    def learn(self, game: Mapping[str, Any], miss: float | None, gap: float | None) -> None:
        """``miss`` is margin minus v10; ``gap`` is the line's margin minus v10."""
        a, (x, z) = self.assume, self._rows(game)
        if miss is not None:
            self._one(x, miss, a.result_sd**2)
        if gap is not None:
            if miss is None:
                self._one(z, gap, a.line_sd**2)
            else:  # the part of the line's surprise that the result does not already explain
                k = a.shared * a.line_sd / a.result_sd
                self._one(z - k * x, gap - k * miss, a.line_sd**2 * (1.0 - a.shared**2))

    def _one(self, x: FloatArray, seen: float, noise: float) -> None:
        gain = self.cov @ x
        total = gain @ x + noise
        self.mean += gain * ((seen - self.mean @ x) / total)[:, None]
        self.cov -= gain[:, :, None] * gain[:, None, :] / total[:, None, None]


def refreshes(
    games: Sequence[Mapping[str, Any]], lines: Sequence[c.Line]
) -> Iterator[tuple[list[Mapping[str, Any]], dict[str, float], list[Mapping[str, Any]]]]:
    """For each playing day: games finished since the last one, their line margins, and today's."""
    table = schedule(games)
    by_game: dict[str, list[c.Line]] = {}
    for line in lines:
        by_game.setdefault(line.game_id, []).append(line)
    by_day: dict[str, list[Mapping[str, Any]]] = {}
    for g in games:
        by_day.setdefault(g["game_date"], []).append(g)
    before: list[Mapping[str, Any]] = []
    for d in sorted(by_day):
        day = date.fromisoformat(d)
        eligible = c.eligible_lines(
            [x for g in before for x in by_game.get(g["game_id"], [])],
            table,
            target_day=day,
            refresh_at=refresh(day),
            tier="retrospective",
        )
        for g in before:
            final = table[g["game_id"]].final_at
            if final is None or final >= refresh(day):
                raise c.ContractError(f"{g['game_id']} was not final by the next refresh")
        yield before, {k: -v.home_spread for k, v in eligible.lines.items()}, by_day[d]
        before = by_day[d]


def correct(
    games: Sequence[Mapping[str, Any]], lines: Sequence[c.Line], arm: str, assume: Assumptions
) -> dict[str, tuple[float, float, int]]:
    """Each game's correction to v10, its standard deviation and the setting used.

    At the first refresh of each week the setting with the smallest squared error on every
    earlier game is chosen. The first 200 games use the smallest lean.
    """
    use_result, use_line = ARMS[arm]
    teams = sorted({g["home"] for g in games} | {g["away"] for g in games})
    bank = Bank(teams, GRID, assume)
    loss, count, chosen, week = np.zeros(len(GRID)), 0, START, -1
    guesses: dict[str, FloatArray] = {}
    out = {}
    for before, line_margin, today in refreshes(games, lines):
        for g in before:
            v10 = g["forecasts"][PURE_MODEL][0]
            miss, quote = g["margin"] - v10, line_margin.get(g["game_id"])
            loss += (miss - guesses.pop(g["game_id"])) ** 2
            count += 1
            bank.advance(g["ordinal"], g["season"])
            bank.roster(g)
            bank.learn(
                g,
                miss if use_result else None,
                quote - v10 if use_line and quote is not None else None,
            )
        now = (today[0]["ordinal"] - 1) // 7
        if now != week:
            week = now
            if count >= MIN_GAMES:
                chosen = int(np.argmin(loss))
        bank.advance(today[0]["ordinal"], today[0]["season"])
        for g in today:
            view = bank
            if assume.roster_reset and (g["home_new"] or g["away_new"]):
                view = _copy(bank)  # tonight's lineup is known, but the game is not yet played
                view.roster(g)
            mean, sd = view.predict(g)
            guesses[g["game_id"]] = mean
            out[g["game_id"]] = (float(mean[chosen]), float(sd[chosen]), chosen)
    return out


def _copy(bank: Bank) -> Bank:
    other = object.__new__(Bank)
    other.__dict__.update(bank.__dict__)
    other.mean, other.cov = bank.mean.copy(), bank.cov.copy()
    return other


def shifted(
    games: Sequence[Mapping[str, Any]], moves: Mapping[str, tuple[float, float, int]]
) -> dict[str, list[float]]:
    """v10 with each margin moved, and its probability moved by the same amount."""
    normal, out = NormalDist(), {}
    for g in games:
        margin, p = g["forecasts"][PURE_MODEL]
        q = normal.inv_cdf(min(max(p, 1e-6), 1 - 1e-6)) + moves[g["game_id"]][0] / 13.0
        out[g["game_id"]] = [margin + moves[g["game_id"]][0], normal.cdf(q)]
    return out


def compare(
    rows: Sequence[Mapping[str, Any]],
    fc: Mapping[str, Mapping[str, Sequence[float]]],
    pairs: Sequence[tuple[str, str]],
) -> dict[str, Any]:
    y = np.array([g["margin"] for g in rows])
    weeks = np.array([(g["ordinal"] - 1) // 7 for g in rows])
    v = {a: np.array([f[g["game_id"]] for g in rows]) for a, f in fc.items()}
    return {
        "games": len(rows),
        "arms": {a: metrics(x[:, 0], x[:, 1], y, None) for a, x in v.items()},
        "paired": {f"{a} - {b}": paired(v[a][:, 0], v[b][:, 0], y, weeks, None) for a, b in pairs},
    }


def run(
    games: Sequence[Mapping[str, Any]],
    lines: Sequence[c.Line],
    pure: c.PureSnapshot,
    root: Path,
) -> dict[str, Any]:
    games = [g for g in games if PURE_MODEL in g["forecasts"]]
    if {g["game_id"]: g for g in pure_rows(games)} != {k: dict(v) for k, v in pure.rows.items()}:
        raise c.ContractError("the export and the sealed Pure snapshot disagree")
    ids = {g["game_id"] for g in games}
    lines = [x for x in lines if x.game_id in ids]
    moves = {arm: correct(games, lines, arm, Assumptions()) for arm in ARMS}
    base = {g["game_id"]: list(g["forecasts"][PURE_MODEL]) for g in games}
    fc = {"v10": base} | {a: shifted(games, m) for a, m in moves.items()}
    pairs = [("joint", "results"), ("results", "v10"), ("market", "v10"), ("joint", "v10")]
    periods = {"deciding": DECIDING, "later": LATER} | {str(s): (s,) for s in (*DECIDING, *LATER)}
    rows = {p: [g for g in games if g["season"] in s] for p, s in periods.items()}
    rows = {p: r for p, r in rows.items() if r}
    checks = {}
    for name in ("deciding", "later"):
        checks[name] = {a: _calibration(rows[name], m) for a, m in moves.items()}
    groups = {
        "big_lineup_news": {g["game_id"] for g in games if abs(g["news"]) >= BIG_NEWS},
        "new_players": {g["game_id"] for g in games if max(g["home_new"], g["away_new"]) >= 0.1},
    }
    trials: dict[str, Any] = {}
    keep = np.random.default_rng(535).random(len(lines)) >= 0.2
    variants = {k: (lines, a) for k, a in SENSITIVITY.items()}
    variants["one_in_five_lines_missing"] = (
        [x for x, k in zip(lines, keep, strict=True) if k],
        Assumptions(),
    )
    with ProcessPoolExecutor(max_workers=4) as pool:
        results = pool.map(_variant, [(games, some, assume) for some, assume in variants.values()])
        for name, alt in zip(variants, results, strict=True):
            trials[name] = {
                p: compare(rows[p], {"v10": base} | alt, [("joint", "results"), ("joint", "v10")])
                for p in ("deciding", "later")
            }
    scores = {p: compare(r, fc, pairs) for p, r in rows.items()}
    end = date.fromisoformat(max(g["game_date"] for g in games)) + timedelta(days=1)
    table = schedule(games)
    whole = c.eligible_lines(
        lines, table, target_day=end, refresh_at=refresh(end), tier="retrospective"
    )
    code = sha256(b"".join((Path(__file__).parent / n).read_bytes() for n in CODE)).hexdigest()
    saved = [
        {"game_id": i, **{a: [*fc[a][i], m[i][1], m[i][2]] for a, m in moves.items()}}
        for i in sorted(ids)
    ]
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    _, digest = c.write_output(
        root, "forecasts.json", saved, eligible=whole, pure=pure, games=table, code_sha256=code
    )
    record = {
        "issue": 786,
        "contract": c.VERSION,
        "lineage": c.MARKET,
        "tier": "retrospective",
        "prospective_claim": False,
        "games_sha256": GAMES_SHA256,
        "pure_sha256": pure.sha256,
        "lines_sha256": whole.digest,
        "forecasts_sha256": digest,
        "code_sha256": code,
        "tests": {
            "lines_add_to_results": verdict(scores["deciding"], "joint", "results"),
            "joint_improves_v10": verdict(scores["deciding"], "joint", "v10"),
        },
        "scores": scores,
        "calibration": checks,
        "groups": {
            k: {p: compare(r, fc, pairs) for p in ("deciding", "later") if (r := [g for g in rows[p] if g["game_id"] in members])}  # noqa: E501
            for k, members in groups.items()
        },
        "sensitivity": trials,
        "weeks_on_setting": {a: _weeks(m, games) for a, m in moves.items()},
    }  # fmt: skip
    c._write_once(root / "results.json", json.dumps(record, indent=1, sort_keys=True).encode())
    return record


def _calibration(
    rows: Sequence[Mapping[str, Any]], moves: Mapping[str, tuple[float, float, int]]
) -> dict[str, float | None]:
    """Slope of v10's real miss on the correction: 1 is right-sized, 0 is useless."""
    move = np.array([moves[g["game_id"]][0] for g in rows])
    sd = np.array([moves[g["game_id"]][1] for g in rows])
    miss = np.array([g["margin"] - g["forecasts"][PURE_MODEL][0] for g in rows])
    total = np.sqrt(sd**2 + 13.0**2)
    centred = move - move.mean()
    spread = float(centred @ centred)
    return {
        "correction_sd": round(float(move.std()), 3),
        "slope": round(float(centred @ miss) / spread, 3) if spread > 1e-9 else None,
        "inside_80": round(float(np.mean(np.abs(miss - move) < 1.2816 * total)), 4),
        "inside_95": round(float(np.mean(np.abs(miss - move) < 1.96 * total)), 4),
    }


def _weeks(
    moves: Mapping[str, tuple[float, float, int]], games: Sequence[Mapping[str, Any]]
) -> dict[str, int]:
    """Weeks spent on each setting, one count per week."""
    chosen = {(g["ordinal"] - 1) // 7: moves[g["game_id"]][2] for g in games}
    used = Counter(chosen.values())
    return {"lean {} days {} taste {}".format(*GRID[k]): n for k, n in sorted(used.items())}


def _variant(
    job: tuple[Sequence[Mapping[str, Any]], Sequence[c.Line], Assumptions],
) -> dict[str, dict[str, list[float]]]:
    games, lines, assume = job
    return {a: shifted(games, correct(games, lines, a, assume)) for a in ("results", "joint")}


def verdict(scored: Mapping[str, Any], a: str, b: str) -> dict[str, Any]:
    """Passes if the RMSE interval is below zero and log loss is no worse, unrounded."""
    test = scored["paired"][f"{a} - {b}"]
    loss = scored["arms"][a]["log_loss"] - scored["arms"][b]["log_loss"]
    return {**test, "delta_log_loss": loss, "passes": bool(test["ci95"][1] < 0.0 and loss <= 0.0)}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("games", "pure", "data", "output"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    parser.add_argument("--pure-sha256", required=True)
    a = parser.parse_args(argv)
    games = load_games(a.games)
    pure = c.load_pure(a.pure, a.pure_sha256)
    lines, _ = importer.load_lines(a.data, {g["event_id"]: g["game_id"] for g in games})
    record = run(games, lines, pure, a.output)
    for name in ("deciding", "later"):
        print(name, json.dumps(record["scores"][name]), json.dumps(record["calibration"][name]))
    print(json.dumps(record["tests"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
