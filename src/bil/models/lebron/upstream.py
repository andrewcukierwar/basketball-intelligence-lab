"""Experimental: development comparison of #382's upstream fixes.

#382 reports three defects upstream of the LEBRON RAPM. This module measures what fixing them
changes, on development possessions only (before 2023-07-01):

- **Aligned roles and box prior.** ``lebron-box-prior-v4-aligned`` re-scores prior seasons
  under the current parent, adds a multi-season role lookback, sums ridge weights to 1 with
  α > 0, drops the offense ridge's ``pts``, and pads early-season pace, GS% and centering. It is compared with the frozen v3
  build for padding (ii), (i) and (iii). The falsification test: does (ii) beat (i) and (iii)
  once parent drift is removed?
- **Team-level opponent-shooting padding.** ``team_teamx_asof`` replaces ``team_asof`` as the
  defense fit's target.
- **Model-row p̂.** ``shooter_modelrow_asof`` replaces ``shooter_asof`` as the offense fit's
  target.

The design follows #381 (``bil.models.lebron.penalty``):
- Every regular-season development possession is scored once, from cutoffs at days 0, 1, 3,
  7 and 14, then every 14 days.
- Variant A ratings, centered on window exposure, with the window-mean level.
- Two penalties: #317's frozen α = λ·n/2 and #381's fixed α = 3,000.
- Paired differences carry game-clustered 95% intervals.

Nothing is selected here: every arm and constant was fixed before this run. The #317 reference
and its builds are unchanged (project plan rule 3).

Usage:
    python -m bil.models.lebron.upstream --summary docs/research/lebron-upstream-v1.json
"""

from __future__ import annotations

import argparse
import json
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.models.lebron import penalty, rapm
from bil.models.lebron.luck import _quote, _verify
from bil.models.lebron.validation import KeyedRows, load_keyed_rows

FloatArray = NDArray[np.float64]

VERSION = "lebron-upstream-issue-382-v1"
ALIGNED_BOX_BUILD = Path("data/processed/lebron-box-prior-v4-aligned")
ALIGNED_BOX_MANIFEST_SHA256 = "b6e0586b447ada6665708075694c18ad015a74fc250689bdec83bb1bf66eac00"
LUCK_SENSITIVITY_BUILD = Path("data/processed/lebron-luck-sensitivity-v1")
LUCK_SENSITIVITY_MANIFEST_SHA256 = (
    "c2566d1574b5e21a2c3b3e913299fe4c989eabb00a5dca211085c3254cef8599"
)
FIXED_ALPHA = 3000.0  # #381's choice for both configurations
PRIOR_SETS = {
    f"{build}_{variant}": (path, sha, variant)
    for build, path, sha in (
        ("v3", rapm.BOX_BUILD, rapm.BOX_MANIFEST_SHA256),
        ("v4", ALIGNED_BOX_BUILD, ALIGNED_BOX_MANIFEST_SHA256),
    )
    for variant in ("ii", "i", "iii")
}
# Luck arm -> (rows.y key replaced, sensitivity column), with v3 (ii) priors.
LUCK_ARMS = {
    "team_teamx": ("team:asof", "adj_team_teamx_asof"),
    "shooter_modelrow": ("shooter:asof", "adj_shooter_modelrow_asof"),
}
SEASONS = {c: tuple(sorted({*penalty.SELECT[c], *penalty.TEST})) for c in rapm.CONFIGS}
CONTRASTS = (
    ("v4_ii", "v3_ii"),  # alignment, primary padding
    ("v3_i", "v3_ii"),
    ("v3_iii", "v3_ii"),
    ("v4_i", "v4_ii"),  # falsification: does aligned (ii) beat (i) and (iii)?
    ("v4_iii", "v4_ii"),
    ("team_teamx", "v3_ii"),
    ("shooter_modelrow", "v3_ii"),
)


def sensitivity_targets(
    data_root: Path, keyed: KeyedRows, digests: dict[str, str] | None = None
) -> dict[str, FloatArray]:
    """The #382 luck columns (×100), in ``keyed`` row order."""
    build = data_root.parent / LUCK_SENSITIVITY_BUILD
    _verify(build / "manifest.json", LUCK_SENSITIVITY_MANIFEST_SHA256)
    if digests is not None:
        digests[str(LUCK_SENSITIVITY_BUILD / "manifest.json")] = LUCK_SENSITIVITY_MANIFEST_SHA256
    manifest = json.loads((build / "manifest.json").read_bytes())
    columns = [c for _, c in LUCK_ARMS.values()]
    parts = []
    db = duckdb.connect()
    for season in manifest["seasons"]:
        path = build / season["output"]
        digest = _verify(path, season["output_sha256"])
        if digests is not None:
            digests[str(LUCK_SENSITIVITY_BUILD / season["output"])] = digest
        parts.append(
            db.execute(
                f"SELECT game_id, possession_seq, {', '.join(columns)} "
                f"FROM read_parquet({_quote(str(path))})"
            ).fetchnumpy()
        )
    data = {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}
    where = {
        (str(g), int(s)): i
        for i, (g, s) in enumerate(zip(data["game_id"], data["possession_seq"], strict=True))
    }
    if len(where) != len(data["game_id"]):
        raise ValueError("duplicate (game, possession) keys in the sensitivity build")
    index = np.array(
        [where[(str(g), int(s))] for g, s in zip(keyed.game_id, keyed.seq, strict=True)]
    )
    return {c: 100.0 * np.asarray(data[c], dtype=np.float64)[index] for c in columns}


def with_target(rows: rapm.Rows, key: str, values: FloatArray) -> rapm.Rows:
    y = dict(rows.y)
    y[key] = values
    return rapm.Rows(season=rows.season, day=rows.day, y=y, design=rows.design)


def _arms(config: str) -> dict[str, str]:
    return {
        "frozen": f"scaled:{penalty.FROZEN[config]:g}|window",
        "fixed": f"fixed:{FIXED_ALPHA:g}|window",
        "prior": "prior|window",
    }


def summarize(
    scored: Mapping[str, penalty.Scored],
    config: str,
    season_of: Mapping[str, int],
    contrasts: Sequence[tuple[str, str]] = CONTRASTS,
    base: str = "v3_ii",
    arms_of: Callable[[str], dict[str, str]] | None = None,
) -> dict[str, Any]:
    """MSE per set and arm, and paired contrasts, overall, in days 0-14 and in 2020-23.

    ``arms_of`` maps a set name to its arm keys (default: ``config``'s frozen λ for all)."""
    arrays = {name: penalty.arrays(s) for name, s in scored.items()}
    y, game, day, _ = arrays[base]
    games = np.concatenate(scored[base].game)
    for name, (yy, _, dd, _) in arrays.items():
        same_games = np.array_equal(np.concatenate(scored[name].game), games)
        if not (np.array_equal(yy, y) and np.array_equal(dd, day) and same_games):
            raise ValueError(f"{name}: held-out possessions differ from {base}")
    test = np.isin(np.array([season_of[str(g)] for g in games]), penalty.TEST)
    subsets = {
        "all": np.ones(y.size, dtype=bool),
        "days_0_14": day <= penalty.EARLY_DAYS[-1],
        "test_2020_22": test,
    }
    out: dict[str, Any] = {"possessions": {k: int(m.sum()) for k, m in subsets.items()}}
    arms = {name: (arms_of(name) if arms_of else _arms(config)) for name in arrays}
    out["mse"] = {
        subset: {
            name: {
                a: round(float(np.mean((y[m] - preds[key][m]) ** 2)), 3)
                for a, key in arms[name].items()
            }
            for name, (_, _, _, preds) in arrays.items()
        }
        for subset, m in subsets.items()
    }
    result: dict[str, Any] = {}
    for a, b in contrasts:
        for arm in arms[a]:
            for subset, m in subsets.items():
                pred = {
                    "a": arrays[a][3][arms[a][arm]][m],
                    "b": arrays[b][3][arms[b][arm]][m],
                }
                result[f"{a}_minus_{b}|{arm}|{subset}"] = penalty.compare(
                    y[m], game[m], pred, "a", "b"
                )
    out["contrasts"] = result
    return out


def run(data_root: Path, summary: Path) -> dict[str, Any]:
    started = time.perf_counter()
    digests: dict[str, str] = {}
    keyed = load_keyed_rows(data_root, digests)
    rows = keyed.rows
    for config in rapm.CONFIGS:
        last = max(SEASONS[config])
        if int(np.max(rows.day[rows.season == last])) >= rapm.DEV_END.toordinal():
            raise RuntimeError("development seasons reach past the development cutoff")
    targets = sensitivity_targets(data_root, keyed, digests)
    digests[str(ALIGNED_BOX_BUILD / "manifest.json")] = ALIGNED_BOX_MANIFEST_SHA256
    season_of = {str(g): int(s) for g, s in zip(keyed.game_id, rows.season, strict=True)}
    priors = {
        name: rapm.PriorTable(data_root, digests, path, sha, variant)
        for name, (path, sha, variant) in PRIOR_SETS.items()
    }
    out: dict[str, Any] = {
        "version": VERSION,
        "provenance": "Development only (rows before 2023-07-01). Experimental (#382); the "
        "#317 reference and its builds are unchanged (project plan rule 3).",
        "fixed_alpha": FIXED_ALPHA,
        "frozen_lambda": penalty.FROZEN,
        "seasons": {k: list(v) for k, v in SEASONS.items()},
        "test_seasons": list(penalty.TEST),
        "inputs_sha256": {},
        "configs": {},
    }
    for config in rapm.CONFIGS:
        scored: dict[str, penalty.Scored] = {}

        def score(name: str, r: rapm.Rows, p: rapm.PriorTable) -> None:
            t0 = time.perf_counter()
            scored[name] = penalty.forecast(
                r,
                keyed.game_id,
                keyed.playoff,
                p,
                config,
                SEASONS[config],
                rapm.PROVISIONAL_HALF_LIFE,
                levels=("window",),
                log=False,
                fixed_alphas=(FIXED_ALPHA,),
                scaled_lambdas=(penalty.FROZEN[config],),
            )
            print(f"{config} {name}: {time.perf_counter() - t0:.0f}s", flush=True)

        for name, table in priors.items():
            score(name, rows, table)
        for name, (key, column) in LUCK_ARMS.items():
            score(name, with_target(rows, key, targets[column]), priors["v3_ii"])
        out["configs"][config] = summarize(scored, config, season_of)
    out["inputs_sha256"] = dict(sorted(digests.items()))
    out["runtime_seconds"] = round(time.perf_counter() - started, 1)
    summary.write_text(json.dumps(out, indent=1, allow_nan=False) + "\n")
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=Path("data"))
    parser.add_argument(
        "--summary", type=Path, default=Path("docs/research/lebron-upstream-v1.json")
    )
    args = parser.parse_args()
    run(args.data_root, args.summary)


if __name__ == "__main__":
    main()
