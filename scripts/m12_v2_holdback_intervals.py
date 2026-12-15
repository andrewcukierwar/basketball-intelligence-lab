"""Exact predictive-interval diagnostic for the v1 holdbacks (#682).

Reproduces, on the identical dev ``cold_0`` / ``1_4`` rows, why the v1
normal-approximation predictive interval held back ``ft_pct`` and
``stl_per_36`` (scout S03): exact beta-binomial (``ft_pct``) and
negative-binomial (``stl_per_36``) 90% predictive intervals cover at
~0.99 / ~0.96 where the v1 normal rule covers 0.850 / 0.897 -- the
holdback was an interval-shape artefact at tiny exposures, not
under-dispersion. Diagnostic/report only: no v1 artifact is changed and
no selection is made from these numbers beyond the #666 frozen design.

Records are reused from the S03 scratch cache
(``/tmp/bil666/scratch/S03-holdbacks/records.pkl``) when present;
otherwise they are rebuilt with the identical S03 walk (2018-2022 rows,
v1 default ``fit_params``, candidate arm, dev seasons 2021/2022).

Output JSON is exclusive-create and must live outside the repository.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import pickle
import sys
import time
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any

WATCH_CHANNELS = ("ft_pct", "stl_per_36")
BUCKETS = ("cold_0", "1_4", "5_19", "20_plus")
GATE_BUCKETS = ("cold_0", "1_4")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _build_records(
    data_root: Path,
) -> tuple[list[dict[str, Any]], dict[str, float], dict[str, Any]]:
    """Identical to S03 exact_pred.py's cache build (dev 2021/2022)."""
    from bil.models.m12_skills import (
        CHANNEL_BY_NAME,
        CHANNELS,
        SkillsConfig,
        WalkEngine,
        _history_bucket,
        channel_observation,
        fit_params,
        iter_walk_evaluations,
        load_ages,
        load_player_games,
        score_targets,
    )

    cfg = SkillsConfig()
    rows, _info = load_player_games(data_root, tuple(range(2018, 2023)))
    ages, _age_info = load_ages(data_root)
    fit = fit_params(rows, ages=ages, config=cfg)
    fitk = {c.name: fit.params[c.name].k for c in CHANNELS}
    eng = WalkEngine(rows, cfg)
    snap = date(2021, 7, 1)
    eng.advance_to(snap)
    tau_info: dict[str, Any] = {}
    for ch, min_exp in (("ft_pct", 100.0), ("stl_per_36", 50.0)):
        spec = CHANNEL_BY_NAME[ch]
        rates: list[float] = []
        exps: list[float] = []
        for pid in eng.universe(snap, 2021):
            raw = eng.raw_channel(pid, spec, snap, 2021)
            num, exp = raw.career
            if exp >= min_exp:
                rates.append(num / exp)
                exps.append(exp)
        import numpy as np

        rates_arr = np.array(rates)
        exps_arr = np.array(exps)
        mu = float(np.sum(rates_arr * exps_arr) / np.sum(exps_arr))
        if spec.kind == "fraction":
            sampling = rates_arr * (1 - rates_arr) / exps_arr
        else:
            sampling = rates_arr / exps_arr
        tau = math.sqrt(max(float(np.var(rates_arr, ddof=1)) - float(np.mean(sampling)), 1e-9))
        tau_info[ch] = {"mu": mu, "tau": tau, "n": int(len(rates))}
    records: list[dict[str, Any]] = []

    def on_target(t: Any) -> None:
        state, game = t.state, t.game
        if game.season_start_year not in (2021, 2022):
            return
        for spec in CHANNELS:
            if spec.name not in WATCH_CHANNELS:
                continue
            obs = channel_observation(spec, game)
            if obs is None or obs[1] <= 0:
                continue
            chan = state.channel(spec.name)
            cand = chan.arm("candidate_decay_shrunk")
            if cand.rate is None or cand.sd is None:
                continue
            records.append(
                {
                    "channel": spec.name,
                    "season": game.season_start_year,
                    "bucket": _history_bucket(chan.covered_games),
                    "covered": chan.covered_games,
                    "num": float(obs[0]),
                    "exp": float(obs[1]),
                    "actual": obs[0] / obs[1],
                    "rate": cand.rate,
                    "sd": cand.sd,
                    "league": chan.league_rate,
                }
            )

    score_targets(
        iter_walk_evaluations(
            rows,
            fit.params,
            ages=ages,
            age_factors=fit.age_factors,
            eval_seasons=(2021, 2022),
            config=cfg,
        ),
        draws=10,
        seed=535,
        config=cfg,
        on_target=on_target,
    )
    return records, fitk, tau_info


def _load_records(
    data_root: Path, cache: Path | None
) -> tuple[list[dict[str, Any]], dict[str, float], dict[str, Any], dict[str, Any]]:
    if cache is not None and cache.is_file():
        records, fitk, tau_info = pickle.loads(cache.read_bytes())  # noqa: S301 - local S03 scratch pin
        records = [r for r in records if r["channel"] in WATCH_CHANNELS]
        meta = {
            "source": "s03_records_cache",
            "cache_path": str(cache),
            "cache_sha256": _sha256_file(cache),
        }
        return records, fitk, tau_info, meta
    records, fitk, tau_info = _build_records(data_root)
    return records, fitk, tau_info, {"source": "rebuilt_walk", "data_root": str(data_root)}


def _reconstruct(r: dict[str, Any], channel: str) -> tuple[float, float]:
    """Posterior params from candidate rate/sd.

    Exact for the shrunk arm up to the x1.5 role-change SD inflation in
    the published sd; review #682-r1 verified the gate buckets are
    unaffected (0 inflated cold_0 rows in either channel).
    """
    mu, sd = float(r["rate"]), float(r["sd"])
    var = sd * sd
    if channel == "ft_pct":
        total = mu * (1 - mu) / var - 1.0 if var > 0 else 1e9
        return max(mu * total, 1e-9), max((1 - mu) * total, 1e-9)
    rate_param = mu / var if var > 0 else 1e9
    return (mu * mu / var if var > 0 else 1e9), rate_param


def _bucket_cell(recs: list[dict[str, Any]], channel: str, bucket: str) -> dict[str, Any]:
    from scipy import stats

    from bil.models.m12_skills import CHANNEL_BY_NAME, _interval

    kind = CHANNEL_BY_NAME[channel].kind
    normal_covered = 0
    exact_covered = 0
    for r in recs:
        sampling_var = (
            r["rate"] * (1 - r["rate"]) / r["exp"] if kind == "fraction" else r["rate"] / r["exp"]
        )
        lo, hi = _interval(kind, r["rate"], math.sqrt(r["sd"] ** 2 + sampling_var))
        normal_covered += int(lo <= r["actual"] <= hi)
        a, b = _reconstruct(r, channel)
        if channel == "ft_pct":
            n = int(round(r["exp"]))
            elo = stats.betabinom.ppf(0.05, n, a, b) / r["exp"]
            ehi = stats.betabinom.ppf(0.95, n, a, b) / r["exp"]
        else:
            p = b / (b + r["exp"])
            elo = stats.nbinom.ppf(0.05, a, p) / r["exp"]
            ehi = stats.nbinom.ppf(0.95, a, p) / r["exp"]
        exact_covered += int(elo <= r["actual"] <= ehi)
    return {
        "gate_bucket": bucket in GATE_BUCKETS,
        "n": len(recs),
        "normal_covered": normal_covered,
        "normal_coverage": normal_covered / len(recs),
        "exact_covered": exact_covered,
        "exact_coverage": exact_covered / len(recs),
        "exact_family": "beta_binomial" if channel == "ft_pct" else "negative_binomial",
    }


def _coverage(records: list[dict[str, Any]], channel: str) -> dict[str, Any]:
    buckets: dict[str, dict[str, Any]] = {}
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        grouped[record["bucket"]].append(record)
    for bucket in BUCKETS:
        recs = grouped.get(bucket, [])
        if recs:
            buckets[bucket] = _bucket_cell(recs, channel, bucket)
    by_season: dict[str, Any] = {}
    for season in (2021, 2022):
        recs = [r for r in records if r["season"] == season and r["bucket"] == "cold_0"]
        if recs:
            entry = _bucket_cell(recs, channel, "cold_0")
            by_season[str(season)] = {
                "n": entry["n"],
                "normal_coverage": entry["normal_coverage"],
                "exact_coverage": entry["exact_coverage"],
            }
    return {"buckets": buckets, "cold_0_by_season": by_season}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=Path("data"))
    parser.add_argument(
        "--records-cache",
        type=Path,
        default=Path("/tmp/bil666/scratch/S03-holdbacks/records.pkl"),
        help="S03 records cache (rebuilt from data if absent)",
    )
    parser.add_argument("--output-json", type=Path, required=True)
    args = parser.parse_args(argv)
    out = args.output_json
    if out.exists() or out.is_symlink():
        raise FileExistsError(f"refusing to overwrite {out}")
    repo_root = Path(__file__).resolve().parent.parent
    if out.resolve().is_relative_to(repo_root):
        raise ValueError(f"output must be outside the repository: {out}")
    started = time.time()
    records, fitk, tau_info, meta = _load_records(args.data_root, args.records_cache)
    channels: dict[str, Any] = {}
    for channel in WATCH_CHANNELS:
        subset = [r for r in records if r["channel"] == channel]
        result = _coverage(subset, channel)
        channels[channel] = {
            "fitted_k": fitk.get(channel),
            "tau_info": tau_info.get(channel),
            **result,
        }
    evidence: dict[str, Any] = {
        "issue": 682,
        "script": "scripts/m12_v2_holdback_intervals.py",
        "records_source": meta,
        "dev_seasons": [2021, 2022],
        "nominal_coverage": 0.90,
        "channels": channels,
        "elapsed_seconds": time.time() - started,
        "interpretation": (
            "Exact beta-binomial/NB predictive intervals restore ~0.99/0.96 "
            "cold_0 coverage where the v1 normal rule gives 0.850/0.897; the "
            "v1 holdback was an interval-shape artefact at tiny exposures"
            " (S03). Diagnostic only; v1 artifacts unchanged."
        ),
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("x", encoding="utf-8") as handle:
        json.dump(evidence, handle, indent=2, sort_keys=True)
        handle.write("\n")
    for channel in WATCH_CHANNELS:
        for bucket in GATE_BUCKETS:
            cell = channels[channel]["buckets"][bucket]
            print(
                f"{channel} {bucket} n={cell['n']} normal={cell['normal_coverage']:.3f} "
                f"exact={cell['exact_coverage']:.3f}"
            )
    print(f"wrote {out} sha256={_sha256_file(out)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
