"""Weekly sums with curved player inputs, for a prior that is not a straight line (#1032).

``python scripts/m15_curved_sums.py SUMS OUT``. Adds hinges ``max(0, a.z + b)`` over two or three
random standardized inputs each to the output of ``m15_prior_sums.py``. A ridge on many of them is a
smooth curved function with interactions, learned straight from possessions. The hinges are drawn
once, blind to results; scales and thresholds come from seasons up to 2016-17. Inputs are those
before a player's first game of the week, for the straight columns too.
"""

from __future__ import annotations

import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from m15_engine_lab import F, bend

HINGES, LAST_KNOWN = 192, 2017
CURVED = sorted({*range(1, 29), *range(39, 44), *range(120, 134)} - {12, 21, 22})  # no plus-minus


def draw(folder: Path, weeks: list[list[int]], linear: int) -> dict[str, np.ndarray]:
    """Random hinges on standardized inputs of the seasons before any judged one."""
    rng = np.random.default_rng(1032)
    seen = []
    for s, monday, regular in weeks:
        if s <= LAST_KNOWN and regular and s >= 2014:
            with np.load(folder / "weeks" / f"{monday}-{int(regular)}.npz") as z:
                seen.append(z["x"][:, :linear])
    x = np.concatenate(seen).astype(float)
    mean, sd = x.mean(0), x.std(0)
    # Box rates, age and size, and tracking: the inputs with a plausible curve.
    usable = np.flatnonzero((sd > 1e-3) & np.isin(np.arange(linear), CURVED))
    slope = np.zeros((linear, HINGES))
    for j in range(HINGES):
        pick = rng.choice(usable, rng.integers(1, 4), replace=False)
        slope[pick, j] = rng.normal(size=len(pick)) / sd[pick]
    slope /= np.linalg.norm(slope * sd[:, None], axis=0)
    reach = (x - mean) @ slope
    at = -np.array([np.quantile(reach[:, j], rng.uniform(0.1, 0.9)) for j in range(HINGES)])
    out = {"mean": mean, "slope": slope, "at": at, "level": np.zeros(HINGES)}
    out["level"] = np.maximum(0, reach + at).mean(0)
    return out


def one(job: tuple[Path, int, bool, dict[str, np.ndarray]]) -> tuple[np.ndarray, np.ndarray]:
    folder, monday, regular, hinges = job
    with np.load(folder / "weeks" / f"{monday}-{int(regular)}.npz") as z:
        x, gram, moment = bend(z["x"].astype(float), hinges), z["gram"].astype(float), z["moment"]
    m, k = x.shape
    design = np.zeros((F + 2 * m, F + 2 * k))
    design[:F, :F] = np.eye(F)
    design[F : F + m, F : F + k] = x
    design[F + m :, F + k :] = x
    return (design.T @ (gram @ design)).astype(np.float32), design.T @ moment


if __name__ == "__main__":
    folder_, out_ = Path(sys.argv[1]).resolve(), Path(sys.argv[2])
    said = json.loads((folder_ / "weeks.json").read_text())
    k_ = max(hi for _, hi in said["blocks"].values())
    out_.mkdir()
    hinges_ = draw(folder_, said["weeks"], said["blocks"]["matchup"][0])
    np.savez(out_ / "hinges.npz", **hinges_)  # type: ignore[arg-type]
    (out_ / "weeks").symlink_to(folder_ / "weeks")
    size = F + 2 * (k_ + HINGES)
    grams = np.lib.format.open_memmap(
        out_ / "gram.npy", "w+", np.float32, (len(said["weeks"]), size, size)
    )
    moments = np.zeros((len(said["weeks"]), size, 3))
    jobs = [(folder_, m, r, hinges_) for _, m, r in said["weeks"]]
    with ProcessPoolExecutor(2) as pool:
        for i, (g, v) in enumerate(pool.map(one, jobs, chunksize=4)):
            grams[i], moments[i] = g, v
    grams.flush()
    np.save(out_ / "moment.npy", moments)
    said["blocks"]["curved"] = (k_, k_ + HINGES)
    (out_ / "weeks.json").write_text(json.dumps(said))
