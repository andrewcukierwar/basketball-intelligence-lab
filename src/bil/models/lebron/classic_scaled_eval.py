"""Experimental: development comparison of the scaled classic prior (#384).

The build is ``bil.models.lebron.classic_scaled``; this module pins its manifest and compares
it with the frozen v3 classic prior and with ``lebron-2026`` on development possessions,
using #381's and #382's forecast design (``bil.models.lebron.upstream``). It also scores the
classic prior on #316's #28 target folds. Nothing is selected; the documented classic arm is
unchanged (project plan rule 3).

Usage:
    python -m bil.models.lebron.classic_scaled_eval --summary docs/research/lebron-classic-scaled-v1.json
"""

from __future__ import annotations

import argparse
import json
import math
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from bil.models.lebron import box_prior, penalty, rapm, roles, upstream
from bil.models.lebron.classic_scaled import BUILD, SIDES, VARIANTS, FloatArray, _desc_lookup, slope
from bil.models.lebron.luck import _quote, _verify
from bil.models.lebron.validation import load_keyed_rows

VERSION = "lebron-classic-scaled-issue-384-v1"
BUILD_MANIFEST_SHA256 = "4ef9a2d0fd7dfe8e51fa081e90e4520686b0ee5c69a647be996b2c7bb9532910"


def target_folds(data_root: Path, digests: dict[str, str]) -> dict[str, Any]:
    """#316's development folds (2021-22, 2022-23) for the classic prior: weighted RMSE and r
    against the season's contiguous #28 targets, unscaled, scaled (scalar fit at the origin
    closing the previous season) and zero."""
    source = data_root.parent / rapm.BOX_BUILD
    _verify(source / "manifest.json", rapm.BOX_MANIFEST_SHA256)
    listed = json.loads((source / "manifest.json").read_bytes())["outputs_sha256"]
    digests[str(rapm.BOX_BUILD / "descriptive.parquet")] = _verify(
        source / "descriptive.parquet", listed["descriptive.parquet"]
    )
    targets, closes = box_prior.load_targets(data_root.parent / box_prior.TARGETS, digests)
    desc = (
        duckdb.connect()
        .execute(
            "SELECT season_start_year, player_id, "
            + ", ".join(f'"classic_{v}_{s}"' for v in VARIANTS for s in SIDES)
            + f" FROM read_parquet({_quote(str(source / 'descriptive.parquet'))})"
        )
        .fetchnumpy()
    )
    out: dict[str, Any] = {}
    for season in box_prior.DEV_FOLDS:
        train = box_prior._origin(closes, "contiguous", season - 1)
        valid = box_prior._origin(closes, "contiguous", season)
        if not (train and valid and closes[valid] == season):
            raise ValueError(f"no contiguous #28 folds for {season}")
        fold: dict[str, Any] = {}
        for v in VARIANTS:
            entry: dict[str, Any] = {}
            for side_i, side in enumerate(SIDES):
                look = _desc_lookup(desc, f"classic_{v}_{side}")
                tk = [k for k in targets[train] if k in look]
                s = slope(
                    np.array([look[k] for k in tk]),
                    np.array([targets[train][k][side_i] for k in tk]),
                    np.array([targets[train][k][2 + side_i] for k in tk]),
                )
                vk = [k for k in targets[valid] if k[0] == season and k in look]
                x = np.array([look[k] for k in vk])
                y = np.array([targets[valid][k][side_i] for k in vk])
                w = np.array([targets[valid][k][2 + side_i] for k in vk])

                def rmse(pred: FloatArray, y: FloatArray = y, w: FloatArray = w) -> float:
                    return round(math.sqrt(float((w * (y - pred) ** 2).sum() / w.sum())), 4)

                entry[side] = {
                    "scalar": round(s, 4),
                    "rmse_unscaled": rmse(x),
                    "rmse_scaled": rmse(s * x),
                    "rmse_zero": rmse(0 * x),
                    "r": round(float(np.corrcoef(x, y)[0, 1]), 4),
                    "rows": len(vk),
                }
            fold[v] = entry
        out[roles._label(season)] = fold
    return out


PRIOR_SETS = {
    "classic_v3_ii": (rapm.BOX_BUILD, rapm.BOX_MANIFEST_SHA256, "ii"),
    "classic_v3_i": (rapm.BOX_BUILD, rapm.BOX_MANIFEST_SHA256, "i"),
    "classic_v3_iii": (rapm.BOX_BUILD, rapm.BOX_MANIFEST_SHA256, "iii"),
    "scaled_ii": (BUILD, BUILD_MANIFEST_SHA256, "ii"),
    "scaled_i": (BUILD, BUILD_MANIFEST_SHA256, "i"),
    "scaled_iii": (BUILD, BUILD_MANIFEST_SHA256, "iii"),
}
CONTRASTS = (
    ("scaled_ii", "classic_v3_ii"),
    ("scaled_i", "scaled_ii"),
    ("scaled_iii", "scaled_ii"),
    ("classic_v3_i", "classic_v3_ii"),
    ("classic_v3_iii", "classic_v3_ii"),
)
GAP_CONTRASTS = (("classic_v3_ii", "2026_v3_ii"), ("scaled_ii", "2026_v3_ii"))


def evaluate(data_root: Path, summary: Path) -> dict[str, Any]:
    started = time.perf_counter()
    digests: dict[str, str] = {str(BUILD / "manifest.json"): BUILD_MANIFEST_SHA256}
    keyed = load_keyed_rows(data_root, digests)
    rows = keyed.rows
    seasons = upstream.SEASONS
    for config in rapm.CONFIGS:
        last = max(seasons[config])
        if int(np.max(rows.day[rows.season == last])) >= rapm.DEV_END.toordinal():
            raise RuntimeError("development seasons reach past the development cutoff")
    season_of = {str(g): int(s) for g, s in zip(keyed.game_id, rows.season, strict=True)}

    def score(config: str, table: rapm.PriorTable, which: Sequence[int]) -> penalty.Scored:
        t0 = time.perf_counter()
        out = penalty.forecast(
            rows,
            keyed.game_id,
            keyed.playoff,
            table,
            config,
            which,
            rapm.PROVISIONAL_HALF_LIFE,
            levels=("window",),
            log=False,
            fixed_alphas=(upstream.FIXED_ALPHA,),
            scaled_lambdas=(penalty.FROZEN[config],),
        )
        print(f"{config}: {time.perf_counter() - t0:.0f}s", flush=True)
        return out

    scored = {
        name: score("classic", rapm.PriorTable(data_root, digests, *spec), seasons["classic"])
        for name, spec in PRIOR_SETS.items()
    }
    classic = upstream.summarize(scored, "classic", season_of, CONTRASTS, base="classic_v3_ii")
    # The gap to lebron-2026 on the seasons both configurations score.
    common = seasons["2026"]
    gap_scored = {
        "2026_v3_ii": score("2026", rapm.PriorTable(data_root, digests), common),
        **{
            name: score("classic", rapm.PriorTable(data_root, digests, *PRIOR_SETS[name]), common)
            for name in ("classic_v3_ii", "scaled_ii")
        },
    }
    gap = upstream.summarize(
        gap_scored, "2026", season_of, GAP_CONTRASTS, base="2026_v3_ii", arms_of=_gap_arms
    )
    out = {
        "version": VERSION,
        "provenance": "Development only (rows before 2023-07-01); #28 targets of origins closing "
        "by 2022-23. Experimental (#384); the documented classic arm is unchanged.",
        "build_manifest_sha256": BUILD_MANIFEST_SHA256,
        "seasons": {"classic": list(seasons["classic"]), "gap": list(common)},
        "target_folds": target_folds(data_root, digests),
        "classic": classic,
        "gap_to_2026": gap,
        "inputs_sha256": dict(sorted(digests.items())),
        "runtime_seconds": round(time.perf_counter() - started, 1),
    }
    summary.write_text(json.dumps(out, indent=1, allow_nan=False) + "\n")
    return out


def _gap_arms(name: str) -> dict[str, str]:
    """Each set's own frozen λ: classic sets use classic's, the 2026 set uses 2026's."""
    config = "2026" if name.startswith("2026") else "classic"
    return {
        "frozen": f"scaled:{penalty.FROZEN[config]:g}|window",
        "fixed": f"fixed:{upstream.FIXED_ALPHA:g}|window",
        "prior": "prior|window",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=Path("data"))
    parser.add_argument(
        "--summary", type=Path, default=Path("docs/research/lebron-classic-scaled-v1.json")
    )
    args = parser.parse_args()
    evaluate(args.data_root, args.summary)


if __name__ == "__main__":
    main()
