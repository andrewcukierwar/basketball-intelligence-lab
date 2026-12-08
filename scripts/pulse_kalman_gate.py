"""Synthetic recovery gate for the Current PULSE Kalman filter (spec §3.7, criteria 1-5).

Usage: uv run python scripts/pulse_kalman_gate.py OUT.json [--seed 2023]

Criterion 3's profile likelihoods are computed from three starts per fixed parameter (the
diagonal MLE, the truth, the spec start), and the unrestricted maximum is the best of three
unrestricted fits, so optimizer imprecision cannot fake a pass. Also reported: the exact (dense)
filter's log-likelihood at the truth and at the diagonal MLE, which separates approximation bias
from weak identification.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import math
import platform
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from bil.models.pulse import kalman as K
from bil.models.pulse import synthetic as S

CHI2_95_1DF = 3.841
DRIFT = ("q_o", "q_d", "qoff_o", "qoff_d")


def _corr(
    world: S.World, run: Callable[..., K.FilterResult], **kw: Any
) -> tuple[K.FilterResult, float]:
    est: list[np.ndarray] = []
    tru: list[np.ndarray] = []

    def snap(day: int, season: int, delta: np.ndarray, var: np.ndarray, seen: np.ndarray) -> None:
        truth = world.truth[day]
        on = np.isfinite(truth[0])
        est.append(delta[:, on].ravel())
        tru.append(truth[:, on].ravel())

    res = run(world.panel, snapshot=snap, **kw)
    return res, float(np.corrcoef(np.concatenate(est), np.concatenate(tru))[0, 1])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--seed", type=int, default=2023)
    args = parser.parse_args()
    t0 = time.time()
    truth = S.TRUE_THETA
    world = S.simulate(seed=args.seed)
    panel = world.panel
    out: dict[str, Any] = {
        "seed": args.seed,
        "observations": len(panel),
        "players": world.players,
        "true_theta": dataclasses.asdict(truth),
        "git_commit": subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=False
        ).stdout.strip(),
        "python": platform.python_version(),
    }

    dense, c_dense = _corr(world, K.dense_filter, theta=truth)
    block0, _ = _corr(world, K.block_filter, theta=truth, window=None)
    c1 = {
        "max_abs_delta": float(np.nanmax(np.abs(dense.delta - block0.delta))),
        "max_abs_var": float(np.nanmax(np.abs(dense.var - block0.var))),
        "loglik_diff": abs(dense.loglik - block0.loglik),
    }
    c1["pass"] = c1["max_abs_delta"] <= 1e-8 and c1["max_abs_var"] <= 1e-8
    out["c1_block_equals_dense"] = c1
    print("c1", c1, flush=True)

    t = time.time()
    block, c_block = _corr(world, K.block_filter, theta=truth, window=250)
    block_seconds = time.time() - t
    c2 = {
        "corr_dense": c_dense,
        "corr_block250": c_block,
        "ratio": c_block / c_dense,
        "evictions": block.evictions,
        "max_cohort": block.max_cohort,
        "block_pass_seconds": round(block_seconds, 1),
    }
    c2["pass"] = c2["ratio"] >= 0.98
    out["c2_cohort_correlation"] = c2
    print("c2", c2, flush=True)

    start = K.Theta(1.5, 1 / 365, 1 / 365, 1.0, 1.0, 4.0, 4.0)
    fits = [K.fit_theta(panel, start), K.fit_theta(panel, truth)]
    fits.append(K.fit_theta(panel, max(fits, key=lambda f: f.loglik).theta))
    best = max(fits, key=lambda f: f.loglik)
    hat = best.theta
    err = {n: abs(math.log(getattr(hat, n)) - math.log(getattr(truth, n))) for n in K.Theta.NAMES}
    profiles: dict[str, Any] = {}
    for name in DRIFT:
        pf = [
            K.fit_theta(panel, s, fixed={name: getattr(truth, name)}) for s in (hat, truth, start)
        ]
        top = max(p.loglik for p in pf)
        lr = 2.0 * (best.loglik - top)
        profiles[name] = {
            "lr": lr,
            "covers": lr <= CHI2_95_1DF,
            "start_logliks": [p.loglik for p in pf],
        }
        print("profile", name, profiles[name], flush=True)
    exact_truth = K.block_filter(panel, truth, window=None).loglik
    exact_hat = K.block_filter(panel, hat, window=None).loglik
    c3 = {
        "fits": [
            {
                "loglik": f.loglik,
                "iterations": f.iterations,
                "converged": f.converged,
                "theta": dataclasses.asdict(f.theta),
            }
            for f in fits
        ],  # fmt: skip
        "theta_hat": dataclasses.asdict(hat),
        "abs_log_error": err,
        "sigma2_ok": err["sigma2"] <= math.log(1.1),
        "s0_ok": err["s0_o"] <= math.log(1.5) and err["s0_d"] <= math.log(1.5),
        "profiles": profiles,
        "diag_loglik": {"truth": K.diag_filter(panel, truth).loglik, "theta_hat": best.loglik},
        "exact_loglik": {"truth": exact_truth, "theta_hat": exact_hat},
    }
    c3["pass"] = c3["sigma2_ok"] and c3["s0_ok"] and all(p["covers"] for p in profiles.values())
    out["c3_diag_mle_recovery"] = c3
    print("c3", c3["pass"], flush=True)

    dates = np.unique(panel.date)
    rows = int(np.searchsorted(panel.date, dates[dates.size // 2]))

    def snaps(p: K.Panel) -> dict[int, tuple[np.ndarray, np.ndarray]]:
        got: dict[int, tuple[np.ndarray, np.ndarray]] = {}

        def keep(d: int, s: int, de: np.ndarray, v: np.ndarray, se: np.ndarray) -> None:
            got[d] = (de.copy(), v.copy())

        K.block_filter(p, hat, window=250, snapshot=keep)
        return got

    full, part = snaps(panel), snaps(panel.head(rows))
    same = all(
        np.array_equal(full[d][0], part[d][0], equal_nan=True)
        and np.array_equal(full[d][1], part[d][1], equal_nan=True)
        for d in part
    )
    out["c4_append_invariance"] = {"dates_compared": len(part), "pass": bool(same)}
    print("c4", out["c4_append_invariance"], flush=True)

    _, c_hat = _corr(world, K.block_filter, theta=hat, window=250)
    c5 = {"corr_block_theta_hat": c_hat, "corr_block_true": c_block, "ratio": c_hat / c_block}
    c5["pass"] = c5["ratio"] >= 0.98
    out["c5_production_configuration"] = c5
    print("c5", c5, flush=True)

    out["all_pass"] = all(
        out[k]["pass"]
        for k in ("c1_block_equals_dense", "c2_cohort_correlation", "c3_diag_mle_recovery",
                  "c4_append_invariance", "c5_production_configuration")
    )  # fmt: skip
    out["runtime_seconds"] = round(time.time() - t0, 1)
    args.out.write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
    print("all_pass", out["all_pass"], flush=True)


if __name__ == "__main__":
    main()
