"""The daily EPM replica: skills, prior and one possession regression for every date (#1047).

    python scripts/m15_epm_daily.py {exports,sums,skills,round,daily,score} SOURCES OUT

OUT holds what ``m15_epm_daily_inputs.py`` made. The exports teach how skills and prior are weighted
(ADR-0149); no rating made here reads one. ``round`` fits the prior and rates every week since 2011-12,
which gives the next round the strength of the opponents each player met: run it with --number 0, 1
and 2. ``daily`` rates every date of the exports, ``score`` compares. The season 2026-27 teaches
nothing and is the test. No market data and no real game margin of 2024-26 is scored.
"""

from __future__ import annotations

import argparse
import json
import pickle
from concurrent.futures import ProcessPoolExecutor
from functools import cached_property
from pathlib import Path
from typing import Any

import duckdb
import m15_epm_daily_inputs as inputs
import m15_epm_daily_wide as wide
import numpy as np
import pandas as pd

from bil.models import epm_daily as ed

HALF, SUMMER, PULL = 190.0, 66.5, (4700.0, 5000.0)
TAUGHT = range(2020, 2027)  # seasons whose exports teach; 2026-27 is the test
FOLDS = 5
SKILL_PULL = 3e-6  # ridge of the skills, per row of standardized inputs
STACK = ("p_pts_100", "p_tspct")  # skills read off the others in a second step
LISTED_PULL = 1e-6  # the prior's listed inputs go nearly free
# Ridges of its wide part: skills bent, their products, tonight, own counts, company
WIDE_PULL = {"curves": 0.03, "products": 1.0, "tonight": 0.03, "own": 0.003, "company": 0.003}
MEMORIES = {False: (150, 400, 1000, 2500, 6000, 20000), True: (25, 70, 180, 450, 1100, 3000)}
STATS = {
    "p_ftpct": ("ft_pct",), "p_fg3pct": ("three_pct",), "p_fg2pct": ("two_pct",),
    "p_fg2a_100": ("two_rate",), "p_fg3a_100": ("three_rate",), "p_fta_100": ("ft_rate",),
    "p_orb_100": ("oreb_rate",), "p_drb_100": ("dreb_rate",), "p_ast_100": ("assists",),
    "p_tov_100": ("turnovers",), "p_stl_100": ("steals",), "p_blk_100": ("blocks",),
    "p_pts_100": (), "p_tspct": (), "p_usg": (),
}  # fmt: skip
SHARES = ("p_ftpct", "p_fg3pct", "p_fg2pct", "p_tspct")
SHOTS = ("rim_rate", "rim_pct", "mid_rate", "mid_pct")
# Half-life, padding and a second, short half-life of each skill: days for shares, else possessions.
# Searched on the exports of 2019-20 to 2025-26
CLOCKS = {
    "p_ftpct": (4343, 15, 226), "p_fg3pct": (1314, 75, 484), "p_fg2pct": (342, 76, 60),
    "p_fg2a_100": (489, 52, 180), "p_fg3a_100": (530, 76, 128), "p_fta_100": (1267, 133, 235),
    "p_orb_100": (4688, 142, 139), "p_drb_100": (15038, 215, 640), "p_ast_100": (5692, 108, 99),
    "p_tov_100": (2504, 245, 656), "p_stl_100": (8858, 427, 805), "p_blk_100": (3800, 128, 324),
    "p_pts_100": (1101, 444, 618), "p_tspct": (653, 245, 21), "p_usg": (72, 76, 331),
}  # fmt: skip
LOWEST = {"p_ftpct": 0.3, "p_fg3pct": 0.15, "p_fg2pct": 0.3, "p_tspct": 0.35, "p_usg": 0.03}
CENTERS = {
    "ts": ("p_tspct", 0.56, 0.04), "pts": ("p_pts_100", 20, 6), "ast": ("p_ast_100", 4, 2.4),
    "orb": ("p_orb_100", 2.4, 1.5), "stl": ("p_stl_100", 1.4, 0.4), "blk": ("p_blk_100", 1, 0.75),
    "3a": ("p_fg3a_100", 7, 3.3), "3p": ("p_fg3pct", 0.35, 0.034), "2a": ("p_fg2a_100", 9, 3.9),
    "2p": ("p_fg2pct", 0.53, 0.05), "fta": ("p_fta_100", 4, 2), "age": ("age", 27, 4),
    "ht": ("t0", 0, 1),
}  # fmt: skip
# What each prior reads: "name@half-life/padding" for hidden stats, "a*b" for products
OFFENSE = (
    "p_pts_100", "p_ast_100", "p_tov_100", "p_tspct", "p_fg2a_100", "p_orb_100", "seen 100",
    "opponents' defense@4000/1000", "opponents' offense@4000/1000", "age", "ts*pts", "minutes 30",
    "teammates' offense@4000/3000", "guarded points@4000/3000", "midrange share@4000/3000",
    "ts*fta", "guarded height@4000/1000", "opponents' defense@4000/3000",
    "guarded points@1000/1000", "ts*ast", "ts*2a", "offensive box-outs@4000/3000",
    "guarded stars@4000/3000", "orb*fta", "guarded guard@4000/3000",
    "offensive rebounds won@1000/1000", "assisted shots@1000/300", "offensive chances@1000/1000",
    "t5", "rim tries@1000/300", "dead turnovers@1000/1000", "pull-up twos@1000/1000",
    "teammates' offense@4000/1000", "unassisted shots@4000/300", "ast*3p",
    "unassisted shots@4000/1000", "dead turnovers@4000/1000", "guarded center@4000/1000",
    "points on court@4000/300", "opponents' turnovers@4000/3000", "opponents' assists@4000/3000",
    "minutes 400", "2p*2p", "opponents' assists@1000/1000", "points on court@4000/1000",
)  # fmt: skip
DEFENSE = (
    "p_stl_100", "p_blk_100", "p_drb_100", "new 100", "rim made against@1000/1000",
    "guarded turnovers@4000/1000", "guarded fta@4000/1000", "guarded assists@1000/1000",
    "p_pts_100", "guarded points@4000/1000", "guarded assists@4000/3000",
    "opponents' defense@1000/1000", "rim share against@1000/1000", "new 1000",
    "guarded threes@1000/1000", "opponents' offense@4000/1000", "opponents' offense@4000/3000",
    "t6", "2a*age", "charges@4000/3000", "orb*stl", "rim made against@4000/1000",
    "turnovers against@1000/1000", "ht*ht", "fouls@1000/1000", "p_fta_100", "pts*pts", "p_orb_100",
    "offensive rebound chances@1000/1000", "t0", "offensive rebounds won@1000/1000",
    "guarded points@1000/300", "fouls off shots@4000/3000", "minutes 30", "blk*2a",
    "offensive fouls@4000/3000", "guarded turnovers@1000/300", "age", "twos against@1000/1000",
    "rim share against@4000/3000", "pts*fta", "fga against@4000/300",
    "defensive box-outs@1000/300", "guarded fga@4000/3000", "contested twos@1000/300",
    "rim tries against@4000/1000", "points against on court@4000/300", "points on court@4000/300",
    "3a*age", "t8", "offensive fouls@1000/300", "opponents' assists@4000/300",
)  # fmt: skip
RATED = ("opponents' defense", "opponents' offense", "teammates' offense", "opponents' assists",
         "opponents' turnovers", "points on court", "points against on court", "guarded points",
         "guarded stars")  # fmt: skip
# Game days whose possessions we lack: play-in tournaments and the finals of the in-season cup
ELSEWHERE = (
    "2020-08-15 2021-05-18 2021-05-19 2021-05-20 2021-05-21 2022-04-12 2022-04-13 2022-04-15 "
    "2023-04-11 2023-04-12 2023-04-14 2023-12-09 2024-04-16 2024-04-17 2024-04-19 2024-12-17 "
    "2025-04-15 2025-04-16 2025-04-18 2025-12-16 2026-04-14 2026-04-15 2026-04-17 2026-12-11"
).split()
UNKNOWN = {"oepm": -1.8, "depm": -0.4, "p_pts_100": 16.0, "p_ast_100": 3.5, "p_tov_100": 2.6}


def names(side: tuple[str, ...], number: int) -> list[str]:
    """The first round knows nobody's rating yet."""
    return [c for c in side if number > 0 or c.split("@")[0] not in RATED]


class Data:
    """Player-games, their running sums and the schedule, read from the folder as needed."""

    def __init__(self, src: dict[str, Any], out: Path):
        self.src, self.out = src, out
        self.pulls = np.empty(0)  # ridges of the wide inputs last made
        self.t = inputs.Table(src["rows"])
        self.g = self.t.games
        two, three, ft = (self.t.n(f"n_{k}_pct") for k in ("two", "three", "ft"))
        tries = self.t.n("n_two_rate") + self.t.n("n_three_rate") + 0.44 * self.t.n("n_ft_rate")
        points = 2 * two + 3 * three + ft
        # Usage is a share of the team's plays, of which a possession can hold several
        team = np.unique(self.t.r["game"].astype(np.int64) * 2 + (self.t.r["home"] > 0), return_inverse=True)[1]  # fmt: skip
        own = tries + self.t.n("n_turnovers")
        plays = np.bincount(team, own) / np.maximum(np.bincount(team, self.t.off) / 5, 1)
        made = {"p_pts_100": (points, self.t.off), "p_tspct": (points / 2, tries),
                "p_usg": (own, self.t.off * plays[team])}  # fmt: skip
        self.stat = {}
        for s, name in STATS.items():
            n, d = made[s] if s in made else (self.t.n(f"n_{name[0]}"), self.t.n(f"d_{name[0]}"))
            self.stat[s] = (n, d, 100 if s.endswith("_100") else 1)
        r = self.t.r
        # Fixed numbers of the league come from the five seasons before the first export
        self.before = (r["season"] >= TAUGHT[0] - 5) & (r["season"] < TAUGHT[0])
        self.league = {s: n[self.before].sum() / d[self.before].sum() for s, (n, d, _) in self.stat.items()}  # fmt: skip
        self.shots = np.column_stack([self.t.n(f"{k}_{s}") for s in SHOTS for k in "nd"])
        self.order = np.argsort(r["day"], kind="stable")
        self.days = r["day"][self.order]
        team = pd.DataFrame({k: r[k] for k in ("season", "team", "day", "home", "opponent", "playoffs")})  # fmt: skip
        s = team.groupby(["season", "team", "day"]).first().reset_index()
        s["number"] = s.groupby(["season", "team"]).cumcount() + 1
        self.schedule = {int(str(k)): q for k, q in s.groupby("team")}
        self.opening = s[~s.playoffs].groupby("season").day.min()

    @cached_property
    def people(self) -> pd.DataFrame:
        """Size, position and draft of everyone ever listed, birthday as a day and first season."""
        with np.load(self.src["rows"]) as z:
            d = pd.DataFrame(z["traits"], columns=[f"t{i}" for i in range(12)])
            d["player"], d["born"] = z["player"], z["day"] - z["age"] * 365.25
            # t9 holds the seasons since the first, ten at most, before each row's season
            past = np.round(np.exp(d.t9 + 1.5) - 1)
            d["first"] = (z["season"] - past).groupby(d.player).transform("min")
        return d.drop_duplicates("player", keep="last").set_index("player")

    @cached_property
    def allowed(self) -> dict[int, tuple[np.ndarray, np.ndarray, np.ndarray]]:
        """What each team gave up, day by day, in every skill."""
        d = pd.DataFrame({"team": self.t.r["opponent"], "day": self.t.r["day"]})
        for i, (n, of, _) in enumerate(self.stat.values()):
            d[f"n{i}"], d[f"d{i}"] = n, of
        q = d.groupby(["team", "day"]).sum()
        k = range(len(STATS))
        return {int(str(o)): (x.index.get_level_values(1).to_numpy(), x[[f"n{i}" for i in k]].to_numpy(),
                x[[f"d{i}" for i in k]].to_numpy()) for o, x in q.groupby(level=0)}  # fmt: skip

    def season_of(self, day: np.ndarray) -> np.ndarray:
        """The season under way, or the last one in summer."""
        at = np.searchsorted(self.opening.to_numpy(), day, side="right") - 1
        out: np.ndarray = self.opening.index.to_numpy()[at]
        return out

    def sums(self, name: str) -> np.ndarray:
        if name not in self.__dict__.setdefault("_sums", {}):
            self._sums[name] = np.load(self.out / f"sum-{name}.npy", mmap_mode="r")
        out: np.ndarray = self._sums[name]
        return out

    def write(self, name: str, x: np.ndarray, half: float, days: bool = False) -> None:
        np.save(self.out / f"sum-{name}.npy", self.g.running(x, half, days).astype(np.float32))

    def league_rates(self, x: np.ndarray, days: np.ndarray) -> np.ndarray:
        """Made over possible across the league in the 365 days before each date."""
        total = np.vstack([np.zeros(x.shape[1]), np.cumsum(x[self.order], 0, dtype=float)])
        a, b = np.searchsorted(self.days, days - 365), np.searchsorted(self.days, days)
        d = total[b] - total[a]
        rate: np.ndarray = d[:, ::2] / np.maximum(d[:, 1::2], 1e-9)
        return rate


def build_sums(data: Data) -> None:
    pair = np.column_stack([c for s in data.stat.values() for c in s[:2]])
    both = np.column_stack([pair, data.shots])
    for half in (800, 3000):
        data.write(f"skill-{half}", both, half)
    for k, at in (("own", 0), ("short", 2)):
        for i, s in enumerate(STATS):
            data.write(f"{k}-{s}", pair[:, 2 * i : 2 * i + 2], CLOCKS[s][at], s in SHARES)
    for half in (120, 1500):
        for i, s in enumerate(STATS):
            if s in SHARES:
                data.write(f"days{half}-{s}", pair[:, 2 * i : 2 * i + 2], half, True)
    r = data.t.r
    allowed = met(data, r["opponent"], r["day"])
    usual = data.league_rates(pair, r["day"])
    for i, (s, (n, of, unit)) in enumerate(data.stat.items()):
        x = np.column_stack([n, of, of * allowed[:, i] / unit, of * (r["home"] - 0.5),
                             of * usual[:, i], of * r["playoffs"]])  # fmt: skip
        z = [data.g.running(x, h, d).astype(np.float32) for d, hs in MEMORIES.items() for h in hs]
        np.save(data.out / f"sum-memory-{s}.npy", np.hstack(z))
    time = np.column_stack([data.t.r["m"], np.ones(len(data.g.key))])
    data.write("minutes-30", time, 30, True)
    data.write("minutes-400", time, 400, True)
    data.write("seen", data.t.off, 1e12)
    x = np.load(data.out / "counts.npy")
    for half in (1000, 4000):
        data.write(f"hidden-{half}", x, half)
    np.save(data.out / "league-hidden.npy", hidden_league(data, x))
    wide.save(data, "own", wide.own_counts(data))


def hidden_league(data: Data, x: np.ndarray) -> np.ndarray:
    """By day since 1990: the league's rate of the year before, and what a possession holds."""
    span = np.arange(int(data.days[-1]) + 30)
    rate = data.league_rates(x, span)
    of, dfn = x[data.before, 1::2].astype(float), data.t.dfn[data.before]
    per = np.array([c.sum() / dfn[c > 0].sum() for c in of.T])
    return np.stack([rate, np.broadcast_to(per, rate.shape)])


def next_game(data: Data, ids: np.ndarray, day: int) -> tuple[np.ndarray, ...]:
    """Venue, opponent, number and second-night-in-a-row of the next game of the team each player last played for."""
    at = data.g.last(ids, day)
    home, opponent, number = np.full(len(ids), 0.5), np.full(len(ids), -1), np.full(len(ids), 41.0)
    again = np.zeros(len(ids))
    r = data.t.r
    for i in np.flatnonzero((at >= 0) & (day - r["day"][np.maximum(at, 0)] < 200)):
        s = data.schedule[int(r["team"][at[i]])]
        d = s.day.to_numpy()
        j = int(np.searchsorted(d, day))
        if j < len(d) and d[j] - day <= 10:
            home[i], opponent[i] = s.home.iat[j], s.opponent.iat[j]
            number[i] = min(s.number.iat[j], 82)
            again[i] = j > 0 and d[j] - d[j - 1] == 1
    return home, opponent, number, again


def met(data: Data, opponent: np.ndarray, day: np.ndarray, half: float = 120.0) -> np.ndarray:
    """What the next opponent gives up in each skill, against the league."""
    league = np.array(list(data.league.values()))
    unit = np.array([s[2] for s in data.stat.values()])
    pairs, at = np.unique(np.column_stack([opponent, day]), axis=0, return_inverse=True)
    out = np.zeros((len(pairs), len(STATS)))
    for i, (o, t) in enumerate(pairs):
        if o not in data.allowed:
            continue
        d, n, of = data.allowed[o]
        k = (d < t) & (d > t - 700)
        if k.sum() >= 3:
            w = 2.0 ** (-(t - d[k]) / half)
            pad = of[k].mean(0) * 8
            out[i] = unit * ((w @ n[k] + pad * league) / (w @ of[k] + pad) - league)
    done: np.ndarray = out[at.ravel()]
    return done


def person(data: Data, ids: np.ndarray, day: np.ndarray, home: np.ndarray, opponent: np.ndarray,
           number: np.ndarray, again: np.ndarray) -> dict[str, np.ndarray]:  # fmt: skip
    """Everything a skill's model reads that is not the skill's own record."""
    at = data.g.last(ids, day)
    p = data.people.reindex(ids)
    v = {f"t{i}": p[f"t{i}"].fillna(0).to_numpy() for i in range(12)}
    since = np.clip(data.season_of(day) - p["first"].to_numpy(), 0, 10)
    since = np.nan_to_num(since)
    v |= {"t7": since == 0, "t8": since == 1, "t9": np.log1p(since) - 1.5}
    v["age"] = np.nan_to_num((day - p.born.to_numpy()) / 365.25, nan=25.0)
    v |= {"at": at, "day": day, "home": home - 0.5, "number": (number - 41) / 41, "again": again}
    v["gap"] = (day - data.g.day[np.maximum(at, 0)]).astype(float)
    v["seen"] = ed.taken(data.sums("seen"), at)[:, 0]
    for half in (30, 400):
        s = ed.taken(data.sums(f"minutes-{half}"), at) * 2.0 ** (-v["gap"] / half)[:, None]
        v[f"minutes {half}"] = (s[:, 0] + 24) / (s[:, 1] + 2)
    for half in (800, 3000):
        z = ed.taken(data.sums(f"skill-{half}"), at)
        for i, s in enumerate(STATS):
            k = 30 if s in SHARES else 150
            v[f"{s} {half}"] = data.stat[s][2] * (z[:, 2 * i] + k * data.league[s]) / (z[:, 2 * i + 1] + k)  # fmt: skip
    for j, s in enumerate(SHOTS):
        n, d = data.shots[data.before, 2 * j].sum(), data.shots[data.before, 2 * j + 1].sum()
        k = 30 if s.endswith("pct") else 200
        i = 2 * (len(STATS) + j)
        v[s] = (z[:, i] + k * n / d) / (z[:, i + 1] + k)
    a = met(data, opponent, day)
    return v | {f"{s} allowed": a[:, i] for i, s in enumerate(STATS)}


def terms(data: Data, s: str, v: dict[str, np.ndarray]) -> np.ndarray:
    """The columns of one skill's model. The less a player has done, the more the rest speaks."""
    half, pad, short = CLOCKS[s]
    unit, lg = data.stat[s][2], data.stat[s][2] * data.league[s]
    share = s in SHARES
    fade = (lambda h: 2.0 ** (-v["gap"] / h)[:, None]) if share else (lambda h: 1.0)
    z = ed.taken(data.sums(f"own-{s}"), v["at"]) * fade(half)
    q = ed.taken(data.sums(f"short-{s}"), v["at"]) * fade(short)
    k = pad / (z[:, 1] + pad)
    own = unit * z[:, 0] / (z[:, 1] + pad)
    rate = own + k * lg
    age, seen, mp = v["age"] - 27, np.log(v["seen"] + 200), v["minutes 30"]
    c = [own, k, unit * (q[:, 0] - q[:, 1] * rate / unit) / (q[:, 1] + pad), age, age**2 / 10,
         k * age, k * age**2 / 10, k * v["home"], v["home"], v["number"] * k, (rate - lg) * age,
         (rate - lg) ** 2, k**2, v[f"{s} allowed"], k * v[f"{s} allowed"], mp, k * mp, seen,
         k * seen, (rate - lg) * seen, v[f"{s} 800"], v["again"]]  # fmt: skip
    c += [k * v[f"t{i}"] for i in (0, 2, 3, 4, 5, 6, 7, 8, 9)]
    for o in STATS:
        c += [v[f"{o} 3000"], k * v[f"{o} 3000"], k * v[f"{o} 800"]]
    c += [v[k_] for k_ in SHOTS]
    if share:
        for h in (120, 1500):
            w = ed.taken(data.sums(f"days{h}-{s}"), v["at"]) * fade(h)
            c.append((w[:, 0] + 20 * data.league[s]) / (w[:, 1] + 20))
    past = memories(data, s, v)
    c += list(past.T)
    c += [v[f"{o} 800"] for o in STATS if o != s]
    c += [v[f"t{i}"] for i in range(10)]
    c += [v["minutes 400"], np.log(mp + 1), v["age"] ** 3 / 1e3, v["home"] * past[:, 1],
          v["number"], v["home"] * v["age"], k * v["home"] * v["t0"],
          v[f"{s} allowed"] * past[:, 1], v[f"{s} allowed"] * mp]  # fmt: skip
    for o in STATS:
        if o != s:
            c += [v[f"{o} allowed"], k * v[f"{o} allowed"]]
    # How far back a skill looks depends on how much there is to see, on age and on time away
    each = past.reshape(len(past), -1, 6)
    rates, record = each[:, :, 0], each[:, :, :3].reshape(len(past), -1)
    for by in ((seen - 8) / 2, age / 4, 500 / (v["seen"] + 500), np.minimum(v["gap"], 400) / 100):
        c += list((record * by[:, None]).T)
    c += [*(rates**2).T, *(rates * mp[:, None]).T]
    return np.column_stack(c)


def memories(data: Data, s: str, v: dict[str, np.ndarray]) -> np.ndarray:
    """A skill's record at twelve memories, with the opponents, venues and playoffs it came from."""
    n, of, unit = data.stat[s]
    game = float(np.median(of[data.before & (of > 0)]))
    kept = ed.taken(data.sums(f"memory-{s}"), v["at"])
    c, i = [], 0
    for days, halves in MEMORIES.items():
        for h in halves:
            z = kept[:, i : i + 6] * (2.0 ** (-v["gap"] / h)[:, None] if days else 1.0)
            i += 6
            c += [unit * (z[:, 0] - z[:, 4]) / (z[:, 1] + p * game) for p in (4, 20)]
            d = z[:, 1] + 8 * game
            c += [unit * z[:, 2] / d, z[:, 3] / d, z[:, 5] / d, 8 * game / d]
    return np.column_stack(c)


def season_terms(data: Data, s: str, day: np.ndarray) -> np.ndarray:
    """What moves a skill for everybody: the league's own numbers and the time of the season."""
    n, of, unit = data.stat[s]
    total = [np.r_[0, np.cumsum(x[data.order])] for x in (n, of)]
    b = np.searchsorted(data.days, day)

    def rate(back: int) -> np.ndarray:
        a = np.searchsorted(data.days, day - back)
        return unit * (total[0][b] - total[0][a]) / np.maximum(total[1][b] - total[1][a], 1)

    start = data.opening.to_numpy()
    into = day - start[np.searchsorted(start, day, side="right") - 1]
    year, w = rate(400), np.minimum(into, 60) / 60
    return np.column_stack([year, rate(800), (rate(60) - year) * w, (rate(150) - year) * w,
                            np.exp(-into / 10), np.exp(-into / 40), into / 100, (into / 100) ** 2])  # fmt: skip


def ridge(x: np.ndarray, y: np.ndarray, small: float, w: np.ndarray) -> np.ndarray:
    scale = x.std(0) + 1e-9
    z = x / scale
    a = (z * w[:, None]).T @ z
    a[np.diag_indices(len(a))] += small * w.sum()
    out: np.ndarray = np.linalg.solve(a, (z * w[:, None]).T @ y) / scale
    return out


def within(x: np.ndarray, of: np.ndarray, w: np.ndarray) -> np.ndarray:
    """What is left of each column after its date's weighted mean."""
    total = np.bincount(of, w)
    mean = np.column_stack([np.bincount(of, c * w) for c in x.T]) / total[:, None]
    out: np.ndarray = x - mean[of]
    return out


def robust(x: np.ndarray, y: np.ndarray, of: np.ndarray, w: np.ndarray, fold: np.ndarray) -> tuple[np.ndarray, np.ndarray]:  # fmt: skip
    """Weights of a skill's inputs within dates, and what they say of players left out.

    A few players back from years away are listed with wild rates. The second pass lets a miss count
    only up to one and a half times the usual one."""
    held, miss = w, np.zeros(len(y))
    for _ in range(2):
        zx, zy = within(x, of, held), within(y[:, None], of, held)[:, 0]
        for f in range(FOLDS):
            k = fold == f
            miss[k] = zy[k] - zx[k] @ ridge(zx[~k], zy[~k], SKILL_PULL, held[~k])
        b = ridge(zx, zy, SKILL_PULL, held)
        usual = 1.5 * np.sqrt(np.average(miss**2, weights=w))
        held = w * np.minimum(1, usual / np.maximum(np.abs(miss), 1e-9))
    return b, y - miss


def shooting(f: dict[str, np.ndarray]) -> np.ndarray:
    """True shooting as the other skills have it."""
    two, three, ft = f["p_fg2a_100"], f["p_fg3a_100"], f["p_fta_100"]
    points = 2 * two * f["p_fg2pct"] + 3 * three * f["p_fg3pct"] + ft * f["p_ftpct"]
    out: np.ndarray = points / 2 / np.maximum(two + three + 0.44 * ft, 3)
    return out


def load_exports(data: Data) -> pd.DataFrame:
    """The exports with the date each was made: a date without games repeats the last one with some."""
    e = pd.read_parquet(data.out / "exports.parquet")
    other = (pd.to_datetime(list(ELSEWHERE)) - pd.Timestamp("1990-01-01")).days
    days = np.unique(np.r_[data.days, other, data.days[-1] + 1])
    e["run"] = days[np.searchsorted(days, e.day, side="right") - 1]
    return e


def read_exports(data: Data) -> None:
    """One table of the season folders; what is set aside in other folders stays there."""
    parts = []
    for f in sorted(Path(data.src["exports"]).glob("*/epm_expected_*.csv")):
        if f.parent.name[:2] == "20" or f.parent.name == "live-version":
            parts.append(pd.read_csv(f).drop(columns=["name", "team"]).assign(date=f.stem[-10:]))
    d = pd.concat(parts, ignore_index=True)
    d["day"] = (pd.to_datetime(d.pop("date")) - pd.Timestamp("1990-01-01")).dt.days
    d["nba_id"] = d.nba_id.astype(np.int64)
    if d.duplicated(["nba_id", "day"]).any():
        raise ValueError("a player is exported twice for a date")
    d.sort_values(["day", "nba_id"]).to_parquet(data.out / "exports.parquet", index=False)
    print(len(d), "rows of", d.day.nunique(), "dates;", d.groupby("season").day.nunique().to_dict())


def fit_skills(data: Data, every: int = 11) -> None:
    e = load_exports(data)
    e = e[e.season.isin(TAUGHT)]
    ids, day = e.nba_id.to_numpy(), e.day.to_numpy()
    key = np.unique(data.t.r["team"].astype(np.int64) * 100_000 + data.t.r["day"])
    r = data.t.r
    at = data.g.last(ids, day)
    # Skills change with a team's game: only rows of game days teach, one in ``every``
    plays = (at >= 0) & np.isin(r["team"][np.maximum(at, 0)] * 100_000 + day, key)
    e = e[plays].iloc[::every]
    parts = [
        next_game(data, q.nba_id.to_numpy(), int(str(d))) for d, q in e.groupby("day", sort=True)
    ]
    v = person(data, e.nba_id.to_numpy(), e.day.to_numpy(), *(np.concatenate(p) for p in zip(*parts, strict=True)))  # fmt: skip
    dates, of = np.unique(e.day.to_numpy(), return_inverse=True)
    n = np.bincount(of)
    fold, w = e.nba_id.to_numpy() % FOLDS, np.sqrt(e.p_mpg.to_numpy())
    model: dict[str, Any] = {}
    first: dict[str, np.ndarray] = {}

    def learn(s: str, x: np.ndarray) -> np.ndarray:
        """Fits one skill; returns what it says of players left out."""
        y = e[s].to_numpy()
        b, left_out = robust(x, y, of, w, fold)
        level = np.bincount(of, y - x @ b) / n
        z = season_terms(data, s, dates)
        a = ridge(z - z.mean(0), level - level.mean(), 0.002, np.ones(len(z)))
        model[s] = {"b": b, "season": a, "center": z.mean(0), "level": level.mean()}
        zy = within(y[:, None], of, w)[:, 0]
        miss = within((y - left_out)[:, None], of, w)[:, 0]
        print(f"{s:11s} spread {zy.std():.4f} miss, players held out {miss.std():.4f} r {np.corrcoef(zy, zy - miss)[0, 1]:.4f}", flush=True)  # fmt: skip
        return left_out

    for s in STATS:
        first[s] = learn(s, terms(data, s, v))
    x = np.column_stack([*first.values(), shooting(first)])
    alone = {s: model[s] for s in STACK}
    for s in STACK:
        first[s] = learn(s, x)
    model = {"first": model | alone, "second": {s: model[s] for s in STACK}}
    z = np.column_stack([first[k] for k in STATS] + [v["age"], np.log(v["seen"] + 200), v["minutes 30"]])  # fmt: skip
    np.savez(data.out / "bends.npz", mean=z.mean(0), std=z.std(0))
    (data.out / "skills.pkl").write_bytes(pickle.dumps(model))


def skills_at(
    data: Data, ids: np.ndarray, day: int, model: dict[str, Any]
) -> dict[str, np.ndarray]:
    """Skills of a date from box scores before it, with who they are and how much was seen."""
    days = np.full(len(ids), day)
    v = person(data, ids, days, *next_game(data, ids, day))
    f = {
        k: v[k] for k in ("age", "seen", "minutes 30", "minutes 400", *(f"t{i}" for i in range(12)))
    }

    def say(s: str, m: dict[str, Any], x: np.ndarray) -> np.ndarray:
        level = m["level"] + (season_terms(data, s, np.array([day]))[0] - m["center"]) @ m["season"]
        out: np.ndarray = np.maximum(x @ m["b"] + level, LOWEST.get(s, 0))
        return out

    for s, m in model["first"].items():
        f[s] = say(s, m, terms(data, s, v))
    x = np.column_stack([*(f[s] for s in STATS), shooting(f)])
    for s, m in model["second"].items():
        f[s] = say(s, m, x)
    tonight = np.column_stack([v["home"], v["again"], v["number"], *(v[f"{s} allowed"] for s in STATS)])  # fmt: skip
    away = np.column_stack([np.minimum(v["gap"], 200) / 50, np.log1p(v["gap"])])
    fades = [k / (v["seen"] + k) for k in (500, 5000)]
    f["tonight"] = np.hstack([tonight, *(tonight * q[:, None] for q in fades), away])
    f["at"] = v["at"]
    return f


def prior_inputs(data: Data, f: dict[str, np.ndarray], day: int, want: list[str]) -> np.ndarray:
    hidden = json.loads((data.out / "counts.json").read_text())
    rated = [f"rated-{h}" for h in (1000, 4000)]
    z = {k: ed.taken(data.sums(k), f["at"]) for k in ("hidden-1000", "hidden-4000", *(rated if any(c.split("@")[0] in RATED for c in want) else []))}  # fmt: skip
    if "_league" not in data.__dict__:
        data._league = {"hidden": np.load(data.out / "league-hidden.npy", mmap_mode="r")}
    if "rated-1000" in z and "rated" not in data._league:
        data._league["rated"] = np.load(data.out / "league-rated.npy", mmap_mode="r")
    if "skills" not in data._league:
        pair = np.column_stack([c for s in data.stat.values() for c in s[:2]])
        unit = np.array([s[2] for s in data.stat.values()])
        data._league["skills"] = unit * data.league_rates(pair, np.arange(int(data.days[-1]) + 30))
    usual = dict(zip(STATS, data._league["skills"][day], strict=True))
    std = {k: (f[c] - m) / s for k, (c, m, s) in CENTERS.items()}
    out = []
    for c in want:
        if "@" in c:
            name, clock = c.split("@")
            half, pad = clock.split("/")
            kind, i = ("rated", RATED.index(name)) if name in RATED else ("hidden", hidden.index(name))  # fmt: skip
            s = z[f"{kind}-{half}"]
            rate, per = data._league[kind][:, day, i]
            out.append(ed.padded(s[:, 2 * i], s[:, 2 * i + 1], rate, float(pad) * per))
        elif "*" in c:
            a, b = c.split("*")
            out.append((std[a] * std[b]).clip(-8, 8))
        elif c.startswith(("seen ", "new ")):
            k = float(c.split()[1])
            out.append(np.log(f["seen"] + k) if c[0] == "s" else k / (f["seen"] + k))
        else:
            out.append(f[c] - usual.get(c, 0.0))
    return np.column_stack(out)


def wide_inputs(data: Data, f: dict[str, np.ndarray], day: int, number: int) -> np.ndarray:
    """Bent skills and every count we hold; from the second round on, the company kept as well."""
    with np.load(data.out / "bends.npz") as b:
        z = np.column_stack([f[k] for k in STATS] + [f["age"], np.log(f["seen"] + 200), f["minutes 30"]])  # fmt: skip
        z = (z - b["mean"]) / b["std"]
    parts = wide.curves(z, f["seen"], [f[f"t{i}"] for i in range(10)]) | {"tonight": f["tonight"]}
    parts |= {g: wide.read(data, g, f["at"], day) for g in (("own", "company") if number else ("own",))}  # fmt: skip
    data.pulls = np.concatenate([np.full(x.shape[1], WIDE_PULL[k]) for k, x in parts.items()])
    return np.hstack(list(parts.values()))


def all_inputs(
    data: Data, f: dict[str, np.ndarray], day: int, number: int
) -> tuple[np.ndarray, ...]:
    """What the offensive and the defensive prior read: the wide part first, then the listed one."""
    both = wide_inputs(data, f, day, number)
    x = prior_inputs(data, f, day, names(OFFENSE, number) + names(DEFENSE, number))
    k = len(names(OFFENSE, number))
    return np.hstack([both, x[:, :k]]), np.hstack([both, x[:, k:]])


def window(data: Data, season: int, dates: list[int]) -> tuple[np.ndarray, Any]:
    ids = np.load(data.out / "ids.npy")
    past = range(max(inputs.FIRST, season - 8), season + 1)
    days = {y: pickle.loads((data.out / f"days-{y}.pkl").read_bytes()) for y in past}
    who, steps = ed.walk(days, dates, season, len(ids), HALF, SUMMER)
    return ids[who], steps


def opening(data: Data, day: int) -> float:
    """EPM's levels start each season elsewhere and drift back; this is how much of it is left."""
    start = data.opening.to_numpy()
    return float(2.0 ** (-(day - start[np.searchsorted(start, day, side="right") - 1]) / 25))


def design(job: tuple[dict[str, Any], Path, int, int, list[int]]) -> None:
    """A season's part of the prior's fit: inputs as they arrive in the ratings of some dates."""
    src, out, number, season, dates = job
    data = Data(src, out)
    model = pickle.loads((out / "skills.pkl").read_bytes())
    e = load_exports(data)
    who, steps = window(data, season, dates)
    parts: dict[str, list[np.ndarray]] = {}
    level = np.zeros(len(TAUGHT) + 1)
    level[season - TAUGHT[0]] = 1
    for day, g, right in steps:
        q = e[e.day == day].set_index("nba_id")
        seen = np.flatnonzero(np.isin(who, q.index))
        q = q.loc[who[seen]]
        share, rest = ed.pulls(g, right, seen, PULL)
        level[-1] = opening(data, day)
        f = skills_at(data, who, day, model)
        a, b = (np.column_stack([p, np.tile(level, (len(p), 1))]) for p in all_inputs(data, f, day, number))  # fmt: skip
        n, k = len(who), len(seen)
        row = {"oo": share[:k, :n] @ a, "od": share[:k, n:] @ b, "dd": share[k:, n:] @ b,
               "do": share[k:, :n] @ a, "yo": q.oepm.to_numpy() - rest[:k],
               "yd": q.depm.to_numpy() - rest[k:], "to": q.oepm.to_numpy(), "td": q.depm.to_numpy(),
               "minutes": q.p_mpg.to_numpy(), "player": who[seen]}  # fmt: skip
        for name, value in row.items():
            parts.setdefault(name, []).append(
                value.astype(np.float32) if value.ndim == 2 else value
            )
    np.save(out / f"design-{season}-pulls.npy", data.pulls)
    for name, value in parts.items():
        np.save(out / f"design-{season}-{name}.npy", np.concatenate(value))


def said(miss: np.ndarray, truth: np.ndarray, w: np.ndarray) -> str:
    m = np.average(miss**2, weights=w)
    v = np.average((truth - np.average(truth, weights=w)) ** 2, weights=w)
    return f"miss {m**0.5:.3f} fit {(1 - m / v) ** 0.5:.4f}"


def fit_round(data: Data, number: int, workers: int) -> None:
    e = load_exports(data)
    jobs = []
    for y in TAUGHT:
        dates = np.unique(e.run[(e.season == y) & (e.run == e.day)])
        jobs.append((data.src, data.out, number, y, dates[10::16].tolist()))
    with ProcessPoolExecutor(workers) as pool:
        list(pool.map(design, jobs))

    def part(y: int, name: str) -> np.ndarray:
        x: np.ndarray = np.load(data.out / f"design-{y}-{name}.npy")
        return x.astype(float)

    folds = {y: (part(y, "player").astype(np.int64) * 7919) % FOLDS for y in TAUGHT}
    sums: dict[tuple[str, int], ed.Equations] = {}
    for y in TAUGHT:
        w = np.sqrt(part(y, "minutes"))
        for side, own, other in (("o", "oo", "od"), ("d", "dd", "do")):
            x, z, left = part(y, own), part(y, other), part(y, f"y{side}")
            for f in range(FOLDS):
                k = folds[y] == f
                q = ed.equations(ed.Side(x[k], z[k], left[k]), w[k])
                sums[side, f] = sums[side, f] + q if (side, f) in sums else q
    total = {side: sum((sums[side, f] for f in range(1, FOLDS)), sums[side, 0]) for side in "od"}
    listed = [len(names(c, number)) + len(TAUGHT) + 1 for c in (OFFENSE, DEFENSE)]
    held = [np.r_[part(TAUGHT[0], "pulls"), np.full(n, LISTED_PULL)] for n in listed]
    pull = (held[0], held[1])
    weights = [ed.fit_prior(total["o"], total["d"], pull)]
    weights += [ed.fit_prior(total["o"] - sums["o", f], total["d"] - sums["d", f], pull) for f in range(FOLDS)]  # fmt: skip
    miss: dict[str, list[np.ndarray]] = {"o": [], "d": []}
    for y in TAUGHT:
        for i, side, own, other in ((0, "o", "oo", "od"), (1, "d", "dd", "do")):
            x, z, left = part(y, own), part(y, other), part(y, f"y{side}")
            for f in range(FOLDS):
                k = folds[y] == f
                left[k] -= x[k] @ weights[1 + f][i] + z[k] @ weights[1 + f][1 - i]
            miss[side].append(left)
    o, d = np.concatenate(miss["o"]), np.concatenate(miss["d"])
    to, td, w = (
        np.concatenate([part(y, name) for y in TAUGHT]) for name in ("to", "td", "minutes")
    )
    print(f"round {number}, players held out: O {said(o, to, w)} | D {said(d, td, w)} | total {said(o + d, to + td, w)}", flush=True)  # fmt: skip
    k = len(TAUGHT) + 1
    for side, w in zip("OD", weights[0], strict=True):
        print("levels", side, w[-k:].round(2))
    (data.out / f"prior-{number}.pkl").write_bytes(pickle.dumps(weights))


def prior(data: Data, f: dict[str, np.ndarray], day: int, season: int, number: int,
          weights: list[Any]) -> np.ndarray:  # fmt: skip
    """Priors of both sides under each fit. A season that taught nothing has the last one's level."""
    level = int(np.clip(season - TAUGHT[0], 0, len(TAUGHT) - 1))
    k, start = len(TAUGHT) + 1, opening(data, day)
    parts = all_inputs(data, f, day, number)
    return np.stack([np.column_stack([p @ w[:-k] + w[-k:][level] + start * w[-1] for p, w in zip(parts, both, strict=True)]) for both in weights], 2)  # fmt: skip


def rate_weeks(job: tuple[dict[str, Any], Path, int, int]) -> pd.DataFrame:
    src, out, number, season = job
    data = Data(src, out)
    model = pickle.loads((out / "skills.pkl").read_bytes())
    weights = pickle.loads((out / f"prior-{number}.pkl").read_bytes())[:1]
    r = data.t.r
    dates = np.unique(r["day"][r["season"] == season])[3::6].tolist()
    who, steps = window(data, season, dates)
    parts = []
    for day, g, right in steps:
        f = skills_at(data, who, day, model)
        b = ed.ratings(g, right, prior(data, f, day, season, number, weights), PULL)  # fmt: skip
        d = pd.DataFrame({"nba_id": who, "day": day, "oepm": b[:, 0, 0], "depm": b[:, 1, 0]})
        parts.append(d.assign(**{k: f[k] for k in list(UNKNOWN)[2:]}))
    return pd.concat(parts)


def lineup_strength(
    job: tuple[dict[str, Any], int, np.ndarray, np.ndarray],
) -> tuple[np.ndarray, np.ndarray]:
    """By player and day of a season: the rated company kept, and points on the court."""
    src, season, keys, known = job
    with np.load(Path(src["panels"]) / f"{season - 1}.npz") as q:
        idx, share, off, dfn = q["idx"], q["base"], q["off"], q["defn"]
        day, points = (q["day"] - inputs.EPOCH).astype(np.int64)[idx], q["Y"][idx][:, :2]
    ko, kd = (x.astype(np.int64) * 100_000 + day[:, None] for x in (off, dfn))
    u, at = np.unique(np.concatenate([ko, kd], 1), return_inverse=True)
    at = at.reshape(len(ko), 10)
    k = np.searchsorted(keys, u, side="right") - 1
    ok = (k >= 0) & (keys[np.maximum(k, 0)] // 100_000 == u // 100_000)
    v = np.where(ok[:, None], known[np.maximum(k, 0)], np.array(list(UNKNOWN.values())))
    o, d = v[at[:, :5]], v[at[:, 5:]]
    n = len(u)
    out = np.zeros((n, 2 * 7))

    def add(col: int, seat: np.ndarray, value: np.ndarray, of: np.ndarray) -> None:
        out[:, 2 * col] += np.bincount(seat, of * value, n)
        out[:, 2 * col + 1] += np.bincount(seat, of, n)

    for j in range(5):
        me, foe = at[:, j], at[:, 5 + j]
        add(0, me, d[:, :, 1].mean(1), share)
        add(1, foe, o[:, :, 0].mean(1), share)
        add(2, me, (o[:, :, 0].sum(1) - o[:, j, 0]) / 4, share)
        add(3, me, d[:, :, 3].mean(1), share)
        add(4, me, d[:, :, 4].mean(1), share)
        add(5, me, points[:, 0], share)
        add(6, foe, points[:, 1], share)
    return u, out


def company(data: Data, weeks: pd.DataFrame, workers: int) -> None:
    """The rated counts of a round: each game with the last round's ratings before it."""
    weeks = weeks.sort_values(["nba_id", "day"])
    keys = weeks.nba_id.to_numpy() * 100_000 + weeks.day.to_numpy()
    known = weeks[list(UNKNOWN)].to_numpy()
    jobs = [(data.src, y, keys, known) for y in range(2012, inputs.LAST + 1)]
    with ProcessPoolExecutor(workers) as pool:
        parts = list(pool.map(lineup_strength, jobs))
    key = np.concatenate([p[0] for p in parts])
    at = inputs.rows_of(key, data.g.key)
    x = np.zeros((len(at), 2 * len(RATED)))
    x[:, :14] = np.where((at >= 0)[:, None], np.vstack([p[1] for p in parts])[at], 0)
    p = np.load(data.out / "pairs.npz")
    k = data.g.key[p["o"]]
    i = np.searchsorted(keys, k, side="right") - 1
    ok = (i >= 0) & (keys[np.maximum(i, 0)] // 100_000 == k // 100_000)
    points = np.where(ok, known[np.maximum(i, 0), 2], UNKNOWN["p_pts_100"])
    star = np.where(ok, known[np.maximum(i, 0), 0], UNKNOWN["oepm"]) > 2
    for col, value in ((7, points), (8, star)):
        x[:, 2 * col] = np.bincount(p["d"], p["possessions"] * value, len(x))
        x[:, 2 * col + 1] = np.bincount(p["d"], p["possessions"], len(x))
    for half in (1000, 4000):
        data.write(f"rated-{half}", x, half)
    np.save(data.out / "league-rated.npy", hidden_league(data, x))
    del x
    at = data.g.last(data.t.r["player"], data.t.r["day"])
    z = ed.taken(data.sums("skill-3000"), at)
    profile = {}
    for i, (s, (_, _, unit)) in enumerate(data.stat.items()):
        pad = 30 if s in SHARES else 150
        profile[s] = unit * (z[:, 2 * i] + pad * data.league[s]) / (z[:, 2 * i + 1] + pad)
    i = np.searchsorted(keys, data.g.key, side="right") - 1
    ok = (i >= 0) & (keys[np.maximum(i, 0)] // 100_000 == data.g.key // 100_000)
    for j, s in enumerate(("oepm", "depm")):
        profile[s] = np.where(ok, known[np.maximum(i, 0), j], UNKNOWN[s])
    profile["height"] = np.nan_to_num(data.t.r["traits"][:, 0])
    profile["age"] = np.nan_to_num(data.t.r["age"], nan=26)
    wide.save(data, "company", wide.company_counts(data, np.column_stack(list(profile.values())), list(profile), workers))  # fmt: skip


def rate_days(job: tuple[dict[str, Any], Path, int, int, list[int]]) -> pd.DataFrame:
    """Every exported date of some of a season's: ratings of all, new players' included."""
    src, out, number, season, dates = job
    data = Data(src, out)
    model = pickle.loads((out / "skills.pkl").read_bytes())
    weights = pickle.loads((out / f"prior-{number}.pkl").read_bytes())
    e = load_exports(data)[["nba_id", "run"]].drop_duplicates()
    who, steps = window(data, season, dates)
    parts = []
    for day, g, right in steps:
        # Listed players without an NBA possession are rated by their prior alone
        listed = e.nba_id[e.run == day].to_numpy()
        ids = np.r_[who, np.setdiff1d(listed, who)]
        f = skills_at(data, ids, day, model)
        b = prior(data, f, day, season, number, weights)
        b[: len(who)] = ed.ratings(g, right, b[: len(who)], PULL)
        fold = 1 + (ids * 7919) % FOLDS
        i = np.arange(len(ids))
        d = pd.DataFrame({"nba_id": ids, "run": day, "season": season, "seen": f["seen"],
                          "o": b[:, 0, 0], "d": b[:, 1, 0], "o_held": b[i, 0, fold],
                          "d_held": b[i, 1, fold]} | {s: f[s] for s in STATS})  # fmt: skip
        parts.append(d[d.nba_id.isin(listed)])
    return pd.concat(parts)


def daily(data: Data, number: int, workers: int, every: int) -> None:
    e = load_exports(data)
    jobs = []
    end = int(data.days[-1]) + 1  # the last date whose games are all known
    for y in [*TAUGHT, inputs.LAST]:
        dates = np.unique(e.run[(e.season == y) & (e.day <= end)])[::every]
        jobs += [(data.src, data.out, number, y, p.tolist()) for p in np.array_split(dates, max(len(dates) // 60, 1))]  # fmt: skip
    with ProcessPoolExecutor(workers) as pool:
        d = pd.concat(list(pool.map(rate_days, jobs)))
    d = e.loc[e.day <= end, ["nba_id", "day", "run"]].merge(d, on=["nba_id", "run"])
    d.to_parquet(data.out / "daily.parquet", index=False)
    print(len(d), "ratings of", d.day.nunique(), "dates")


def score(data: Data) -> None:
    """Against the exports: levels, changes over listings, and the players who are hardest."""
    q = duckdb.sql(f"""SELECT r.*, x.oepm, x.depm, x.epm, x.p_mpg AS minutes, {", ".join(f"x.{s} AS x_{s}" for s in STATS)}
        FROM '{data.out / "daily.parquet"}' r JOIN '{data.out / "exports.parquet"}' x USING (nba_id, day)
        ORDER BY nba_id, day""").df()  # fmt: skip
    first = pd.Series(data.t.r["season"]).groupby(data.t.r["player"]).min()
    rookie = ~(q.nba_id.map(first) < q.season)

    def line(tag: str, z: pd.DataFrame, o: str, d: str) -> None:
        w = z.minutes.to_numpy()
        a, b = (z[o] - z.oepm).to_numpy(), (z[d] - z.depm).to_numpy()
        r = np.corrcoef(z[o] + z[d], z.epm)[0, 1]
        near = np.mean(np.abs(a + b) <= 0.5)
        print(f"{tag:24s} O {said(a, z.oepm.to_numpy(), w)} | D {said(b, z.depm.to_numpy(), w)} | "
              f"total {said(a + b, z.epm.to_numpy(), w)} r {r:.4f} within half a point {near:.2f} n {len(z)}")  # fmt: skip

    test, taught = q[q.season == inputs.LAST], q[q.season < inputs.LAST]
    line("2026-27, unseen", test, "o", "d")
    line("  its rookies", test[rookie[test.index]], "o", "d")
    line("  under 500 possessions", test[test.seen < 500], "o", "d")
    line("2019-26, left out of prior", taught, "o_held", "d_held")
    line("2019-26, in the fit", taught, "o", "d")
    for y, z in taught.groupby("season"):
        line(f"  {y}, left out of prior", z, "o_held", "d_held")
    line("  rookies left out of it", taught[rookie[taught.index]], "o_held", "d_held")
    for tag, z, o, d in (("unseen", test, "o", "d"), ("left out", taught, "o_held", "d_held")):
        z = z.assign(total=z[o] + z[d])
        g = z.groupby(["nba_id", "season"])
        for n in (1, 5, 10, 20):
            c = {k: g[k].diff(n) for k in (o, d, "total", "oepm", "depm", "epm")}
            k = c["epm"].notna()
            r = [np.corrcoef(c[a][k], c[b][k])[0, 1] for a, b in ((o, "oepm"), (d, "depm"), ("total", "epm"))]  # fmt: skip
            print(f"  change over {n:2d} listings, {tag}: r O {r[0]:.3f} D {r[1]:.3f} total {r[2]:.3f}")  # fmt: skip
    print("skills, unseen season: r", {s: round(float(np.corrcoef(test[s], test[f"x_{s}"])[0, 1]), 4) for s in STATS})  # fmt: skip


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("mode", choices=("exports", "sums", "skills", "round", "daily", "score"))
    parser.add_argument("sources", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--number", type=int, default=2)
    parser.add_argument("--every", type=int, default=1, help="daily: only each so-many-th date")
    parser.add_argument("--workers", type=int, default=4)
    a = parser.parse_args()
    data = Data(json.loads(a.sources.read_text()), a.out)
    if a.mode == "exports":
        read_exports(data)
    elif a.mode == "sums":
        build_sums(data)
    elif a.mode == "skills":
        fit_skills(data)
    elif a.mode == "round":
        if a.number:
            company(data, pd.read_parquet(a.out / f"weeks-{a.number - 1}.parquet"), 3)
        fit_round(data, a.number, a.workers)
        seasons = range(2012, inputs.LAST + 1)
        with ProcessPoolExecutor(a.workers) as pool:
            jobs = [(data.src, a.out, a.number, y) for y in seasons]
            weeks = pd.concat(list(pool.map(rate_weeks, jobs)))
        weeks.to_parquet(a.out / f"weeks-{a.number}.parquet", index=False)
    elif a.mode == "daily":
        daily(data, a.number, a.workers, a.every)
    else:
        score(data)


if __name__ == "__main__":
    main()
