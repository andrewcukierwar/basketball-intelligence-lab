"""The daily EPM replica: skills, prior and one possession regression for every date (#1047).

    python scripts/m15_epm_daily.py {exports,sums,skills,round,daily,score} SOURCES OUT

OUT holds what ``m15_epm_daily_inputs.py`` made. The exports teach how skills and prior are weighted
(ADR-0149); no rating made here reads one. ``round`` fits the prior and rates every week since 2011-12,
which gives the next round the strength of the opponents each player met: run it with --number 0, 1
and 2. ``daily`` rates every date of the exports, ``score`` compares. The season 2026-27 teaches
nothing and is the test: ``score`` shows it only with --unseen. SOURCES also names ``contracts``, the
spells of ``bil.data.contract_ledger_939``: EPM keeps listing players who were waived, frozen as they
were on their last day under contract. The exports' team column says which team a player is with. No
market data and no real game margin of 2024-26 is scored.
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

HOME = 2.5  # points per 100 a home team scores beyond a visitor
CARRIED = 8.0  # games the last season's end counts in a team's rating
HALF, SUMMER = 220.0, 0.0  # days; a summer counts like any other time
PULL = (0.02, 0.0225)  # a share of all faded possessions
TAUGHT = range(2018, 2027)  # seasons whose exports teach; 2026-27 is the test
STEADY = range(2015, 2020)  # seasons that give the league's fixed numbers
FOLDS = 5
SKILL_PULL = 3e-6  # ridge of the skills, per row of standardized inputs
CHANGES = 3.0  # what a change since the last listing teaches the skills, against a level
RATED_CHANGES = 3.0  # the same for the prior
NEAR, OWN_PULL = 0.7, (30.0, 0.03)  # a season's own weights: whom they learn from, how stiffly
SETTLED = 0.75  # how far an untaught season's offense moves to the usual path of the league's
STACK = ("p_pts_100", "p_tspct")  # skills read off the others in a second step
LISTED_PULL = 1e-6  # the prior's listed inputs go nearly free
# Ridges of its wide part: skills bent, their products, tonight, own counts, company
WIDE_PULL = {"curves": 0.001, "products": 2.0, "tonight": 0.001, "own": 0.1, "company": 0.2}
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


OFF = ("waived", "ten days", "unknown")  # ends of a contract that leave a player without a team
# By season: its days of games, the teams, and their ratings before the first and after each
Form = dict[int, tuple[np.ndarray, np.ndarray, np.ndarray]]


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
        self.before = np.isin(r["season"], STEADY)
        self.league = {s: n[self.before].sum() / d[self.before].sum() for s, (n, d, _) in self.stat.items()}  # fmt: skip
        self.shots = np.column_stack([self.t.n(f"{k}_{s}") for s in SHOTS for k in "nd"])
        self.order = np.argsort(r["day"], kind="stable")
        self.days = r["day"][self.order]
        team = pd.DataFrame({k: r[k] for k in ("season", "team", "day", "home", "opponent", "playoffs")})  # fmt: skip
        s = team.groupby(["season", "team", "day"]).first().reset_index()
        s["number"] = s.groupby(["season", "team"]).cumcount() + 1
        s["again"] = s.groupby("team").day.diff() == 1
        self.schedule = {int(str(k)): q for k, q in s.groupby("team")}
        self.opening = s[~s.playoffs].groupby("season").day.min()
        self.again = set((s.team * 100_000 + s.day)[s.again].tolist())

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

    @cached_property
    def form(self) -> Form:
        """How much each team scores and gives up per 100 for whom it met, before every day.

        All teams of a season are solved together, each pulled to where it ended the season before.
        """
        r, t = self.t.r, self.t
        points = 2 * t.n("n_two_pct") + 3 * t.n("n_three_pct") + t.n("n_ft_pct")
        d = pd.DataFrame({"team": r["team"], "day": r["day"], "other": r["opponent"], "season": r["season"],
                          "home": r["home"], "points": points, "of": t.off / 5})  # fmt: skip
        g = d.groupby(["day", "team"]).agg(other=("other", "first"), season=("season", "first"),
            home=("home", "first"), points=("points", "sum"), of=("of", "sum")).reset_index()  # fmt: skip
        g = g[g.of > 0]
        usual = self.league_rates(np.column_stack([points, t.off / 5]), g.day.to_numpy())[:, 0]
        g["made"] = 100 * (g.points / g.of - usual) - HOME * (g.home - 0.5)
        teams = np.unique(g.team)
        n = len(teams)
        last = np.zeros(2 * n)
        out: Form = {}
        for season, now in g.groupby("season"):
            a, b = CARRIED * np.eye(2 * n), CARRIED * last
            days, first = np.unique(now.day, return_index=True)
            own = np.searchsorted(teams, now.team)
            other = n + np.minimum(np.searchsorted(teams, now.other), n - 1)
            made, kept = now.made.to_numpy(), [last]
            for games in np.split(np.arange(len(now)), first[1:]):
                i, j = own[games], other[games]
                for x, y in ((i, i), (j, j), (i, j), (j, i)):
                    np.add.at(a, (x, y), 1.0)
                np.add.at(b, i, made[games])
                np.add.at(b, j, made[games])
                kept.append(np.linalg.solve(a, b))
            last = kept[-1]
            out[int(str(season))] = (days, teams, np.stack(kept).reshape(-1, 2, n))
        return out

    @cached_property
    def contracts(self) -> tuple[np.ndarray, ...]:
        """By player and first day of a contract: the last day it held, and if it ran out."""
        if "contracts" not in self.src:
            return tuple(np.empty(0, np.int64) for _ in range(3))
        d = duckdb.sql(f"""SELECT player_id::BIGINT player, ended,
            date_diff('day', DATE '1990-01-01', first) a,
            coalesce(date_diff('day', DATE '1990-01-01', last), {inputs.GAME}) b
            FROM '{self.src["contracts"]}'""").df()
        # A contract counts from the day after it is reported
        d["a"] = np.minimum(d.a + 1, d.b)
        d = d.sort_values(["player", "a", "b"])
        until = d.groupby("player").b.cummax()
        gone = d.ended.isin(OFF).where(d.b >= until).groupby(d.player).ffill()
        return (d.player * 100_000 + d.a).to_numpy(), until.to_numpy(), gone.to_numpy(bool)

    def still(self, ids: np.ndarray, day: np.ndarray) -> np.ndarray:
        """The day a player's numbers stand still at: today, or this season's last under contract.

        EPM goes on listing players who were waived, as they were on that day."""
        key, until, gone = self.contracts
        if len(key) == 0:
            return day
        i = np.searchsorted(key, ids * 100_000 + day, side="right") - 1
        j = np.maximum(i, 0)
        off = (i >= 0) & (key[j] // 100_000 == ids) & gone[j] & (until[j] < day)
        off &= (until[j] >= self.opening.to_numpy()[0]) & (day - until[j] < 300)
        off[off] = self.season_of(until[j][off]) == self.season_of(day[off])
        out: np.ndarray = np.where(off, until[j], day)
        return out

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

    def recent(self, day: int) -> np.ndarray:
        """Players with a game in the 15 days before a date."""
        a, b = np.searchsorted(self.days, [day - 15, day])
        return np.unique(self.t.r["player"][self.order[a:b]])

    @cached_property
    def roster(self) -> tuple[np.ndarray, np.ndarray]:
        """Who was listed with which team on which day, as sorted keys and team numbers."""
        path = self.out / "roster.npz"
        if not path.exists():
            return np.empty(0, np.int64), np.empty(0, np.int64)
        with np.load(path) as z:
            return z["key"], z["team"]

    def team_of(self, ids: np.ndarray, day: np.ndarray) -> np.ndarray:
        """Each player's team on a day: the one that lists him, or else the last one he played for."""
        at = self.g.last(ids, day)
        team = np.where(at >= 0, self.t.r["team"][np.maximum(at, 0)], -1)
        key, listed = self.roster
        if len(key) == 0:
            return team
        i = np.searchsorted(key, ids * 100_000 + day, side="right") - 1
        j = np.maximum(i, 0)
        seen = np.where((i >= 0) & (key[j] // 100_000 == ids), key[j] % 100_000, -1)
        played = np.where(at >= 0, self.g.day[np.maximum(at, 0)], -1)
        out: np.ndarray = np.where((seen > played) & (day - seen <= 200), listed[j], team)
        return out

    def league_rates(self, x: np.ndarray, days: np.ndarray) -> np.ndarray:
        """Made over possible across the league in the 365 days before each date."""
        total = np.vstack([np.zeros(x.shape[1]), np.cumsum(x[self.order], 0, dtype=float)])
        a, b = np.searchsorted(self.days, days - 365), np.searchsorted(self.days, days)
        d = total[b] - total[a]
        rate: np.ndarray = d[:, ::2] / np.maximum(d[:, 1::2], 1e-9)
        return rate


def rating(form: Form, team: np.ndarray, day: np.ndarray, season: np.ndarray) -> np.ndarray:
    """Points scored and given up by teams before a day, against the league (see ``Data.form``)."""
    out = np.zeros((len(team), 2))
    for k in np.unique(season):
        at = np.flatnonzero(season == k)
        if int(k) in form:
            days, teams, kept = form[int(k)]
        elif int(k) - 1 in form:  # a season yet to open: where the last one ended
            days, teams, kept = form[int(k) - 1]
        else:
            continue
        i = np.minimum(np.searchsorted(teams, team[at]), len(teams) - 1)
        known = teams[i] == team[at]
        out[at] = kept[np.searchsorted(days, day[at]), :, i] * known[:, None]
    return out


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
    rivals = rating(data.form, r["opponent"], r["day"], r["season"])
    again, theirs = (np.array([k in data.again for k in (r[c].astype(np.int64) * 100_000 + r["day"]).tolist()]) for c in ("team", "opponent"))  # fmt: skip
    for i, (s, (n, of, unit)) in enumerate(data.stat.items()):
        x = np.column_stack([n, of, of * allowed[:, i] / unit, of * (r["home"] - 0.5),
                             of * usual[:, i], of * r["playoffs"], of * again, of * theirs,
                             of * rivals[:, 0], of * rivals[:, 1]])  # fmt: skip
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


def meant_for(data: Data, ids: np.ndarray, day: np.ndarray) -> np.ndarray:
    """The day each player's skills are made for: his team's next game, or the day after its last.

    EPM's skills never change while a team is idle. What others did after ``day`` is not read."""
    team = data.team_of(ids, day)
    out = day.copy()
    for k in np.unique(team[team >= 0]):
        at = np.flatnonzero(team == k)
        d = data.schedule[int(k)].day.to_numpy()
        j = np.searchsorted(d, day[at])
        ahead, past = d[np.minimum(j, len(d) - 1)], d[np.maximum(j - 1, 0)]
        soon = (j < len(d)) & (ahead - day[at] <= 10)
        done = (j > 0) & (day[at] - past < 100)
        out[at] = np.where(soon, ahead, np.where(done, past + 1, day[at]))
    return out


def next_game(data: Data, ids: np.ndarray, day: np.ndarray) -> tuple[np.ndarray, ...]:
    """Venue, opponent, number and second-night-in-a-row of the next game of each player's team."""
    team = data.team_of(ids, day)
    home, opponent, number = np.full(len(ids), 0.5), np.full(len(ids), -1), np.full(len(ids), 41.0)
    again, theirs = np.zeros(len(ids)), np.zeros(len(ids))
    for k in np.unique(team[team >= 0]):
        s = data.schedule[int(k)]
        d = s.day.to_numpy()
        at = np.flatnonzero(team == k)
        j = np.searchsorted(d, day[at])
        soon = (j < len(d)) & (d[np.minimum(j, len(d) - 1)] - day[at] <= 10)
        at, j = at[soon], j[soon]
        home[at], opponent[at] = s.home.to_numpy()[j], s.opponent.to_numpy()[j]
        number[at], again[at] = np.minimum(s.number.to_numpy()[j], 82), s["again"].to_numpy()[j]
        theirs[at] = [k in data.again for k in (opponent[at] * 100_000 + d[j]).tolist()]
    return home, opponent, number, again, theirs


def standing(data: Data, day: int) -> pd.DataFrame:
    """Everyone active before a day: team, recent minutes and the last ratings of the round kept."""
    kept: dict[int, pd.DataFrame] = data.__dict__.setdefault("_standing", {})
    if day not in kept:
        with np.load(data.out / "strength.npz") as z:
            weeks = data.__dict__.setdefault("_strength", {k: z[k] for k in z.files})
        ids = data.recent(day)
        at = data.g.last(ids, np.full(len(ids), day))
        gap = day - data.g.day[at]
        s = ed.taken(data.sums("minutes-30"), at) * 2.0 ** (-gap / 30)[:, None]
        i = np.searchsorted(weeks["key"], ids * 100_000 + day) - 1
        rated = (i >= 0) & (weeks["key"][np.maximum(i, 0)] // 100_000 == ids)
        both = np.where(rated[:, None], weeks["rating"][np.maximum(i, 0)], (-1.5, -0.3))
        w = (s[:, 0] + 24) / (s[:, 1] + 2)
        kept[day] = pd.DataFrame({"team": data.team_of(ids, np.full(len(ids), day)), "w": w, "o": both[:, 0] * w,
                                  "d": both[:, 1] * w}, index=ids)  # fmt: skip
    return kept[day]


def strength(data: Data, team: np.ndarray, day: np.ndarray, less: np.ndarray | None = None) -> np.ndarray:  # fmt: skip
    """Mean offense and defense of a team's active players, by minutes, without the players ``less``."""
    out = np.zeros((len(team), 2))
    if not (data.out / "strength.npz").exists():
        return out
    sums: dict[int, pd.DataFrame] = data.__dict__.setdefault("_sides", {})
    for t in np.unique(day).tolist():
        k = np.flatnonzero(day == t)
        q = standing(data, t)
        if t not in sums:
            sums[t] = q.groupby("team")[["w", "o", "d"]].sum()
        total = sums[t].reindex(team[k]).fillna(0).to_numpy()
        if less is not None:
            mine = q.reindex(less[k]).fillna(0)
            total = total - np.where(
                (mine.team.to_numpy() == team[k])[:, None], mine[["w", "o", "d"]], 0
            )
        out[k] = total[:, 1:] / np.maximum(total[:, :1], 1)
    return out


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
           number: np.ndarray, again: np.ndarray, theirs: np.ndarray, when: np.ndarray | None = None) -> dict[str, np.ndarray]:  # fmt: skip
    """Everything a skill's model reads that is not the skill's own record.

    ``day`` says which games are known, ``when`` which day it is made for. If that is still ahead,
    only what the schedule and the calendar say of it is used."""
    at = data.g.last(ids, day)
    team = data.team_of(ids, day)
    when = day if when is None else when
    day, known = when, np.minimum(day, when)
    p = data.people.reindex(ids)
    v = {f"t{i}": p[f"t{i}"].fillna(0).to_numpy() for i in range(12)}
    since = np.clip(data.season_of(day) - p["first"].to_numpy(), 0, 10)
    since = np.nan_to_num(since)
    v |= {"t7": since == 0, "t8": since == 1, "t9": np.log1p(since) - 1.5}
    v["age"] = np.nan_to_num((day - p.born.to_numpy()) / 365.25, nan=25.0)
    v |= {
        "at": at,
        "day": known,
        "home": home - 0.5,
        "number": (number - 41) / 41,
        "again": again,
        "theirs": theirs,
    }
    v["year"] = np.clip(data.season_of(day) - 2022, -4, 0) / 4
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
    mates, them = strength(data, team, known, ids), strength(data, opponent, known)
    v |= {
        "mates o": mates[:, 0],
        "mates d": mates[:, 1],
        "them o": them[:, 0],
        "them d": them[:, 1],
    }
    rival = rating(data.form, opponent, known, data.season_of(day))
    v |= {"rival o": rival[:, 0] / 4, "rival d": rival[:, 1] / 4}
    a = met(data, opponent, known)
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
    for side in ("mates o", "mates d", "them o", "them d"):
        c += [v[side], v[side] * k, v[side] * 500 / (v["seen"] + 500), v[side] * (rate - lg), v[side] * mp]  # fmt: skip
    # How far back a skill looks depends on how much there is to see, on age and on time away
    each = past.reshape(len(past), -1, 10)
    rates, record = each[:, :, 0], each[:, :, :3].reshape(len(past), -1)
    for by in ((seen - 8) / 2, age / 4, 500 / (v["seen"] + 500), np.minimum(v["gap"], 400) / 100):
        c += list((record * by[:, None]).T)
    c += [*(rates**2).T, *(rates * mp[:, None]).T]
    # Tonight's game speaks through what the record leaves open (``each`` column 5); less so late in a season, and in
    # EPM's seasons before 2022
    fresh = 500 / (v["seen"] + 500)
    early, year = 5 / (46 + 41 * v["number"]), v["year"]
    who = (v["t9"], np.log1p(np.minimum(v["gap"], 200)), mp / 10, age / 5, v["t0"], v["number"], early, year)  # fmt: skip
    for x in (v["home"], v["again"], v["theirs"], v["rival o"], v["rival d"], v["them o"], v["them d"], v[f"{s} allowed"]):  # fmt: skip
        c += [x, x * k, x * k**2, x * fresh] + [x * by for by in who] + [x * k * by for by in who]
        c += list((x[:, None] * each[:, :, 5]).T)
    return np.column_stack(c)


def memories(data: Data, s: str, v: dict[str, np.ndarray]) -> np.ndarray:
    """A skill's record at twelve memories, with the opponents, venues and playoffs it came from."""
    n, of, unit = data.stat[s]
    game = float(np.median(of[data.before & (of > 0)]))
    kept = ed.taken(data.sums(f"memory-{s}"), v["at"])
    c, i = [], 0
    for days, halves in MEMORIES.items():
        for h in halves:
            z = kept[:, i : i + 10] * (2.0 ** (-v["gap"] / h)[:, None] if days else 1.0)
            i += 10
            c += [unit * (z[:, 0] - z[:, 4]) / (z[:, 1] + p * game) for p in (4, 20)]
            d = z[:, 1] + 8 * game
            c += [unit * z[:, 2] / d, z[:, 3] / d, z[:, 5] / d, 8 * game / d, *(z[:, 6:].T / d)]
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


def robust(x: np.ndarray, y: np.ndarray, of: np.ndarray, w: np.ndarray, fold: np.ndarray,
           step: tuple[np.ndarray, np.ndarray, np.ndarray] | None = None) -> tuple[np.ndarray, np.ndarray]:  # fmt: skip
    """Weights of a skill's inputs within dates, and what they say of players left out.

    ``step`` holds inputs and skill of the listing before, and whether there is one. What a listing
    changes is taught along with its level: a player's own lasting distance from the model drops out
    of it. A few players back from years away are listed with wild rates. The second pass lets a miss
    count only up to one and a half times the usual one."""
    scale = x.std(0) + 1e-9
    held, miss = w, np.zeros(len(y))
    before_x, before_y, follows = step or (x, y, np.zeros(len(y)))
    moved = w * follows
    dx = (within(x - before_x, of, moved + 1e-9) / scale).astype(np.float32)
    dy = within((y - before_y)[:, None], of, moved + 1e-9)[:, 0]
    dy = dy.clip(*(np.array([-4, 4]) * np.sqrt(np.average(dy**2, weights=moved + 1e-9))))

    def sums(z: np.ndarray, t: np.ndarray, v: np.ndarray) -> list[tuple[np.ndarray, np.ndarray]]:
        out = []
        for f in range(FOLDS):
            k = fold == f
            own = z[k].astype(float)
            a = own * v[k][:, None]
            out.append((a.T @ own, a.T @ t[k]))
        return out

    steps = sums(dx, dy, CHANGES * moved)
    b = np.zeros(x.shape[1])
    for _ in range(2):
        zx = (within(x, of, held) / scale).astype(np.float32)
        zy = within(y[:, None], of, held)[:, 0]
        parts = sums(zx, zy, held)

        def weights(folds: list[int], total: float, parts: Any = parts) -> np.ndarray:
            a = sum(parts[f][0] + steps[f][0] for f in folds)
            a[np.diag_indices(len(a))] += SKILL_PULL * total
            out: np.ndarray = np.linalg.solve(a, sum(parts[f][1] + steps[f][1] for f in folds))
            return out

        for f in range(FOLDS):
            k = fold == f
            miss[k] = zy[k] - zx[k] @ weights([g for g in range(FOLDS) if g != f], held[~k].sum())
        b = weights(list(range(FOLDS)), held.sum()) / scale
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


def save_roster(data: Data, d: pd.DataFrame) -> None:
    """The team each player is listed with. Names of teams are matched on players who just played."""
    ids, day = d.nba_id.to_numpy(), d.day.to_numpy()
    at = data.g.last(ids, day)
    fresh = (at >= 0) & (day - data.g.day[np.maximum(at, 0)] < 4)
    played = pd.Series(data.t.r["team"][np.maximum(at, 0)][fresh])
    number = played.groupby(d.team.to_numpy()[fresh]).agg(lambda x: x.mode().iat[0])
    team = d.team.map(number).fillna(-1).to_numpy().astype(np.int64)
    key = ids * 100_000 + day
    order = np.argsort(key)
    order = order[team[order] >= 0]
    np.savez(data.out / "roster.npz", key=key[order], team=team[order])


def read_exports(data: Data) -> None:
    """One table of the season folders; what is set aside in other folders stays there."""
    parts = []
    for f in sorted(Path(data.src["exports"]).glob("*/epm_expected_*.csv")):
        if f.parent.name[:2] == "20" or f.parent.name == "live-version":
            parts.append(pd.read_csv(f).drop(columns="name").assign(date=f.stem[-10:]))
    d = pd.concat(parts, ignore_index=True)
    d["day"] = (pd.to_datetime(d.pop("date")) - pd.Timestamp("1990-01-01")).dt.days
    d["nba_id"] = d.nba_id.astype(np.int64)
    save_roster(data, d)
    d = d.drop(columns="team")
    if d.duplicated(["nba_id", "day"]).any():
        raise ValueError("a player is exported twice for a date")
    d.sort_values(["day", "nba_id"]).to_parquet(data.out / "exports.parquet", index=False)
    print(len(d), "rows of", d.day.nunique(), "dates;", d.groupby("season").day.nunique().to_dict())


def fit_skills(data: Data, number: int, every: int = 11) -> None:
    """Weights of the skills. With ``number`` they read team strength from the round before it."""
    (data.out / "strength.npz").unlink(missing_ok=True)
    if number:
        w = pd.read_parquet(data.out / f"weeks-{number - 1}.parquet").sort_values(["nba_id", "day"])
        np.savez(data.out / "strength.npz", key=w.nba_id.to_numpy() * 100_000 + w.day.to_numpy(),
                 rating=w[["oepm", "depm"]].to_numpy())  # fmt: skip
    e = load_exports(data)
    e = e[e.season.isin(TAUGHT)]
    ids, day = e.nba_id.to_numpy(), e.day.to_numpy()
    key = np.unique(data.t.r["team"].astype(np.int64) * 100_000 + data.t.r["day"])
    # Skills change with a team's game: only rows of game days teach, one in ``every``
    team = data.team_of(ids, day)
    e = e.assign(team=team)[np.isin(team.astype(np.int64) * 100_000 + day, key)]
    e = e[data.still(e.nba_id.to_numpy(), e.day.to_numpy()) == e.day]
    e = e.sort_values(["nba_id", "day"])
    prev = e.shift()
    before = (e.nba_id == prev.nba_id) & (e.season == prev.season) & (e.team == prev.team) & (e.day - prev.day < 8)  # fmt: skip
    pick = np.arange(0, len(e), every)
    pick = pick[np.argsort(e.day.to_numpy()[pick], kind="stable")]
    follows = before.to_numpy()[pick]
    back = np.where(follows, pick - 1, pick)

    def known(q: pd.DataFrame) -> dict[str, np.ndarray]:
        who, on = q.nba_id.to_numpy(), q.day.to_numpy()
        return person(data, who, on, *next_game(data, who, on))

    old, e = e.iloc[back], e.iloc[pick]
    v, v_old = known(e), known(old)
    dates, of = np.unique(e.day.to_numpy(), return_inverse=True)
    n = np.bincount(of)
    fold, w = e.nba_id.to_numpy() % FOLDS, np.sqrt(e.p_mpg.to_numpy())
    model: dict[str, Any] = {}
    first: dict[str, np.ndarray] = {}
    first_old: dict[str, np.ndarray] = {}

    def learn(s: str, x: np.ndarray, x_old: np.ndarray) -> np.ndarray:
        """Fits one skill; returns what it says of players left out."""
        y = e[s].to_numpy()
        y_old = old[s].to_numpy()
        b, left_out = robust(x, y, of, w, fold, (x_old, y_old, follows))
        level = np.bincount(of, y - x @ b) / n
        z = season_terms(data, s, dates)
        a = ridge(z - z.mean(0), level - level.mean(), 0.002, np.ones(len(z)))
        model[s] = {"b": b, "season": a, "center": z.mean(0), "level": level.mean()}
        zy = within(y[:, None], of, w)[:, 0]
        miss = within((y - left_out)[:, None], of, w)[:, 0]
        print(f"{s:11s} spread {zy.std():.4f} miss, players held out {miss.std():.4f} r {np.corrcoef(zy, zy - miss)[0, 1]:.4f}", flush=True)  # fmt: skip
        moved = follows * w
        dx, dy = x - x_old, y - y_old
        change = within((dy - dx @ b)[:, None], of, moved + 1e-9)[:, 0]
        print(f"            of its changes {np.average(change**2, weights=moved)**0.5 / zy.std():.4f} in the fit, they move {np.average(within(dy[:, None], of, moved + 1e-9)[:, 0]**2, weights=moved)**0.5 / zy.std():.4f}")  # fmt: skip
        first_old[s] = left_out - dx @ b
        return left_out

    for s in STATS:
        first[s] = learn(s, terms(data, s, v), terms(data, s, v_old))
    x, x_old = (np.column_stack([*(f[s] for s in STATS), shooting(f)]) for f in (first, first_old))
    alone = {s: model[s] for s in STACK}
    for s in STACK:
        first[s] = learn(s, x, x_old)
    model = {"first": model | alone, "second": {s: model[s] for s in STACK}}
    z = np.column_stack([first[k] for k in STATS] + [v["age"], np.log(v["seen"] + 200), v["minutes 30"]])  # fmt: skip
    np.savez(data.out / "bends.npz", mean=z.mean(0), std=z.std(0))
    (data.out / "skills.pkl").write_bytes(pickle.dumps(model))


def skills_at(
    data: Data, ids: np.ndarray, day: int, model: dict[str, Any]
) -> dict[str, np.ndarray]:
    """Skills of a date from box scores before it, with who they are and how much was seen."""
    days = data.still(ids, np.full(len(ids), day))
    v = person(data, ids, days, *next_game(data, ids, days), meant_for(data, ids, days))
    when = v["day"]
    dates, of = np.unique(when, return_inverse=True)
    f = {
        k: v[k] for k in ("age", "seen", "minutes 30", "minutes 400", *(f"t{i}" for i in range(12)))
    }

    def say(s: str, m: dict[str, Any], x: np.ndarray) -> np.ndarray:
        level = m["level"] + ((season_terms(data, s, dates) - m["center"]) @ m["season"])[of]
        out: np.ndarray = np.maximum(x @ m["b"] + level, LOWEST.get(s, 0))
        return out

    for s, m in model["first"].items():
        f[s] = say(s, m, terms(data, s, v))
    x = np.column_stack([*(f[s] for s in STATS), shooting(f)])
    for s, m in model["second"].items():
        f[s] = say(s, m, x)
    f |= {side: v[side] for side in ("mates o", "mates d")}
    tonight = np.column_stack([v["mates o"], v["mates d"], v["them o"], v["them d"], v["home"], v["again"], v["theirs"], v["rival o"], v["rival d"], v["number"], *(v[f"{s} allowed"] for s in STATS)])  # fmt: skip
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
               "minutes": q.p_mpg.to_numpy(), "player": who[seen], "day": np.full(k, day)}  # fmt: skip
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


def fit_round(data: Data, number: int, workers: int, reuse: bool = False) -> None:
    e = load_exports(data)
    jobs = []
    for y in TAUGHT:
        dates = np.unique(e.run[(e.season == y) & (e.run == e.day)])
        # Every sixteenth date teaches its level, and with the date before it what one listing changes
        both = np.union1d(dates[10::16], dates[9:-1:16])
        jobs.append((data.src, data.out, number, y, both.tolist()))
    if not reuse:
        with ProcessPoolExecutor(workers) as pool:
            list(pool.map(design, jobs))

    def part(y: int, name: str) -> np.ndarray:
        x: np.ndarray = np.load(data.out / f"design-{y}-{name}.npy")
        return x.astype(float)

    level, before = {}, {}
    for y in TAUGHT:
        level[y], before[y] = ed.steps(part(y, "player"), part(y, "day"))
    folds = {y: (part(y, "player")[level[y]].astype(np.int64) * 7919) % FOLDS for y in TAUGHT}
    sums: dict[tuple[str, int, int], ed.Equations] = {}
    for y in TAUGHT:
        now, back = level[y], before[y]
        w = np.sqrt(part(y, "minutes"))[now]
        for side, own, other in (("o", "oo", "od"), ("d", "dd", "do")):
            x, z, left = part(y, own), part(y, other), part(y, f"y{side}")
            for f in range(FOLDS):
                k = folds[y] == f
                i, j = now[k], back[k]
                q = ed.equations(ed.Side(x[i], z[i], left[i]), w[k])
                m, i, j = w[k][j >= 0], i[j >= 0], j[j >= 0]
                step = ed.equations(ed.Side(x[i] - x[j], z[i] - z[j], left[i] - left[j]), m)
                q = q + ed.Equations(RATED_CHANGES * step.own, RATED_CHANGES * step.cross, RATED_CHANGES * step.left, 0.0)  # fmt: skip
                sums[side, f, y] = q

    def total(side: str, left_out: int = -1, near: int = 0) -> ed.Equations:
        """All seasons' equations without a fold; with ``near`` a season counts by its nearness."""
        parts = [sums[side, f, y] * (np.exp(-abs(y - near) / NEAR) if near else 1.0)
                 for y in TAUGHT for f in range(FOLDS) if f != left_out]  # fmt: skip
        return sum(parts[1:], parts[0])

    listed = [len(names(c, number)) + len(TAUGHT) + 1 for c in (OFFENSE, DEFENSE)]
    held = [np.r_[part(TAUGHT[0], "pulls"), np.full(n, LISTED_PULL)] for n in listed]
    pull = (held[0], held[1])
    folds_out = range(-1, FOLDS)
    common = [ed.fit_prior(total("o", f), total("d", f), pull) for f in folds_out]
    # What a season's own weights add to those of all: EPM's inputs, or ours, drift over the years
    stiff = tuple(np.r_[p[: len(p) - n] * OWN_PULL[0], np.full(n, OWN_PULL[1])] for p, n in zip(pull, listed, strict=True))  # fmt: skip
    weights = {0: common}
    for y in TAUGHT:
        weights[y] = []
        for f, (a, b) in zip(folds_out, common, strict=True):
            da, db = ed.fit_prior(total("o", f, y).after(a, b), total("d", f, y).after(b, a), (stiff[0], stiff[1]), 6)  # fmt: skip
            weights[y].append((a + da, b + db))
    miss: dict[str, list[np.ndarray]] = {"o": [], "d": []}
    for y in TAUGHT:
        for i, side, own, other in ((0, "o", "oo", "od"), (1, "d", "dd", "do")):
            x, z, left = (part(y, name)[level[y]] for name in (own, other, f"y{side}"))
            for f in range(FOLDS):
                k = folds[y] == f
                left[k] -= x[k] @ weights[y][1 + f][i] + z[k] @ weights[y][1 + f][1 - i]
            miss[side].append(left)
    o, d = np.concatenate(miss["o"]), np.concatenate(miss["d"])
    to, td, w = (
        np.concatenate([part(y, name)[level[y]] for y in TAUGHT])
        for name in ("to", "td", "minutes")
    )
    print(f"round {number}, players held out: O {said(o, to, w)} | D {said(d, td, w)} | total {said(o + d, to + td, w)}", flush=True)  # fmt: skip
    k = len(TAUGHT) + 1
    for side, w in zip("OD", common[0], strict=True):
        print("levels", side, w[-k:].round(2))
    (data.out / f"prior-{number}.pkl").write_bytes(pickle.dumps(weights))


def prior(data: Data, f: dict[str, np.ndarray], day: int, season: int, number: int,
          fits: dict[int, list[Any]]) -> np.ndarray:  # fmt: skip
    """Priors of both sides under each fit. A season that taught nothing has the weights of all
    seasons and the last one's level."""
    level = int(np.clip(season - TAUGHT[0], 0, len(TAUGHT) - 1))
    k, start = len(TAUGHT) + 1, opening(data, day)
    parts = all_inputs(data, f, day, number)
    weights = fits.get(season, fits[0])
    return np.stack([np.column_stack([p @ w[:-k] + w[-k:][level] + start * w[-1] for p, w in zip(parts, both, strict=True)]) for both in weights], 2)  # fmt: skip


def rate_weeks(job: tuple[dict[str, Any], Path, int, int]) -> pd.DataFrame:
    src, out, number, season = job
    data = Data(src, out)
    model = pickle.loads((out / "skills.pkl").read_bytes())
    weights = pickle.loads((out / f"prior-{number}.pkl").read_bytes())
    weights = {y: w[:1] for y, w in weights.items()}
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
        d = pd.DataFrame({"nba_id": ids, "run": day, "season": season, "seen": f["seen"], "mp": f["minutes 30"],
                          "o": b[:, 0, 0], "d": b[:, 1, 0], "o_held": b[i, 0, fold],
                          "d_held": b[i, 1, fold]} | {s: f[s] for s in STATS})  # fmt: skip
        parts.append(d[d.nba_id.isin(listed)])
    return pd.concat(parts)


def settled(d: pd.DataFrame, exports: pd.DataFrame, season: int) -> np.ndarray:
    """What to add to a season's offense for the league's level, which no weights of its own know.

    EPM's league average follows much the same path each season. Up to each date, ours is moved
    most of the way to the average path of the last two seasons. Reads none of the season's
    exports. (Defense gained nothing from it on the seasons that teach.)"""
    past = d[d.season.isin([season - 2, season - 1])].merge(exports[["nba_id", "day", "oepm"]])
    now = d[d.season == season]
    unique = ["nba_id", "run"]  # a date without games repeats the last one with some

    def path(z: pd.DataFrame, value: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        g = (
            z.drop_duplicates(unique)
            .assign(sum=z[value] * z.mp)
            .groupby("run")[["sum", "mp"]]
            .sum()
        )
        return g.index.to_numpy(), (g["sum"] / g.mp).to_numpy(), g.mp.to_numpy()

    run, ours, minutes = path(now, "o")
    usual = [path(z, "oepm") for _, z in past.groupby("season")]
    aim = np.mean([np.interp(run - run[0], r - r[0], x) for r, x, _ in usual], axis=0)
    gap = np.cumsum((aim - ours) * minutes) / np.cumsum(minutes)
    out: np.ndarray = SETTLED * gap[np.searchsorted(run, now.run.to_numpy())]
    return out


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
    d.loc[d.season == inputs.LAST, ["o", "o_held"]] += settled(d, e, inputs.LAST)[:, None]
    d.to_parquet(data.out / "daily.parquet", index=False)
    print(len(d), "ratings of", d.day.nunique(), "dates")


def score(data: Data, unseen: bool) -> None:
    """Against the exports: levels, changes over listings, and the players who are hardest.

    2026-27, the test, is shown only when asked for."""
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
    if unseen:
        line("2026-27, unseen", test, "o", "d")
        line("  its rookies", test[rookie[test.index]], "o", "d")
        line("  under 500 possessions", test[test.seen < 500], "o", "d")
    line("2018-26, left out of prior", taught, "o_held", "d_held")
    line("2018-26, in the fit", taught, "o", "d")
    for y, z in taught.groupby("season"):
        line(f"  {y}, left out of prior", z, "o_held", "d_held")
    line("  rookies left out of it", taught[rookie[taught.index]], "o_held", "d_held")
    sides = [("unseen", test, "o", "d"), ("left out", taught, "o_held", "d_held")]
    for tag, z, o, d in sides if unseen else sides[1:]:
        z = z.assign(total=z[o] + z[d])
        g = z.groupby(["nba_id", "season"])
        for n in (1, 5, 10, 20):
            c = {k: g[k].diff(n) for k in (o, d, "total", "oepm", "depm", "epm")}
            k = c["epm"].notna()
            r = [np.corrcoef(c[a][k], c[b][k])[0, 1] for a, b in ((o, "oepm"), (d, "depm"), ("total", "epm"))]  # fmt: skip
            print(f"  change over {n:2d} listings, {tag}: r O {r[0]:.3f} D {r[1]:.3f} total {r[2]:.3f}")  # fmt: skip
    if unseen:
        print("skills, unseen season: r", {s: round(float(np.corrcoef(test[s], test[f"x_{s}"])[0, 1]), 4) for s in STATS})  # fmt: skip


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("mode", choices=("exports", "sums", "skills", "round", "daily", "score"))
    parser.add_argument("sources", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--number", type=int, default=0)
    parser.add_argument("--every", type=int, default=1, help="daily: only each so-many-th date")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--unseen", action="store_true", help="score: show 2026-27 as well")
    a = parser.parse_args()
    data = Data(json.loads(a.sources.read_text()), a.out)
    if a.mode == "exports":
        read_exports(data)
    elif a.mode == "sums":
        build_sums(data)
    elif a.mode == "skills":
        fit_skills(data, a.number)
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
        score(data, a.unseen)


if __name__ == "__main__":
    main()
