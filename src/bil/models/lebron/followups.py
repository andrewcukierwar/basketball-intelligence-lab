"""LEBRON v2 follow-up checks on development folds (#395, Experimental).

Preregistered in ``docs/research/lebron-v2-followups.md``. Both checks reuse v2's harness
(``rapm.forecast``) and read nothing on or after 2023-07-01. This module only imports the
frozen v2 code (``rapm``), so ``validation.check_freeze`` still accepts v2 at HEAD.

- ``level``: candidate ``2026`` levels for the v2 arm (box prior v3, variant A, the frozen
  α). Regular-season-only decayed means (``recent_rs:h``) and a season-start blend
  (``start:h:k``), selected on the selection seasons and promoted only by the preregistered
  rule (``LEVEL_RULE``).
- ``prior``: #392's box-prior check (``rapm.compare_priors``) for a candidate build, with code
  provenance.

No LEBRON value or EPM output is read or fit.

Usage:
    python -m bil.models.lebron.followups level --summary docs/research/lebron-level-check-v1.json
    python -m bil.models.lebron.followups prior data/processed/lebron-box-prior-v5-smoothing-only \\
        <manifest sha256> --summary docs/research/lebron-box-prior-v5-check.json
"""

from __future__ import annotations

import argparse
import json
import subprocess
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np

from bil.models.lebron import rapm
from bil.models.lebron.luck import _sha256
from bil.models.lebron.rapm import BoolArray, FloatArray, KeyedRows, Rows, Spec

FREEZE = Path("docs/research/lebron-freeze-v2.json")
CONFIG = "2026"
REFERENCE = "recent:90"  # v2's 2026 level
CURRENT_HALF_LIFE = 90.0  # the start blend's within-season half-life (v2's 2026 level), fixed
CANDIDATES = (
    *rapm.LEVELS,
    *(f"recent_rs:{h}" for h in (30, 90, 365)),
    *(f"start:{h}:{k}" for h in (90, 365) for k in (10_000, 30_000, 100_000)),
)
LEVEL_RULE = (
    "selected level is not recent:90; versus recent:90, days 0-14 interval entirely below 0 on "
    "all development folds and on the test seasons, and no 'worse' verdict overall on either"
)
CODE = (
    "bil/models/lebron/followups.py",
    "bil/models/lebron/rapm.py",
    "bil/models/lebron/luck.py",
    "bil/models/lebron/box_prior.py",
    "bil/models/rapm/multiseason.py",
)


def _rs_mean(rows: Rows, playoff: BoolArray, cutoff: int, half_life: float) -> tuple[float, float]:
    """Decayed mean and weight sum of the regular-season rows before ``cutoff``."""
    index, weights = rapm.decay(rows, cutoff, half_life)
    keep = ~playoff[index]
    w = weights[keep]
    if not w.size or w.sum() <= 0:
        return float("nan"), 0.0
    return float(np.average(rows.y["none:asof"][index[keep]], weights=w)), float(w.sum())


def candidate_level(
    rows: Rows, playoff: BoolArray, kind: str, cutoff: int, season: int, first: int
) -> float:
    """A #395 candidate level for a cutoff of ``season`` (first game day ``first``)."""
    name, *args = kind.split(":")
    if name == "recent_rs":
        return _rs_mean(rows, playoff, cutoff, float(args[0]))[0]
    if name == "start":
        prior = _rs_mean(rows, playoff, first, float(args[0]))[0]
        k = float(args[1])
        index, weights = rapm.decay(rows, cutoff, CURRENT_HALF_LIFE)
        keep = (rows.season[index] == season) & ~playoff[index]
        w = weights[keep]
        if not w.size:
            return prior
        mean = float(np.average(rows.y["none:asof"][index[keep]], weights=w))
        return (float(w.sum()) * mean + k * prior) / (float(w.sum()) + k)
    raise ValueError(f"unknown candidate level {kind!r}")


def candidate_levels(
    keyed: KeyedRows, seasons: Sequence[int], kinds: Sequence[str]
) -> tuple[FloatArray, dict[str, FloatArray]]:
    """Held-out truth and each candidate level, row-aligned with ``rapm.forecast``."""
    rows, playoff = keyed.rows, keyed.playoff
    ys: list[FloatArray] = []
    out: dict[str, list[FloatArray]] = {k: [] for k in kinds}
    for season in seasons:
        first = int(rows.day[rows.season == season].min())
        for cutoff, hold in rapm.holdouts(rows, playoff, season):
            ys.append(rows.y["none:asof"][hold])
            for kind in kinds:
                value = candidate_level(rows, playoff, kind, cutoff, season, first)
                out[kind].append(np.full(hold.size, value))
    return np.concatenate(ys), {k: np.concatenate(v) for k, v in out.items()}


def _bias(y: FloatArray, pred: FloatArray) -> float:
    return round(float(np.mean(y - pred)), 4)


def level_check(
    keyed: KeyedRows, priors: rapm.BoxPriors, alpha: float, log: bool = True
) -> dict[str, Any]:
    """Select a ``2026`` level among ``CANDIDATES`` and apply the preregistered rule."""
    rows = keyed.rows
    if int(np.max(rows.day[rows.season == max(rapm.TEST)])) >= rapm.DEV_END.toordinal():
        raise RuntimeError("development seasons reach past the development cutoff")
    v2 = Spec("box", "A", f"fixed:{alpha:g}")
    v1 = Spec("box", "A_v1", f"scaled:{rapm.V1_LAMBDA[CONFIG]:g}")
    seasons = sorted({*rapm.SELECT[CONFIG], *rapm.TEST})
    scored = rapm.forecast(keyed, priors, CONFIG, seasons, [v2, v1], log=log)
    new = [k for k in CANDIDATES if k not in rapm.LEVELS]
    y, extra = candidate_levels(keyed, seasons, new)
    f = rapm.arrays(scored)
    if not np.array_equal(y, f.y):
        raise ValueError("candidate levels are not aligned with the forecast rows")
    base = f.preds.base[v2.name]
    levels = {**f.preds.levels, **extra}
    preds = {k: base + levels[k] for k in CANDIDATES}
    v1_pred = f.preds[f"{v1.name}|window"]
    sel = np.isin(f.season, rapm.SELECT[CONFIG])
    test = np.isin(f.season, rapm.TEST)
    early = f.day <= rapm.EARLY_DAYS[-1]
    grid = {k: rapm._mse(f.y[sel], preds[k][sel]) for k in CANDIDATES}
    if not all(np.isfinite(v) for v in grid.values()):
        raise ValueError("a candidate level is missing on a selection fold")
    best = min(grid, key=lambda k: grid[k])
    subsets = {
        "development": np.ones(f.y.size, dtype=bool),
        "development_days_0_14": early,
        "test": test,
        "test_days_0_14": test & early,
    }

    def contrast(a: FloatArray, b: FloatArray) -> dict[str, Any]:
        return {k: rapm.compare(f.y[m], f.game[m], a[m], b[m]) for k, m in subsets.items()}

    vs_v2 = contrast(preds[best], preds[REFERENCE])
    promote = (
        best != REFERENCE
        and vs_v2["development_days_0_14"]["ci95_game"][1] < 0
        and vs_v2["test_days_0_14"]["ci95_game"][1] < 0
        and vs_v2["development"]["ci95_game"][0] <= 0
        and vs_v2["test"]["ci95_game"][0] <= 0
    )
    sel_early = sel & early
    seasons_early = {
        str(s): {k: _bias(f.y[m], preds[k][m]) for k in dict.fromkeys((REFERENCE, "window", best))}
        for s in seasons
        for m in [(f.season == s) & early]
    }
    return {
        "config": CONFIG,
        "alpha": alpha,
        "reference_level": REFERENCE,
        "candidates": list(CANDIDATES),
        "current_half_life": CURRENT_HALF_LIFE,
        "seasons": {"select": list(rapm.SELECT[CONFIG]), "test": list(rapm.TEST)},
        "possessions": {k: int(m.sum()) for k, m in subsets.items()},
        "select_mse": grid,
        "select_mse_days_0_14": {
            k: rapm._mse(f.y[sel_early], p[sel_early]) for k, p in preds.items()
        },
        "selected": best,
        "mse": {
            k: {
                "selected": rapm._mse(f.y[m], preds[best][m]),
                "v2": rapm._mse(f.y[m], preds[REFERENCE][m]),
                "v1": rapm._mse(f.y[m], v1_pred[m]),
            }
            for k, m in subsets.items()
        },
        "mean_residual_days_0_14": {
            "selection_seasons": {k: _bias(f.y[sel_early], p[sel_early]) for k, p in preds.items()},
            "by_season": seasons_early,
        },
        "selected_minus_v2": vs_v2,
        "selected_minus_v1": contrast(preds[best], v1_pred),
        "v2_minus_v1_reproduction": contrast(preds[REFERENCE], v1_pred),
        "rule": LEVEL_RULE,
        "promote": bool(promote),
    }


def provenance() -> dict[str, Any]:
    """The code commit (from a clean ``src/`` tree) and each code file's sha256."""
    dirty = subprocess.run(
        ["git", "status", "--porcelain", "--", "src"], capture_output=True, text=True, check=True
    ).stdout
    if dirty.strip():
        raise RuntimeError("run from a clean src/ tree, so the check's code has a commit")
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    src = Path(__file__).resolve().parents[3]
    return {"code_commit": commit, "code_sha256": {p: _sha256(src / p) for p in CODE}}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=Path("data"))
    sub = parser.add_subparsers(dest="command", required=True)
    lv = sub.add_parser("level", help="#395 item 1: the 2026 early-season level")
    lv.add_argument("--summary", type=Path, required=True)
    pr = sub.add_parser("prior", help="#395 item 2: a candidate box prior against v3")
    pr.add_argument("build", type=Path)
    pr.add_argument("manifest_sha256")
    pr.add_argument("--summary", type=Path, required=True)
    args = parser.parse_args()
    started = time.perf_counter()
    result = provenance()
    digests: dict[str, str] = {}
    keyed = rapm.load_rows(args.data_root, digests)
    base = rapm.load_priors(args.data_root, keyed.rows.design, digests)
    if args.command == "level":
        frozen = json.loads(FREEZE.read_bytes())
        alpha = float(frozen["selection"]["alphas"][CONFIG])
        if frozen["selection"]["development_folds"][CONFIG]["level"] != REFERENCE:
            raise ValueError("the v2 freeze's 2026 level is not the reference")
        result["freeze_sha256"] = _sha256(FREEZE)
        result.update(level_check(keyed, base, alpha))
    else:
        cols = [c for config in rapm.CONFIGS for c in rapm.prior_columns(config)]
        build = rapm.box_build(args.data_root, args.build, args.manifest_sha256, digests)
        candidate = rapm.BoxPriors(build, keyed.rows.design, cols)
        result["candidate_build"] = str(args.build)
        result.update(rapm.compare_priors(keyed, base, candidate))
    result["inputs_sha256"] = dict(sorted(digests.items()))
    result["runtime_seconds"] = round(time.perf_counter() - started, 1)
    args.summary.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
