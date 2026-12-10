"""Preregistered joint-LR three-seed recovery gate for Current PULSE (ADR-0066, #360).

Usage: VECLIB_MAXIMUM_THREADS=1 python scripts/pulse_kalman_gate_joint.py OUT.json [--workers 8]

Replaces criterion 3's per-parameter checks on a single seed (ADR-0066). On each of the fresh
seeds 2025, 2026 and 2027 (main-world design, TRUE_THETA, first season burn-in) it runs only the
two-start unrestricted exact block-filter MLE (ADR-0065 lower bounds) and records
l(theta_hat), l(theta_true), the sigma2 recovery and criterion 5. Binding pass rule:
- on every seed: two starts within 1.0 log-likelihood units, |log sigma2_hat - log sigma2| <=
  log 1.1, and criterion 5 (block filter with theta_hat >= 0.98 x with the true theta);
- pooled: sum_k 2 (l_k(theta_hat_k) - l_k(theta_true)) <= chi2_{21, 0.95} = 32.67.
Every completed fit is checkpointed to OUT.partial.json; a rerun resumes from it.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import math
import platform
import subprocess
import time
from pathlib import Path
from typing import Any

import pulse_kalman_gate as G
from scipy import stats

from bil.models.pulse import kalman as K
from bil.models.pulse import synthetic as S

SEEDS = (2025, 2026, 2027)
CHI2_21_95 = 32.67


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()
    t0 = time.time()
    G.CK_PATH.append(args.out.with_suffix(".partial.json"))
    if G.CK_PATH[0].exists():
        G.CK.update(json.loads(G.CK_PATH[0].read_text()))
    truth = S.TRUE_THETA
    out: dict[str, Any] = {
        "git_commit": subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=False
        ).stdout.strip(),
        "python": platform.python_version(),
        "spec": "pulse-methodology.md §3.7, criterion 3 as replaced by ADR-0066",
        "seeds": list(SEEDS),
        "true_theta": dataclasses.asdict(truth),
        "per_seed": {},
    }
    total = 0.0
    for seed in SEEDS:
        world = S.simulate(seed=seed)
        mp = G._masked(world)
        ms = G._mle(mp, args.workers, f"seed{seed}")
        hat = ms.best.theta
        ll_hat = K.block_filter(mp, hat, window=250).loglik
        ll_true = K.block_filter(mp, truth, window=250).loglik
        lr = 2.0 * (ll_hat - ll_true)
        total += lr
        _, c_true = G._corr(world, K.block_filter, theta=truth, window=250)
        _, c_hat = G._corr(world, K.block_filter, theta=hat, window=250)
        rec = G._recovery(hat, truth)
        row = {
            "observations": int(ms.best.observations),
            "fits": [G._fit_dict(f) for f in ms.fits],
            "starts_agree": ms.agree,
            "theta_hat": dataclasses.asdict(hat),
            "loglik_hat": ll_hat,
            "loglik_hat_from_fit": ms.best.loglik,
            "loglik_true": ll_true,
            "lr_joint_7df": lr,
            "abs_log_error": rec["abs_log_error"],
            "sigma2_ok": rec["sigma2_ok"],
            "c5": {
                "corr_block_theta_hat": c_hat,
                "corr_block_true": c_true,
                "ratio": c_hat / c_true,
                "pass": c_hat / c_true >= 0.98,
            },  # fmt: skip
        }
        row["pass"] = bool(ms.agree and rec["sigma2_ok"] and row["c5"]["pass"])
        out["per_seed"][str(seed)] = row
        G._log(f"seed {seed} lr {lr:.3f} agree {ms.agree} sigma2_ok {rec['sigma2_ok']} "
               f"c5 {row['c5']['ratio']:.5f}")  # fmt: skip
    out["pooled_lr_21df"] = total
    out["pooled_p_value"] = float(stats.chi2.sf(total, 3 * len(K.Theta.NAMES)))
    out["threshold"] = CHI2_21_95
    out["all_pass"] = bool(total <= CHI2_21_95 and all(r["pass"] for r in out["per_seed"].values()))
    out["runtime_seconds"] = round(time.time() - t0, 1)
    args.out.write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
    print("pooled_lr", round(total, 3), "all_pass", out["all_pass"], flush=True)
    assert math.isfinite(total)


if __name__ == "__main__":
    main()
