"""A small copy of the APEX rating engine for comparing designs in minutes (#1032).

``python scripts/m15_engine_lab.py SUMS OUT.json DESIGN ...`` with SUMS from ``m15_prior_sums.py``.

The copy steps by week, not by day, and joins the three readings of a possession into one, with the
weights that are best when all three measure the same skill. Everything else follows the builder:
prior from earlier weeks, then one Gaussian update of teams and players. Each week is forecast before
it is learned from. The score is the squared error of real points on the regular-season possessions
of a week, given who was on the floor. Lower is better. It ranks designs; a full replay decides.
"""

from __future__ import annotations

import json
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import numpy as np
from scipy.linalg import solve_triangular  # type: ignore[import-untyped]

from bil.models import bil_joint as bj
from bil.models.apex.config import PRIOR_PENALTIES

C, F, DRAWS = 9, 69, 2000
SHRINK = bj.SETTINGS.filter.shrink
CHAIN = {
    "box": PRIOR_PENALTIES["box44"], "form": PRIOR_PENALTIES["signals11"],
    "role": PRIOR_PENALTIES["role982_51"], "rookie": PRIOR_PENALTIES["rookie_gated14"],
    "tracking": PRIOR_PENALTIES["tracking14"],
}  # fmt: skip
SEASONS = tuple(range(2018, 2025))


@dataclass(frozen=True)
class Design:
    """``chain`` learns block after block on what is left over, as today; otherwise all together."""

    chain: bool = True
    penalties: dict[str, tuple[float, float]] = field(default_factory=lambda: dict(CHAIN))
    decay: float = 1.0  # weight of past seasons in the prior, each year
    shrink: float = SHRINK  # of the whole joint prior; of the box block in a chain
    teams: float = 0.0  # ridge on team columns beside a joint prior, 0 for none
    without: tuple[int, ...] = ()  # columns of the box block left out
    noise: float = 1.0
    filter: Any = bj.SETTINGS.filter
    rookie: tuple[float, float] = (0.0, 0.0)  # wider start for players without a career
    first: int = 2004


JOINT = {
    "box": (20e3, 100e3), "form": (150e3, 250e3), "role": (250e3, 350e3),
    "rookie": (300e3, 400e3), "tracking": (150e3, 200e3),
}  # fmt: skip
PLUS_MINUS = (12, 21)  # plus-minus and net rating rates, after the intercept
joint = Design(chain=False, penalties=JOINT, decay=0.82)
clean = replace(joint, without=PLUS_MINUS, teams=5e3)
with_matchup = replace(clean, penalties={**JOINT, "matchup": (150e3, 200e3)})
recalibrated = replace(
    bj.SETTINGS.filter, keep_player=0.82, day_offense=1e-4, day_defense=0.6e-4, entry_offense=0.45,
    entry_defense=0.80,
)  # fmt: skip
DESIGNS = {
    "today": Design(),
    "joint_decay": joint,
    "joint_decay_clean": clean,
    "joint_decay_matchup": with_matchup,
    "joint_kalman_recal": replace(with_matchup, filter=recalibrated, noise=1.35, rookie=(2.0, 1.5)),
    # Taking the first design apart.
    "chain_decay": Design(decay=0.82),
    "chain_defence_ridge": Design(penalties={**CHAIN, "box": (15e3, 140e3)}),
    "joint_only": replace(joint, decay=1.0),
    "joint_old_penalties": replace(joint, penalties=dict(CHAIN), decay=1.0),
    "joint_no_shrink": replace(joint, shrink=1.0),
    "joint_position": replace(joint, penalties={**JOINT, "position": (50e3, 50e3), "crossed": (100e3, 100e3)}),
    "recal_only": Design(filter=recalibrated, noise=1.35, rookie=(2.0, 1.5)),
}  # fmt: skip


def scaled(d: Design, by: float, only: tuple[str, ...] = (), side: int | None = None) -> Design:
    """The same design with some ridges multiplied."""
    new = {
        k: tuple(
            v * by if (not only or k in only) and side in (None, i) else v for i, v in enumerate(p)
        )
        for k, p in d.penalties.items()
    }
    return replace(d, penalties=new)  # type: ignore[arg-type]


# Round two: joint_decay changed in one way at a time.
DESIGNS |= {
    **{f"decay_{int(100 * g)}": replace(joint, decay=g) for g in (0.6, 0.7, 0.9)},
    "half_ridge": scaled(joint, 0.5),
    "double_ridge": scaled(joint, 2.0),
    "triple_ridge_defence": scaled(joint, 3.0, side=1),
    "joint_teams": replace(joint, teams=5e3),
    "joint_no_pm": replace(joint, without=PLUS_MINUS),
    "joint_matchup": replace(joint, penalties={**JOINT, "matchup": (150e3, 200e3)}),
    "joint_recal": replace(joint, filter=recalibrated, noise=1.35, rookie=(2.0, 1.5)),
    "joint_noise": replace(joint, noise=1.35),
    "joint_wide_entry": replace(joint, rookie=(2.0, 1.5)),
}


# Round three: Gemini Neon's designs after reviewing round one, and a fair test of plus-minus.
ALL_PLUS_MINUS = (12, 21, 22, 33, 38)  # with on-off and the two recent trends
asym = Design(
    chain=False, decay=0.80, shrink=0.92,
    penalties={"box": (8e3, 120e3), "form": (60e3, 250e3), "role": (100e3, 350e3),
               "rookie": (120e3, 400e3), "tracking": (60e3, 160e3)},
)  # fmt: skip
lead = Design(
    chain=False, decay=0.75, shrink=0.90,
    penalties={"box": (12e3, 160e3), "form": (80e3, 250e3), "role": (150e3, 300e3),
               "rookie": (180e3, 350e3), "tracking": (45e3, 60e3), "matchup": (45e3, 60e3)},
)  # fmt: skip
DESIGNS |= {
    "asym_scaled": asym,
    "tracking_lead": lead,
    "modern_only": Design(
        chain=False, first=2014, decay=0.85, shrink=0.90,
        penalties={"box": (12e3, 100e3), "form": (80e3, 200e3), "role": (150e3, 250e3),
                   "rookie": (150e3, 300e3), "tracking": (50e3, 70e3)},
    ),
    "asym_pos_matchup": replace(
        lead, penalties={**lead.penalties, "position": (30e3, 30e3), "crossed": (60e3, 60e3)}
    ),
    "no_all_pm": replace(asym, without=ALL_PLUS_MINUS),
    "no_all_pm_noise": replace(asym, without=ALL_PLUS_MINUS, noise=1.25),  # for the full engine
    "asym_teams": replace(asym, teams=5e3),
    "no_all_pm_teams": replace(asym, without=ALL_PLUS_MINUS, teams=5e3),
}  # fmt: skip


# Round four: what helped alone in round two, together.
free = replace(scaled(joint, 0.5), shrink=1.0)
wide_inputs = {
    "matchup": (75e3, 100e3),
    "position": (25e3, 25e3),
    "crossed": (50e3, 50e3),
}
everything = replace(free, noise=1.35, penalties={**free.penalties, **wide_inputs})
DESIGNS |= {
    "quarter_ridge": scaled(joint, 0.25),
    "free": free,
    "free_noise": replace(free, noise=1.35),
    "free_noise_more": replace(free, noise=1.8),
    "free_all": everything,
    "free_all_looser": scaled(everything, 0.5),
    "free_all_decay_90": replace(everything, decay=0.9),
    "free_all_no_matchup": replace(
        everything, penalties={k: v for k, v in everything.penalties.items() if k != "matchup"}
    ),
}


# Round five: a curved prior, on the sums of ``m15_curved_sums.py`` only.
DESIGNS |= {
    f"curved_{int(r / 1e3)}": replace(free, penalties={**free.penalties, "curved": (r, 1.4 * r)})
    for r in (30e3, 100e3, 300e3, 1000e3)
}
DESIGNS |= {
    f"curved_all_{int(r / 1e3)}": replace(
        everything, noise=1.0, penalties={**everything.penalties, "curved": (r, 1.4 * r)}
    )
    for r in (100e3, 300e3)
}

# Round six: hinges on box, age and tracking inputs only, off where an input is missing.
DESIGNS |= {
    f"{k}_curved_{int(r / 1e3)}": replace(
        DESIGNS[k], penalties={**DESIGNS[k].penalties, "curved": (r, 1.4 * r)}
    )
    for k in ("no_all_pm", "asym_pos_matchup")
    for r in (200e3, 600e3, 2000e3)
}


def reading() -> tuple[np.ndarray, float]:
    """Weights of the three readings, and the noise of their sum."""
    inverse = np.linalg.inv(np.array(bj.SETTINGS.noise))
    return inverse.sum(0) / inverse.sum(), float(1 / inverse.sum())


class Prior:
    """Learns player weights from sums over seasons, with each season's own intercept."""

    def __init__(self, d: Design, blocks: dict[str, tuple[int, int]], k: int) -> None:
        self.d, self.k, self.blocks = d, k, blocks
        use = [b for b in d.penalties]
        self.groups = [[b] for b in use] if d.chain else [use]
        self.done = [self.zero() for _ in self.groups]
        self.now = [self.zero() for _ in self.groups]
        self.weights = np.zeros((2 * k, 3))

    def zero(self) -> list[Any]:
        size = F + 2 * self.k
        return [np.zeros((size, size)), np.zeros((size, 3))]

    def columns(self, group: list[str]) -> tuple[np.ndarray, np.ndarray]:
        at, ridge = [], []
        for side in (0, 1):
            for b in group:
                lo, hi = self.blocks[b]
                cols = [c for c in range(lo, hi) if b != "box" or c - lo not in self.d.without]
                at += [F + side * self.k + c for c in cols]
                ridge += [self.d.penalties[b][side]] * len(cols)
        return np.array(at), np.array(ridge)

    def end_season(self) -> None:
        for i, (g, m) in enumerate(self.now):
            scale = max(g[0, 0], 1e-9)
            g, m = g - np.outer(g[0], g[0]) / scale, m - np.outer(g[0], m[0]) / scale
            if self.d.teams:  # a team is another team next season, so its level leaves the sums
                own = np.linalg.solve(
                    g[C:F, C:F] + self.d.teams * np.eye(F - C), np.c_[g[C:F], m[C:F]]
                )
                m = m - g[:, C:F] @ own[:, len(g) :]
                g = g - g[:, C:F] @ own[:, : len(g)]
                g[C:F], g[:, C:F], m[C:F] = 0.0, 0.0, 0.0
            self.done[i][0] = self.d.decay * (self.done[i][0] + g)
            self.done[i][1] = self.d.decay * (self.done[i][1] + m)
        self.now = [self.zero() for _ in self.groups]

    def refresh(self) -> list[np.ndarray]:
        """Each group's weights, already shrunk as the design asks."""
        out = []
        for i, group in enumerate(self.groups):
            g, m = self.now[i]
            scale = max(g[0, 0], 1e-9)
            gram = self.done[i][0] + g - np.outer(g[0], g[0]) / scale
            moment = self.done[i][1] + m - np.outer(g[0], m[0]) / scale
            at, ridge = self.columns(group)
            fixed = np.arange(1, F if self.d.teams else C)
            pen = np.r_[np.full(C - 1, 10.0), np.full(F - C, self.d.teams)][: len(fixed)]
            use = np.r_[fixed, at]
            w = np.zeros((2 * self.k, 3))
            if np.abs(moment).max() > 1e-9:
                left = gram[np.ix_(use, use)] + np.diag(np.r_[pen, ridge])
                w[at - F] = np.linalg.solve(left, moment[use])[len(fixed) :]
            out.append(w * (self.d.shrink if group[0] == "box" else 1.0))
        return out

    def learn(self, gram: np.ndarray, moment: np.ndarray, known: list[np.ndarray]) -> None:
        before = np.zeros((2 * self.k, 3))
        for i in range(len(self.groups)):
            self.now[i][0] = self.now[i][0] + gram
            self.now[i][1] = self.now[i][1] + moment - gram[:, F:] @ before
            before = before + known[i]


class Filter:
    """One Gaussian state for teams and players, as in the builder, for the joined reading."""

    def __init__(self, d: Design) -> None:
        self.d, self.s = d, d.filter
        self.players = np.zeros(0, dtype=np.int64)
        self.mean = np.zeros(F)
        self.cov = np.diag(np.r_[1e4, np.full(C - 1, 100.0), np.full(F - C, self.s.entry_team)])
        self.seen: dict[int, int] = {}

    def add(self, added: np.ndarray) -> None:
        self.cov[np.diag_indices_from(self.cov)] += added

    def new_season(self, day: int) -> None:
        s, k = self.s, self.players.size
        stay = np.array(
            [i for i, p in enumerate(self.players) if day - self.seen[p] <= s.forget_days],
            dtype=int,
        )
        keep, m = np.r_[np.arange(F), F + stay, F + k + stay].astype(int), stay.size
        fade = np.r_[
            0.0, np.ones(C - 1), np.full(F - C, s.keep_team), np.full(2 * m, s.keep_player)
        ]
        self.players = self.players[stay]
        self.mean = self.mean[keep] * np.r_[1.0, fade[1:]]
        self.cov = self.cov[np.ix_(keep, keep)] * fade[:, None] * fade
        self.add(np.r_[25.0, np.ones(C - 1), np.full(F - C, s.season_team),
                       np.full(m, s.season_offense), np.full(m, s.season_defense)])  # fmt: skip

    def drift(self, days: int) -> None:
        s, k = self.s, self.players.size
        self.add(np.r_[0.05, np.zeros(C - 1), np.full(F - C, s.day_team * days),
                       np.full(k, s.day_offense * days), np.full(k, s.day_defense * days)])  # fmt: skip

    def enter(self, who: np.ndarray, rookie: np.ndarray) -> None:
        new = ~np.isin(who, self.players)
        if not new.any():
            return
        k, m = self.players.size, int(new.sum())
        old = np.r_[np.arange(F + k), np.arange(F + k + m, F + 2 * k + m)]
        size = F + 2 * (k + m)
        mean, cov = np.zeros(size), np.zeros((size, size))
        mean[old], cov[np.ix_(old, old)] = self.mean, self.cov
        self.players, self.mean, self.cov = np.r_[self.players, who[new]], mean, cov
        fresh = np.zeros(size)
        for side, start, grow in zip((0, 1), (self.s.entry_offense, self.s.entry_defense), self.d.rookie, strict=True):  # fmt: skip
            fresh[F + side * (k + m) + k : F + side * (k + m) + k + m] = start * (
                1 + grow * rookie[new]
            )
        self.add(fresh)

    def at(self, who: np.ndarray) -> np.ndarray:
        order = np.argsort(self.players)
        place = order[np.searchsorted(self.players, who, sorter=order)]
        return np.r_[np.arange(F), F + place, F + self.players.size + place]

    def absorb(self, cols: np.ndarray, gram: np.ndarray, moment: np.ndarray, prior: np.ndarray, noise: float) -> None:  # fmt: skip
        used = np.flatnonzero(np.diag(gram) > 0)
        g, cols = gram[np.ix_(used, used)], cols[used]
        now = self.mean[cols] + prior[used]
        half = np.linalg.cholesky(g + 1e-3 * np.eye(len(used))) / np.sqrt(noise)
        part = self.cov[:, cols] @ half
        lower = np.linalg.cholesky(np.eye(len(used)) + half.T @ part[cols])
        gain = solve_triangular(lower, part.T, lower=True, check_finite=False)
        slope = solve_triangular(
            half, (moment[used] - g @ now) / noise, lower=True, check_finite=False
        )
        self.mean = self.mean + gain.T @ solve_triangular(
            lower, slope, lower=True, check_finite=False
        )
        self.cov = self.cov - gain.T @ gain


def bend(x: np.ndarray, hinges: Any) -> np.ndarray:
    """The inputs with their hinges beside them."""
    z = (x[:, : len(hinges["mean"])] - hinges["mean"]) @ hinges["slope"] + hinges["at"]
    out = np.maximum(0, z) - hinges["level"]
    # An input that nobody has yet (tracking before 2013-14) says nothing, so its hinges are off.
    absent = ~x[:, : len(hinges["mean"])].any(axis=0)
    out[:, (hinges["slope"][absent] != 0).any(axis=0)] = 0.0
    return np.concatenate([x, out], axis=1)


def replay(folder: Path, name: str) -> dict[str, Any]:
    d = DESIGNS[name]
    said = json.loads((folder / "weeks.json").read_text())
    blocks = {k: tuple(v) for k, v in said["blocks"].items()}
    k = max(hi for _, hi in blocks.values())
    grams = np.load(folder / "gram.npy", mmap_mode="r")
    moments = np.load(folder / "moment.npy", mmap_mode="r")
    hinges = dict(np.load(folder / "hinges.npz")) if (folder / "hinges.npz").exists() else None
    prior, state = Prior(d, blocks, k), Filter(d)  # type: ignore[arg-type]
    mix, noise = reading()
    noise *= d.noise
    season = day = None
    rows = []
    for i, (s, monday, regular) in enumerate(said["weeks"]):
        if s < d.first:
            continue
        if season is not None and s != season:
            prior.end_season()
            state.new_season(monday)
        elif day is not None:
            state.drift(monday - day)
        season, day = s, monday
        weights = prior.refresh()
        total = sum(weights)
        with np.load(folder / "weeks" / f"{monday}-{int(regular)}.npz") as z:
            who, x, gram, moment = (
                z["who"],
                z["x"].astype(float),
                z["gram"].astype(float),
                z["moment"],
            )
        if hinges is not None:
            x = bend(x, hinges)
        start = np.concatenate([np.zeros((F, 3)), x @ total[:k], x @ total[k:]])
        state.enter(who, x[:, blocks["box"][1] - 1])
        cols, m = state.at(who), len(who)
        if regular and s in SEASONS:

            def loss(rating: np.ndarray) -> float:
                # Game state is refitted within the week: every design gets the same freedom.
                a, b = gram[:C, :C] + np.eye(C), moment[:C, 0] - gram[:C, C:] @ rating
                free = np.linalg.solve(a, b)
                full = np.r_[free, rating]
                return float(full @ gram @ full - 2 * full @ moment[:, 0])

            both = state.mean[cols[C:]] + start[C:, 0]
            alone = start[C:, 0]
            o, dd = both[F - C : F - C + m], both[F - C + m :]
            played = np.diag(gram)[F : F + m]
            rows.append([s, float(gram[0, 0]), loss(both), loss(alone),
                         loss(np.zeros(F - C + 2 * m)), float(np.sqrt(np.cov(o, aweights=played))),
                         float(np.sqrt(np.cov(dd, aweights=played)))])  # fmt: skip
        state.absorb(cols, gram, moment @ mix, start @ mix, noise)
        state.seen.update(dict.fromkeys(who.tolist(), monday + 6))
        prior.learn(np.asarray(grams[i]), np.asarray(moments[i]), weights)
    return {"name": name, "rows": rows}


def summary(results: dict[str, Any], reference: str) -> dict[str, Any]:
    """Squared error against the reference, per possession, with whole weeks drawn again."""
    base = np.array(results[reference])
    draws = np.random.default_rng(1032).integers(0, len(base), (DRAWS, len(base)))
    out = {}
    for name, rows in results.items():
        r = np.array(rows)
        said: dict[str, Any] = {}
        for label, col in (("rating", 2), ("prior", 3)):
            gap, weight = r[:, col] - base[:, col], r[:, 1]
            spread = gap[draws].sum(1) / weight[draws].sum(1)
            said[label] = [
                round(float(v), 3)
                for v in (gap.sum() / weight.sum(), *np.percentile(spread, [2.5, 97.5]))
            ]
        for label, keep in (
            ("choose_2018_21", r[:, 0] <= 2021),
            ("check_2022_24", r[:, 0] >= 2022),
        ):
            said[label] = round(float((r[keep, 2] - base[keep, 2]).sum() / r[keep, 1].sum()), 3)
        said["seasons_better"] = int(
            sum((r[r[:, 0] == s, 2] - base[r[:, 0] == s, 2]).sum() < 0 for s in SEASONS)
        )
        said["explained"] = round(float((r[:, 4] - r[:, 2]).sum() / r[:, 1].sum()), 2)
        said["sd_o_d"] = [round(float(v), 2) for v in r[:, 5:7].mean(0)]
        out[name] = said
    return out  # fmt: skip


if __name__ == "__main__":
    folder_, out_ = Path(sys.argv[1]), Path(sys.argv[2])
    wanted = list(dict.fromkeys(["today", *(sys.argv[3:] or DESIGNS)]))
    with ProcessPoolExecutor(3) as pool:
        got = {r["name"]: r["rows"] for r in pool.map(replay, [folder_] * len(wanted), wanted)}
    said_ = summary(got, "today")
    out_.write_text(json.dumps(said_, indent=1) + "\n")
    for k_, v_ in said_.items():
        print(k_, v_)
