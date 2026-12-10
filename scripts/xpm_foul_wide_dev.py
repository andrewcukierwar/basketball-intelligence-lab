"""#456: `foul-wide` against `xpm`'s `foul_state` on the #26/#353 development blocks.

Implements the criterion pre-declared in docs/research/xpm-foul-wide-dev.md. Only rows dated
before 2023-07-01 are loaded for fitting or scoring. Writes an aggregate JSON (no row data).

#463 adds a lineup-only score (intercept + lineup, without the context head controls @ gamma,
which never enters xPM's player ratings) and splits the full-prediction delta into rows whose
foul flags differ and identical rows, with the `final_two_minutes` share of the latter.

    python scripts/xpm_foul_wide_dev.py data data/processed/xpm-possessions-v3 out.json
"""

from __future__ import annotations

import argparse
import json
import subprocess
import time
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np

from bil.data.pilot_sources import sha256_file
from bil.models.xpm import rapm

ARMS = ("xpm", "foul-wide")
HALF_LIFE, OFFENSE_RIDGE, DEFENSE_RIDGE = 730.0, 2000.0, 1000.0
RESAMPLES, SEED = 2000, 456
SCRIPT_DIR = Path(__file__).resolve().parent
FIRST_SEASON = 2016  # 1,825-day decay window behind the first origin (2021-10-01)


def date_cluster_ci(diff: np.ndarray, day: np.ndarray) -> tuple[float, float]:
    """95% percentile interval of the pooled mean difference, resampling calendar dates."""
    keys, inverse = np.unique(day, return_inverse=True)
    sums = np.bincount(inverse, weights=diff, minlength=keys.size)
    counts = np.bincount(inverse, minlength=keys.size).astype(np.float64)
    rng = np.random.default_rng(SEED)
    stats = np.empty(RESAMPLES)
    for b in range(RESAMPLES):
        pick = rng.integers(0, keys.size, keys.size)
        stats[b] = sums[pick].sum() / counts[pick].sum()
    lo, hi = np.percentile(stats, [2.5, 97.5])
    return float(lo), float(hi)


def verdict(lo: float, hi: float) -> str:
    if hi < 0:
        return "adopt foul_state_wide (recommendation for a future freeze version)"
    if lo > 0:
        return "keep foul_state"
    return "inconclusive: keep foul_state (registered primary)"


def decompose(diff: np.ndarray, differ: np.ndarray, late: np.ndarray) -> dict[str, Any]:
    """Split a per-row squared-error difference into rows whose foul flags differ and identical
    rows, and the identical rows into `final_two_minutes` and the rest (#463). Sums are in
    points² per 100; shares are of the total sum."""
    total = float(diff.sum())

    def part(mask: np.ndarray) -> dict[str, Any]:
        n = int(mask.sum())
        sub = float(diff[mask].sum())
        return {
            "rows": n,
            "sum": sub,
            "mean": sub / n if n else float("nan"),
            "share_of_total": sub / total if total else float("nan"),
        }

    same = ~differ
    return {
        "total_sum": total,
        "differing_rows": part(differ),
        "identical_rows": part(same),
        "identical_final_two_minutes": part(same & late),
        "identical_other": part(same & ~late),
    }


def paired_summary(diff: np.ndarray, day: np.ndarray, season_of: np.ndarray) -> dict[str, Any]:
    lo, hi = date_cluster_ci(diff, day)
    per_season = {}
    for s in rapm.DEV_SEASONS:
        m = season_of == s
        slo, shi = date_cluster_ci(diff[m], day[m])
        per_season[str(s)] = {"rows": int(m.sum()), "delta": float(diff[m].mean()),
                              "ci95_date": [slo, shi]}  # fmt: skip
    return {"delta": float(diff.mean()), "ci95_date": [lo, hi], "verdict": verdict(lo, hi),
            "per_season": per_season}  # fmt: skip


def rms(values: np.ndarray) -> float:
    return float(np.sqrt(np.mean(values**2)))


def run(data_root: Path, possessions: Path) -> dict[str, Any]:
    started = time.perf_counter()
    rows = rapm.load_rows(
        data_root, possessions, seasons=range(FIRST_SEASON, rapm.DEV_END.year)
    ).before(rapm.DEV_END)
    if int(np.max(rows.day)) >= rapm.DEV_END.toordinal():
        raise ValueError("development view leaks past 2023-07-01")
    design = rapm.make_design(rows)
    months = rapm.months_of(rows)
    blocks = [b for s in rapm.DEV_SEASONS for b in rapm.dev_blocks(s)]
    errors: dict[str, list[np.ndarray]] = {a: [] for a in ARMS}
    lineup_errors: dict[str, list[np.ndarray]] = {a: [] for a in ARMS}
    context: dict[str, list[np.ndarray]] = {a: [] for a in ARMS}
    lineup: dict[str, list[np.ndarray]] = {a: [] for a in ARMS}
    differ_rows: list[np.ndarray] = []
    late_rows: list[np.ndarray] = []
    gammas: dict[str, list[dict[str, Any]]] = {a: [] for a in ARMS}
    scored_day: list[np.ndarray] = []
    scored_season: list[np.ndarray] = []
    scorer = rapm.DevScorer(rows, design, rapm.ARMS["xpm"], months, blocks)
    for season, cutoff, end in blocks:
        index = scorer.scored_index(season, cutoff, end)  # DevScorer's own scored rows
        scored_day.append(rows.day[index])
        scored_season.append(rows.season[index])
        differ_rows.append(
            rows.controls["foul_state"][index] != rows.controls["foul_state_wide"][index]
        )
        late_rows.append(rows.controls["final_two_minutes"][index] != 0)
        for arm in ARMS:
            spec = rapm.ARMS[arm]
            fit = rapm.fit_cutoff(
                rows, design, cutoff, spec, HALF_LIFE, OFFENSE_RIDGE, DEFENSE_RIDGE
            )
            if fit is None:
                raise ValueError(f"no rows before {cutoff}")
            pred = rapm.predict_rows(rows, design, fit, index, months[index])
            ctx = np.column_stack([rows.controls[c][index] for c in fit.controls]) @ fit.gamma
            effects = np.concatenate([fit.offense, fit.defense])
            errors[arm].append(rows.y["y_raw"][index] - pred)
            lineup_errors[arm].append(rows.y["y_raw"][index] - (pred - ctx))
            context[arm].append(ctx)
            lineup[arm].append(design.players[index] @ effects)
            foul = next(c for c in spec.controls if c.startswith("foul_state"))
            gammas[arm].append(
                {
                    "cutoff": cutoff.isoformat(),
                    foul: float(fit.gamma[spec.controls.index(foul)]),
                    "final_two_minutes": float(fit.gamma[spec.controls.index("final_two_minutes")]),
                }
            )
    day = np.concatenate(scored_day)
    season_of = np.concatenate(scored_season)
    se = {a: np.concatenate(errors[a]) ** 2 for a in ARMS}
    diff = se["foul-wide"] - se["xpm"]
    lo, hi = date_cluster_ci(diff, day)
    per_season = {}
    for s in rapm.DEV_SEASONS:
        m = season_of == s
        slo, shi = date_cluster_ci(diff[m], day[m])
        per_season[str(s)] = {
            "rows": int(m.sum()),
            "delta": float(diff[m].mean()),
            "ci95_date": [slo, shi],
        }
    se_lineup = {a: np.concatenate(lineup_errors[a]) ** 2 for a in ARMS}
    diff_lineup = se_lineup["foul-wide"] - se_lineup["xpm"]
    differ = np.concatenate(differ_rows)
    late = np.concatenate(late_rows)
    d_ctx = np.concatenate(context["foul-wide"]) - np.concatenate(context["xpm"])
    d_lineup = np.concatenate(lineup["foul-wide"]) - np.concatenate(lineup["xpm"])
    dev_regular = (~rows.playoff) & np.isin(rows.season, rapm.DEV_SEASONS)
    flags = {c: rows.controls[c][dev_regular] for c in ("foul_state", "foul_state_wide")}
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
        cwd=SCRIPT_DIR,
    ).stdout.strip()
    return {
        "issue": 456,
        "criterion": "docs/research/xpm-foul-wide-dev.md (pre-declared at 0c1da10)",
        "git_commit": commit,
        "possessions_manifest_sha256": sha256_file(possessions / "manifest.json"),
        "hyperparameters": {
            "half_life_days": HALF_LIFE,
            "offense_ridge": OFFENSE_RIDGE,
            "defense_ridge": DEFENSE_RIDGE,
        },
        "origins": [c.isoformat() for _, c, _ in blocks],
        "latest_row_day": date.fromordinal(int(np.max(rows.day))).isoformat(),
        "scored_rows": int(diff.size),
        "scored_dates": int(np.unique(day).size),
        "pooled_mse": {a: float(se[a].mean()) for a in ARMS},
        "delta_foul_wide_minus_xpm": float(diff.mean()),
        "ci95_date": [lo, hi],
        "bootstrap": {"resamples": RESAMPLES, "seed": SEED, "cluster": "calendar date"},
        "verdict": verdict(lo, hi),
        "per_season": per_season,
        "foul_rows_2021_23_regular": {
            "foul_state": int(np.count_nonzero(flags["foul_state"])),
            "foul_state_wide": int(np.count_nonzero(flags["foul_state_wide"])),
            "differ": int(np.count_nonzero(flags["foul_state"] != flags["foul_state_wide"])),
            "rows": int(flags["foul_state"].size),
        },
        "foul_gamma_by_origin": gammas,
        "lineup_only": {
            "definition": "intercept + lineup (predict_rows without controls @ gamma): the part "
            "of the fit that feeds xPM's ratings (#463)",
            "pooled_mse": {a: float(se_lineup[a].mean()) for a in ARMS},
            **paired_summary(diff_lineup, day, season_of),
        },
        "decomposition_full_prediction": decompose(diff, differ, late),
        "rms_delta": {
            "context_head": rms(d_ctx),
            "lineup": rms(d_lineup),
            "context_head_max_abs": float(np.max(np.abs(d_ctx))),
        },  # fmt: skip
        "runtime_seconds": round(time.perf_counter() - started, 1),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data_root", type=Path)
    parser.add_argument("possessions", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = run(args.data_root, args.possessions)
    args.output.write_text(json.dumps(result, indent=1, sort_keys=True) + "\n")
    print(
        json.dumps(
            {
                k: result[k]
                for k in ("pooled_mse", "delta_foul_wide_minus_xpm", "ci95_date", "verdict")
            },
            indent=1,
        )
    )


if __name__ == "__main__":
    main()
