"""What does EPM's rating weigh each skill with, if it is an SPM prior plus a daily RAPM? (#1047)

    python scripts/m15_epm_implied.py UPSTREAM PRIOR EXPORTS OUT

For given RAPM settings a prior-centered ridge is linear in the prior: ``beta = N y + M X w``. So if
our skills ``X`` and possessions are EPM's, its ratings are a linear function of our columns with
one set of SPM weights ``w``. This reads how well any such set can fit, for players left out, by memory
and pull. It is a structural reading under ADR-0148: the weights are not stored for any model, and a
replica's weights come from our own outcomes. Prints aggregates only.
"""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import m15_replica_prior as rp
import m15_stage2_spm as second
import numpy as np
import pandas as pd
from scipy.linalg import solve_triangular  # type: ignore[import-untyped]

from bil.models import spm_1038 as sp

LIVES = (200.0, 300.0, 400.0, 500.0, 800.0)
#: Offense, defense and thin
PULLS = (*((p, p, t) for p in (2000.0, 4000.0, 8000.0, 16_000.0, 32_000.0, 64_000.0) for t in (0.0, 4.0, 16.0)),
         (4000.0, 16_000.0, 0.0), (4000.0, 32_000.0, 0.0), (4000.0, 64_000.0, 0.0), (8000.0, 32_000.0, 4.0), (16_000.0, 64_000.0, 4.0))  # fmt: skip
SKILLS = ("p_mpg", "p_usg", "p_pts_100", "p_tspct", "p_fg2a_100", "p_fg2pct", "p_fg3a_100", "p_fg3pct", "p_fta_100",
          "p_ftpct", "p_orb_100", "p_drb_100", "p_ast_100", "p_tov_100", "p_stl_100", "p_blk_100")  # fmt: skip
EPOCH = pd.Timestamp("1990-01-01")


#: Mixes of actual points, points with every free throw at the league's rate, and with every three
TARGETS = {"actual": (1.0, 0.0, 0.0), "free throws": (0.0, 1.0, 0.0), "threes": (0.0, 0.0, 1.0),
           "both": (-1.0, 1.0, 1.0), "free throws, half of threes": (-0.5, 1.0, 0.5), "half of threes": (0.5, 0.0, 0.5)}  # fmt: skip


def lucky(y: np.ndarray) -> np.ndarray:
    """Actual points, and with the luck of free throws or of threes taken out.

    The panel stores both kinds of luck as one sum. Its free-throw part is 100 (made - 0.484 taken),
    which only one whole number of attempts fits.
    """
    taken = np.arange(16)
    made = y[:, 6:7] / 100 + 0.484 * taken
    off = np.abs(made - np.round(made)) + 9 * ((np.round(made) < 0) | (np.round(made) > taken))
    pick = off.argmin(1)
    at = np.arange(len(y))
    if off[at, pick].max() > 2e-3:
        raise ValueError("free throws cannot be read back")
    free = 100 * (0.76 * pick - np.round(made[at, pick]))
    return np.column_stack([y[:, 0], y[:, 0] + free, y[:, 1] - free])


def boards(exports: Path) -> dict[int, pd.DataFrame]:
    out = {}
    for f in sorted((exports / "structure").glob("*.csv")):
        d = pd.Timestamp(f.stem[-10:])
        if pd.Timestamp("2023-10-25") <= d <= pd.Timestamp("2024-06-18"):
            e = pd.read_csv(f, usecols=["nba_id", "oepm", "depm", *SKILLS]).dropna(
                subset=["oepm", "depm", "p_mpg"]
            )
            out[(d - EPOCH).days] = e.set_index("nba_id")
    return out


def parts(job: tuple[Path, Path, Path, Path, float]) -> float:
    """Every column of the prior carried through the RAPM, and what possessions alone say."""
    upstream, prior, exports, out, life = job
    width = np.load(prior / "x.npy", mmap_mode="r").shape[1]
    eye = {s: np.zeros((width, 2)) for s in range(second.RAPM_FROM, 2025)}
    sp.targets = lucky  # the replay reads its targets through this name
    play = rp.Replay(upstream, prior, eye, life, 2024)
    epm = boards(exports)
    with np.load(prior / "rows.npz") as z:
        body = np.column_stack([z["traits"][:, 0], z["traits"][:, 2], (z["age"] - 27) / 5, ((z["age"] - 27) / 5) ** 2])  # fmt: skip
    body = np.nan_to_num(body)
    todo, rows = sorted(epm), {}
    for _, day, *_ in play.days():
        if not todo:
            break
        if day < todo[0]:
            continue
        e = epm[todo.pop(0)]
        n, c = play.rapm.n, sp.CONTEXT
        spot = np.searchsorted(play.key, play.ids * 100_000 + day, side="right") - 1
        known = (spot >= 0) & (play.r["player"][spot] == play.ids)
        x = np.zeros((n, width + 4 + len(SKILLS)))
        x[:-1, :width] = np.asarray(play.x[spot]) * known[:, None]
        # Size and age, then EPM's own skills of the day: not for a replica, but to see whether
        # skills that differ from ours are what is missing
        x[:-1, width : width + 4] = body[spot] * known[:, None]
        own = np.searchsorted(play.ids, e.index.to_numpy())
        there = play.ids[np.minimum(own, len(play.ids) - 1)] == e.index.to_numpy()
        v = e[list(SKILLS)].to_numpy(float)
        v = np.nan_to_num((v - np.nanmean(v, 0)) / np.nanstd(v, 0))
        x[own[there], width + 4 :] = v[there]
        k = x.shape[1]
        mu = np.zeros((2 * n, 2 * k))
        mu[:n, :k], mu[n:, k:] = x, x
        at = np.searchsorted(play.ids, e.index.to_numpy())
        ok = play.ids[np.minimum(at, len(play.ids) - 1)] == e.index.to_numpy()
        at = at[ok]
        gram = play.rapm.gram
        mass = np.diag(gram)
        seen = np.flatnonzero(mass > 1e-6)
        right = np.column_stack([play.rapm.right, -gram[:, c:] @ mu])[seen]
        for one, two, thin in PULLS:
            soft = 1 / (1 + thin * sp.THIN / (mass[c:].reshape(2, n).mean(0) + sp.THIN))
            ridge = np.r_[np.full(c, 1e-6), one * soft, two * soft]
            part = gram[np.ix_(seen, seen)]
            part[np.diag_indices(len(seen))] += ridge[seen]
            lower = np.linalg.cholesky(part)
            found = solve_triangular(lower, solve_triangular(lower, right, lower=True), lower=True, trans="T")  # fmt: skip
            if not np.allclose(part @ found, right, rtol=1e-6, atol=1e-6 * np.abs(right).max()):
                raise ArithmeticError("the solution does not satisfy its equations")
            beta = np.zeros((len(mass), right.shape[1]))
            beta[seen] = found
            beta = beta[c:]
            beta[:, 3:] += mu
            z = np.column_stack([np.full(len(at), day), e.index.to_numpy()[ok], e.p_mpg.to_numpy()[ok],
                                 e.oepm.to_numpy()[ok], e.depm.to_numpy()[ok], beta[at], beta[n + at]])  # fmt: skip
            rows.setdefault((one, two, thin), []).append(z)
    np.savez(out / f"implied-{life:g}.npz", **{f"{p:g} {q:g} {t:g}": np.concatenate(v).astype(np.float32) for (p, q, t), v in rows.items()})  # fmt: skip
    return life


def groups(width: int) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """Columns allowed on offense and on defense."""
    attack, defend = rp.columns(width)
    ours, body = np.arange(width), np.arange(width, width + 4)
    theirs = np.arange(width + 4, width + 4 + len(SKILLS))
    return {
        "replica's": (attack, defend),
        "all of ours on both sides": (ours, ours),
        "replica's, size and age": (np.r_[attack, body], np.r_[defend, body]),
        "EPM's skills alone": (theirs, theirs),
        "replica's and EPM's skills": (np.r_[attack, theirs], np.r_[defend, theirs]),
        "everything": (np.r_[ours, body, theirs],) * 2,
    }


def fitted(z: np.ndarray, side: int, use: tuple[np.ndarray, np.ndarray], target: str = "actual", ridge: float = 1e-3, free: bool = False) -> dict[str, float]:  # fmt: skip
    """Players left out in tenths; the possessions' own part keeps the weight one, unless ``free``."""
    z = z.astype(float)
    m = (z.shape[1] - 5) // 2
    b = z[:, 5 + side * m : 5 + (side + 1) * m]
    k = (m - 3) // 2
    own, w, fold = b[:, :3] @ np.array(TARGETS[target]), z[:, 2], z[:, 1].astype(int) % 10
    y = z[:, 3 + side] - (0 if free else own)
    x = b[:, 3 + np.r_[use[0], k + use[1]]]
    if free:
        x = np.column_stack([own, x])
    size = np.sqrt(np.average(x**2, axis=0, weights=w))
    x = np.column_stack([np.ones(len(x)), x[:, size > 1e-6] / size[size > 1e-6]])
    made = np.zeros(len(y))
    for f in range(10):
        old = fold != f
        g = (x[old] * w[old, None]).T @ x[old] + ridge * w[old].sum() * np.diag(np.r_[0, np.ones(x.shape[1] - 1)])  # fmt: skip
        made[~old] = x[~old] @ np.linalg.solve(g, (x[old] * w[old, None]).T @ y[old])
    c = np.cov(np.vstack([made + (0 if free else own), z[:, 3 + side]]), aweights=w)
    return {"r": float(c[0, 1] / np.sqrt(c[0, 0] * c[1, 1])), "miss": float(np.sqrt(np.average((made - y) ** 2, weights=w)))}  # fmt: skip


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--again", action="store_true", help="only read the stored parts")
    for name in ("upstream", "prior", "exports", "out"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    if not a.again:
        with ProcessPoolExecutor(a.workers) as pool:
            list(pool.map(parts, [(a.upstream, a.prior, a.exports, a.out, v) for v in LIVES]))
    said: dict[str, Any] = {}
    width = np.load(a.prior / "x.npy", mmap_mode="r").shape[1]
    for side, name in enumerate(("offense", "defense")):
        for group, use in groups(width).items():
            for target in TARGETS if group == "replica's" else ("actual", "both"):
                some = []
                for life in LIVES:
                    with np.load(a.out / f"implied-{life:g}.npz") as f:
                        for k in f.files:
                            v = fitted(f[k], side, use, target)
                            said[f"{name}, {group}, {target}, half-life {life:g}, pulls and thin {k}"] = v  # fmt: skip
                            some.append((round(v["miss"], 4), round(v["r"], 4), life, k))
                print(name, "|", group, "|", target, "|", sorted(some)[:3], flush=True)
    (a.out / "implied.json").write_text(json.dumps(said, indent=1))


if __name__ == "__main__":
    main()
