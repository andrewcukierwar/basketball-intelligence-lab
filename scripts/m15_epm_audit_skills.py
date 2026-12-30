"""Gap audit against private EPM exports: how fast do its skills fade, how hard are they pulled? (#1047)

    python scripts/m15_epm_audit_skills.py SKILLS EXPORTS OUT

SKILLS is the output of ``m15_stage2.py skills``. For each stat the script compares our skill with
EPM's on the same mornings of 2023-24, then finds the half-lives and the pull with which our own
game logs reproduce EPM's skill best. These are structural findings under ADR-0148. No weight found
here enters a model. Prints aggregates only.
"""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy.optimize import differential_evolution  # type: ignore[import-untyped]

FITTED = ("2023-10-25", "2023-12-01", "2024-01-16", "2024-02-23", "2024-04-15", "2024-06-18")
#: EPM's column, our count and the factor from ours to EPM's unit
STATS = {
    "p_fg2a_100": ("two_rate", 100), "p_fg2pct": ("two_pct", 1), "p_fg3a_100": ("three_rate", 100),
    "p_fg3pct": ("three_pct", 1), "p_fta_100": ("ft_rate", 100), "p_ftpct": ("ft_pct", 1),
    "p_orb_100": ("oreb_rate", 100), "p_drb_100": ("dreb_rate", 100), "p_ast_100": ("assists", 100),
    "p_tov_100": ("turnovers", 100), "p_stl_100": ("steals", 100), "p_blk_100": ("blocks", 100),
}  # fmt: skip
#: log10 of the half-life in days and in possessions, and of the pull in opportunities
BOUNDS = ((1.3, 4.0), (2.7, 6.0), (0.0, 4.0))


def load(skills: Path, exports: Path, epm: str) -> dict[str, Any]:
    ours, unit = STATS[epm]
    with np.load(skills / "rows.npz") as z:
        r = {k: z[k] for k in ("player", "day", "season", "age", "traits", "poss", "m")}
        n, d = z[f"n_{ours}"] * unit, z[f"d_{ours}"]
    with np.load(skills / f"skill-{ours}.npz") as z:
        rate = z["rate"] * unit
    ok = ~np.isnan(n) & (np.nan_to_num(d) > 0) & (r["m"] > 0)
    # Finished seasons whole; the season of the files only up to each file's date
    league = np.array([n[ok & (r["season"] == s)].sum() / max(d[ok & (r["season"] == s)].sum(), 1) for s in range(2025)])  # fmt: skip
    played = np.where(r["m"] > 0, np.nan_to_num(r["poss"]), 0.0)
    total = np.cumsum(played)
    key = r["player"] * 100_000 + r["day"]
    games, who, target, weight, mine, form = [], [], [], [], [], []
    count = 0
    for date in FITTED:
        e = pd.read_csv(exports / "structure" / f"epm_expected_{date}.csv", usecols=["nba_id", "p_mpg", epm]).dropna()  # fmt: skip
        day = (pd.Timestamp(date) - pd.Timestamp("1990-01-01")).days
        now = ok & (r["season"] == 2024) & (r["day"] < day)
        if now.sum() > 2000:
            level = n[now].sum() / d[now].sum()
        else:
            level = league[2023]
        begin = np.searchsorted(r["player"], e.nba_id.to_numpy())
        end = np.searchsorted(key, e.nba_id.to_numpy() * 100_000 + day)
        for p, v, w, a, b in zip(e.nba_id, e[epm], e.p_mpg, begin, end, strict=True):
            if b - a < 20:
                continue
            at = np.arange(a, b)[ok[a:b]]
            if not len(at):
                continue
            # Age of each game in days and in possessions played since
            games.append(np.column_stack([np.full(len(at), count), day - r["day"][at], total[b - 1] - total[at],
                                          n[at] - d[at] * np.where(r["season"][at] == 2024, level, league[r["season"][at]]), d[at]]))  # fmt: skip
            who.append(p)
            target.append(v - level)
            weight.append(w)
            # Our skill for his next game within ten days: it knows the same games as the file
            near = b < len(key) and r["player"][b] == p and r["day"][b] - day < 10
            mine.append(rate[b] - level if near else np.nan)
            form.append(np.r_[1.0, r["traits"][b - 1], r["age"][b - 1] - 27, (r["age"][b - 1] - 27) ** 2])  # fmt: skip
            count += 1
    g = np.concatenate(games)
    return {"row": g[:, 0].astype(int), "days": g[:, 1], "poss": g[:, 2], "n": g[:, 3], "d": g[:, 4],
            "y": np.array(target), "w": np.array(weight), "mine": np.array(mine),
            "form": np.nan_to_num(np.array(form))}  # fmt: skip


def solve(t: dict[str, Any], x: np.ndarray, clocks: tuple[bool, bool] = (True, True)) -> tuple[float, np.ndarray]:  # fmt: skip
    """Share of the skill's variance left when a player's history fades and is pulled like this."""
    age = np.zeros(len(t["n"]))
    if clocks[0]:
        age += t["days"] / 10 ** x[0]
    if clocks[1]:
        age += t["poss"] / 10 ** x[1]
    w = 2.0**-age
    k = 10 ** x[2]
    size = len(t["y"])
    base = np.bincount(t["row"], w * t["d"], size) + k
    own = np.bincount(t["row"], w * t["n"], size) / base
    # The pull goes to what players like him do; age may move the whole
    design = np.column_stack([(k / base)[:, None] * t["form"], t["form"][:, -2:], np.ones(size)])
    root = np.sqrt(t["w"])
    beta = np.linalg.lstsq(design * root[:, None], (t["y"] - own) * root, rcond=1e-8)[0]
    made = own + design @ beta
    mean = np.average(t["y"], weights=t["w"])
    left = np.average((t["y"] - made) ** 2, weights=t["w"]) / np.average((t["y"] - mean) ** 2, weights=t["w"])  # fmt: skip
    return float(left), made


def one(job: tuple[Path, Path, str]) -> tuple[str, dict[str, Any]]:
    t = load(*job)
    said: dict[str, Any] = {"players and dates": len(t["y"])}
    ok = ~np.isnan(t["mine"])
    y, m, w = t["y"][ok], t["mine"][ok], t["w"][ok]
    c = np.cov(np.vstack([y, m]), aweights=w)
    said["ours"] = {"n": int(ok.sum()), "r": float(c[0, 1] / np.sqrt(c[0, 0] * c[1, 1])),
                    "spread, ours over EPM's": float(np.sqrt(c[1, 1] / c[0, 0])),
                    "mean, ours less EPM's, in EPM's spreads": float(np.average(m - y, weights=w) / np.sqrt(c[0, 0]))}  # fmt: skip
    for name, clocks in (("both clocks", (True, True)), ("days", (True, False)), ("possessions", (False, True))):  # fmt: skip
        best = differential_evolution(lambda x, c=clocks: solve(t, x, c)[0], BOUNDS, popsize=8, maxiter=25, tol=1e-5, seed=1047, polish=False)  # fmt: skip
        made = solve(t, best.x, clocks)[1]
        both = np.cov(np.vstack([t["y"], made]), aweights=t["w"])
        said[name] = {"r": float(both[0, 1] / np.sqrt(both[0, 0] * both[1, 1])), "half-life, days": float(10 ** best.x[0]) if clocks[0] else None,
                      "half-life, possessions": float(10 ** best.x[1]) if clocks[1] else None, "pull": float(10 ** best.x[2])}  # fmt: skip
    return job[2], said


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--workers", type=int, default=4)
    for name in ("skills", "exports", "out"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    with ProcessPoolExecutor(a.workers) as pool:
        said = dict(pool.map(one, [(a.skills, a.exports, k) for k in STATS]))
    a.out.write_text(json.dumps(said, indent=1))
    for k, v in said.items():
        o = [f"{x:.3f}" for x in v["ours"].values()]
        clocks = [
            [round(x or 0, 4) for x in v[c].values()]
            for c in ("both clocks", "days", "possessions")
        ]
        print(k, "ours", *o, "| r, days, possessions, pull:", *clocks)


if __name__ == "__main__":
    main()
