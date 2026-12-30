"""The replica's priors: SPMs with a side each, on the skills package (#1047, gap 2).

    python scripts/m15_replica_prior.py {skills,sums,search,ratings,choose,histories} UPSTREAM JALEN OLD PACKAGE LABELS OUT

OLD is the output of ``m15_stage2.py skills``, PACKAGE that of ``m15_skills_context.py`` for all
seasons, LABELS the season sums of ``m15_stage2_spm.py``. ``search`` sets offense and defense apart
on the possessions of 2014-17 and names three finalists. ``ratings`` runs the daily RAPM, whose
settings stay, around each. ``choose`` compares them on the T-30 games of 2016-18 by the rules frozen
on #1047. No EPM value and no market data is read.
"""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Any

import m15_epm_audit_games as audit
import m15_stage2 as first
import m15_stage2_spm as second
import m15_thin_slice as thin
import numpy as np

from bil.models import slice_1038 as sl
from bil.models import spm_1038 as sp
from bil.models import stage2_1038 as s2

FROM, TO = second.SKILLS_FROM, second.SEARCHED[-1]
SEASONS = (2017, 2018)  # whose games choose among the finalists
GAMES = 2621
BOX = s2.BOX
RIM = 2  # rim shots, and their worth beyond the league's accuracy
OFFENSE = BOX + RIM
TRACKED = second.TRACKED
Table = dict[str, np.ndarray]


@dataclass(frozen=True)
class Side:
    """Settings of one side's labels and SPM."""

    window: int = 3
    pull: float = 1000.0
    mix: tuple[float, float, float] = (1.0, 0.0, 0.0)
    box: float = 0.03
    track: float = 0.0001
    blend: float = 0.25


@dataclass(frozen=True)
class Both:
    offense: Side = Side()
    defense: Side = Side()
    rim: bool = True


# --- Inputs ------------------------------------------------------------------------------------------


def assemble(old: Path, package: Path, out: Path) -> None:
    """The features of ``m15_stage2`` from the new skills; the rim split comes last."""
    out.mkdir(parents=True, exist_ok=True)
    (out / "rows.npz").unlink(missing_ok=True)
    (out / "rows.npz").symlink_to(old / "rows.npz")
    kinds: dict[str, Table] = {"rate": {}, "league": {}}
    for s in (*first.ALL, "rim_rate", "rim_pct"):
        with np.load(package / f"skill-{s}.npz") as z:
            kinds["rate"][s], kinds["league"][s] = z["full neutral"], z["league"]
        # Every season must be there: the package is new exactly where the present skill exists
        with np.load(old / f"skill-{s if s in first.ALL else 'two_rate'}.npz") as z:
            if (np.isnan(z["rate"]) != np.isnan(kinds["rate"][s])).any():
                raise ValueError(f"the package does not cover all seasons of {s}")
    r = np.load(old / "rows.npz")
    rate, league = kinds["rate"], kinds["league"]
    # The two rim columns stand beside all twos, so other twos are what is left of both
    x = s2.features(rate, league, s2.playing_time(r["player"], r["m"]))
    rim = np.column_stack([100 * (rate["rim_rate"] - league["rim_rate"]),
                           200 * rate["rim_rate"] * (rate["rim_pct"] - league["rim_pct"])])  # fmt: skip
    x = np.column_stack([x, np.nan_to_num(rim)])
    x[np.isnan(rate["two_rate"])] = 0
    np.save(out / "x.npy", x)


def columns(width: int) -> tuple[np.ndarray, np.ndarray]:
    """Features of offense (box, rim) and of defense (box, tracking)."""
    return np.r_[np.arange(BOX), width - 2, width - 1], s2.columns(2)[1]


def one_season(job: tuple[int, Path, Path]) -> int:
    season, upstream, out = job
    r = dict(np.load(out / "rows.npz"))
    x = np.load(out / "x.npy", mmap_mode="r")
    attack, defend = columns(x.shape[1])
    at = np.flatnonzero((r["season"] == season) & (r["m"] > 0))
    ids, who = np.unique(r["player"][at], return_inverse=True)
    value = np.asarray(x[at]) * r["poss"][at][:, None]
    top = np.column_stack([np.bincount(who, v) for v in value.T])
    p = thin.panel(upstream, season, {k: r[k] for k in ("season", "player", "day")})
    whole = np.asarray(x)
    design = s2.design(p, sl.lineup_sum(p, whole[:, attack], p.offense), sl.lineup_sum(p, whole[:, defend], p.defense))  # fmt: skip
    with np.load(upstream / "panels" / f"{season - 1}.npz") as z:
        y = z["Y"][:, 0].astype(float)
    held, right = s2.moments(design, p.weight, y)
    np.savez(out / f"season-{season}.npz", ids=ids, base=np.bincount(who, r["poss"][at]), offense=top[:, attack], defense=top[:, defend],
             held=held, right=right, square=float(p.weight @ y**2))  # fmt: skip
    return season


# --- Prior -------------------------------------------------------------------------------------------


class Bench:
    """Priors made from sums by season, never from the season they are for or a later one."""

    def __init__(self, labels: Path, out: Path, last: int) -> None:
        self.z = {s: dict(np.load(out / f"season-{s}.npz")) for s in range(FROM, last + 1)}
        self.whole = {}
        for s in range(FROM, last + 1):
            with np.load(labels / f"season-{s}.npz") as z:
                self.whole[s] = sp.Season(z["players"], z["gram"], z["right"])
        self.held = {s: sp.Held(z["held"], z["right"], float(z["square"])) for s, z in self.z.items()}  # fmt: skip
        self.label = lru_cache(None)(self._label)
        self.rows = lru_cache(None)(self._rows)
        self.weights = lru_cache(None)(self._weights)

    def _label(self, a: int, b: int, pull: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        return sp.label([self.whole[s] for s in range(a, b + 1)], pull)

    def _rows(self, a: int, b: int, pull: float, side: int) -> sp.Rows:
        """One window's regression sums of a side's labels on the skills of the same games."""
        players, value, mass = self.label(a, b, pull)
        z = [self.z[s] for s in range(a, b + 1)]
        ids, who = np.unique(np.concatenate([p["ids"] for p in z]), return_inverse=True)
        top = np.concatenate([p["defense" if side else "offense"] for p in z])
        base = np.bincount(who, np.concatenate([p["base"] for p in z]))
        x = np.column_stack([np.bincount(who, v) for v in top.T]) / np.maximum(base, 1e-9)[:, None]
        _, i, j = np.intersect1d(players, ids, return_indices=True)
        return sp.rows(x[j], value[side, i], mass[side, i])

    def _weights(self, c: Side, side: int, rim: bool, season: int) -> np.ndarray:
        """What each feature of a side is worth, before scaling."""
        mix = np.array(c.mix)

        def windows(since: int, end: int) -> list[tuple[int, int]]:
            if c.window == 0:
                return [(since, season - 1)]
            return [(max(since, e - c.window + 1), e) for e in range(end, season)]

        def cut(p: sp.Rows, n: int) -> sp.Rows:
            return sp.Rows(p.weight, p.mean[:n], p.gram[:n, :n], p.right[:n] @ mix[:, None])

        size = OFFENSE if side == 0 else BOX + second.TRACK
        use = OFFENSE if side == 0 and rim else BOX
        parts = [cut(self.rows(a, b, c.pull, side), use) for a, b in windows(FROM, second.LABELS_TO)]  # fmt: skip
        box = np.zeros(size)
        box[:use] = sp.spm(parts, c.box)[:, 0]
        if side == 0 or season < TRACKED + 2 or c.blend == 0:
            return box
        late = [cut(self.rows(a, b, c.pull, side), size) for a, b in windows(TRACKED, TRACKED)]
        return (1 - c.blend) * box + c.blend * sp.spm(late, c.track, box[:, None])[:, 0]

    def columns(self, c: Both, season: int) -> np.ndarray:
        attack, defend = self.weights(c.offense, 0, c.rim, season), self.weights(c.defense, 1, c.rim, season)  # fmt: skip
        out = np.zeros((len(attack) + len(defend), 2))
        out[: len(attack), 0], out[len(attack) :, 1] = attack, defend
        return out

    def beta(self, c: Both, season: int) -> np.ndarray:
        """Context and the size of each side, from up to five earlier seasons."""
        past = range(max(second.SPM_FROM, season - second.CALIBRATE), season)
        return sp.scales([self.held[t].onto(self.columns(c, t)) for t in past])

    def loss(self, c: Both, seasons: tuple[int, ...] = second.SEARCHED) -> float:
        lost = sum(sp.error(self.held[s].onto(self.columns(c, s)), self.beta(c, s)) for s in seasons)  # fmt: skip
        return lost / sum(self.held[s].gram[0, 0] for s in seasons)


#: Label windows and luck-adjusted targets stay as they are, by the frozen list
GRIDS = [g for g in second.SPM_GRIDS if g.name in ("pull", "box", "track", "blend")]
#: The third finalist: only its defense is searched again, with tracking at least half and hard label
#: pulls, as the audit suggests. Its offense is that of the best on possessions
NEAR = {"blend": (0.5, 0.75, 1.0), "pull": (4000.0, 8000.0, 16_000.0)}


def reaching(g: sp.Grid, value: Any) -> sp.Grid:
    """The grid, already extended as far as a value that an earlier search had moved to."""
    v, below, above = list(g.values), list(g.below), list(g.above)
    while value not in v:
        if value in below:
            v.insert(0, below.pop(0))
        else:
            v.append(above.pop(0))
    return replace(g, values=tuple(v), below=tuple(below), above=tuple(above))


def search(labels: Path, out: Path) -> dict[str, Any]:
    bench = Bench(labels, out, TO)
    start = Both()
    said: dict[str, Any] = {"present": {"setting": asdict(start), "error": bench.loss(start)}}

    def side_of(c: Both, side: str, grids: list[sp.Grid]) -> tuple[Both, dict[str, Any]]:
        best, about = sp.search(getattr(c, side), [reaching(g, getattr(getattr(c, side), g.name)) for g in grids], lambda some: [bench.loss(replace(c, **{side: s})) for s in some])  # fmt: skip
        return replace(c, **{side: best}), about

    c, history = start, []
    for _ in range(3):
        before = c
        for rim in (True, False):
            if bench.loss(replace(c, rim=rim)) < bench.loss(c) - 0.002:
                c = replace(c, rim=rim)
        c, a = side_of(c, "offense", [g for g in GRIDS if g.name not in ("track", "blend")])
        c, b = side_of(c, "defense", GRIDS)
        history.append({"offense": a, "defense": b})
        if c == before:
            break
    said["best on possessions"] = {"setting": asdict(c), "error": bench.loss(c)}
    said["search"] = history[-1]
    near = replace(c, defense=replace(c.defense, blend=0.5, pull=4000.0))
    grids = [replace(g, values=NEAR[g.name], below=(), above=()) if g.name in NEAR else g for g in GRIDS]  # fmt: skip
    near, about = side_of(near, "defense", grids)
    said["near EPM"] = {"setting": asdict(near), "error": bench.loss(near), "search": about}
    (out / "search.json").write_text(json.dumps(said, indent=1))
    return said


FINALISTS = ("present", "best on possessions", "near EPM")
HISTORIES = "documented histories"  # a sensitivity, not a finalist


def setting(out: Path, name: str) -> Both:
    if name == HISTORIES:
        # As EPM documents them, 20 seasons of box labels and six of tracking, cut off before the
        # forecast: for 2016-18 that is every finished season, 19 or 20 of box and three or four
        # of tracking. RAPM from 2001 is left out: possessions before 2008-09 would weigh under 1%
        c = setting(out, json.loads((out / "choice.json").read_text())["chosen"])
        return replace(
            c, offense=replace(c.offense, window=0), defense=replace(c.defense, window=0)
        )
    s = json.loads((out / "search.json").read_text())[name]["setting"]
    sides = {k: Side(**(s[k] | {"mix": tuple(s[k]["mix"])})) for k in ("offense", "defense")}
    return Both(**sides, rim=s["rim"])


# --- Ratings -----------------------------------------------------------------------------------------


class Replay(second.Replay):
    """The daily RAPM of the second design around these priors."""

    def __init__(self, upstream: Path, out: Path, weights: dict[int, np.ndarray], life: float, last: int) -> None:  # fmt: skip
        self.upstream, self.last, self.r = upstream, last, first.keys(out)
        self.x, self.weights = np.load(out / "x.npy", mmap_mode="r"), weights
        late = self.r["season"] >= second.RAPM_FROM
        self.ids = np.unique(self.r["player"][late])
        self.number = np.full(len(self.x) + 1, len(self.ids))
        self.number[:-1][late] = np.searchsorted(self.ids, self.r["player"][late])
        with np.load(out / "rows.npz") as z:
            listed = ~np.isnan(z["min_t30"])
        # Who took part without being on the T-30 list is known a day later
        self.key = self.r["player"] * 100_000 + self.r["day"] + ~listed
        self.rapm = sp.Mixed(len(self.ids) + 1, life)


def ratings(job: tuple[str, Path, Path, Path, int], since: int = thin.T30, into: str = "ratings.npz") -> str:  # fmt: skip
    """Offense, defense and their priors for all rows of the seasons from ``since`` on, known that morning."""
    name, upstream, labels, out, last = job
    bench, c = Bench(labels, out, last - 1), setting(out, name)
    width = np.load(out / "x.npy", mmap_mode="r").shape[1]
    attack, defend = columns(width)
    weights = {}
    for season in range(second.RAPM_FROM, last + 1):
        w = bench.columns(c, season) * bench.beta(c, season)[sp.CONTEXT :]
        weights[season] = np.zeros((width, 2))
        weights[season][attack, 0], weights[season][defend, 1] = w[: len(attack), 0], w[len(attack) :, 1]  # fmt: skip
    best = json.loads((labels / "rapm.json").read_text())["best"]
    play = Replay(upstream, out, weights, best["life"], last)
    made = np.full((len(play.r["player"]), 4), np.nan)
    order = np.argsort(play.r["day"], kind="stable")
    day_of = play.r["day"][order]
    for season, day, *_ in play.days():
        if season < since:
            continue
        mu = play.mu(day, season)
        beta = play.rapm.solve(mu, best["offense"], best["defense"], best["thin"], [tuple(best["mix"])])  # fmt: skip
        at = order[np.searchsorted(day_of, day) : np.searchsorted(day_of, day, side="right")]
        made[at] = np.r_[beta[sp.CONTEXT :, 0], mu].reshape(4, -1)[:, play.number[at]].T
    folder = out / name.replace(" ", "-")
    folder.mkdir(exist_ok=True)
    np.savez(
        folder / into,
        player=play.r["player"],
        day=play.r["day"],
        value=made,
    )
    np.savez(folder / "weights.npz", **{str(k): v for k, v in weights.items()})
    return name


def choose(upstream: Path, jalen: Path, root: Path, out: Path, names: tuple[str, ...] = FINALISTS) -> dict[str, Any]:  # fmt: skip
    """Margin errors of the finalists; each week from weights on all the others of both seasons."""
    said: dict[str, Any] = {}
    error, group, listed = {}, np.zeros(0, dtype=np.int64), None
    for name in names:
        t, _ = first.listed(upstream, jalen, root, out / name.replace(" ", "-"), SEASONS[-1])
        y, week, _ = first.results(upstream, t, SEASONS)
        if len(y) != GAMES or (listed is not None and (listed != t["game"]).any()):
            raise ValueError("the finalists do not share the same games")
        listed = t["game"]
        x = np.column_stack([t["new"], t["at home"], t["rest"]])
        f, w = audit.held_out(x, y, week)
        error[name], group = (y - f) ** 2, np.unique(week, return_inverse=True)[1]
        said[name] = {"games": len(y), "rmse": float(np.sqrt(error[name].mean())), "weight": float(w[0]),
                      "by season": {int(s): float(np.sqrt(error[name][t["season"] == s].mean())) for s in SEASONS}}  # fmt: skip
    pick = np.random.default_rng(1047).integers(0, group.max() + 1, (4000, group.max() + 1))
    size = np.bincount(group)[pick].sum(1)
    many = {k: np.sqrt(np.bincount(group, e)[pick].sum(1) / size) for k, e in error.items()}
    for name in names[1:]:
        said[name][f"against {names[0]}"] = [said[name]["rmse"] - said[names[0]]["rmse"], *np.quantile(many[name] - many[names[0]], [0.025, 0.975]).tolist()]  # fmt: skip
    if names != FINALISTS:
        (out / "histories.json").write_text(json.dumps(said, indent=1))
        return said
    said["chosen"] = min(FINALISTS, key=lambda k: said[k]["rmse"])
    (out / "choice.json").write_text(json.dumps(said, indent=1))
    return said


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--repo-root", type=Path, default=thin.ROOT)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument(
        "mode", choices=("skills", "sums", "search", "ratings", "choose", "histories")
    )
    for name in ("upstream", "jalen", "old", "package", "labels", "out"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    if a.mode == "skills":
        assemble(a.old, a.package, a.out)
    elif a.mode == "sums":
        with ProcessPoolExecutor(a.workers) as pool:
            list(pool.map(one_season, [(s, a.upstream, a.out) for s in range(FROM, second.LAST)]))
    elif a.mode == "search":
        print(json.dumps(search(a.labels, a.out), indent=1))
    elif a.mode == "ratings":
        with ProcessPoolExecutor(a.workers) as pool:
            for name in pool.map(ratings, [(k, a.upstream, a.labels, a.out, SEASONS[-1]) for k in FINALISTS]):  # fmt: skip
                print(name, flush=True)
    elif a.mode == "histories":
        ratings((HISTORIES, a.upstream, a.labels, a.out, SEASONS[-1]))
        chosen = json.loads((a.out / "choice.json").read_text())["chosen"]
        print(json.dumps(choose(a.upstream, a.jalen, a.repo_root, a.out, (chosen, HISTORIES)), indent=1))  # fmt: skip
    else:
        print(json.dumps(choose(a.upstream, a.jalen, a.repo_root, a.out), indent=1))


if __name__ == "__main__":
    main()
