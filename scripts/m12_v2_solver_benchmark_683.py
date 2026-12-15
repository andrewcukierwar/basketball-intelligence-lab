"""Synthetic #683 solver benchmark (no real data; output outside the repo only).

Builds a fractional design shaped like a real residual window, times
:class:`bil.models.m12_v2_solver.RidgeFit` fits, and writes one exclusive-create
JSON report.  Peak RSS is the process ``ru_maxrss`` high-water mark reported
at the end of each fit (the design is resident, as a caller would hold it).
"""

from __future__ import annotations

import argparse
import gc
import json
import platform
import resource
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from bil.models.m12_luck import build_fractional_design  # noqa: E402
from bil.models.m12_v2_solver import decay_weights, fit_context_ridge  # noqa: E402


def peak_rss_bytes() -> int:
    raw = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    return raw * 1024 if sys.platform.startswith("linux") else raw


def build_design(rng: np.random.Generator, rows: int, players: int, active: int, prob2: float):
    counts = 1 + (rng.random(rows) < prob2).astype(np.int64)
    seg_possession = np.repeat(np.arange(rows), counts)
    shares = np.ones(int(counts.sum()), dtype=np.float64)
    starts = np.zeros(rows, dtype=np.int64)
    starts[1:] = np.cumsum(counts)[:-1]
    first = starts[counts == 2]
    u = rng.uniform(0.2, 0.8, size=len(first))
    shares[first] = u
    shares[first + 1] = 1.0 - u
    vals = rng.integers(0, active, size=(len(seg_possession), 10))
    for _ in range(20):
        dup = np.any(np.diff(np.sort(vals, axis=1), axis=1) == 0, axis=1)
        if not np.any(dup):
            break
        vals[dup] = rng.integers(0, active, size=(int(dup.sum()), 10))
    offense = vals[:, :5] + 1
    defense = vals[:, 5:] + 1
    design = build_fractional_design(
        seg_possession, shares, offense, defense, tuple(range(1, players + 1)), rows
    )
    return design, float(counts.mean()), int(counts.sum())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, help="JSON report path (outside the repo)")
    parser.add_argument("--seed", type=int, default=683)
    parser.add_argument("--rows", type=int, default=700_000)
    parser.add_argument("--players", type=int, default=2000)
    parser.add_argument("--active", type=int, default=1800, help="active players per side")
    parser.add_argument("--two-segment-prob", type=float, default=0.3)
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parents[1]
    output = Path(args.output).resolve()
    if output == repo_root or repo_root in output.parents:
        parser.error("--output must be outside the repository")
    if output.exists():
        parser.error(f"refusing to overwrite existing output {output}")

    rng = np.random.default_rng(args.seed)
    t0 = time.perf_counter()
    design, segments_per_row, n_segments = build_design(
        rng, args.rows, args.players, args.active, args.two_segment_prob
    )
    true = rng.normal(0.0, 2.0, size=2 * args.players)
    y = 105.0 + np.asarray(design[:, 1:] @ true).ravel() + rng.normal(0.0, 15.0, args.rows)
    known = np.sort(rng.integers(735000, 735000 + 1095, size=args.rows))
    weights = decay_weights(known, 735000 + 1096, 365.0)
    context = np.empty((args.rows, 8), dtype=np.float64)
    context[:, 0] = rng.choice([-1.0, 1.0], size=args.rows)
    context[:, 1] = rng.uniform(-20.0, 20.0, size=args.rows)
    period = rng.choice([1, 2, 3, 4, 5], size=args.rows, p=[0.735, 0.12, 0.12, 0.02, 0.005])
    context[:, 2] = period == 2
    context[:, 3] = period == 3
    context[:, 4] = period == 4
    context[:, 5] = period >= 5
    context[:, 6] = rng.random(args.rows) < 0.05
    context[:, 7] = (period >= 4) & (rng.random(args.rows) < 0.08)
    build_seconds = time.perf_counter() - t0
    gc.collect()
    rss_before_fits = peak_rss_bytes()

    fits = []
    for label, kwargs in (
        ("unit_no_context", {}),
        ("decay365_context8", {"weights": weights, "Z": context}),
    ):
        start = time.perf_counter()
        fit = fit_context_ridge(design, y, **kwargs)
        seconds = time.perf_counter() - start
        fits.append(
            {
                "label": label,
                "seconds": seconds,
                "peak_rss_bytes_at_fit_end": peak_rss_bytes(),
                "active_off": int(np.sum(fit.exposure_off > 0)),
                "active_def": int(np.sum(fit.exposure_def > 0)),
                "sigma2": fit.sigma2,
                "n_eff": fit.n_eff,
            }
        )
        print(f"{label}: {seconds:.3f} s, peak RSS {peak_rss_bytes() / 1024**3:.3f} GiB")

    report = {
        "seed": args.seed,
        "rows": args.rows,
        "players": args.players,
        "active_pool_per_side": args.active,
        "n_segments": n_segments,
        "segments_per_possession": segments_per_row,
        "design_nnz": int(design.nnz),
        "build_seconds": build_seconds,
        "peak_rss_bytes_before_fits": rss_before_fits,
        "fits": fits,
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "threads_env": {
            name: __import__("os").environ.get(name)
            for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS")
        },
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2, sort_keys=True)
        fh.write("\n")
    print(f"wrote {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
