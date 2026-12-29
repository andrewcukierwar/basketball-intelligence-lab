"""Second design of Stage 2: SPM priors on multi-season RAPM labels, then a daily RAPM (#1038).

    python scripts/m15_stage2_spm.py {sums,spm,prior,tune,daily,games,why} UPSTREAM JALEN REFERENCE SKILLS OUT

SKILLS is the output of ``m15_stage2.py skills`` and ``prior``. ``sums`` condenses the possessions by
season, ``spm`` searches the labels and SPMs on 2014-17, ``prior`` compares them on 2017-18 with the
first design's prior and JALEN's box prior in REFERENCE. Only after that passes do ``tune`` and
``daily`` make ratings, and only ``games`` looks at margins. ``why`` was added after
the score and decides nothing. The design is registered on #1038.
No EPM output and no market data is read.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable, Iterator
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Any

import m15_stage2 as first
import m15_thin_slice as thin
import numpy as np

from bil.models import slice_1038 as sl
from bil.models import spm_1038 as sp
from bil.models import stage2_1038 as s2

START, LAST = 1997, 2024
SKILLS_FROM, LABELS_TO, SPM_FROM, TRACKED = 1998, 2002, 2005, 2014
CALIBRATE = 5
SEARCHED, GATE = (2015, 2016, 2017), 2018
RAPM_FROM, TUNED = 2009, (2015, 2018)
BOX, TRACK = s2.BOX, len(s2.DEFENSE)
SHARE_OF_JALEN = 0.9
Table = dict[str, np.ndarray]


@dataclass(frozen=True)
class Choice:
    """Settings of the labels and SPMs."""

    inputs: str = "T"
    window: int = 5  # 0 for all seasons
    pull: float = 4000.0
    mix: tuple[float, float, float] = (1.0, 0.0, 0.0)
    box: float = 0.03
    track: float = 0.1
    blend: float = 0.5


RIDGES = (0.001, 0.003, 0.01, 0.03, 0.1, 0.3, 1.0)
MORE_RIDGES = (0.0003, 0.0001), (3.0, 10.0, 30.0, 100.0)
SPM_GRIDS = (
    sp.Grid("inputs", ("T", "E")),
    sp.Grid("window", (3, 5, 8, 0)),
    sp.Grid("pull", **sp.doubling(1000.0, 16_000.0, 125.0, 1_024_000.0)),
    sp.Grid("mix", sp.MIXES),
    sp.Grid("box", RIDGES, *MORE_RIDGES),
    sp.Grid("track", RIDGES, *MORE_RIDGES),
    sp.Grid("blend", (0.0, 0.25, 0.5, 0.75, 1.0)),
)


# --- Sums --------------------------------------------------------------------------------------------


def volumes() -> list[tuple[str, str, str | None]]:
    """How each feature is made from counts: numerator, whose opportunities, and a share's volume.

    A share counts as its excess makes per opportunity of its volume. For guarded twos that is per
    guarded possession, where the skills use accuracy times all guarded use.
    """
    pairs = [("two_pct", "two_rate"), ("three_pct", "three_rate"), ("ft_pct", "ft_rate")]
    worth = {"two_pct": 200.0, "three_pct": 300.0, "ft_pct": 100.0}
    assert list(worth) == list(sl.SHARES)
    out: list[tuple[str, str, str | None]] = [(a, a, b) for a, b in pairs]
    out += [(k, k, None) for k in sl.COUNTS]
    out.append(("time", "time", None))
    for k in s2.DEFENSE:
        out.append((k, k, None) if isinstance(k, str) else (k[1], k[1], k[0]))
    return out


WORTH = {"two_pct": 200.0, "three_pct": 300.0}


def player_totals(r: Table, season: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Players of a season with the numerator and denominator of every feature, league taken off."""
    at = np.flatnonzero((r["season"] == season) & (r["m"] > 0))
    ids, who = np.unique(r["player"][at], return_inverse=True)

    def total(v: np.ndarray, use: np.ndarray) -> np.ndarray:
        return np.bincount(who, np.where(use, v, 0.0), len(ids))

    top, base = [], []
    for name, _, volume in volumes():
        if name == "time":
            top.append(total(r["m"][at], at >= 0))
            base.append(np.bincount(who, minlength=len(ids)).astype(float))
            continue
        n, d = r[f"n_{name}"][at], r[f"d_{name}"][at]
        ok = ~np.isnan(n) & (np.nan_to_num(d) > 0)
        league = n[ok].sum() / d[ok].sum() if ok.any() else 0.0
        top.append(WORTH.get(name, 100.0) * (total(n, ok) - league * total(d, ok)))
        over = r[f"d_{volume}"][at] if volume else d
        base.append(total(over, ~np.isnan(over) & (ok | (volume is not None and ok.any()))))
    return ids, np.column_stack(top), np.column_stack(base)


def one_season(job: tuple[int, Path, Path, Path]) -> int:
    season, upstream, skills, out = job
    r = dict(np.load(skills / "rows.npz"))
    with np.load(upstream / "panels" / f"{season - 1}.npz") as z:
        raw = {k: z[k] for k in ("Y", "off", "defn", "idx", "base", "ctx", "day", "reg")}
    y = sp.targets(raw["Y"].astype(float))
    context = raw["ctx"].astype(float)
    weight = thin.bil_joint.leverage(context)
    whole = sp.season_sums(context, y, weight, raw["off"].astype(np.int64), raw["defn"].astype(np.int64),
                           raw["base"].astype(float), raw["idx"].astype(np.int64))  # fmt: skip
    save: dict[str, Any] = {"players": whole.players, "gram": whole.gram, "right": whole.right}
    save["ids"], save["top"], save["base"] = player_totals(r, season)
    if season >= SKILLS_FROM:
        x = np.load(skills / "x.npy", mmap_mode="r")
        at = np.flatnonzero((r["season"] == season) & (r["m"] > 0))
        ids, who = np.unique(r["player"][at], return_inverse=True)
        poss = r["poss"][at]
        keep = np.r_[np.arange(BOX), np.arange(BOX + len(s2.OFFENSE), x.shape[1])]
        value = np.asarray(x[at])[:, keep] * poss[:, None]
        save["e ids"], save["e base"] = ids, np.bincount(who, poss)
        save["e top"] = np.column_stack([np.bincount(who, v) for v in value.T])
        # What the morning's skills say of each possession
        p = thin.panel(upstream, season, {k: r[k] for k in ("season", "player", "day")})
        design = s2.design(p, *first.sides(p, np.asarray(x)))
        save["held"], save["held right"] = s2.moments(design, weight, y[:, 0])
        save["square"] = float(weight @ y[:, 0] ** 2)
        some = weight * raw["reg"]
        save["regular"], save["regular right"] = s2.moments(design, some, y[:, 0])
        save["regular square"] = float(some @ y[:, 0] ** 2)
    np.savez(out / f"season-{season}.npz", **save)
    return season


def jalen_sums(job: tuple[int, Path, Path, Path]) -> None:
    """JALEN's prior of each week, added up over the lineups of a season."""
    season, upstream, reference, out = job
    with np.load(reference) as z:
        players, monday, value = z["players"], z["monday"], z["value"].astype(float)
    with np.load(upstream / "panels" / f"{season - 1}.npz") as z:
        raw = {k: z[k] for k in ("Y", "off", "defn", "idx", "base", "ctx", "day", "reg")}
    day, of = raw["day"].astype(np.int64), raw["idx"].astype(np.int64)
    # The playoffs of 2013-14 and 2017-18 have no stored week; the last one before them stands in
    week = np.searchsorted(monday, day - (day - 1) % 7, side="right") - 1
    if week.min() < 0 or (day - monday[week])[raw["reg"]].max() > 6:
        raise ValueError(f"regular-season weeks without a prior in {season}")
    parts, share = [], raw["base"].astype(float)
    for side, ids in ((0, raw["off"]), (1, raw["defn"])):
        spot = np.searchsorted(players, ids)
        if not (players[spot] == ids).all():
            raise ValueError("players without a prior")
        parts.append(np.bincount(of, value[week[of][:, None], spot, side].sum(1) * share, len(day)))
    context = raw["ctx"].astype(float)
    y, weight = raw["Y"][:, 0].astype(float), thin.bil_joint.leverage(context)
    x = np.column_stack([np.ones(len(y)), context, parts[0], -parts[1]])
    save = {}
    for name, w in (("", weight), ("regular ", weight * raw["reg"])):
        save[f"{name}gram"], save[f"{name}right"] = s2.moments(x, w, y)
        save[f"{name}square"] = w @ y**2
    np.savez(out / f"jalen-{season}.npz", **save)


# --- Prior -------------------------------------------------------------------------------------------


class Bench:
    """The sums of all seasons, and priors made from them without looking past a season."""

    def __init__(self, out: Path, last: int) -> None:
        self.z = {s: dict(np.load(out / f"season-{s}.npz")) for s in range(START, last + 1)}
        self.whole = {s: sp.Season(z["players"], z["gram"], z["right"]) for s, z in self.z.items()}
        self.held = {
            s: sp.Held(z["held"], z["held right"], float(z["square"]))
            for s, z in self.z.items() if "held" in z
        }  # fmt: skip
        self.label = lru_cache(None)(self._label)
        self.stats = lru_cache(None)(self._stats)
        self.rows = lru_cache(None)(self._rows)

    def _label(self, a: int, b: int, pull: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        return sp.label([self.whole[s] for s in range(a, b + 1)], pull)

    def _stats(self, a: int, b: int, inputs: str) -> tuple[np.ndarray, np.ndarray]:
        """Players and their features over a window."""
        names = ("ids", "top", "base") if inputs == "T" else ("e ids", "e top", "e base")
        z = [self.z[s] for s in range(a, b + 1)]
        ids, who = np.unique(np.concatenate([p[names[0]] for p in z]), return_inverse=True)
        top = np.concatenate([p[names[1]] for p in z])
        base = np.concatenate([p[names[2]] for p in z])
        base = base if base.ndim == 2 else np.repeat(base[:, None], top.shape[1], 1)
        n = np.column_stack([np.bincount(who, v) for v in top.T])
        d = np.column_stack([np.bincount(who, v) for v in base.T])
        x = np.divide(n, d, out=np.zeros_like(n), where=d > 0)
        if inputs == "T":
            x[:, BOX - 1] = 10 * np.log(np.maximum(x[:, BOX - 1], 1.0) / s2.TYPICAL)
        return ids, x

    def _rows(self, a: int, b: int, inputs: str, pull: float) -> tuple[sp.Rows, sp.Rows]:
        """One window's regression sums, for offense (box) and defense (box and tracking)."""
        players, value, mass = self.label(a, b, pull)
        ids, x = self.stats(a, b, inputs)
        both, i, j = np.intersect1d(players, ids, return_indices=True)
        return (
            sp.rows(x[j][:, :BOX], value[0, i], mass[0, i]),
            sp.rows(x[j], value[1, i], mass[1, i]),
        )

    def windows(
        self, season: int, window: int, first_season: int, first_end: int
    ) -> list[tuple[int, int]]:
        """Windows that end before ``season``; 0 is one window of everything."""
        if window == 0:
            return [(first_season, season - 1)]
        return [(max(first_season, e - window + 1), e) for e in range(first_end, season)]

    def weights(self, c: Choice, season: int) -> tuple[np.ndarray, np.ndarray]:
        """What each feature is worth on offense and on defense, before scaling."""
        mix = np.array(c.mix)
        parts = [self.rows(a, b, c.inputs, c.pull)
                 for a, b in self.windows(season, c.window, SKILLS_FROM if c.inputs == "E" else START, LABELS_TO)]  # fmt: skip
        offense = sp.spm([p[0] for p in parts], c.box) @ mix
        cut = [
            sp.Rows(p[1].weight, p[1].mean[:BOX], p[1].gram[:BOX, :BOX], p[1].right[:BOX])
            for p in parts
        ]
        box = np.r_[sp.spm(cut, c.box) @ mix, np.zeros(TRACK)]
        if season < TRACKED + 2 or c.blend == 0:
            return offense, box
        late = [self.rows(a, b, c.inputs, c.pull)[1]
                for a, b in self.windows(season, c.window, TRACKED, TRACKED)]  # fmt: skip
        late = [sp.Rows(p.weight, p.mean, p.gram, p.right @ mix[:, None]) for p in late]
        track = sp.spm(late, c.track, box[:, None])[:, 0]
        return offense, (1 - c.blend) * box + c.blend * track

    def columns(self, c: Choice, season: int) -> np.ndarray:
        """The weights as two columns over the lineup sums of the morning's skills."""
        attack, defend = (len(k) for k in s2.columns(2))
        offense, defense = self.weights(c, season)
        out = np.zeros((attack + defend, 2))
        out[:BOX, 0] = offense
        out[attack:, 1] = defense
        return out

    def beta(self, c: Choice, season: int) -> np.ndarray:
        """Context and the two scales, from up to five earlier seasons."""
        past = range(max(SPM_FROM, season - CALIBRATE), season)
        return sp.scales([self.held[t].onto(self.columns(c, t)) for t in past])

    def loss(self, c: Choice, seasons: tuple[int, ...]) -> float:
        lost = sum(
            sp.error(self.held[s].onto(self.columns(c, s)), self.beta(c, s)) for s in seasons
        )
        return lost / sum(self.held[s].gram[0, 0] for s in seasons)


def search_spm(out: Path) -> dict[str, Any]:
    bench = Bench(out, max(SEARCHED))
    best, said = sp.search(
        Choice(), SPM_GRIDS, lambda some: [bench.loss(c, SEARCHED) for c in some]
    )
    said = {"best": asdict(best)} | said
    (out / "spm.json").write_text(json.dumps(said, indent=1))
    return said


def chosen(out: Path) -> Choice:
    best = json.loads((out / "spm.json").read_text())["best"]
    return Choice(**(best | {"mix": tuple(best["mix"])}))


def compare_priors(skills: Path, out: Path) -> dict[str, Any]:
    """The prior's gate, on the regular season of 2017-18: JALEN's prior is stored for all its weeks."""
    bench, c = Bench(out, GATE), chosen(out)
    past = range(GATE - CALIBRATE, GATE)
    z = bench.z[GATE]
    held = sp.Held(z["regular"], z["regular right"], float(z["regular square"]))
    lost: dict[str, float] = {}
    size: dict[str, list[float]] = {}

    def add(name: str, calibrate: list[sp.Held], test: sp.Held) -> None:
        beta = sp.scales(calibrate)
        lost[name], size[name] = sp.error(test, beta), beta[sp.CONTEXT :].round(3).tolist()

    def ours(name: str, columns: Callable[[int], np.ndarray]) -> None:
        add(name, [bench.held[t].onto(columns(t)) for t in past], held.onto(columns(GATE)))

    ours("none", lambda t: np.zeros((len(held.gram) - sp.CONTEXT, 0)))
    ours("new", lambda t: bench.columns(c, t))
    box, other = replace(c, blend=0.0), replace(c, inputs="E" if c.inputs == "T" else "T")
    ours("new, box alone", lambda t: bench.columns(box, t))
    ours("new, other inputs", lambda t: bench.columns(other, t))
    old, attack = np.load(skills / "prior.npz"), len(s2.columns(2)[0])

    def first_design(t: int) -> np.ndarray:
        w = old[str(t)][first.FREE :]
        return np.column_stack(
            [np.r_[w[:attack], 0 * w[attack:]], np.r_[0 * w[:attack], w[attack:]]]
        )

    ours("first design", first_design)
    jalen = {t: dict(np.load(out / f"jalen-{t}.npz")) for t in (*past, GATE)}
    kept = [sp.Held(jalen[t]["gram"], jalen[t]["right"], float(jalen[t]["square"])) for t in past]
    z = jalen[GATE]
    add(
        "JALEN box prior",
        kept,
        sp.Held(z["regular gram"], z["regular right"], float(z["regular square"])),
    )
    share = {k: 1 - v / lost["none"] for k, v in lost.items()}
    jalens = share["JALEN box prior"]
    said = {
        "possessions, weighted": float(held.gram[0, 0]), "error of context": lost["none"] / held.gram[0, 0],
        "share removed": share, "of JALEN's": {k: v / jalens for k, v in share.items()}, "scales": size,
        "passes": bool(share["new"] > share["first design"] and share["new"] >= SHARE_OF_JALEN * jalens),
    }  # fmt: skip
    (out / "prior-gate.json").write_text(json.dumps(said, indent=1))
    return said


# --- RAPM --------------------------------------------------------------------------------------------

RAPM_GRIDS = (
    sp.Grid("life", **sp.doubling(100.0, 3200.0, 25.0, 12_800.0)),
    sp.Grid("offense", **sp.doubling(1000.0, 128_000.0, 125.0, 1_024_000.0)),
    sp.Grid("defense", **sp.doubling(1000.0, 128_000.0, 125.0, 1_024_000.0)),
    sp.Grid("thin", (0.0, 1.0, 2.0, 4.0, 8.0), (), (16.0, 32.0, 64.0)),
    sp.Grid("mix", sp.MIXES),
)


def write_priors(out: Path) -> None:
    """Each season's SPM weights times their scales, over the columns of the skills' features."""
    bench, c = Bench(out, LAST - 1), chosen(out)
    save = {}
    for season in range(RAPM_FROM, LAST + 1):
        save[str(season)] = bench.columns(c, season) * bench.beta(c, season)[sp.CONTEXT :]
    np.savez(out / "weights.npz", **save)


class Replay:
    """The possessions day by day, with everyone's prior at any time."""

    def __init__(self, upstream: Path, skills: Path, out: Path, life: float, last: int) -> None:
        self.upstream, self.last, self.r = upstream, last, first.keys(skills)
        attack, defend = s2.columns(2)
        self.x = np.load(skills / "x.npy", mmap_mode="r")
        with np.load(out / "weights.npz") as z:
            n = len(attack)
            self.weights = {}
            for s in range(RAPM_FROM, last + 1):
                w = np.zeros((self.x.shape[1], 2))
                w[attack, 0], w[defend, 1] = z[str(s)][:n, 0], z[str(s)][n:, 1]
                self.weights[s] = w
        late = self.r["season"] >= RAPM_FROM
        self.ids = np.unique(self.r["player"][late])
        self.number = np.full(len(self.x) + 1, len(self.ids))
        self.number[:-1][late] = np.searchsorted(self.ids, self.r["player"][late])
        with np.load(skills / "rows.npz") as z:
            listed = ~np.isnan(z["min_t30"])
        # Who took part without being on the T-30 list is known a day later
        self.key = self.r["player"] * 100_000 + self.r["day"] + ~listed
        self.rapm = sp.Mixed(len(self.ids) + 1, life)

    def mu(self, day: int, season: int) -> np.ndarray:
        """This season's prior for everybody, from what was known before the games of ``day``.

        Skills of the day itself count only for players on the T-30 lists, which begin in 2016-17. An
        absent player's last skills are valued with this season's weights.
        """
        spot = np.searchsorted(self.key, self.ids * 100_000 + day, side="right") - 1
        known = (spot >= 0) & (self.r["player"][spot] == self.ids)
        out = np.zeros((2, len(self.ids) + 1))
        out[:, :-1] = (np.asarray(self.x[spot]) @ self.weights[season] * known[:, None]).T
        return out.ravel()

    def days(self) -> Iterator[tuple[int, int, Any, np.ndarray, np.ndarray]]:
        """Each day before its possessions are added: season, day, lineups, targets and weights."""
        for season in range(RAPM_FROM, self.last + 1):
            p = thin.panel(self.upstream, season, self.r)
            with np.load(self.upstream / "panels" / f"{season - 1}.npz") as z:
                y = sp.targets(z["Y"].astype(float))
            stint_day = p.day[p.possession]
            for day in np.unique(np.r_[p.day, self.r["day"][self.r["season"] == season]]):
                at, stint = np.flatnonzero(p.day == day), np.flatnonzero(stint_day == day)
                x = s2.lineups(self.rapm.n, p.context[at], self.number[p.offense[stint]],
                               self.number[p.defense[stint]], p.share[stint],
                               np.searchsorted(at, p.possession[stint]))  # fmt: skip
                self.rapm.move(int(day))
                yield season, int(day), x, y[at], p.weight[at]
                self.rapm.add(x, p.weight[at], y[at])


def replayed(
    job: tuple[Path, Path, Path, float, tuple[tuple[float, float, float], ...]],
) -> dict[Any, float]:
    """Errors on actual points of 2014-18, refitted weekly, for some pulls and every mix."""
    upstream, skills, out, life, pulls = job
    play = Replay(upstream, skills, out, life, TUNED[1])
    lost, size, week = np.zeros((len(pulls), len(sp.MIXES))), 0.0, -1
    beta = np.zeros((0, 0))
    for season, day, x, y, weight in play.days():
        if season < TUNED[0]:
            continue
        if day // 7 != week:
            week, mu = day // 7, play.mu(day, season)
            beta = np.column_stack([play.rapm.solve(mu, *pull, sp.MIXES) for pull in pulls])
        lost += (weight @ (y[:, :1] - x @ beta) ** 2).reshape(lost.shape)
        size += float(weight.sum())
    return {(life, *pull, mix): float(lost[i, j] / size)
            for i, pull in enumerate(pulls) for j, mix in enumerate(sp.MIXES)}  # fmt: skip


def tune(upstream: Path, skills: Path, out: Path, workers: int) -> dict[str, Any]:
    if not json.loads((out / "prior-gate.json").read_text())["passes"]:
        raise SystemExit("the prior is not competitive: no RAPM")
    write_priors(out)
    known: dict[Any, float] = {}

    def loss(some: list[sp.Settings]) -> list[float]:
        name = {s: (s.life, s.offense, s.defense, s.thin, s.mix) for s in some}
        by_life: dict[float, list[tuple[float, float, float]]] = {}
        for k in name.values():
            if k not in known and k[1:4] not in by_life.setdefault(k[0], []):
                by_life[k[0]].append(k[1:4])
        jobs = [(upstream, skills, out, life, tuple(pulls[i::workers]))
                for life, pulls in by_life.items() for i in range(min(workers, len(pulls)))]  # fmt: skip
        for part in pool.map(replayed, jobs):
            known.update(part)
        return [known[name[s]] for s in some]

    with ProcessPoolExecutor(workers) as pool:
        best, said = sp.search(sp.Settings(), RAPM_GRIDS, loss)
    said = {"best": asdict(best), "settings evaluated, mixes included": len(known)} | said
    (out / "rapm.json").write_text(json.dumps(said, indent=1))
    return said


def daily(upstream: Path, skills: Path, out: Path, last: int = LAST) -> None:
    """Offense, defense and their priors for everyone listed from 2016-17 on, known that morning."""
    best = json.loads((out / "rapm.json").read_text())["best"]
    play = Replay(upstream, skills, out, best["life"], last)
    made = np.full((len(play.r["player"]), 4), np.nan)
    order = np.argsort(play.r["day"], kind="stable")
    day_of = play.r["day"][order]
    for season, day, *_ in play.days():
        if season < thin.T30:
            continue
        mu = play.mu(day, season)
        beta = play.rapm.solve(
            mu, best["offense"], best["defense"], best["thin"], [tuple(best["mix"])]
        )
        at = order[np.searchsorted(day_of, day) : np.searchsorted(day_of, day, side="right")]
        both = np.r_[beta[sp.CONTEXT :, 0], mu].reshape(4, -1)
        made[at] = both[:, play.number[at]].T
    np.savez(out / "ratings.npz", player=play.r["player"], day=play.r["day"], value=made)


# --- Games -------------------------------------------------------------------------------------------

WINDOWS = {
    "2021-24": (2022, 2023, 2024),
    "2018-21": (2019, 2020, 2021),
    "both": tuple(range(2019, 2025)),
}
ARMS = {"new": ("new",), "apex": ("apex",), "blend": ("apex", "new"), "jalen": ("jalen",)}
BAR, GAMES = 0.02, 3943


def calibration(y: np.ndarray, f: np.ndarray, week: np.ndarray) -> dict[str, Any]:
    """Slope and level of real home margins on forecasts, and the mean miss, with weekly intervals."""
    _, group = np.unique(week, return_inverse=True)
    parts = np.column_stack([np.bincount(group, v) for v in (np.ones(len(y)), f, y, f * f, f * y)])
    pick = np.random.default_rng(1038).integers(0, len(parts), (first.DRAWS, len(parts)))

    def of(total: np.ndarray) -> np.ndarray:
        n, a, b, aa, ab = total.T
        slope = (n * ab - a * b) / (n * aa - a * a)
        return np.column_stack([slope, (b - slope * a) / n, (b - a) / n])

    low, high = np.quantile(of(parts[pick].sum(1)), [0.025, 0.975], axis=0)
    here = of(parts.sum(0, keepdims=True))[0]
    names = ("slope", "intercept", "mean miss")
    return {
        k: [float(v), float(a), float(b)] for k, v, a, b in zip(names, here, low, high, strict=True)
    }


def games(upstream: Path, jalen: Path, root: Path, out: Path) -> dict[str, Any]:
    if (out / "games.json").exists():
        raise SystemExit("the games are scored once")
    t, gone = first.listed(upstream, jalen, root, out, LAST)
    y, week, _ = first.results(upstream, t, WINDOWS["both"])
    scored = np.isin(t["season"], WINDOWS["both"])
    for label, count in (("2018-21", first.GAMES), ("2021-24", GAMES)):
        if np.isin(t["season"], WINDOWS[label]).sum() != count:
            raise ValueError(f"{label} does not have its {count} games")
    start = int(week[scored].min())
    forecast = {}
    for name, parts in ARMS.items():
        use = t["regular"] if name == "jalen" else np.ones(len(y), dtype=bool)
        x = np.column_stack([*(t[k] for k in parts), t["at home"], t["rest"]])
        f = np.full(len(y), np.nan)
        f[use] = sl.head(x[use], y[use], week[use], start, 0, 0.0)
        forecast[name] = f
    said: dict[str, Any] = {"share of minutes without a rating": gone}
    for label, seasons in WINDOWS.items():
        for kind, some, names in (
            ("all", np.isin(t["season"], seasons), ("new", "apex", "blend")),
            ("regular", np.isin(t["season"], seasons) & t["regular"], tuple(ARMS)),
        ):
            square = {k: (y - forecast[k])[some] ** 2 for k in names}
            many = first.drawn(week[some], square, np.ones(int(some.sum())))
            base = np.sqrt(square["apex"].mean())
            part: dict[str, Any] = {"games": int(some.sum())}
            for k, v in square.items():
                gap = np.sqrt(many[k]) - np.sqrt(many["apex"])
                part[k] = {
                    "rmse": float(np.sqrt(v.mean())), "against apex": float(np.sqrt(v.mean()) - base),
                    "interval": np.quantile(gap, [0.025, 0.975]).tolist(),
                    "calibration": calibration(y[some], forecast[k][some], week[some]),
                }  # fmt: skip
            said[f"{label}, {kind}"] = part
    raw: dict[str, Any] = {}
    for s in WINDOWS["both"]:
        at = t["season"] == s
        raw[str(s)] = {
            k: np.linalg.lstsq(np.column_stack([t[k], t["at home"], t["rest"]])[at], y[at], rcond=None)[0][0]
            for k in ("new", "apex")
        }  # fmt: skip
        raw[str(s)] = {"slope beside home and rest": raw[str(s)], "raw sum": {}}
        for k in ("new", "apex", "jalen"):
            use = at & (t["regular"] | (k != "jalen"))
            raw[str(s)]["raw sum"][k] = calibration(y[use], t[k][use], week[use])
        square = {k: (y - forecast[k])[at] ** 2 for k in ("new", "apex", "blend")}
        raw[str(s)] |= {f"{k} rmse": float(np.sqrt(v.mean())) for k, v in square.items()}
    said["by season"] = raw
    first_window = said["2021-24, all"]
    route = {
        "alone": first_window["new"]["against apex"] <= BAR,
        "blend": first_window["blend"]["against apex"] <= -BAR
        and first_window["blend"]["interval"][1] < 0,
    }
    others = [said["2018-21, all"], said["both, all"]]
    holds = {
        "alone": all(o["new"]["against apex"] <= BAR for o in others),
        "blend": all(o["blend"]["against apex"] < 0 for o in others),
    }
    said["routes on 2021-24"], said["hold elsewhere"] = route, holds
    said["passes"] = [k for k in route if route[k] and holds[k]]
    (out / "games.json").write_text(json.dumps(said, indent=1))
    return said


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--repo-root", type=Path, default=thin.ROOT)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("mode", choices=("sums", "spm", "prior", "tune", "daily", "games", "why"))
    for name in ("upstream", "jalen", "reference", "skills", "out"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    if a.mode == "sums":
        a.out.mkdir(parents=True)
        with ProcessPoolExecutor(a.workers) as pool:
            list(
                pool.map(one_season, [(s, a.upstream, a.skills, a.out) for s in range(START, LAST)])
            )
            some = range(GATE - CALIBRATE, GATE + 1)
            list(pool.map(jalen_sums, [(s, a.upstream, a.reference, a.out) for s in some]))
        return
    if a.mode == "spm":
        said = search_spm(a.out)
    elif a.mode == "prior":
        said = compare_priors(a.skills, a.out)
    elif a.mode == "tune":
        said = tune(a.upstream, a.skills, a.out, a.workers)
    elif a.mode == "daily":
        daily(a.upstream, a.skills, a.out)
        return
    elif a.mode == "why":
        said = {
            k: first.why(a.upstream, a.jalen, a.repo_root, a.out, v)
            for k, v in WINDOWS.items()
            if k != "both"
        }
        (a.out / "why.json").write_text(json.dumps(said, indent=1))
    else:
        said = games(a.upstream, a.jalen, a.repo_root, a.out)
    print(json.dumps(said, indent=1))


if __name__ == "__main__":
    main()
