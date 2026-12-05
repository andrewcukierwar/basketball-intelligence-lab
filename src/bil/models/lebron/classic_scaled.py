"""Experimental: a scaled boxPIPM prior for ``lebron-classic`` (#384).

``lebron-classic`` uses the documented boxPIPM coefficients (S5) unchanged. Against BIL's
independent RAPM targets (#28), the classic prior ranks players almost as well as
``lebron-2026``'s ridge, but its spread is about 1.6 times too wide. Its RMSE is then worse
than predicting zero (#316). #384 asks how much of ``lebron-classic``'s forecast gap to
``lebron-2026`` comes from that over-dispersion.

The ``classic_scaled`` arm multiplies the frozen v3 classic prior by two scalars per output
season *s*, one per side (s_off, s_def), for padding (ii), (i) and (iii). Each scalar is a
possession-weighted least-squares slope through the origin of the #28 targets on the
season-matched descriptive prior. It is fit at the latest extended-reference origin that
closes *s*−1 or earlier, exactly as the ``lebron-2026`` ridge is dated (#316). Every origin
closes by 2022–23 and is dated before 2023-07-01. Seasons with no such origin (2004–05 and
2005–06) keep a multiplier of 1 and are flagged. No LEBRON, boxLEBRON or EPM value is read.

The build writes a derived prior with the same columns as the v3 build: classic columns
scaled, ``2026`` columns copied. The development comparison then reuses #381's and #382's
forecast design (``bil.models.lebron.upstream``).

**Evidence class.** **Experimental.** The documented classic arm is unchanged (project plan
rule 3).

Usage:
    python -m bil.models.lebron.classic_scaled build --out data/processed/lebron-box-prior-classic-scaled-v1
    python -m bil.models.lebron.classic_scaled evaluate --summary docs/research/lebron-classic-scaled-v1.json
"""

from __future__ import annotations

import argparse
import json
import math
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.models.lebron import box_prior, penalty, rapm, roles, upstream
from bil.models.lebron.luck import _quote, _sha256, _verify
from bil.models.lebron.validation import load_keyed_rows

FloatArray = NDArray[np.float64]

VERSION = "lebron-classic-scaled-issue-384-v1"
CONTRACT = "lebron-box-prior-classic-scaled-issue-384-v1"
BUILD = Path("data/processed/lebron-box-prior-classic-scaled-v1")
BUILD_MANIFEST_SHA256 = "33e9a6b31f501e083dc619b8bfb757e6cafb1a41ce172903835b30d660bf44bb"
VARIANTS = ("ii", "i", "iii")
SIDES = ("off", "def")
LAST_TARGET_SEASON = 2022  # every #28 origin must close by 2022-23


def slope(x: FloatArray, y: FloatArray, w: FloatArray) -> float:
    """Weighted least-squares slope through the origin."""
    ok = np.isfinite(x) & np.isfinite(y) & (w > 0)
    den = float((w[ok] * x[ok] ** 2).sum())
    return float((w[ok] * x[ok] * y[ok]).sum()) / den if den > 0 else 1.0


def _desc_lookup(desc: Mapping[str, NDArray[Any]], column: str) -> dict[tuple[int, int], float]:
    return {
        (int(s), int(p)): float(v)
        for s, p, v in zip(desc["season_start_year"], desc["player_id"], desc[column], strict=True)
    }


def fit_scalars(
    desc: Mapping[str, NDArray[Any]],
    targets: box_prior.Targets,
    closes: Mapping[str, int],
    seasons: Sequence[int],
) -> dict[int, dict[str, Any]]:
    """Per output season: the origin used and (s_off, s_def) per padding variant."""
    if max(closes.values()) > LAST_TARGET_SEASON:
        raise ValueError("a #28 origin closes after 2022-23")
    lookups = {
        (v, side): _desc_lookup(desc, f"classic_{v}_{side}") for v in VARIANTS for side in SIDES
    }
    out: dict[int, dict[str, Any]] = {}
    for season in seasons:
        origin = box_prior._origin(closes, "extended", season - 1)
        scalars: dict[str, list[float]] = {}
        for v in VARIANTS:
            pair = []
            for side_i, side in enumerate(SIDES):
                if origin is None:
                    pair.append(1.0)
                    continue
                keys = [k for k in targets[origin] if k in lookups[(v, side)]]
                x = np.array([lookups[(v, side)][k] for k in keys])
                y = np.array([targets[origin][k][side_i] for k in keys])
                w = np.array([targets[origin][k][2 + side_i] for k in keys])
                pair.append(slope(x, y, w))
            scalars[v] = pair
        out[season] = {"origin": origin, "scalars": scalars}
    return out


def _columns() -> list[str]:
    return [f"{c}_{v}_{s}" for c in rapm.CONFIGS for v in VARIANTS for s in SIDES]


def _scaled(
    table: dict[str, NDArray[Any]], fits: Mapping[int, Mapping[str, Any]]
) -> dict[str, NDArray[Any]]:
    out = dict(table)
    seasons = np.asarray(table["season_start_year"], dtype=np.int64)
    for v in VARIANTS:
        for side_i, side in enumerate(SIDES):
            factor = np.array([fits[int(s)]["scalars"][v][side_i] for s in seasons])
            name = f"classic_{v}_{side}"
            out[name] = np.asarray(table[name], dtype=np.float64) * factor
    return out


def build(data_root: Path, out: Path) -> dict[str, Any]:
    if out.exists():
        raise FileExistsError(f"{out} exists; each build uses a new output directory")
    source = data_root.parent / rapm.BOX_BUILD
    _verify(source / "manifest.json", rapm.BOX_MANIFEST_SHA256)
    manifest = json.loads((source / "manifest.json").read_bytes())
    digests = {str(rapm.BOX_BUILD / "manifest.json"): rapm.BOX_MANIFEST_SHA256}
    for name, digest in manifest["outputs_sha256"].items():
        digests[str(rapm.BOX_BUILD / name)] = _verify(source / name, digest)
    targets, closes = box_prior.load_targets(data_root.parent / box_prior.TARGETS, digests)
    db = duckdb.connect()
    cols = ", ".join(f'"{c}"' for c in _columns())
    desc = db.execute(
        f"SELECT season_start_year, player_id, {cols} "
        f"FROM read_parquet({_quote(str(source / 'descriptive.parquet'))}) ORDER BY 1, 2"
    ).fetchnumpy()
    asof = db.execute(
        f"SELECT season_start_year, player_id, game_id, game_date, {cols} "
        f"FROM read_parquet({_quote(str(source / 'asof.parquet'))}) "
        "ORDER BY season_start_year, player_id, game_date, game_id"
    ).fetchnumpy()
    seasons = sorted({int(s) for s in desc["season_start_year"]})
    fits = fit_scalars(desc, targets, closes, seasons)
    staging = out.with_name(out.name + ".partial")
    staging.mkdir(parents=True)

    def write(table: dict[str, NDArray[Any]], name: str, order: str) -> Path:
        columns: dict[str, NDArray[Any]] = {}
        for k, v in _scaled(table, fits).items():
            if k == "game_date":
                columns[k] = np.asarray(v, dtype="datetime64[D]")
            elif k in ("season_start_year", "player_id"):
                columns[k] = np.asarray(v, dtype=np.int64)
            elif k == "game_id":
                columns[k] = np.asarray(v, dtype=str)
            else:
                columns[k] = np.round(np.asarray(v, dtype=np.float64), 10)
        path = staging / name
        roles._write_parquet(db, columns, path, order, staging)
        return path

    paths = [
        write(dict(desc), "descriptive.parquet", "season_start_year, player_id"),
        write(dict(asof), "asof.parquet", "season_start_year, player_id, game_date, game_id"),
    ]
    result = {
        "contract": CONTRACT,
        "code_sha256": _sha256(Path(__file__)),
        "source_build": str(rapm.BOX_BUILD),
        "source_manifest_sha256": rapm.BOX_MANIFEST_SHA256,
        "last_target_season": LAST_TARGET_SEASON,
        "scalars": {
            roles._label(s): {
                "origin": f["origin"],
                **{v: [round(x, 6) for x in f["scalars"][v]] for v in VARIANTS},
            }
            for s, f in fits.items()
        },
        "inputs_sha256": dict(sorted(digests.items())),
        "outputs_sha256": {p.name: _sha256(p) for p in paths},
    }
    (staging / "manifest.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    staging.rename(out)
    return result


def target_folds(data_root: Path) -> dict[str, Any]:
    """#316's development folds (2021-22, 2022-23) for the classic prior: weighted RMSE and r
    against the season's contiguous #28 targets, unscaled, scaled (scalar fit at the origin
    closing the previous season) and zero."""
    source = data_root.parent / rapm.BOX_BUILD
    _verify(source / "manifest.json", rapm.BOX_MANIFEST_SHA256)
    targets, closes = box_prior.load_targets(data_root.parent / box_prior.TARGETS, {})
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
        assert train and valid and closes[valid] == season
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
    digests: dict[str, str] = {}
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
        "target_folds": target_folds(data_root),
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
    sub = parser.add_subparsers(dest="command", required=True)
    b = sub.add_parser("build")
    b.add_argument("--data-root", type=Path, default=Path("data"))
    b.add_argument("--out", type=Path, default=BUILD)
    e = sub.add_parser("evaluate")
    e.add_argument("--data-root", type=Path, default=Path("data"))
    e.add_argument(
        "--summary", type=Path, default=Path("docs/research/lebron-classic-scaled-v1.json")
    )
    args = parser.parse_args()
    if args.command == "build":
        build(args.data_root, args.out)
    else:
        evaluate(args.data_root, args.summary)


if __name__ == "__main__":
    main()
