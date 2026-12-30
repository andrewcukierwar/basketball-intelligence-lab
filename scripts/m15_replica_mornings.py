"""Everybody's skills on the morning of each export file (#1047).

    python scripts/m15_replica_mornings.py SKILLS EXPORTS OUT

The rows of SKILLS stand before games, so a player whose season is over, or who is hurt, has none that
knows his last game. This adds a row without any observation for every player of the last 500 days on
the date of each file, and values the skills there with the engine and settings of his season. Rows
before games stay as they are. Of the files only the dates are read.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import Any

import m15_replica_matchups as matchups
import m15_skills_context as context
import m15_stage2 as first
import numpy as np
import pandas as pd

from bil.data.player_games import SHARES
from bil.models import skills_1031 as sk

EPOCH = pd.Timestamp("1990-01-01")
RECENT = 500  # days
ALL = (*first.ALL, *context.NEW, *matchups.STATS)


def season_of(day: int) -> int:
    d = EPOCH + pd.Timedelta(day, "D")
    return d.year + (d.month >= 9)


def extended(r: dict[str, np.ndarray], days: list[int]) -> dict[str, np.ndarray]:
    """The rows with an empty one for every recent player and day; ``base`` is the old position, or -1."""
    new = []
    for day in days:
        at = np.flatnonzero(r["day"] <= day)
        # Rows are in order of player and day, so the last one of each player is his latest
        last = at[np.r_[np.diff(r["player"][at]) != 0, True]]
        last = last[(r["day"][last] < day) & (r["day"][last] >= day - RECENT)]
        new.append(np.column_stack([last, np.full(len(last), day)]))
    rows = np.concatenate(new)
    old, day = rows[:, 0], rows[:, 1]
    out = {}
    for k, v in r.items():
        more = v[old].copy()
        if k[:2] in ("n_", "d_"):
            more[:] = np.nan
        elif k in ("m", "poss", "min_t30", "game", "home", "playoffs"):
            more[:] = 0
        elif k == "day":
            more = day.astype(v.dtype)
        elif k == "season":
            more = np.array([season_of(d) for d in day], dtype=v.dtype)
        elif k == "age":
            more = more + (day - r["day"][old]) / 365.25
        out[k] = np.concatenate([v, more])
    out["base"] = np.r_[np.arange(len(r["day"])), np.full(len(old), -1)]
    order = np.lexsort((out["day"], out["player"]))
    return {k: v[order] for k, v in out.items()}


def games_of(r: Any, use: np.ndarray | slice = slice(None)) -> sk.Games:
    return sk.Games(*(r[k][use] for k in ("player", "day", "season", "playoffs", "opponent", "poss", "age", "traits")))  # fmt: skip


def spread(v: np.ndarray, real: np.ndarray, fill: float) -> np.ndarray:
    """Values of the real rows among the empty ones."""
    out = np.full((len(real), *v.shape[1:]), fill)
    out[real] = v
    return out


def level(g: sk.Games, s: sk.Stat, lg: np.ndarray, more: sk.Games) -> np.ndarray:
    """The league of ``g`` on the mornings of ``more``: every earlier game and nothing else.

    A day with games has one level for all, that of a playoff on a day of one. Any other day has the
    level of the regular season.
    """
    out = np.full(len(more.day), np.nan)
    for day in np.unique(more.day):
        at = more.day == day
        if (g.day == day).any():
            out[at] = lg[g.day == day][0]
            continue
        use = np.flatnonzero(g.day < day)
        # One row without a game on the day itself; only days, seasons and playoffs matter here
        q = np.r_[use, use[-1]]
        one = replace(g, player=g.player[q], day=np.r_[g.day[use], day], season=np.r_[g.season[use], more.season[at][0]],
                      playoffs=np.r_[g.playoffs[use], False], opponent=g.opponent[q], possessions=g.possessions[q], age=g.age[q], traits=g.traits[q])  # fmt: skip
        out[at] = sk.league(one, sk.Stat(np.r_[s.n[use], np.nan], np.r_[s.d[use], np.nan], s.share))[-1]  # fmt: skip
    return out


def widened(p: sk.Prepared, share: bool, real: np.ndarray, every: sk.Games, lg: np.ndarray) -> sk.Prepared:  # fmt: skip
    """What was prepared from the real rows, with the empty ones among them."""
    change = sk.age_change(every.age, p.curve)
    now = np.nan_to_num(lg) + change if share else np.nan_to_num(lg) * np.exp(change)
    mean = sk.mean_of(every.traits, p.weights, share)
    now[real], mean[real] = p.now, p.mean
    return replace(p, n=spread(p.n, real, 0.0), e=spread(p.e, real, 0.0), now=now, mean=mean)


def standing(play: Any, when: int, day: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:  # fmt: skip
    """A replay that stands at ``day``, seen on the morning ``when``: rows, who has one, both sums.

    No game may lie between the two. The fade of the days between is undone or added.
    """
    spot = np.searchsorted(play.key, play.ids * 100_000 + when, side="right") - 1
    known = (spot >= 0) & (play.r["player"][spot] == play.ids)
    late = 2.0 ** ((day - when) / play.rapm.life)
    return spot, known, play.rapm.gram * late, play.rapm.right * late


def one(job: tuple[str, Path, Path]) -> str:
    stat, skills, out = job
    r = np.load(out / "rows.npz")
    real = r["base"] >= 0
    every, g = games_of(r), games_of(r, real)
    n, d = r[f"n_{stat}"], r[f"d_{stat}"]
    share = stat in SHARES or stat in context.NEW_SHARES or matchups.STATS.get(stat, False)
    s = sk.Stat(n[real], d[real], share)
    with np.load(skills / f"skill-{stat}.npz") as z:
        old, lg, opp = z["rate"], z["league"], z["opponent"]
    rate, league = spread(old, real, np.nan), spread(lg, real, np.nan)
    league[~real] = level(g, s, lg, games_of(r, ~real))
    for season in np.unique(every.season[~real]):
        p = sk.prepare(g, s, lg, opp, season)
        fit = sk.tune(g, s, lg, p, season)
        at, value, _ = sk.apply(every, sk.Stat(n, d, share), widened(p, share, real, every, league), fit, season)  # fmt: skip
        same = real[at]
        if not np.allclose(rate[at][same], value[same], equal_nan=True, rtol=1e-6):
            raise ValueError(f"{stat} of {season} is not what it was before games")
        rate[at[~same]] = value[~same]
    np.savez(out / f"skill-{stat}.npz", rate=rate, league=league, opponent=spread(opp, real, np.nan))  # fmt: skip
    return stat


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--workers", type=int, default=5)
    parser.add_argument("--table", type=Path, required=True, help="player-games, for matchups")
    parser.add_argument("--shots", type=Path, required=True, help="folder with shots.npy")
    for name in ("skills", "exports", "out"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    days = sorted((pd.Timestamp(f.stem[-10:]) - EPOCH).days for f in a.exports.glob("*/*.csv"))
    r, _ = context.loaded(a.skills, a.shots)
    for s in matchups.STATS:
        r[f"n_{s}"], r[f"d_{s}"] = matchups.counts(s, a.table, r)
    r = extended(r, days)
    np.savez(a.out / "rows.npz", **r)
    print(int((r["base"] < 0).sum()), "empty rows on", len(days), "mornings")
    with ProcessPoolExecutor(a.workers) as pool:
        print(list(pool.map(one, [(s, a.skills, a.out) for s in ALL])))


if __name__ == "__main__":
    main()
