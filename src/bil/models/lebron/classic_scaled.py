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
closes *s*−1 or earlier, exactly as the ``lebron-2026`` ridge is dated (#316). The build
refuses any origin that closes after 2022–23 or is dated on or after 2023-07-01. Seasons with
no such origin (2004–05 and 2005–06) keep a multiplier of 1, recorded as origin ``null``.
No LEBRON, boxLEBRON or EPM value is read.

The scalars are fit on the season-end (descriptive) prior and applied to both clocks, so
early as-of priors, whose spread differs, are scaled by the same factor.

The build writes a derived prior holding the keys and the (ii), (i) and (iii) prior columns,
which are all ``rapm.PriorTable`` reads. Classic columns are scaled; ``2026`` columns are
copied, re-rounded to 1e-10. Padding (iv), ``asof_mu`` and ``parents.json`` are not carried
over. The development comparison is ``bil.models.lebron.classic_scaled_eval``, which pins
this build's manifest.

**Evidence class.** **Experimental.** The documented classic arm is unchanged (project plan
rule 3).

Usage:
    python -m bil.models.lebron.classic_scaled --out data/processed/lebron-box-prior-classic-scaled-v1
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.models.lebron import box_prior, rapm, roles
from bil.models.lebron.luck import _quote, _sha256, _verify

FloatArray = NDArray[np.float64]

CONTRACT = "lebron-box-prior-classic-scaled-issue-384-v1"
BUILD = Path("data/processed/lebron-box-prior-classic-scaled-v1")
VARIANTS = ("ii", "i", "iii")
SIDES = ("off", "def")
LAST_TARGET_SEASON = 2022  # every #28 origin must close by 2022-23
DEV_END = rapm.DEV_END  # and be dated before 2023-07-01


def slope(x: FloatArray, y: FloatArray, w: FloatArray) -> float:
    """Weighted least-squares slope through the origin; an error when there is no signal."""
    ok = np.isfinite(x) & np.isfinite(y) & (w > 0)
    den = float((w[ok] * x[ok] ** 2).sum())
    if den <= 0:
        raise ValueError("no weighted prior variation to fit a scalar on")
    return float((w[ok] * x[ok] * y[ok]).sum()) / den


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
    if any(date.fromisoformat(o.split("@")[1]) >= DEV_END for o in closes):
        raise ValueError("a #28 origin is dated on or after 2023-07-01")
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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=Path("data"))
    parser.add_argument("--out", type=Path, default=BUILD)
    args = parser.parse_args()
    build(args.data_root, args.out)


if __name__ == "__main__":
    main()
