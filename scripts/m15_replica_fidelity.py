"""The replica rebuilt for likeness to EPM, up to this season's mornings (#1047).

    python scripts/m15_replica_fidelity.py {skills,sums,carry,search,agree,everywhere,daily} UPSTREAM SKILLS LABELS EXPORTS OUT

SKILLS holds the skills to 2026-27 and on the mornings of the export files, from
``m15_replica_mornings.py``. ``skills`` adds three-point % in EPM's form, writes the features and the
minutes the games use, ``sums`` adds features up by season, ``carry`` takes every feature through the
daily RAPM on those mornings. ``search`` picks the structure (label seasons, pulls, inputs, targets,
size of the priors) that comes closest to EPM on the 2023-24 and 2026-27 files for a fixed half of the
players (ADR-0148). The SPM's weights are fitted on our own outcomes of 2003-04 to 2022-23, the seasons
EPM documents. ``agree`` compares the other half too. No market data is read, and no margin of 2024-26.
Prints aggregates only.
"""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Any

import m15_epm_implied as implied
import m15_replica_mornings as mornings
import m15_replica_prior as rp
import m15_stage2 as first
import numpy as np
import pandas as pd
from scipy.linalg import solve_triangular  # type: ignore[import-untyped]

from bil.models import skills_1031 as sk
from bil.models import slice_1038 as sl
from bil.models import spm_1038 as sp
from bil.models import stage2_1038 as s2

SPM_SEASONS, TRACK_SEASONS = range(2004, 2024), range(2018, 2024)  # as EPM documents them
CUT = SPM_SEASONS[-1] + 1  # every weight is fitted on seasons before this one
FT_LIFE, FT_PULL = 24_000.0, 200.0  # possessions and attempts behind three-point %
NAMES = ("two-point points", "three-point points", "free-throw points", *sl.COUNTS, "minutes",
         *(k if isinstance(k, str) else k[1] for k in (*s2.OFFENSE, *s2.DEFENSE)),
         "height", "weight", "age", "age squared",
         "two-point %", "three-point %", "free-throw %", "usage", "points",
         "rim shots", "rim points", "other twos", "points of other twos",
         "guarded threes", "guarded points", "guarded twos alone", "rim allowed alone",
         "draft", "undrafted", "rookie", "second season", "experience", "drafted rookie", "new", "newish", "career")  # fmt: skip
K = len(NAMES)
WIDE = 2 * K  # every feature, then every feature times how much more than usual he plays
BOX, BODY = tuple(range(s2.BOX)), tuple(range(s2.BOX + 16, s2.BOX + 20))
PLAIN = tuple(range(s2.BOX + 20, s2.BOX + 25))
SHOTS, FACED = tuple(range(s2.BOX + 25, s2.BOX + 29)), tuple(range(s2.BOX + 29, s2.BOX + 33))
PAST, EXPOSED = tuple(range(s2.BOX + 33, s2.BOX + 39)), tuple(range(s2.BOX + 39, s2.BOX + 42))
MOVES = tuple(range(s2.BOX, s2.BOX + len(s2.OFFENSE)))
GUARDS = tuple(range(s2.BOX + len(s2.OFFENSE), s2.BOX + 16))
#: Memory in days and in possessions, pull in opportunities, and level and slope of what a player is
#: pulled to. Read off EPM's 2023-24 and 2026-27 files for the choosers (ADR-0148); what players like him
#: do is our own fit
CLOCKS = {
    "two_rate": (583.4, 1014, 8.85, -0.14, 0.49),
    "three_rate": (774.5, 950.6, 3.34, -0.17, 0.21),
    "ft_rate": (798, 2360, 10.8, -0.30, 0.18),
    "oreb_rate": (7413, 3090, 5.07, 0.40, 0.42),
    "dreb_rate": (5728, 2183, 17.9, -0.01, 0.52),
    "assists": (423.6, 1854, 6.47, -0.45, 0.69),
    "turnovers": (1288, 3733, 8.93, -0.05, 0.76),
    "steals": (5821, 6761, 10.8, -0.11, 0.55),
    "blocks": (3420, 3048, 1.87, 0.34, 0.46),
    "two_pct": (623.7, 1.91e+04, 54.1, 0.00, 1.18),
    "ft_pct": (829.9, 1.758e+04, 16.1, -0.01, 0.68),
    "points": (414, 2051, 44.6, -0.29, 0.17),
}  # fmt: skip
#: The same for minutes a game, with memory in days and in games: the short one, the long one
AHEAD = ((37.4, 2.49, 8.95), (3590.0, 26.1, 337.0), -0.44, 0.50)
REGULAR = 20.0  # minutes they are measured against
RAPMS = tuple((300.0, pull, thin) for pull, thin in (
    (3000.0, 0.0), (4000.0, 0.0), (6000.0, 0.0), (8000.0, 0.0), (4000.0, 4.0), (6000.0, 4.0), (8000.0, 4.0), (12_000.0, 4.0), (16_000.0, 4.0)))  # fmt: skip
TARGET = {"offense": "actual", "defense": "both"}
EPOCH = pd.Timestamp("1990-01-01")


# --- Skills ------------------------------------------------------------------------------------------


def three_pct(skills: Path, near: dict[str, dict[str, np.ndarray]], cut: int = CUT) -> np.ndarray:
    """Three-point % pulled to what his free-throw % and three-point volume suggest.

    The form, memory and pull were read off EPM's 2023-24 files; the weights are fitted on next games
    up to 2022-23, with players of few attempts counting for more than their attempts.
    """
    r = np.load(skills / "rows.npz")
    g = sk.Games(*(r[k] for k in ("player", "day", "season", "playoffs", "opponent", "poss", "age", "traits")))  # fmt: skip
    s = sk.Stat(r["n_three_pct"], r["d_three_pct"], True)
    z = {
        k: {"rate": near["rate"][k], "league": near["league"][k]} for k in ("three_rate", "ft_pct")
    }
    lg = near["league"]["three_pct"]
    n, e = (np.nan_to_num(v) for v in sk.expected(s, lg, np.zeros(len(lg))))
    m = sk.Matrix(g, np.ones(len(lg), dtype=bool))
    top, base = m.sums((n, e), 1e4, FT_LIFE)
    volume = np.exp(first_against(z["three_rate"], False))
    form = np.nan_to_num(np.column_stack([np.ones(len(lg)), first_against(z["ft_pct"], True), volume]))  # fmt: skip
    pull = FT_PULL / (base + FT_PULL)
    own = top / (base + FT_PULL)
    at = np.flatnonzero(s.held & ~np.isnan(lg) & (g.season >= SPM_SEASONS[0]) & (g.season < cut))  # fmt: skip
    weight = s.d[at] / (1 + base[at] / FT_PULL)
    x = pull[at, None] * form[at]
    heavy = (x * weight[:, None]).T
    beta = np.linalg.solve(heavy @ x + np.eye(3), heavy @ (s.n[at] / s.d[at] - lg[at] - own[at]))
    return np.asarray(lg + own + pull * (form @ beta))


def first_against(z: dict[str, np.ndarray], share: bool) -> np.ndarray:
    a, b = z["rate"], z["league"]
    if share:
        return np.asarray(np.nan_to_num(a - b))
    return np.asarray(np.nan_to_num(np.clip(np.log(np.maximum(a, 1e-6) / np.maximum(b, 1e-6)), -3, 3)))  # fmt: skip


def clocked(job: tuple[str, Path, int]) -> tuple[np.ndarray, np.ndarray]:
    """A skill with EPM's memory and pull, before each game, and the league's level.

    Games are measured against the league of their day. The pull goes to a weakened version of what
    players of his size, position and experience did up to 2022-23. Only shares move with age.
    """
    stat, skills, cut = job
    r = np.load(skills / "rows.npz")
    real = r["base"] >= 0 if "base" in r.files else np.ones(len(r["day"]), dtype=bool)
    every, g = mornings.games_of(r), mornings.games_of(r, real)
    share = stat.endswith("pct")
    if stat == "points":
        n, d = 2 * r["n_two_pct"] + 3 * r["n_three_pct"] + r["n_ft_pct"], r["d_two_rate"]
        n = np.where(np.nan_to_num(d) > 0, np.nan_to_num(n), np.nan)
    else:
        n, d = r[f"n_{stat}"], r[f"d_{stat}"]
    s = sk.Stat(n[real], d[real], share)
    lg = sk.league(g, s)
    usual = np.zeros(len(lg)) if share else np.ones(len(lg))
    days, played, pull, level, slope = CLOCKS[stat]
    p = sk.prepare(g, s, lg, usual, cut)
    if not share:  # counts do not move with age
        n, e = sk.expected(s, lg, usual)
        p = replace(p, n=n, e=e, curve=np.zeros(2), now=np.nan_to_num(lg))
    league = mornings.spread(lg, real, np.nan)
    if not real.all():
        league[~real] = mornings.level(g, s, lg, mornings.games_of(r, ~real))
    p = mornings.widened(p, share, real, every, league)
    mean = level + slope * p.mean if share else np.exp(level) * np.maximum(p.mean, 1e-6) ** slope
    m = sk.Matrix(every, np.ones(len(real), dtype=bool))
    top, base = m.sums((np.nan_to_num(p.n), np.nan_to_num(p.e)), days, played)
    return sk.forecast(top, base, pull, mean, p.now, share), league


def minutes_ahead(skills: Path, cut: int = CUT) -> np.ndarray:
    """Minutes a game when he plays, as EPM lists them, from his earlier games.

    A short memory over a long one over what players of his size, pick and experience usually get. The
    memories and pulls were read off EPM's listed minutes of half the players (ADR-0148); the traits'
    weights are fitted on minutes played up to 2022-23. A game he sat out changes nothing.
    """
    r = np.load(skills / "rows.npz")
    real = r["base"] >= 0 if "base" in r.files else np.ones(len(r["day"]), dtype=bool)
    m = np.where(real, np.nan_to_num(r["m"]), 0.0)
    played = np.where(m > 0, 1.0, np.nan)
    every = replace(mornings.games_of(r), possessions=np.nan_to_num(played))  # memory counts games
    g = replace(mornings.games_of(r, real), possessions=every.possessions[real])
    s = sk.Stat((m * played)[real], played[real], False)
    lg, usual = np.full(real.sum(), REGULAR), np.ones(real.sum())
    n, e = sk.expected(s, lg, usual)
    p = replace(sk.prepare(g, s, lg, usual, cut), n=n, e=e, curve=np.zeros(2), now=lg)
    p = mornings.widened(p, False, real, every, np.full(len(real), REGULAR))
    matrix, sums = sk.Matrix(every, np.ones(len(real), dtype=bool)), (np.nan_to_num(p.n), np.nan_to_num(p.e))  # fmt: skip
    short, long, level, slope = AHEAD
    mean = np.exp(level) * np.maximum(p.mean, 1e-6) ** slope
    for days, games, pull in (long, short):
        top, base = matrix.sums(sums, days, games)
        mean = (top + pull * mean) / (base + pull)
    return np.asarray(REGULAR * mean)


SHOT_SKILLS = ("rim_rate", "rim_pct", "mid_rate", "mid_pct")
MATCHED = ("guarded_three_pct", "guarded_points", "guarded_two_pct", "rim_allowed")
Table = dict[str, np.ndarray]


def described(a: Table, b: Table, minutes: np.ndarray, body: np.ndarray) -> np.ndarray:
    """The features of ``NAMES`` from skills ``a`` against the league ``b``, all by stat."""
    shares = [100 * (a[k] - b[k]) for k in ("two_pct", "three_pct", "ft_pct")]
    use = [100 * (v["two_rate"] + v["three_rate"] + 0.44 * v["ft_rate"] + v["turnovers"]) for v in (a, b)]  # fmt: skip
    where = []
    for k in ("rim", "mid"):
        n = a[f"{k}_rate"]
        where += [100 * (n - b[f"{k}_rate"]), 200 * n * (a[f"{k}_pct"] - b[f"{k}_pct"])]
    return np.column_stack([s2.features(a, b, minutes), body, *shares, use[0] - use[1], 100 * (a["points"] - b["points"]),
                            *where, *(100 * (a[k] - b[k]) for k in MATCHED)])  # fmt: skip


def more(x: np.ndarray) -> np.ndarray:
    """A player's average minutes over the usual ones, less one."""
    return np.asarray(np.exp(x[:, NAMES.index("minutes")] / 10) - 1)


def exposure(player: np.ndarray, possessions: np.ndarray) -> np.ndarray:
    """How new a player is to the league: two fading marks and the log of his earlier possessions."""
    before = np.cumsum(possessions) - possessions
    first_row = np.r_[True, np.diff(player) != 0]
    career = before - np.maximum.accumulate(np.where(first_row, before, 0))
    return np.column_stack([np.exp(-career / 1000), np.exp(-career / 5000), np.log(career + 500) - 9])  # fmt: skip


def skilled(skills: Path, cut: int = CUT) -> tuple[Table, Table]:
    """Every skill in the replica's form and the league's level."""
    rate, league = {}, {}
    for s in (*first.ALL, *SHOT_SKILLS, "guarded_three_pct", "guarded_points"):
        with np.load(skills / f"skill-{s}.npz") as z:
            rate[s], league[s] = z["rate"], z["league"]
    none = np.isnan(rate["two_rate"])
    with ProcessPoolExecutor(6) as pool:
        for s, made in zip(
            CLOCKS, pool.map(clocked, [(s, skills, cut) for s in CLOCKS]), strict=True
        ):
            if np.isnan(made[0][~none]).any():
                raise ValueError(f"{s} is empty where a player has a history")
            rate[s], league[s] = made
    rate["three_pct"] = three_pct(skills, {"rate": rate, "league": league}, cut)
    for s in rate:
        rate[s] = np.where(none, np.nan, rate[s])
    return rate, league


def features(skills: Path, out: Path, cut: int = CUT) -> None:
    rate, league = skilled(skills, cut)
    none = np.isnan(rate["two_rate"])
    r = np.load(skills / "rows.npz")
    age = (r["age"] - 27) / 5
    body = np.column_stack([r["traits"][:, 0], r["traits"][:, 2], age, age**2])
    past = np.nan_to_num(r["traits"][:, 5:11])  # pick, undrafted, rookie, second season, experience
    seen = exposure(r["player"], np.where(r["m"] > 0, r["poss"], 0.0))
    # Ratings use a plain ten-game average; EPM's kind of minutes brought them no closer
    x = np.column_stack([described(rate, league, s2.playing_time(r["player"], r["m"]), body), past, seen])  # fmt: skip
    x[none] = 0
    # Shots by place, tracking and matchups start in later seasons
    x = np.where(np.isnan(x) & (r["season"] <= TRACK_SEASONS[0])[:, None], 0.0, x)
    late = (r["season"] > TRACK_SEASONS[0]) & ~none
    if np.isnan(x[late]).any() or (x[late].std(0) < 1e-9).any():
        raise ValueError("a feature is empty")
    out.mkdir(parents=True, exist_ok=True)
    np.save(out / "x.npy", np.column_stack([x, more(x)[:, None] * x]).astype(np.float32))
    np.save(out / "minutes.npy", minutes_ahead(skills, cut))
    np.savez(out / "skills.npz", **{f"rate {k}": v for k, v in rate.items()}, **{f"league {k}": v for k, v in league.items()})  # fmt: skip
    (out / "rows.npz").unlink(missing_ok=True)
    (out / "rows.npz").symlink_to(skills / "rows.npz")


def sums(out: Path, cut: int = CUT) -> None:
    """Each player's features of a season, weighted by possessions."""
    r, x = np.load(out / "rows.npz"), np.load(out / "x.npy", mmap_mode="r")
    save = {}
    for season in range(SPM_SEASONS[0], cut):
        at = np.flatnonzero((r["season"] == season) & (r["m"] > 0))
        ids, who = np.unique(r["player"][at], return_inverse=True)
        poss = r["poss"][at]
        save[f"ids {season}"], save[f"base {season}"] = ids, np.bincount(who, poss)
        save[f"top {season}"] = np.column_stack([np.bincount(who, v) for v in (np.asarray(x[at]) * poss[:, None]).T])  # fmt: skip
    np.savez(out / "seasons.npz", **save)


# --- SPM ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Form:
    """How one side's prior is made."""

    use: str = "box"
    window: int = 0  # seasons in a label; 0 for all
    pull: float = 4000.0
    lucky: float = 0.0  # share of shooting luck taken out of the labels
    box: float = 0.03
    track: float = 0.03
    blend: float = 0.5  # weight of the tracking model
    size: float = 1.0  # the prior's scale
    even: float = 1.0  # power of a player's possessions in the regression
    guards: str = "all"  # which tracking the second model of defense has
    fresh: bool = False  # that model starts from nothing, not from the box model
    late_window: int = 0
    late_pull: float = 4000.0
    late_lucky: float = 0.0
    tilt: float = 0.0  # how much more a prior counts for who plays twice the usual minutes
    learned: bool = False  # whether our own fit may weigh a stat by playing time
    known: str = "nothing"  # what of a player's past counts beside his stats
    recent: float = 0.0  # seasons after which a label counts half; 0 for no fade
    #: Points by which a player without a game in the league starts lower on offense, higher on defense
    low: float = 0.0
    #: The same for a mark that fades five times as fast, over his first months
    first: float = 0.0


KNOWN = {"nothing": (), "draft and years": PAST, "exposure": EXPOSED, "both": PAST + EXPOSED}
POINTS = (NAMES.index("points"),)


def some(*names: str) -> tuple[int, ...]:
    return tuple(NAMES.index(n) for n in names)


#: Each side with the stats of that side alone
ATTACK = some("two-point points", "three-point points", "free-throw points", "two_rate", "three_rate", "ft_rate",
              "turnovers", "assists", "oreb_rate", "minutes", "points")  # fmt: skip
STOPS = some("dreb_rate", "steals", "blocks", "fouls", "minutes")
OWN = {"attack": ATTACK, "attack and shots": ATTACK + SHOTS, "attack and steals": ATTACK + some("steals"),
       "stops, usage and body": STOPS + some("usage", "ft_rate") + BODY, "stops and usage": STOPS + some("usage"),
       "stops, usage and steal": STOPS + some("usage", "ft_rate", "age squared"),
       "stops": STOPS, "stops and body": STOPS + BODY, "stops and size": STOPS + BODY[:2],
       "stops, threes and boards": STOPS + some("three_rate", "oreb_rate"),
       "stops, threes, boards and body": STOPS + some("three_rate", "oreb_rate") + BODY}  # fmt: skip
USES = {"box": BOX, "box and points": BOX + POINTS, "box, points and movement": BOX + POINTS + MOVES, "box, points and shots": BOX + POINTS + SHOTS, "box and body": BOX + BODY, "box and movement": BOX + MOVES, "box and shots": BOX + SHOTS,
        "box, movement and body": BOX + MOVES + BODY, "box, shots and body": BOX + SHOTS + BODY,
        "plain and body": BOX[3:] + PLAIN + BODY, "box, shots and movement": BOX + SHOTS + MOVES,
        "all but plain": BOX + SHOTS + MOVES + BODY, "all": BOX + MOVES + BODY + PLAIN + SHOTS}  # fmt: skip


USES |= OWN
KEY = some(
    "rim_defended",
    "rim_allowed",
    "dreb_chances",
    "dreb_won",
    "guarded_two_pct",
    "guarded_turnovers",
)
READ = some("rim_defended", "rim allowed alone", "dreb_chances", "guarded_turnovers")
WATCH = {"read": READ, "read and boards won": READ + some("dreb_won"), "read and twos": READ + some("dreb_won", "guarded twos alone"),
         "read and hustle": READ + some("dreb_won", "contested", "deflections"), "key": KEY, "key and faced": KEY + FACED[:2], "faced": GUARDS + FACED, "key with shares": KEY + FACED,
         "all": GUARDS, "without matchups": GUARDS[:-3], "rim and hustle": GUARDS[:5], "rim": GUARDS[:2],
         "rim and matchups": GUARDS[:2] + GUARDS[-3:]}  # fmt: skip


class Bench:
    def __init__(self, labels: Path, out: Path, cut: int = CUT) -> None:
        self.whole = {}
        self.box, self.track = (range(v[0], cut) for v in (SPM_SEASONS, TRACK_SEASONS))
        for s in self.box:
            with np.load(labels / f"season-{s}.npz") as z:
                self.whole[s] = sp.Season(z["players"], z["gram"], z["right"])
        self.z = dict(np.load(out / "seasons.npz"))
        self.label = lru_cache(None)(lambda a, b, pull: sp.label([self.whole[s] for s in range(a, b + 1)], pull))  # fmt: skip
        self.rows = lru_cache(None)(self._rows)

    def _rows(self, a: int, b: int, pull: float, side: int, even: float) -> sp.Rows:
        players, value, mass = self.label(a, b, pull)
        span = range(a, b + 1)
        ids, who = np.unique(np.concatenate([self.z[f"ids {s}"] for s in span]), return_inverse=True)  # fmt: skip
        top = np.concatenate([self.z[f"top {s}"] for s in span])
        base = np.bincount(who, np.concatenate([self.z[f"base {s}"] for s in span]))
        x = np.column_stack([np.bincount(who, v) for v in top.T]) / np.maximum(base, 1e-9)[:, None]
        _, i, j = np.intersect1d(players, ids, return_indices=True)
        return sp.rows(x[j], value[side, i], mass[side, i] ** even)

    def fit(self, c: Form, side: int) -> np.ndarray:
        """What each feature is worth on one side."""

        def part(seasons: range, use: tuple[int, ...], ridge: float, start: np.ndarray | None,
                 window: int, pull: float, lucky: float) -> np.ndarray:  # fmt: skip
            a, b = seasons[0], seasons[-1]
            spans = [(a, b)] if window == 0 else [(max(a, e - window + 1), e) for e in range(min(a + window - 1, b), b + 1)]  # fmt: skip
            some, at = [], np.array(use + tuple(j + K for j in use) if c.learned else use)
            mix = np.array([1 - lucky, lucky, 0.0])
            for span in spans:
                p = self.rows(*span, pull, side, c.even)
                fade = 2.0 ** ((span[1] - b) / c.recent) if c.recent else 1.0
                some.append(sp.Rows(p.weight * fade, p.mean[at], p.gram[np.ix_(at, at)] * fade, p.right[at] @ mix[:, None] * fade))  # fmt: skip
            out = np.zeros(WIDE)
            out[at] = sp.spm(some, ridge, None if start is None else start[at, None])[:, 0]
            return out

        def tilted(w: np.ndarray) -> np.ndarray:
            out = np.r_[w[:K], w[K:] + c.tilt * w[:K]]
            sign = 1 if side == 0 else -1
            out[NAMES.index("newish")] -= c.low * sign
            out[NAMES.index("new")] -= c.first * sign
            return out

        box = part(self.box, USES[c.use] + KNOWN[c.known], c.box, None, c.window, c.pull, c.lucky)
        if side == 0 or c.blend == 0:
            return tilted(c.size * box)
        late = part(self.track, USES[c.use] + KNOWN[c.known] + WATCH[c.guards], c.track, None if c.fresh else box,
                    c.late_window, c.late_pull, c.late_lucky)  # fmt: skip
        return tilted(c.size * ((1 - c.blend) * box + c.blend * late))


# --- Mornings ----------------------------------------------------------------------------------------


def choosing(folder: str, date: pd.Timestamp) -> bool:
    """Whether an old file may set the structure: the dates within the regular season of 2023-24."""
    return folder == "structure" and pd.Timestamp("2023-10-25") <= date <= pd.Timestamp("2024-04-15")  # fmt: skip


def boards(exports: Path) -> dict[int, tuple[str, pd.DataFrame]]:
    out = {}
    for folder in ("structure", "live-version"):
        for f in sorted((exports / folder).glob("*.csv")):
            d = pd.Timestamp(f.stem[-10:])
            if choosing(folder, d) or folder == "live-version":
                e = pd.read_csv(f, usecols=["nba_id", "p_mpg", "oepm", "depm"]).dropna()
                out[(d - EPOCH).days] = folder, e.set_index("nba_id")
    return out


def carry(job: tuple[Path, Path, Path, float]) -> None:
    """For every file: each feature carried through the RAPM, and what possessions alone say."""
    upstream, exports, out, life = job
    sp.targets = implied.lucky  # the replay reads its targets through this name
    k = WIDE
    play = rp.Replay(upstream, out, {}, life, 2027)
    files = boards(exports)
    todo, rows = sorted(files), {}
    for _, day, *_ in play.days():
        while todo and day >= todo[0]:
            when = todo.pop(0)
            folder, e = files[when]
            n, c = play.rapm.n, sp.CONTEXT
            spot, known, gram, held = mornings.standing(play, when, day)
            x = np.zeros((n, k))
            x[:-1] = np.asarray(play.x[spot]) * known[:, None]
            mu = np.zeros((2 * n, 2 * k))
            mu[:n, :k], mu[n:, k:] = x, x
            at = np.searchsorted(play.ids, e.index.to_numpy())
            ok = play.ids[np.minimum(at, len(play.ids) - 1)] == e.index.to_numpy()
            at, e = at[ok], e[ok]
            mass = np.diag(gram)
            seen = np.flatnonzero(mass > 1e-6)
            right = np.column_stack([held, -gram[:, c:] @ mu])[seen]
            for _, pull, thin in (v for v in RAPMS if v[0] == life):
                soft = 1 / (1 + thin * sp.THIN / (mass[c:].reshape(2, n).mean(0) + sp.THIN))
                part = gram[np.ix_(seen, seen)]
                part[np.diag_indices(len(seen))] += np.r_[np.full(c, 1e-6), pull * soft, pull * soft][seen]  # fmt: skip
                lower = np.linalg.cholesky(part)
                found = solve_triangular(lower, solve_triangular(lower, right, lower=True), lower=True, trans="T")  # fmt: skip
                if not np.allclose(part @ found, right, rtol=1e-6, atol=1e-6 * np.abs(right).max()):
                    raise ArithmeticError("the solution does not satisfy its equations")
                beta = np.zeros((len(mass), right.shape[1]))
                beta[seen] = found
                beta = beta[c:]
                beta[:, 3:] += mu
                about = np.column_stack([np.full(len(at), when), e.index, e.p_mpg, e.oepm, e.depm])
                rows.setdefault((folder, pull, thin), []).append(np.column_stack([about, beta[at], beta[n + at]]))  # fmt: skip
        if not todo:
            break
    np.savez(out / f"carried-{life:g}.npz", **{f"{f} {p:g} {t:g}": np.concatenate(v).astype(np.float32) for (f, p, t), v in rows.items()})  # fmt: skip


def rated(z: np.ndarray, side: int, attack: np.ndarray, defend: np.ndarray) -> np.ndarray:
    """One side's ratings of the players in ``z`` from both sides' weights."""
    k = WIDE
    m = 3 + 2 * k
    b = z[:, 5 + side * m : 5 + (side + 1) * m]
    out: np.ndarray = b[:, :3] @ np.array(implied.TARGETS[TARGET["defense" if side else "offense"]]) + b[:, 3:] @ np.r_[attack, defend]  # fmt: skip
    return out


def agreement(a: np.ndarray, b: np.ndarray, w: np.ndarray) -> dict[str, float]:
    c = np.cov(np.vstack([a, b]), aweights=w)
    gap = np.average(a - b, weights=w)
    return {"r": float(c[0, 1] / np.sqrt(c[0, 0] * c[1, 1])), "spread": float(np.sqrt(c[0, 0] / c[1, 1])),
            "mean": float(gap), "miss": float(np.sqrt(np.average((a - b - gap) ** 2, weights=w)))}  # fmt: skip


def loaded(out: Path, folder: str) -> dict[tuple[float, float, float], np.ndarray]:
    made = {}
    for life in sorted({v[0] for v in RAPMS}):
        with np.load(out / f"carried-{life:g}.npz") as f:
            for v in RAPMS:
                if v[0] == life:
                    made[v] = f[f"{folder} {v[1]:g} {v[2]:g}"].astype(float)
    return made


ERAS = ("structure", "live-version")


def era(date: pd.Timestamp) -> str:
    """Which files say how newcomers start: those of 2026-27 from October 2026, those of 2023-24 before."""
    return ERAS[int(date >= pd.Timestamp("2026-10-01"))]


def both(out: Path) -> dict[tuple[float, float, float], np.ndarray]:
    old, new = loaded(out, "structure"), loaded(out, "live-version")
    return {k: np.concatenate([old[k], new[k]]) for k in old}


def choosers(player: np.ndarray) -> np.ndarray:
    """Half of the players set the structure, on the dates of 2023-24 and 2026-27; the others check it."""
    out: np.ndarray = np.random.default_rng(1047).permutation(10_007)[player.astype(np.int64) % 10_007] % 2 == 0  # fmt: skip
    return out


PULLS = (250.0, 500.0, 1000.0, 2000.0, 4000.0, 8000.0, 16_000.0, 32_000.0)
RIDGES = (0.001, 0.003, 0.01, 0.03, 0.1, 0.3, 1.0, 3.0, 10.0)
GRIDS: dict[str, tuple[Any, ...]] = {
    "use": tuple(USES), "window": (0, 3, 5, 8), "pull": PULLS, "lucky": (0.0, 0.5, 1.0), "box": RIDGES,
    "size": (0.7, 0.8, 0.9, 1.0, 1.1, 1.2, 1.35, 1.5, 1.75, 2.0, 2.5), "even": (0.0, 0.25, 0.5, 0.75, 1.0),
    "tilt": (0.0, 0.1, 0.2, 0.3, 0.4, 0.6, 0.8), "learned": (False, True),
    "known": tuple(KNOWN), "recent": (0.0, 2.0, 4.0, 8.0, 16.0), "low": (-1.0, -0.5, 0.0, 0.5, 1.0, 1.5, 2.0),
}  # fmt: skip
MORE: dict[str, tuple[Any, ...]] = {
    "blend": (0.0, 0.25, 0.5, 0.75, 1.0), "track": RIDGES, "guards": tuple(WATCH), "fresh": (False, True),
    "late_window": (0, 1, 2, 3, 4), "late_pull": PULLS, "late_lucky": (0.0, 0.5, 1.0),
}  # fmt: skip
STARTS = 12
NEAR = 6


Found = tuple[float, Form, tuple[float, float, float]]


def descend(job: tuple[Path, Path, str, int, tuple[Form, ...], Found | None]) -> Found:
    """From a random start, one setting after the other; offense is given when defense is searched.

    A start from what was ``found`` has five of its settings drawn anew.
    """
    labels, out, side, seed, offense, found = job
    bench = Bench(labels, out)
    z = {k: v[choosers(v[:, 1])] for k, v in both(out).items()}
    i, grids = int(side == "defense"), GRIDS | (MORE if side == "defense" else {})
    rng = np.random.default_rng([1047, i, seed])
    form = Form(**{k: v[rng.integers(len(v))] for k, v in grids.items()} | ({} if i else {"blend": 0.0}))  # fmt: skip
    if found:
        names = rng.choice(list(grids), 5, replace=False)
        form = replace(found[1], **{k: grids[k][rng.integers(len(grids[k]))] for k in names})
    fit = lru_cache(None)(bench.fit)
    other = np.mean([fit(v, 0) for v in offense], axis=0) if offense else np.zeros(WIDE)

    @lru_cache(None)
    def miss(f: Form, v: tuple[float, float, float]) -> float:
        t, w = z[v], fit(f, i)
        made = rated(t, i, other if i else w, w if i else other)
        return agreement(made, t[:, 3 + i], t[:, 2])["miss"]

    rapm = found[2] if found else RAPMS[rng.integers(len(RAPMS))]
    while True:
        before = miss(form, rapm)
        for name, values in grids.items():
            form = min((form, *(replace(form, **{name: q}) for q in values)), key=lambda f: miss(f, rapm))  # noqa: B023  # fmt: skip
        rapm = min((rapm, *RAPMS), key=lambda v: miss(form, v))  # noqa: B023
        if miss(form, rapm) > before - 1e-4:
            return miss(form, rapm), form, rapm


def search(labels: Path, out: Path) -> dict[str, Any]:
    """The structure closest to EPM for the choosers on the 2023-24 and 2026-27 files, by the distance
    left after the mean."""
    said: dict[str, Any] = {}
    offense: tuple[Form, ...] = ()
    with ProcessPoolExecutor(6) as pool:
        for side in ("offense", "defense"):
            tried = sorted(pool.map(descend, [(labels, out, side, k, offense, None) for k in range(STARTS)]), key=lambda t: t[0])  # fmt: skip
            again = [(labels, out, side, STARTS + k, offense, tried[k % 3]) for k in range(STARTS)]
            tried = sorted([*tried, *pool.map(descend, again)], key=lambda t: t[0])
            miss, form, rapm = tried[0]
            # Settings far apart come out equally near, so the best few are averaged
            near = tuple(dict.fromkeys(f for _, f, v in tried if v == rapm))[:NEAR]
            offense = near
            said[side] = {"form": asdict(form), "near": [asdict(f) for f in near], "rapm": rapm, "miss": miss, "all starts": [t[0] for t in tried]}  # fmt: skip
    (out / "search.json").write_text(json.dumps(said, indent=1))
    return said


LOWER = (-2.0, -1.5, -1.0, -0.5, 0.0, 0.5, 1.0, 1.5)  # added to a form's own start
FIRST = (-1.0, -0.75, -0.5, -0.25, 0.0, 0.25, 0.5, 0.75, 1.0)


def newcomers(labels: Path, out: Path) -> dict[str, Any]:
    """How much lower new players start on offense, by season, for the same choosers.

    EPM rates newcomers otherwise in 2026-27 than in 2023-24. A whole structure for each season fits the
    choosers better but the other players' defense worse, so everything else is shared.
    """
    said, bench = json.loads((out / "search.json").read_text()), Bench(labels, out)
    forms = [Form(**f) for f in said["offense"]["near"]]
    defend = np.mean([bench.fit(Form(**f), 1) for f in said["defense"]["near"]], axis=0)
    fit = lru_cache(None)(bench.fit)
    said["newcomers"] = {}
    for folder in ERAS:
        z = loaded(out, folder)[tuple(said["offense"]["rapm"])]
        z = z[choosers(z[:, 1])]

        def miss(v: tuple[float, float], z: np.ndarray = z) -> float:
            w = np.mean([fit(replace(f, low=f.low + v[0], first=v[1]), 0) for f in forms], axis=0)
            return agreement(rated(z, 0, w, defend), z[:, 3], z[:, 2])["miss"]

        low, first_ = min(((i, j) for i in LOWER for j in FIRST), key=miss)
        said["newcomers"][folder] = {"low": low, "first": first_, "miss": miss((low, first_)), "miss without": miss((0.0, 0.0))}  # fmt: skip
    (out / "search.json").write_text(json.dumps(said, indent=1))
    return dict(said["newcomers"])


def chosen(labels: Path, out: Path, when: str = ERAS[1], cut: int = CUT) -> tuple[np.ndarray, np.ndarray, dict[str, tuple[float, float, float]]]:  # fmt: skip
    """Both sides' weights and RAPM settings, with newcomers as in the season of ``when``."""
    said, bench = json.loads((out / "search.json").read_text()), Bench(labels, out, cut)
    new = said["newcomers"][when]
    forms = {s: [Form(**f) for f in said[s]["near"]] for s in ("offense", "defense")}
    forms["offense"] = [replace(f, low=f.low + new["low"], first=new["first"]) for f in forms["offense"]]  # fmt: skip
    a, d = (np.mean([bench.fit(f, i) for f in v], axis=0) for i, v in enumerate(forms.values()))
    return a, d, {s: tuple(said[s]["rapm"]) for s in forms}  # type: ignore[misc]


def agree(labels: Path, out: Path) -> dict[str, Any]:
    said: dict[str, Any] = {}
    for folder in ERAS:
        a, d, rapm = chosen(labels, out, folder)
        z = loaded(out, folder)
        made, w = [], z[RAPMS[0]][:, 2]
        for i, side in enumerate(("offense", "defense")):
            t = z[rapm[side]]
            made.append((rated(t, i, a, d), t[:, 3 + i]))
        made.append((made[0][0] + made[1][0], made[0][1] + made[1][1]))
        chose = choosers(z[RAPMS[0]][:, 1])
        for who, on in {"players who chose": chose, "other players": ~chose}.items():
            for side, (ours, theirs) in zip(("offense", "defense", "total"), made, strict=True):
                said[f"{folder}, {who}, {side}"] = agreement(ours[on], theirs[on], w[on])
            said[f"{folder}, {who}, players and dates"] = int(on.sum())
    (out / "agree.json").write_text(json.dumps(said, indent=1))
    return said


def everywhere(upstream: Path, labels: Path, exports: Path, out: Path) -> dict[str, Any]:
    """Agreement on every export file, by date, with everything chosen before.

    A file after a season's last game is read from the state of that day, not of the next October.
    """
    sp.targets = implied.lucky
    weights = {e: chosen(labels, out, e) for e in ERAS}
    rapm = weights[ERAS[0]][2]
    life = rapm["offense"][0]
    if life != rapm["defense"][0]:
        raise ValueError("both sides need one memory")
    play = rp.Replay(upstream, out, {}, life, 2027)
    files = {}
    for f in exports.glob("*/*.csv"):
        e = pd.read_csv(f, usecols=["nba_id", "p_mpg", "oepm", "depm"]).dropna().set_index("nba_id")
        files[(pd.Timestamp(f.stem[-10:]) - EPOCH).days] = f.parent.name, f.stem[-10:], e
    todo, said = sorted(files), {}
    parts: dict[str, list[np.ndarray]] = {}

    def read(when: int, day: int) -> None:
        folder, date, e = files[when]
        a, d, _ = weights[era(pd.Timestamp(date))]
        spot, known, gram, right = mornings.standing(play, when, day)
        x = np.asarray(play.x[spot]) * known[:, None]
        mu = np.zeros((2, play.rapm.n))
        mu[:, :-1] = x @ a, x @ d
        kept = play.rapm.gram, play.rapm.right
        play.rapm.gram, play.rapm.right = gram, right
        both = [play.rapm.solve(mu.ravel(), rapm[s][1], rapm[s][1], rapm[s][2], [implied.TARGETS[TARGET[s]]])[sp.CONTEXT :, 0].reshape(2, -1)[i]
                for i, s in enumerate(TARGET)]  # fmt: skip
        play.rapm.gram, play.rapm.right = kept
        at = np.searchsorted(play.ids, e.index.to_numpy())
        ok = play.ids[np.minimum(at, len(play.ids) - 1)] == e.index.to_numpy()
        at, e = at[ok], e[ok]
        z = np.column_stack([both[0][at], both[1][at], e.oepm, e.depm, e.p_mpg])
        said[date] = {"file": folder, "players": len(z)} | compared(z)
        group = folder if folder != "structure" or choosing(folder, pd.Timestamp(date)) else "season ends and starts"  # fmt: skip
        parts.setdefault(group, []).append(z)

    for _, day, *_ in play.days():
        while todo and day >= todo[0]:
            read(todo.pop(0), day)
        last = day
    for when in todo:
        if when - last > 9:
            raise ValueError("a file is far after the last game")
        read(when, last)
    said |= {f"all of {g}": compared(np.concatenate(v)) | {"files": len(v)} for g, v in parts.items()}  # fmt: skip
    said["all files"] = compared(np.concatenate([q for v in parts.values() for q in v])) | {"files": len(files)}  # fmt: skip
    (out / "everywhere.json").write_text(json.dumps(said, indent=1))
    return said


def compared(z: np.ndarray) -> dict[str, Any]:
    made = {"offense": (z[:, 0], z[:, 2]), "defense": (z[:, 1], z[:, 3]), "total": (z[:, 0] + z[:, 1], z[:, 2] + z[:, 3])}  # fmt: skip
    return {k: {i: round(v, 3) for i, v in agreement(*q, z[:, 4]).items()} for k, q in made.items()}


def solved(job: tuple[Path, Path, Path, int]) -> int:
    """Every listed player's offense and defense on every game day of a season, as rated in 2026-27.

    The game model's weights come from earlier seasons, so those have to be rated the same way.
    """
    upstream, labels, out, season = job
    sp.targets = implied.lucky
    a, d, rapm = chosen(labels, out)
    (life, *one), (other, *two) = rapm["offense"], rapm["defense"]
    if life != other:
        raise ValueError("both sides need one memory")
    play = rp.Replay(upstream, out, {}, life, season)
    r = play.r
    made = np.full((len(r["player"]), 2), np.nan)
    order = np.argsort(r["day"], kind="stable")
    day_of = r["day"][order]
    for now, day, *_ in play.days():
        if now != season:
            continue
        spot = np.searchsorted(play.key, play.ids * 100_000 + day, side="right") - 1
        known = (spot >= 0) & (r["player"][spot] == play.ids)
        x = np.asarray(play.x[spot]) * known[:, None]
        mu = np.zeros((2, play.rapm.n))
        mu[:, :-1] = x @ a, x @ d
        o = play.rapm.solve(mu.ravel(), one[0], one[0], one[1], [implied.TARGETS[TARGET["offense"]]])  # fmt: skip
        e = play.rapm.solve(mu.ravel(), two[0], two[0], two[1], [implied.TARGETS[TARGET["defense"]]])  # fmt: skip
        at = order[np.searchsorted(day_of, day) : np.searchsorted(day_of, day, side="right")]
        who = play.number[at]
        c = sp.CONTEXT
        made[at] = np.column_stack([o[c:, 0].reshape(2, -1)[0, who], e[c:, 0].reshape(2, -1)[1, who]])  # fmt: skip
    np.save(out / f"daily-{season}.npy", made[r["season"] == season])
    return season


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--seasons", type=int, nargs="+", default=[2022, 2023, 2024, 2027])
    parser.add_argument(
        "mode",
        choices=("skills", "sums", "carry", "search", "newcomers", "agree", "daily", "everywhere"),
    )
    for name in ("upstream", "skills", "labels", "exports", "out"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    if a.mode == "skills":
        features(a.skills, a.out)
    elif a.mode == "sums":
        sums(a.out)
    elif a.mode == "carry":
        with ProcessPoolExecutor(2) as pool:
            list(pool.map(carry, [(a.upstream, a.exports, a.out, v) for v in sorted({r[0] for r in RAPMS})]))  # fmt: skip
    elif a.mode == "everywhere":
        for k, v in everywhere(a.upstream, a.labels, a.exports, a.out).items():
            print(k, v.get("file", ""), v.get("players", v.get("files")), {s: tuple(v[s][i] for i in ("r", "spread", "miss")) for s in ("offense", "defense", "total")})  # fmt: skip
    elif a.mode == "daily":
        with ProcessPoolExecutor(4) as pool:
            for s in pool.map(solved, [(a.upstream, a.labels, a.out, s) for s in a.seasons]):
                print(s, flush=True)
    else:
        said = {"search": search, "newcomers": newcomers, "agree": agree}[a.mode](a.labels, a.out)
        for k, v in said.items():
            print(k, {i: round(j, 4) if isinstance(j, float) else j for i, j in v.items()} if isinstance(v, dict) else v)  # fmt: skip


if __name__ == "__main__":
    main()
