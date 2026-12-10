"""Upgraded synthetic recovery gate for the Current PULSE Kalman filter (spec §3.7, amended #475).

Usage: VECLIB_MAXIMUM_THREADS=1 uv run python scripts/pulse_kalman_gate.py OUT.json [--workers 6]

Every completed fit is checkpointed to OUT.partial.json; a rerun resumes from it.

Main world (seed 2023, TRUE_THETA): criteria 1-5, with criterion 3 by exact block-filter MLE
(concentrated sigma2, central differences, two starts) on every observation after the burn-in
first season. Each profile likelihood at a true q, Q_off or sigma0^2 (sigma0^2 added post hoc,
ADR-0065) is the best of two fits, warm-started from theta-hat and from the truth. Stress world (seed 2024, NBA-like collinearity and
drift): criteria 2 and 5 are binding; its MLE recovery is reported only.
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
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np

from bil.models.pulse import kalman as K
from bil.models.pulse import synthetic as S

CHI2_95_1DF = 3.841
DRIFT = ("q_o", "q_d", "qoff_o", "qoff_d")
# Amended after the v2 run (#360 review, ADR-0065, post hoc): sigma0^2 is judged by the same
# 95% profile coverage as q and Q_off; its point tolerance is reported, not binding.
PROFILED = (*DRIFT, "s0_o", "s0_d")
SPEC_START = K.Theta(1.5, 1 / 365, 1 / 365, 1.0, 1.0, 4.0, 4.0)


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


def _masked(world: S.World) -> K.Panel:
    """Likelihood over every observation after the first (burn-in) season."""
    p = world.panel
    return dataclasses.replace(p, include=p.season > p.season.min())


CK: dict[str, Any] = {}
CK_PATH: list[Path] = []


def _save() -> None:
    CK_PATH[0].write_text(json.dumps(CK, indent=1, sort_keys=True))


def _log(msg: str) -> None:
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def _fit_from(d: dict[str, Any]) -> K.ThetaFit:
    return K.ThetaFit(K.Theta(**d["theta"]), d["loglik"], d["observations"], d["iterations"],
                      d["evaluations"], d["converged"], d["message"], d["seconds"])  # fmt: skip


def _fit_dict(f: K.ThetaFit) -> dict[str, Any]:
    return {
        "observations": f.observations,
        "loglik": f.loglik,
        "iterations": f.iterations,
        "evaluations": f.evaluations,
        "converged": f.converged,
        "message": f.message,
        "seconds": round(f.seconds, 1),
        "theta": dataclasses.asdict(f.theta),
    }


def _mle(panel: K.Panel, workers: int, key: str) -> K.MultiStart:
    done = CK.setdefault(key, [])

    def keep(f: K.ThetaFit) -> None:
        done.append(_fit_dict(f))
        _save()
        _log(f"{key} fit done {_fit_dict(f)}")

    with ProcessPoolExecutor(workers, initializer=K.init_worker, initargs=(panel,)) as pool:
        return K.fit_multistart(panel, SPEC_START, pool=pool, filter_kw={"window": 250},
                                done=[_fit_from(d) for d in done], on_fit=keep, log=_log)  # fmt: skip


def _recovery(hat: K.Theta, truth: K.Theta) -> dict[str, Any]:
    err = {n: abs(math.log(getattr(hat, n)) - math.log(getattr(truth, n))) for n in K.Theta.NAMES}
    return {
        "abs_log_error": err,
        "sigma2_ok": err["sigma2"] <= math.log(1.1),
        "s0_point_within_1_5": err["s0_o"] <= math.log(1.5) and err["s0_d"] <= math.log(1.5),
    }


def main_world(out: dict[str, Any], workers: int) -> None:
    truth = S.TRUE_THETA
    world = S.simulate(seed=2023)
    panel = world.panel
    out["main"] = m = {"seed": 2023, "observations": len(panel), "players": world.players,
                       "true_theta": dataclasses.asdict(truth)}  # fmt: skip

    dense, c_dense = _corr(world, K.dense_filter, theta=truth)
    block0, _ = _corr(world, K.block_filter, theta=truth, window=None)
    c1 = {
        "max_abs_delta": float(np.nanmax(np.abs(dense.delta - block0.delta))),
        "max_abs_var": float(np.nanmax(np.abs(dense.var - block0.var))),
        "loglik_diff": abs(dense.loglik - block0.loglik),
    }
    c1["pass"] = c1["max_abs_delta"] <= 1e-8 and c1["max_abs_var"] <= 1e-8
    m["c1_block_equals_dense"] = c1
    print("c1", c1, flush=True)

    t = time.time()
    block, c_block = _corr(world, K.block_filter, theta=truth, window=250)
    c2 = {
        "corr_dense": c_dense,
        "corr_block250": c_block,
        "ratio": c_block / c_dense,
        "evictions": block.evictions,
        "reentries": block.reentries,
        "max_cohort": block.max_cohort,
        "block_pass_seconds": round(time.time() - t, 1),
    }
    c2["pass"] = c2["ratio"] >= 0.98 and block.reentries >= 1
    m["c2_cohort_correlation"] = c2
    print("c2", c2, flush=True)

    mp = _masked(world)
    ms = _mle(mp, workers, "main_fits")
    hat = ms.best.theta
    print("mle", _fit_dict(ms.best), "agree", ms.agree, flush=True)
    profiles: dict[str, Any] = {}
    jobs = [(name, s) for name in PROFILED for s in (hat, truth)]
    done = CK.setdefault("profiles", {})
    pf = []
    with ProcessPoolExecutor(workers, initializer=K.init_worker, initargs=(mp,)) as pool:
        for k, (name, s) in enumerate(jobs):
            tag = f"{name}:{k % 2}"
            if tag not in done:
                f = K.fit_theta(mp, s, fixed={name: getattr(truth, name)}, pool=pool,
                                filter_kw={"window": 250}, log=_log)  # fmt: skip
                done[tag] = _fit_dict(f)
                _save()
                _log(f"profile {tag} {done[tag]['loglik']}")
            pf.append(_fit_from(done[tag]))
    for k, name in enumerate(PROFILED):
        pair = pf[2 * k : 2 * k + 2]
        top = max(p.loglik for p in pair)
        lr = max(0.0, 2.0 * (ms.best.loglik - top))
        profiles[name] = {"lr": lr, "covers": lr <= CHI2_95_1DF,
                          "start_logliks": [p.loglik for p in pair]}  # fmt: skip
        print("profile", name, profiles[name], flush=True)
    c3 = {
        "method": "block-filter MLE, concentrated sigma2, central differences, two starts",
        "fits": [_fit_dict(f) for f in ms.fits],
        "starts_agree": ms.agree,
        "theta_hat": dataclasses.asdict(hat),
        **_recovery(hat, truth),
        "profiles": profiles,
        "loglik_truth": K.block_filter(mp, truth, window=250).loglik,
        "loglik_hat": ms.best.loglik,
    }
    c3["pass"] = bool(
        c3["sigma2_ok"] and ms.agree
        and all(p["covers"] for p in profiles.values())
    )  # fmt: skip
    m["c3_block_mle_recovery"] = c3
    print("c3", c3["pass"], flush=True)

    dates = np.unique(panel.date)
    rows = int(np.searchsorted(panel.date, dates[dates.size // 2]))
    c4: dict[str, Any] = {}
    runs: dict[str, Callable[[K.Panel, K.Snapshot], Any]] = {
        "block": lambda p, s: K.block_filter(p, hat, window=250, snapshot=s),
        "diag": lambda p, s: K.diag_filter(p, hat, snapshot=s),
    }
    for name, run in runs.items():

        def snaps(p: K.Panel, run: Callable[[K.Panel, K.Snapshot], Any] = run) -> dict[int, Any]:
            got: dict[int, Any] = {}

            def keep(d: int, s: int, de: np.ndarray, v: np.ndarray, se: np.ndarray) -> None:
                got[d] = (de.copy(), v.copy())

            run(p, keep)
            return got

        full, part = snaps(panel), snaps(panel.head(rows))
        c4[name] = all(
            np.array_equal(full[d][0], part[d][0], equal_nan=True)
            and np.array_equal(full[d][1], part[d][1], equal_nan=True)
            for d in part
        )
    m["c4_append_invariance"] = {"dates_compared": int(dates.size // 2), **c4,
                                 "pass": bool(all(c4.values()))}  # fmt: skip
    print("c4", m["c4_append_invariance"], flush=True)

    _, c_hat = _corr(world, K.block_filter, theta=hat, window=250)
    c5 = {"corr_block_theta_hat": c_hat, "corr_block_true": c_block, "ratio": c_hat / c_block}
    c5["pass"] = c5["ratio"] >= 0.98
    m["c5_production_configuration"] = c5
    print("c5", c5, flush=True)


def stress_world(out: dict[str, Any], workers: int) -> None:
    truth = S.STRESS_THETA
    world = S.simulate(seed=2024, theta=truth, starter_prob=S.STRESS_STARTER_PROB)
    out["stress"] = m = {"seed": 2024, "observations": len(world.panel),
                         "players": world.players, "starter_prob": S.STRESS_STARTER_PROB,
                         "true_theta": dataclasses.asdict(truth)}  # fmt: skip
    _, c_dense = _corr(world, K.dense_filter, theta=truth)
    block, c_block = _corr(world, K.block_filter, theta=truth, window=250)
    c2 = {"corr_dense": c_dense, "corr_block250": c_block, "ratio": c_block / c_dense,
          "evictions": block.evictions, "reentries": block.reentries,
          "max_cohort": block.max_cohort}  # fmt: skip
    c2["pass"] = c2["ratio"] >= 0.98 and block.reentries >= 1
    m["c2_cohort_correlation"] = c2
    print("stress c2", c2, flush=True)
    ms = _mle(_masked(world), workers, "stress_fits")
    hat = ms.best.theta
    m["c3_reported"] = {"fits": [_fit_dict(f) for f in ms.fits], "starts_agree": ms.agree,
                        "theta_hat": dataclasses.asdict(hat), **_recovery(hat, truth),
                        "binding": False}  # fmt: skip
    _, c_hat = _corr(world, K.block_filter, theta=hat, window=250)
    c5 = {"corr_block_theta_hat": c_hat, "corr_block_true": c_block, "ratio": c_hat / c_block}
    c5["pass"] = c5["ratio"] >= 0.98
    m["c5_production_configuration"] = c5
    print("stress c5", c5, flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--workers", type=int, default=6)
    args = parser.parse_args()
    t0 = time.time()
    CK_PATH.append(args.out.with_suffix(".partial.json"))
    if CK_PATH[0].exists():
        CK.update(json.loads(CK_PATH[0].read_text()))
    out: dict[str, Any] = {
        "git_commit": subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=False
        ).stdout.strip(),
        "python": platform.python_version(),
        "spec": "pulse-methodology.md §3.7 as amended at #475",
    }
    main_world(out, args.workers)
    stress_world(out, args.workers)
    keys = ("c1_block_equals_dense", "c2_cohort_correlation", "c3_block_mle_recovery",
            "c4_append_invariance", "c5_production_configuration")  # fmt: skip
    out["all_pass"] = bool(
        all(out["main"][k]["pass"] for k in keys)
        and out["stress"]["c2_cohort_correlation"]["pass"]
        and out["stress"]["c5_production_configuration"]["pass"]
    )
    out["runtime_seconds"] = round(time.time() - t0, 1)
    args.out.write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
    print("all_pass", out["all_pass"], flush=True)


if __name__ == "__main__":
    main()
