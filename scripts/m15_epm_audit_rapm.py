"""Gap audit against private EPM exports: which prior and RAPM settings come closest? (#1047)

    python scripts/m15_epm_audit_rapm.py UPSTREAM SKILLS SECOND EXPORTS OUT

Varies the second design's SPM labels and its RAPM's memory and pulls, and reports how well offense
and defense agree with EPM on mornings of 2023-24. Structural reading under ADR-0148: whether a
setting is any good is decided on basketball outcomes, not here. Prints aggregates only.
"""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import Any

import m15_stage2_spm as second
import numpy as np
import pandas as pd

from bil.models import spm_1038 as sp
from bil.models import stage2_1038 as s2

DATES = ("2023-12-01", "2024-01-16", "2024-02-23", "2024-04-15")
LIVES = (200.0, 400.0, 800.0, 1600.0)
PULLS = tuple(2000.0 * 2**i for i in range(8))
EPOCH = pd.Timestamp("1990-01-01")
Boards = dict[int, pd.DataFrame]


def boards(exports: Path) -> Boards:
    out = {}
    for d in DATES:
        e = pd.read_csv(exports / "structure" / f"epm_expected_{d}.csv", usecols=["nba_id", "p_mpg", "oepm", "depm"])  # fmt: skip
        out[(pd.Timestamp(d) - EPOCH).days] = e.dropna().set_index("nba_id")
    return out


def agreement(parts: list[tuple[np.ndarray, np.ndarray, np.ndarray]]) -> list[float]:
    """Correlation and ratio of spreads over all mornings, weighted by EPM's minutes."""
    a, b, w = (np.concatenate([p[i] for p in parts]) for i in range(3))
    c = np.cov(np.vstack([a, b]), aweights=w)
    return [float(c[0, 1] / np.sqrt(c[0, 0] * c[1, 1])), float(np.sqrt(c[0, 0] / c[1, 1]))]


def with_life(job: tuple[Path, Path, Path, Path, float]) -> dict[str, Any]:
    upstream, skills, before, exports, life = job
    best = json.loads((before / "rapm.json").read_text())["best"]
    epm = boards(exports)
    play = second.Replay(upstream, skills, before, life, 2024)
    parts: dict[tuple[str, str, float], list[Any]] = {}
    todo = sorted(epm)
    for season, day, *_ in play.days():
        if not todo:
            break
        if day < todo[0]:
            continue
        e = epm[todo.pop(0)]
        spot = np.searchsorted(play.ids, e.index.to_numpy())
        ok = play.ids[np.minimum(spot, len(play.ids) - 1)] == e.index.to_numpy()
        mu = play.mu(day, season)
        # The next slate on or after the file's date, before its games: no game lies between
        assert day - max(d for d in epm if d <= day) < 10
        tried = {(str(int(p)), t): (p, p, t) for p in PULLS for t in (0.0, 4.0)}
        tried["as chosen", best["thin"]] = (best["offense"], best["defense"], best["thin"])
        for (pull, thin), use in tried.items():
            beta = play.rapm.solve(mu, *use, [tuple(best["mix"])])[sp.CONTEXT :, 0].reshape(2, -1)
            for i, side in enumerate(("oepm", "depm")):
                parts.setdefault((side, pull, thin), []).append((beta[i, spot[ok]], e[side].to_numpy()[ok], e.p_mpg.to_numpy()[ok]))  # fmt: skip
    return {f"{side}, half-life {life:g}, pull {pull}, thin {thin:g}": agreement(v) for (side, pull, thin), v in parts.items()}  # fmt: skip


def priors(skills: Path, before: Path, exports: Path) -> dict[str, Any]:
    bench, c = second.Bench(before, 2023), second.chosen(before)
    with np.load(skills / "rows.npz") as z:
        key = z["player"] * 100_000 + z["day"]
        player = z["player"]
    x = np.load(skills / "x.npy", mmap_mode="r")
    attack, defend = s2.columns(2)
    epm = boards(exports)
    rows = {}
    for day, e in epm.items():
        at = np.searchsorted(key, e.index.to_numpy() * 100_000 + day, side="right") - 1
        ok = player[at] == e.index.to_numpy()
        rows[day] = np.asarray(x[at[ok]]), e[ok]
    arms = {"chosen": c, "5 seasons": replace(c, window=5), "8 seasons": replace(c, window=8), "all seasons in one label": replace(c, window=0),
            "window totals": replace(c, inputs="E" if c.inputs == "T" else "T"), "label pull 4,000": replace(c, pull=4000.0), "label pull 16,000": replace(c, pull=16000.0),
            "box ridge 0.3": replace(c, box=0.3), "no tracking": replace(c, blend=0.0), "half tracking": replace(c, blend=0.5), "tracking alone": replace(c, blend=1.0),
            "luck-adjusted labels": replace(c, mix=(0.0, 1.0, 0.0)), "expected-points labels": replace(c, mix=(0.0, 0.0, 1.0))}  # fmt: skip
    # Spreads are those before the prior's scale is fitted, so only the correlations compare
    said = {}
    for name, arm in arms.items():
        w = bench.columns(arm, 2024)
        n = len(attack)
        said[name] = {
            "oepm": agreement([(v[:, attack] @ w[:n, 0], e.oepm.to_numpy(), e.p_mpg.to_numpy()) for v, e in rows.values()]),
            "depm": agreement([(v[:, defend] @ w[n:, 1], e.depm.to_numpy(), e.p_mpg.to_numpy()) for v, e in rows.values()]),
        }  # fmt: skip
    return said


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--workers", type=int, default=4)
    for name in ("upstream", "skills", "second", "exports", "out"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    said: dict[str, Any] = {"priors": priors(a.skills, a.second, a.exports), "ratings": {}}
    for k, v in said["priors"].items():
        print(f"{k:28s}", {s: [round(q, 3) for q in p] for s, p in v.items()}, flush=True)
    with ProcessPoolExecutor(a.workers) as pool:
        for part in pool.map(with_life, [(a.upstream, a.skills, a.second, a.exports, v) for v in LIVES]):  # fmt: skip
            said["ratings"] |= part
    a.out.write_text(json.dumps(said, indent=1))
    for side in ("oepm", "depm"):
        some = sorted(
            ((v, k) for k, v in said["ratings"].items() if k.startswith(side)), reverse=True
        )
        for v, k in some[:8]:
            print(k, [round(q, 3) for q in v])


if __name__ == "__main__":
    main()
