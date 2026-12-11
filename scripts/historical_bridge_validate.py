"""Reproducible era-bridge validation for the tiered historical-impact contract (#507, ADR-0069).

Generates ``docs/research/bridge-validation-v2.json`` from pinned local artifacts:

- **W1 reproduction**: BPM v4 ``lead_off`` (pure box) vs LEBRON RAPM v3 descriptive
  ``classic_A`` on the frozen 2004-13 intersection window, exactly as
  ``bridge-validation-v1.json`` (which this script supersedes as the reproducible record;
  v1 stays historical).
- **W1 strengthened**: ``classic_N`` (box prior, raw target), ``classic_zero_prior_A`` and
  ``classic_zero_prior_N`` (strict pure-PBP: zero prior, frozen classic alpha 3000, own-season
  descriptive fits via the LEBRON solver) bounding the box-prior/luck-target confound, on
  2004-13, on 2018-22, and on the strict hyperparameter-out-of-sample 2020-22 subwindow.
  No fit uses 2023+ outcomes: zero-prior fits are restricted to the listed seasons <= 2022
  (the row loader reads later archives into memory but season windows never select them).
- **W2 executed** (contract section 6, preregistered #249 guardrail): frozen tracking-SPM
  opening priors (issue-249 shrinkage v2: ``box`` / ``unshrunk`` / ``shrunk``) rescored
  against the frozen #28 K0 labels via a local mirror of the frozen
  ``tracking_spm.k0_contrasts`` evaluation at the #249 bootstrap parameters (2,000 draws,
  seed 221; reproduces the frozen scores exactly), pooled over the 2019-22 folds, plus
  prior-level and RAPM-vs-tracking bridge metrics.
- **Uncertainty**: empirical bridge bands RMSE(head - reference) by side x possession
  decile with leave-one-season-out +-1.96 coverage (in-sample coverage reported as a
  diagnostic only), the cross-level PBP-withheld chain ratio (kept as a diagnostic), the
  common-target PBP-withheld ratio (Era-1 box vs Era-2 PBP against the same #28 K0
  labels), and the tracking-withheld ratio (box-vs-K0 over shrunk-tracking-vs-K0),
  assessed against the contract gates (>= 1.15 below 2,000 possessions, >= 1.00
  everywhere; LOSO coverage in [0.90, 0.98]).

Deferred with documented prerequisites (see the JSON ``deferred`` section): 1996-2002
bronze rows (no BPM bronze build exists; frozen BPM is read-only under ADR-0055) and the
2011-12 season (no RAPM-side artifact; a regular-only fit would change solver/penalties).

Usage (from the repo root, ``data/`` = the private pinned artifact store)::

    uv run python scripts/historical_bridge_validate.py \
        --data-root data --out docs/research/bridge-validation-v2.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from scipy.stats import rankdata

from bil.data.pilot_sources import sha256_file

SIDES = ("offense", "defense", "total")
BOOTSTRAP_DRAWS = 2000
BOOTSTRAP_SEED = 2023
DECILES = 10
BAND_Z = 1.96


# --- weighted bridge metrics (W1 protocol, frozen in bridge-validation-v1.json) ------------


def _weighted_moments(x: np.ndarray, y: np.ndarray, w: np.ndarray) -> dict[str, float]:
    sw = float(w.sum())
    mx = float(w @ x / sw)
    my = float(w @ y / sw)
    vx = float(w @ (x - mx) ** 2 / sw)
    vy = float(w @ (y - my) ** 2 / sw)
    cov = float(w @ ((x - mx) * (y - my)) / sw)
    return {"mean_x": mx, "mean_y": my, "var_x": vx, "var_y": vy, "cov": cov}


def _cluster_sums(players: np.ndarray, w: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    ids, inverse = np.unique(players, return_inverse=True)
    cols = [w, w * x, w * y, w * x * x, w * y * y, w * x * y]
    return np.column_stack([np.bincount(inverse, weights=c, minlength=len(ids)) for c in cols])


def _bootstrap_statistics(
    players: np.ndarray,
    w: np.ndarray,
    x: np.ndarray,
    y: np.ndarray,
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Player-cluster bootstrap of mean diff, SD ratio and OLS slope (sufficient sums)."""
    sums = _cluster_sums(players, w, x, y)
    n_clusters = len(sums)
    rng = np.random.default_rng(seed)
    picked = rng.integers(0, n_clusters, size=(draws, n_clusters))
    boot = sums[picked].sum(axis=1)
    sw = boot[:, 0]
    mx = boot[:, 1] / sw
    my = boot[:, 2] / sw
    vx = np.clip(boot[:, 3] / sw - mx**2, 0.0, None)
    vy = np.clip(boot[:, 4] / sw - my**2, 0.0, None)
    cov = boot[:, 5] / sw - mx * my
    with np.errstate(divide="ignore", invalid="ignore"):
        sd_ratio = np.sqrt(vx / vy)
        slope = cov / vy
    stats = {
        "weighted_mean_diff": (boot[:, 1] - boot[:, 2]) / sw,
        "weighted_sd_ratio": sd_ratio,
        "ols_slope_head_on_ref": slope,
    }
    out: dict[str, Any] = {}
    for name, values in stats.items():
        finite = values[np.isfinite(values)]
        out[name] = {
            "ci95": [float(np.percentile(finite, 2.5)), float(np.percentile(finite, 97.5))],
            "boot_se": float(np.std(finite, ddof=1)) if len(finite) > 1 else 0.0,
        }
    out["method"] = (
        "player-cluster bootstrap: resample unique players with replacement "
        f"(size=n_unique_players), include all their rows; percentile 95% CI "
        f"({draws} draws, seed {seed})"
    )
    out["n_draws"] = draws
    out["seed"] = seed
    return out


def side_metrics(
    head: np.ndarray,
    ref: np.ndarray,
    w: np.ndarray,
    players: np.ndarray,
    *,
    bootstrap: bool = False,
) -> dict[str, Any]:
    """One side of a bridge comparison (head vs next-era reference), possession-weighted."""
    head = np.asarray(head, dtype=np.float64)
    ref = np.asarray(ref, dtype=np.float64)
    w = np.asarray(w, dtype=np.float64)
    m = _weighted_moments(head, ref, w)
    diff = head - ref

    def _wcorr(a: np.ndarray, b: np.ndarray) -> float:
        ma = float(w @ a / w.sum())
        mb = float(w @ b / w.sum())
        va = float(w @ (a - ma) ** 2 / w.sum())
        vb = float(w @ (b - mb) ** 2 / w.sum())
        if va <= 0 or vb <= 0:
            return float("nan")
        return float(w @ ((a - ma) * (b - mb)) / w.sum() / np.sqrt(va * vb))

    def _spearman(a: np.ndarray, b: np.ndarray) -> float:
        ra, rb = rankdata(a), rankdata(b)
        if np.std(ra) == 0 or np.std(rb) == 0:
            return float("nan")
        return float(np.corrcoef(ra, rb)[0, 1])

    out: dict[str, Any] = {
        "n": int(len(head)),
        "sum_weight": float(w.sum()),
        "weighted_mean_diff_head_minus_ref": float(w @ diff / w.sum()),
        "weighted_mean_head": m["mean_x"],
        "weighted_mean_ref": m["mean_y"],
        "weighted_sd_head": float(np.sqrt(m["var_x"])),
        "weighted_sd_ref": float(np.sqrt(m["var_y"])),
        "weighted_sd_ratio_head_over_ref": float(np.sqrt(m["var_x"] / m["var_y"]))
        if m["var_y"] > 0
        else float("nan"),
        "weighted_pearson_r": _wcorr(head, ref),
        "spearman_rho_unweighted": _spearman(head, ref),
        "ols_slope_head_on_ref": float(m["cov"] / m["var_y"]) if m["var_y"] > 0 else float("nan"),
        "rmse_head_vs_ref_unweighted": float(np.sqrt(np.mean(diff**2))),
        "rmse_zero_vs_ref_unweighted": float(np.sqrt(np.mean(ref**2))),
        "rmse_head_vs_ref_weighted": float(np.sqrt(w @ diff**2 / w.sum())),
        "rmse_zero_vs_ref_weighted": float(np.sqrt(w @ ref**2 / w.sum())),
        "mean_diff_unweighted_suppl": float(np.mean(diff)),
        "sd_ratio_unweighted_suppl": float(np.std(head) / np.std(ref))
        if np.std(ref) > 0
        else float("nan"),
        "pearson_r_unweighted_suppl": float(np.corrcoef(head, ref)[0, 1])
        if np.std(head) > 0 and np.std(ref) > 0
        else float("nan"),
    }
    if bootstrap:
        boot = _bootstrap_statistics(players, w, head, ref)
        out["bootstrap_player_cluster"] = {
            "method": boot["method"],
            "n_draws": boot["n_draws"],
            "seed": boot["seed"],
            "weighted_mean_diff_ci95": boot["weighted_mean_diff"]["ci95"],
            "weighted_mean_diff_boot_se": boot["weighted_mean_diff"]["boot_se"],
            "weighted_sd_ratio_ci95": boot["weighted_sd_ratio"]["ci95"],
            "weighted_sd_ratio_boot_se": boot["weighted_sd_ratio"]["boot_se"],
            "ols_slope_ci95": boot["ols_slope_head_on_ref"]["ci95"],
            "ols_slope_boot_se": boot["ols_slope_head_on_ref"]["boot_se"],
        }
    return out


def season_label(season: int) -> str:
    return f"{season}-{str(season + 1)[-2:]}"


def bridge_comparison(
    head: dict[str, np.ndarray],
    ref: dict[str, np.ndarray],
    weights: dict[str, np.ndarray],
    players: np.ndarray,
    seasons: np.ndarray,
    *,
    bootstrap_pooled: bool = True,
) -> dict[str, Any]:
    """Pooled + per-season side metrics for offense/defense/total arrays."""
    pooled = {
        side: side_metrics(
            head[side], ref[side], weights[side], players, bootstrap=bootstrap_pooled
        )
        for side in SIDES
    }
    per_season: dict[str, Any] = {}
    for season in sorted({int(s) for s in seasons}):
        mask = seasons == season
        per_season[season_label(season)] = {
            "season_start_year": season,
            "n": int(mask.sum()),
            "sides": {
                side: side_metrics(
                    head[side][mask], ref[side][mask], weights[side][mask], players[mask]
                )
                for side in SIDES
            },
        }
    return {
        "n_player_seasons": int(len(players)),
        "n_unique_players": int(len(np.unique(players))),
        "pooled": pooled,
        "per_season": per_season,
    }


# --- empirical bands (contract section 5) ---------------------------------------------------


def decile_assignment(values: np.ndarray, deciles: int = DECILES) -> tuple[np.ndarray, np.ndarray]:
    edges = np.unique(np.quantile(values, np.linspace(0, 1, deciles + 1)))
    if len(edges) < 3:
        return np.zeros(len(values), dtype=int), edges
    idx = np.clip(np.searchsorted(edges, values, side="right") - 1, 0, len(edges) - 2)
    return idx, edges


def _assign_with_edges(values: np.ndarray, edges: np.ndarray) -> np.ndarray:
    if len(edges) < 3:
        return np.zeros(len(values), dtype=int)
    return np.clip(np.searchsorted(edges, values, side="right") - 1, 0, len(edges) - 2)


def band_table(
    diff: np.ndarray, exposure: np.ndarray, seasons: np.ndarray | None = None
) -> dict[str, Any]:
    """RMSE band by exposure decile, with in-sample and leave-one-season-out coverage.

    The in-sample +-1.96 coverage is a near-tautology (for any roughly bell-shaped
    residuals P(|X| <= 1.96*RMS(X)) is ~0.95 by construction), so the calibrated gate
    uses **leave-one-season-out (LOSO) coverage**: decile edges and RMSE bands fit on
    the other seasons, coverage evaluated on the held-out season, pooled over seasons.
    Both are reported; ``coverage_pm196_pooled`` is retained as the in-sample value for
    backward compatibility and ``coverage_pm196_pooled_loso`` is the gated quantity.
    """
    diff = np.asarray(diff, dtype=np.float64)
    exposure = np.asarray(exposure, dtype=np.float64)
    cells_idx, _edges = decile_assignment(exposure)
    cells = []
    band_of_row = np.zeros(len(diff))
    for cell in sorted({int(c) for c in cells_idx}):
        mask = cells_idx == cell
        rmse = float(np.sqrt(np.mean(diff[mask] ** 2))) if mask.any() else float("nan")
        band_of_row[mask] = rmse
        cells.append(
            {
                "decile": cell,
                "n": int(mask.sum()),
                "exposure_min": float(exposure[mask].min()) if mask.any() else None,
                "exposure_max": float(exposure[mask].max()) if mask.any() else None,
                "rmse_band": rmse,
            }
        )
    covered = np.abs(diff) <= BAND_Z * band_of_row
    in_sample = float(np.mean(covered)) if len(diff) else float("nan")
    loso: float | None = None
    if seasons is not None and len(diff):
        seasons_arr = np.asarray(seasons)
        unique = sorted({int(s) for s in seasons_arr})
        if len(unique) >= 2:
            oos_covered = np.zeros(len(diff), dtype=bool)
            for held_out in unique:
                test = seasons_arr == held_out
                train = ~test
                _train_idx, train_edges = decile_assignment(exposure[train])
                train_cells = _assign_with_edges(exposure[train], train_edges)
                pooled_train_rmse = float(np.sqrt(np.mean(diff[train] ** 2)))
                band_by_decile: dict[int, float] = {}
                for cell in sorted({int(c) for c in train_cells}):
                    cell_mask = train_cells == cell
                    band_by_decile[cell] = (
                        float(np.sqrt(np.mean(diff[train][cell_mask] ** 2)))
                        if cell_mask.any()
                        else pooled_train_rmse
                    )
                test_cells = _assign_with_edges(exposure[test], train_edges)
                test_bands = np.array(
                    [band_by_decile.get(int(c), pooled_train_rmse) for c in test_cells]
                )
                oos_covered[test] = np.abs(diff[test]) <= BAND_Z * test_bands
            loso = float(np.mean(oos_covered))
    return {
        "cells": cells,
        "rmse_pooled": float(np.sqrt(np.mean(diff**2))) if len(diff) else float("nan"),
        "coverage_pm196_pooled": in_sample,
        "coverage_pm196_pooled_in_sample": in_sample,
        "coverage_pm196_pooled_loso": loso,
        "band_definition": "unweighted RMSE(head - reference) within exposure-decile cells; "
        "gated coverage is leave-one-season-out (bands fit on other seasons; empty train decile cells fall back to the pooled train RMSE - never triggered on these cohorts)",
    }


def _band_ratio(num: dict[str, Any], den: dict[str, Any]) -> dict[str, Any]:
    """Per-side pooled + per-decile band ratios (decile ranks aligned across tables)."""
    out: dict[str, Any] = {}
    for side in SIDES:
        cells = []
        den_cells = {c["decile"]: c["rmse_band"] for c in den[side]["cells"]}
        for cell in num[side]["cells"]:
            d = den_cells.get(cell["decile"])
            cells.append(
                {
                    "decile": cell["decile"],
                    "exposure_max": cell["exposure_max"],
                    "band_num": cell["rmse_band"],
                    "band_den": d,
                    "ratio": float(cell["rmse_band"] / d) if d else None,
                }
            )
        out[side] = {
            "pooled_ratio": float(num[side]["rmse_pooled"] / den[side]["rmse_pooled"]),
            "cells": cells,
        }
    return out


def side_bands(
    head: dict[str, np.ndarray],
    ref: dict[str, np.ndarray],
    exposures: dict[str, np.ndarray],
    seasons: np.ndarray | None = None,
) -> dict[str, Any]:
    return {side: band_table(head[side] - ref[side], exposures[side], seasons) for side in SIDES}


# --- artifact loaders -----------------------------------------------------------------------


class InputManifest:
    """SHA-256 record of every input file the run reads."""

    def __init__(self, data_root: Path) -> None:
        self.data_root = data_root
        self.entries: dict[str, dict[str, Any]] = {}

    def record(self, path: Path, shown: str | None = None) -> Path:
        if shown is None:
            try:
                shown = str(path.relative_to(self.data_root.parent))
            except ValueError:
                shown = path.name
        if shown not in self.entries:
            self.entries[shown] = {
                "sha256": sha256_file(path),
                "bytes": int(path.stat().st_size),
            }
        return path

    def merge_digests(self, digests: dict[str, str]) -> None:
        for shown, sha in sorted(digests.items()):
            if shown not in self.entries:
                candidate = self.data_root.parent / shown
                size = int(candidate.stat().st_size) if candidate.is_file() else None
                self.entries[shown] = {"sha256": sha, "bytes": size}


def load_bpm(data_root: Path, manifest: InputManifest) -> dict[tuple[int, int], dict[str, Any]]:
    """BPM v4 lead_off descriptive rows: (season, player) -> poss + off/def/total."""
    directory = data_root / "processed" / "bpm-rating-v4"
    files = sorted(directory.glob("*.season.parquet"))
    if not files:
        raise ValueError(f"no BPM v4 season parquets in {directory}")
    for path in files:
        manifest.record(path)
    out: dict[tuple[int, int], dict[str, Any]] = {}
    with duckdb.connect() as con:
        rows = con.execute(
            f"SELECT season, player, poss, lead_off_obpm, lead_off_dbpm, lead_off_bpm "
            f"FROM read_parquet({[str(f) for f in files]!r}) WHERE clock = 'season'"
        ).fetchall()
    for season, player, poss, obpm, dbpm, bpm in rows:
        out[(int(season), int(player))] = {
            "poss": None if poss is None else float(poss),
            "offense": None if obpm is None else float(obpm),
            "defense": None if dbpm is None else float(dbpm),
            "total": None if bpm is None else float(bpm),
        }
    return out


def load_lebron_descriptive(
    data_root: Path, manifest: InputManifest
) -> dict[str, dict[tuple[int, int], dict[str, Any]]]:
    """LEBRON RAPM v3 descriptive ratings by arm: (season, player) -> off/def/total + poss."""
    path = data_root / "processed" / "lebron-rapm-v3" / "descriptive.parquet"
    manifest.record(path)
    arms = ("classic_A", "classic_N")
    cols = ", ".join([f"classic_{v}_{s}" for v in ("A", "N") for s in ("off", "def", "total")])
    with duckdb.connect() as con:
        rows = con.execute(
            f"SELECT season_start_year, player_id, poss_off, poss_def, {cols} "
            f"FROM read_parquet('{path}')"
        ).fetchall()
        names = [d[0] for d in con.description]
    out: dict[str, dict[tuple[int, int], dict[str, Any]]] = {a: {} for a in arms}
    for row in rows:
        record = dict(zip(names, row, strict=True))
        season, player = int(record["season_start_year"]), int(record["player_id"])
        for arm in arms:
            suffix = arm.split("_", 1)[1]
            vals = {
                "offense": record.get(f"classic_{suffix}_off"),
                "defense": record.get(f"classic_{suffix}_def"),
                "total": record.get(f"classic_{suffix}_total"),
            }
            out[arm][(season, player)] = {
                "poss_off": None if record["poss_off"] is None else float(record["poss_off"]),
                "poss_def": None if record["poss_def"] is None else float(record["poss_def"]),
                **{k: None if v is None else float(v) for k, v in vals.items()},
            }
    return out


def zero_prior_classic(
    data_root: Path,
    manifest: InputManifest,
    seasons: list[int],
    repo_root: Path,
    *,
    variant: str,
    alpha: float,
) -> dict[tuple[int, int], dict[str, Any]]:
    """Strict pure-PBP descriptive ratings: LEBRON solver, zero prior, own-season window.

    Mirrors ``bil.models.lebron.agreement.zero_prior_ratings`` restricted to the classic
    configuration, with the target variant selectable (A = luck-adjusted, N = raw points).
    The frozen alpha is the classic zero-prior alpha selected pre-2023 (3000 in the v2
    freeze, same grid point as the box-prior arm - a single-factor toggle).
    """
    from bil.models.lebron import rapm as lebron_rapm

    digests: dict[str, str] = {}
    rows = lebron_rapm.load_rows(data_root, digests).rows
    manifest.merge_digests(digests)
    # Complete the input manifest: load_rows verifies (but does not report) the canonical
    # design inputs - the cohort registration and, per season source, the pilot/row
    # manifests and model_row + pilot tables. Record every file it content-reads (#507 B2).
    from bil.models.lebron.luck import _verified_tables, season_sources

    registration = repo_root / "docs" / "research" / "expanded-rapm-cohort-v1.json"
    manifest.record(registration, shown="docs/research/expanded-rapm-cohort-v1.json")
    for source in season_sources(registration):
        pilot_dir = data_root / "processed" / source.label / source.pilot_build
        rows_dir = data_root / "processed" / source.label / source.row_set
        manifest.record(pilot_dir / "manifest.json")
        manifest.record(rows_dir / "manifest.json")
        for table_path in _verified_tables(source, data_root / "processed").values():
            manifest.record(table_path)
    design = rows.design
    ids = np.asarray(design.player_ids, dtype=np.int64)
    zero = np.zeros(design.size)
    out: dict[tuple[int, int], dict[str, Any]] = {}
    for season in seasons:
        own = lebron_rapm.season_window(rows, season)
        if own.size == 0:
            continue
        counts = np.asarray(design.on_court[own].sum(axis=0), dtype=np.float64).ravel()
        w_off, w_def = counts[: design.size], counts[design.size :]
        played = (w_off + w_def) > 0
        off_t, def_t = (f"{t}:season" for t in lebron_rapm.VARIANTS[variant])
        normal = lebron_rapm.Normal(rows, own, np.ones(own.size))
        fits = lebron_rapm.fit_targets(
            rows, normal, sorted({off_t, def_t}), zero, zero, float(alpha)
        )
        off = lebron_rapm.centered(fits[off_t].offense, w_off)
        dfn = lebron_rapm.centered(fits[def_t].defense, w_def)
        for i in np.flatnonzero(played):
            out[(season, int(ids[i]))] = {
                "poss_off": float(w_off[i]),
                "poss_def": float(w_def[i]),
                "offense": float(off[i]),
                "defense": float(dfn[i]),
                "total": float(off[i] + dfn[i]),
            }
    return out


def joined_arrays(
    bpm: dict[tuple[int, int], dict[str, Any]],
    ref: dict[tuple[int, int], dict[str, Any]],
    seasons: list[int],
) -> dict[str, Any]:
    """Inner-join BPM (head) to a reference arm; primary cohort poss >= 1000, all sides non-null."""
    keys = sorted(set(bpm) & set(ref))
    keys = [k for k in keys if k[0] in seasons]
    head: dict[str, list[float]] = {s: [] for s in SIDES}
    refv: dict[str, list[float]] = {s: [] for s in SIDES}
    weight: dict[str, list[float]] = {s: [] for s in SIDES}
    exp_off: list[float] = []
    exp_def: list[float] = []
    players: list[int] = []
    seasons_out: list[int] = []
    sensitivity_rows = 0
    for key in keys:
        b, r = bpm[key], ref[key]
        if any(b[s] is None or r[s] is None for s in SIDES):
            continue
        sensitivity_rows += 1
        if b["poss"] is None or b["poss"] < 1000:
            continue
        for side in SIDES:
            head[side].append(float(b[side]))
            refv[side].append(float(r[side]))
            weight[side].append(float(b["poss"]))
        exp_off.append(float(r.get("poss_off") or 0.0))
        exp_def.append(float(r.get("poss_def") or 0.0))
        players.append(key[1])
        seasons_out.append(key[0])
    arr = lambda d: {s: np.asarray(d[s], dtype=np.float64) for s in SIDES}  # noqa: E731
    return {
        "head": arr(head),
        "ref": arr(refv),
        "weights": arr(weight),
        "exposures": {
            "offense": np.asarray(exp_off),
            "defense": np.asarray(exp_def),
            "total": (np.asarray(exp_off) + np.asarray(exp_def)) / 2.0,
        },
        "players": np.asarray(players, dtype=np.int64),
        "seasons": np.asarray(seasons_out, dtype=np.int64),
        "n_sensitivity": sensitivity_rows,
    }


# --- W2: frozen tracking-SPM opening priors vs #28 K0 labels --------------------------------


def load_k0_labels(
    data_root: Path, manifest: InputManifest, origin: str = "contiguous@2023-06-13"
) -> dict[tuple[int, int], Any]:
    from bil.models.spm_build import load_labels

    path = data_root / "processed" / "rapm_targets" / "issue-28-v1" / "evaluation_labels.csv"
    manifest.record(path)
    grouped = load_labels(path, evaluation=True)
    # The contiguous origin carries the 2019-2022 evaluation seasons used by the
    # frozen #249 folds (verified against their scores.json in the cross-check).
    # The extended origin additionally carries 2005-07/2015-16 for the common-target arm.
    return grouped[origin]


def common_target_arrays(
    bpm: dict[tuple[int, int], dict[str, Any]],
    ref: dict[tuple[int, int], dict[str, Any]],
    labels: dict[tuple[int, int], Any],
) -> dict[str, Any]:
    """Era-1 box and Era-2 PBP heads scored against the SAME #28 K0 target (#507 review).

    Cohort: K0-eligible (min exposure >= 250) player-seasons with BPM poss >= 1000 and
    all six head values non-null. Exposures are the K0 label exposures per side.
    """
    box: dict[str, list[float]] = {s: [] for s in SIDES}
    pbp: dict[str, list[float]] = {s: [] for s in SIDES}
    target: dict[str, list[float]] = {s: [] for s in SIDES}
    exposures: dict[str, list[float]] = {s: [] for s in SIDES}
    players: list[int] = []
    seasons: list[int] = []
    for (season, player), lab in sorted(labels.items()):
        if not lab.enough():
            continue
        b = bpm.get((season, player))
        r = ref.get((season, player))
        if b is None or r is None or b["poss"] is None or b["poss"] < 1000:
            continue
        if any(b[s] is None or r[s] is None for s in SIDES):
            continue
        off_t, def_t = (float(v) for v in lab.values)
        for side, tval in (("offense", off_t), ("defense", def_t), ("total", off_t + def_t)):
            box[side].append(float(b[side]))
            pbp[side].append(float(r[side]))
            target[side].append(tval)
        exposures["offense"].append(float(lab.exposure[0]))
        exposures["defense"].append(float(lab.exposure[1]))
        exposures["total"].append(float(min(lab.exposure)))
        players.append(player)
        seasons.append(season)
    arr = lambda d: {s: np.asarray(d[s], dtype=np.float64) for s in SIDES}  # noqa: E731
    return {
        "box": arr(box),
        "pbp": arr(pbp),
        "target": arr(target),
        "exposures": arr(exposures),
        "players": np.asarray(players, dtype=np.int64),
        "seasons": np.asarray(seasons, dtype=np.int64),
    }


def w2_fold_errors(
    data_root: Path, manifest: InputManifest, labels: dict[tuple[int, int], Any], season: int
) -> dict[str, Any]:
    """Rebuild frozen #249 opening-surrogate errors for one fold season.

    Eligible = K0 label present with min(off,def) exposure >= 250 (``Label.enough``);
    opening players missing from the snapshot score at the cold fallback - exactly
    ``spm_build.label_scores`` semantics, minus the age-band summary.
    """
    path = (
        data_root
        / "processed"
        / "tracking_spm"
        / "issue-249-shrinkage-v2"
        / f"contiguous-{season}"
        / "opening.npz"
    )
    manifest.record(path)
    data = np.load(path, allow_pickle=True)
    opening_players = np.asarray(data["players"], dtype=np.int64)
    cold = np.asarray(data["cold"], dtype=np.float64)
    eligible = sorted(p for (s, p), lab in labels.items() if s == season and lab.enough())
    actual = np.asarray([labels[(season, int(p))].values for p in eligible], dtype=np.float64)
    exposure = np.asarray(
        [min(labels[(season, int(p))].exposure) for p in eligible], dtype=np.float64
    )
    idx = np.searchsorted(opening_players, eligible)
    idx = np.where(
        (idx >= len(opening_players))
        | (opening_players[np.clip(idx, 0, len(opening_players) - 1)] != eligible),
        len(opening_players),
        idx,
    )
    errors: dict[str, np.ndarray] = {}
    priors: dict[str, np.ndarray] = {}
    for arm in ("box", "unshrunk", "shrunk"):
        values = np.vstack((np.asarray(data[arm], dtype=np.float64), cold))
        indexed = values[idx]
        priors[arm] = indexed
        diff = indexed - actual
        errors[arm] = np.column_stack((diff, diff.sum(axis=1)))
    return {
        "season": season,
        "players": np.asarray(eligible, dtype=np.int64),
        "errors": errors,
        "priors": priors,
        "actual": actual,
        "exposure": exposure,
        "opening_players": opening_players,
        "minutes": np.append(np.asarray(data["minutes"], dtype=np.float64), np.nan)[idx],
    }


W2_BOOTSTRAP_DRAWS = 2000
W2_BOOTSTRAP_SEED = 221


def _rmse_cluster_interval(
    cluster_sums: np.ndarray, *, draws: int = W2_BOOTSTRAP_DRAWS, seed: int = W2_BOOTSTRAP_SEED
) -> list[float]:
    """Paired RMSE-delta player-cluster interval at the #249 protocol parameters.

    Mirrors ``spm_evaluation.clustered_interval`` (single cluster block, rmse=True) but at
    the #249-registered 2,000 draws / seed 221 - the values that reproduce the frozen
    ``scores.json`` intervals exactly. (The repo's current spm_evaluation defaults are
    1,000 draws / seed 30, which shift CIs by up to ~0.003; gate verdicts are unchanged.)
    """
    rng = np.random.default_rng(seed)
    picked = rng.integers(0, len(cluster_sums), size=(draws, len(cluster_sums)))
    draw = cluster_sums[picked].sum(axis=1)
    errors = np.sqrt(draw[:, 1:] / draw[:, :1])
    return [float(v) for v in np.quantile(errors[:, 0] - errors[:, 1], [0.025, 0.975])]


def _k0_contrasts(errors: dict[str, np.ndarray], players: np.ndarray) -> dict[str, Any]:
    """RMSE of each candidate minus ``box`` by side, player-clustered (mirrors the frozen
    ``tracking_spm.k0_contrasts`` with the box benchmark renamed from ``full``)."""
    if not len(players):
        return {"player_seasons": 0}
    ids, inverse = np.unique(players, return_inverse=True)
    out: dict[str, Any] = {
        "player_seasons": int(len(players)),
        "distinct_players": int(len(ids)),
        "side_order": ["offense", "defense", "total"],
        "rmse": {
            name: np.sqrt(np.mean(value**2, axis=0)).tolist() for name, value in errors.items()
        },
        "minus_box": {},
    }
    for name in errors:
        if name == "box":
            continue
        contrasts = []
        for side in range(3):
            stacked = np.column_stack(
                (
                    np.ones(len(players)),
                    errors[name][:, side] ** 2,
                    errors["box"][:, side] ** 2,
                )
            )
            delta = float(np.sqrt(stacked[:, 1].mean()) - np.sqrt(stacked[:, 2].mean()))
            cluster = np.column_stack(
                [np.bincount(inverse, weights=stacked[:, j], minlength=len(ids)) for j in range(3)]
            )
            contrasts.append({"delta": delta, "interval": _rmse_cluster_interval(cluster)})
        out["minus_box"][name] = contrasts
    return out


def w2_guardrail(folds: list[dict[str, Any]]) -> dict[str, Any]:
    """Frozen #249 evaluation per fold and pooled, at the #249 bootstrap parameters.

    Sign convention corrected and documented (#507 review B1): the contract's section-6
    parenthetical "(box - tracking)" contradicts its own cited evidence - the #249
    guardrail is candidate-minus-box (tracking - box): unshrunk deterioration is recorded
    as +0.089 in tracking-spm.md and the #249 protocol gates ``shrunk - box``. Both signed
    deltas are reported below so either reading can be audited; the gate verdict uses the
    #249 candidate-minus-box convention. Under that convention a worse tracking arm fails
    adoption; withholding it is correspondingly harmless (see contract section 6).
    """
    per_fold = {
        str(fold["season"]): _k0_contrasts(fold["errors"], fold["players"]) for fold in folds
    }
    pooled_errors = {
        arm: np.concatenate([f["errors"][arm] for f in folds])
        for arm in ("box", "unshrunk", "shrunk")
    }
    pooled_players = np.concatenate([f["players"] for f in folds])
    pooled = _k0_contrasts(pooled_errors, pooled_players)
    gate: dict[str, Any] = {}
    for arm in ("shrunk", "unshrunk"):
        defense = pooled["minus_box"][arm][1]
        lo, hi = defense["interval"]
        gate[arm] = {
            "defense_rmse_delta_tracking_minus_box": defense["delta"],
            "defense_ci95_tracking_minus_box": [lo, hi],
            "defense_rmse_delta_box_minus_tracking": -defense["delta"],
            "defense_ci95_box_minus_tracking": [-hi, -lo],
            "passes_candidate_minus_box_gate_delta_le_0.05_ci_upper_le_0.10": bool(
                defense["delta"] <= 0.05 and hi <= 0.10
            ),
            "passes_literal_contract_parenthetical_box_minus_tracking_le_0.05": bool(
                -defense["delta"] <= 0.05 and -lo <= 0.10
            ),
            "bootstrap": f"player-cluster, {W2_BOOTSTRAP_DRAWS} draws, seed {W2_BOOTSTRAP_SEED}",
        }
    return {"per_fold": per_fold, "pooled": pooled, "guardrail_gate": gate}


# --- assembly -------------------------------------------------------------------------------


def threshold_assessment(pooled_sides: dict[str, Any]) -> dict[str, Any]:
    mins = {"offense": 0.75, "defense": 0.5, "total": 0.8}
    out: dict[str, Any] = {}
    for side in SIDES:
        m = pooled_sides[side]
        offset = m["weighted_mean_diff_head_minus_ref"]
        ratio = m["weighted_sd_ratio_head_over_ref"]
        r = m["weighted_pearson_r"]
        out[side] = {
            "offset_abs_le_0.25": {"value": offset, "pass": bool(abs(offset) <= 0.25)},
            "sd_ratio_in_[0.85,1.18]": {
                "value": ratio,
                "pass": bool(0.85 <= ratio <= 1.18),
            },
            f"weighted_pearson_r_ge_{mins[side]}": {"value": r, "pass": bool(r >= mins[side])},
            "all_three_stated_thresholds_pass": bool(
                abs(offset) <= 0.25 and 0.85 <= ratio <= 1.18 and r >= mins[side]
            ),
            "rmse_head_lt_rmse_zero_unweighted": {
                "rmse_head": m["rmse_head_vs_ref_unweighted"],
                "rmse_zero": m["rmse_zero_vs_ref_unweighted"],
                "head_better_than_zero": bool(
                    m["rmse_head_vs_ref_unweighted"] < m["rmse_zero_vs_ref_unweighted"]
                ),
            },
        }
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=Path("data"))
    parser.add_argument("--out", type=Path, default=Path("docs/research/bridge-validation-v2.json"))
    parser.add_argument(
        "--skip-zero-prior",
        action="store_true",
        help="debug: skip the (slow) zero-prior refits; strengthened section then covers classic_N only",
    )
    args = parser.parse_args(argv)
    data_root = args.data_root
    manifest = InputManifest(data_root)
    repo_root = Path(__file__).resolve().parents[1]

    bpm = load_bpm(data_root, manifest)
    lebron = load_lebron_descriptive(data_root, manifest)
    freeze_path = repo_root / "docs" / "research" / "lebron-freeze-v2.json"
    frozen = json.loads(freeze_path.read_text(encoding="utf-8"))
    manifest.record(freeze_path, shown="docs/research/lebron-freeze-v2.json")
    zero_alpha = float(frozen["selection"]["zero_prior_alphas"]["classic"])

    w1_requested = list(range(2004, 2013))
    post2016 = [2018, 2019, 2020, 2021, 2022]
    strict_oos = [2020, 2021, 2022]
    zero_seasons = sorted(set(w1_requested) | set(post2016))

    arms: dict[str, dict[tuple[int, int], dict[str, Any]]] = {
        "classic_A": lebron["classic_A"],
        "classic_N": lebron["classic_N"],
    }
    if not args.skip_zero_prior:
        for variant, arm_name in (("A", "classic_zero_prior_A"), ("N", "classic_zero_prior_N")):
            arms[arm_name] = zero_prior_classic(
                data_root, manifest, zero_seasons, repo_root, variant=variant, alpha=zero_alpha
            )

    def run_window(
        ref: dict[tuple[int, int], dict[str, Any]], seasons: list[int]
    ) -> dict[str, Any]:
        joined = joined_arrays(bpm, ref, seasons)
        comp = bridge_comparison(
            joined["head"], joined["ref"], joined["weights"], joined["players"], joined["seasons"]
        )
        return {
            "cohort": {
                "n_primary_poss_ge_1000": comp["n_player_seasons"],
                "n_unique_players": comp["n_unique_players"],
                "n_all_players_nonnull": joined["n_sensitivity"],
                "seasons_used": sorted({int(s) for s in joined["seasons"]}),
            },
            "pooled": comp["pooled"],
            "per_season": comp["per_season"],
            "threshold_assessment_pooled": threshold_assessment(comp["pooled"]),
            "_joined": joined,
        }

    w1_pop = run_window(arms["classic_A"], w1_requested)
    joined_w1 = w1_pop.pop("_joined")
    strengthened: dict[str, Any] = {}
    for arm_name, ref in arms.items():
        if arm_name == "classic_A":
            continue
        entry: dict[str, Any] = {}
        for label, seasons in (
            ("2004_13_window", w1_requested),
            ("2018_22_post2016", post2016),
            ("2020_22_strict_oos", strict_oos),
        ):
            result = run_window(ref, seasons)
            result.pop("_joined")
            entry[label] = result
        strengthened[arm_name] = entry
    post2016_a = run_window(arms["classic_A"], post2016)
    post2016_a.pop("_joined")
    strict_a = run_window(arms["classic_A"], strict_oos)
    strict_a.pop("_joined")

    # W2: frozen #249 opening priors vs #28 K0 (guardrail) + prior/RAPM bridge metrics.
    labels = load_k0_labels(data_root, manifest)
    folds = [w2_fold_errors(data_root, manifest, labels, s) for s in (2019, 2020, 2021, 2022)]
    guardrail = w2_guardrail(folds)
    scores_path = (
        data_root / "processed" / "tracking_spm" / "issue-249-shrinkage-v2" / "scores.json"
    )
    frozen_scores = json.loads(scores_path.read_text(encoding="utf-8"))
    manifest.record(scores_path)
    # Cross-check recomputation against the frozen #249 scores (shrunk vs box, defense):
    # point deltas AND CI limbs, per fold and pooled (must be ~0 at 221/2000 draws).
    crosscheck_diffs = []

    def _crosscheck(mine_contrast: dict[str, Any], frozen_pair: dict[str, Any]) -> None:
        crosscheck_diffs.append(abs(mine_contrast["delta"] - frozen_pair["delta"]))
        crosscheck_diffs.append(abs(mine_contrast["interval"][0] - frozen_pair["ci95"][0]))
        crosscheck_diffs.append(abs(mine_contrast["interval"][1] - frozen_pair["ci95"][1]))

    for season in (2019, 2020, 2021, 2022):
        _crosscheck(
            guardrail["per_fold"][str(season)]["minus_box"]["shrunk"][1],
            frozen_scores["players"][str(season)]["all"]["pairs"]["shrunk vs box"]["defense"],
        )
    _crosscheck(
        guardrail["pooled"]["minus_box"]["shrunk"][1],
        frozen_scores["players"]["pooled"]["all"]["pairs"]["shrunk vs box"]["defense"],
    )

    # Prior-level bridge: box prior vs shrunk tracking prior (same opening cohorts).
    prior_head = {
        s: np.concatenate([f["priors"]["box"][:, i] for f in folds])
        for i, s in enumerate(("offense", "defense"))
    }
    prior_head["total"] = prior_head["offense"] + prior_head["defense"]
    prior_ref = {
        s: np.concatenate([f["priors"]["shrunk"][:, i] for f in folds])
        for i, s in enumerate(("offense", "defense"))
    }
    prior_ref["total"] = prior_ref["offense"] + prior_ref["defense"]
    prior_minutes_all = np.concatenate([f["minutes"] for f in folds])
    prior_players_all = np.concatenate([f["players"] for f in folds])
    prior_seasons_all = np.concatenate([np.full(len(f["players"]), f["season"]) for f in folds])
    # Cold-fallback rows (no opening history) carry NaN minutes and identical priors on
    # both arms; the prior-level bridge cohort is opening-history players only.
    known_mask = np.isfinite(prior_minutes_all)
    prior_head = {s: v[known_mask] for s, v in prior_head.items()}
    prior_ref = {s: v[known_mask] for s, v in prior_ref.items()}
    prior_minutes = prior_minutes_all[known_mask]
    prior_weights = {s: prior_minutes for s in SIDES}
    prior_players = prior_players_all[known_mask]
    prior_seasons = prior_seasons_all[known_mask]
    prior_bridge = bridge_comparison(
        prior_head, prior_ref, prior_weights, prior_players, prior_seasons
    )
    # The #249 bundle's box arm is the frozen #30 Full prior: verify on common players.
    spm30_max_gap = 0.0
    for fold in folds:
        spm_path = (
            data_root
            / "processed"
            / "spm"
            / "issue-30-v2"
            / f"contiguous-{fold['season']}"
            / "opening.npz"
        )
        manifest.record(spm_path)
        spm = np.load(spm_path, allow_pickle=True)
        candidates = [str(c) for c in spm["candidates"]]
        full_idx = candidates.index("full")
        spm_players = np.asarray(spm["player_id"], dtype=np.int64)
        spm_full = np.asarray(spm["priors"], dtype=np.float64)[:, full_idx, :]
        common, spm_pos, fold_pos = np.intersect1d(
            spm_players, fold["opening_players"], return_indices=True
        )
        # fold priors are indexed by eligible K0 players, not opening order: rebuild the
        # #249 box values for opening players from the fold bundle directly.
        bundle = np.load(
            data_root
            / "processed"
            / "tracking_spm"
            / "issue-249-shrinkage-v2"
            / f"contiguous-{fold['season']}"
            / "opening.npz",
            allow_pickle=True,
        )
        bundle_box = np.asarray(bundle["box"], dtype=np.float64)
        if len(common):
            gap = float(np.max(np.abs(spm_full[spm_pos] - bundle_box[fold_pos])))
            spm30_max_gap = max(spm30_max_gap, gap)

    # RAPM-vs-tracking bridge: classic_A descriptive (2019-2022) vs shrunk opening prior.
    tracking_by_key: dict[tuple[int, int], tuple[float, float]] = {}
    for fold in folds:
        for player, prior in zip(fold["players"], fold["priors"]["shrunk"], strict=True):
            tracking_by_key[(fold["season"], int(player))] = (float(prior[0]), float(prior[1]))
    rapm_head: dict[str, list[float]] = {s: [] for s in SIDES}
    rapm_ref: dict[str, list[float]] = {s: [] for s in SIDES}
    rapm_w: dict[str, list[float]] = {s: [] for s in SIDES}
    rapm_players: list[int] = []
    rapm_seasons: list[int] = []
    for (season, player), rating in sorted(lebron["classic_A"].items()):
        if season not in (2019, 2020, 2021, 2022) or (season, player) not in tracking_by_key:
            continue
        if any(rating[s] is None for s in SIDES):
            continue
        off_t, def_t = tracking_by_key[(season, player)]
        rapm_head["offense"].append(float(rating["offense"]))
        rapm_head["defense"].append(float(rating["defense"]))
        rapm_head["total"].append(float(rating["total"]))
        rapm_ref["offense"].append(off_t)
        rapm_ref["defense"].append(def_t)
        rapm_ref["total"].append(off_t + def_t)
        rapm_w["offense"].append(float(rating["poss_off"] or 0.0))
        rapm_w["defense"].append(float(rating["poss_def"] or 0.0))
        rapm_w["total"].append(
            float(((rating["poss_off"] or 0.0) + (rating["poss_def"] or 0.0)) / 2.0)
        )
        rapm_players.append(player)
        rapm_seasons.append(season)
    rapm_arrays = {
        name: {side: np.asarray(vals, dtype=np.float64) for side, vals in groups.items()}
        for name, groups in (("head", rapm_head), ("ref", rapm_ref), ("weights", rapm_w))
    }
    rapm_bridge = bridge_comparison(
        rapm_arrays["head"],
        rapm_arrays["ref"],
        rapm_arrays["weights"],
        np.asarray(rapm_players, dtype=np.int64),
        np.asarray(rapm_seasons, dtype=np.int64),
    )
    rapm_exposures = {
        "offense": rapm_arrays["weights"]["offense"],
        "defense": rapm_arrays["weights"]["defense"],
        "total": rapm_arrays["weights"]["total"],
    }

    # Uncertainty: bands + coverage + ratios (definitions in schema_notes). Coverage
    # gates use leave-one-season-out bands (#507 review): in-sample coverage is reported
    # alongside as a diagnostic only.
    bands_w1 = side_bands(
        joined_w1["head"], joined_w1["ref"], joined_w1["exposures"], joined_w1["seasons"]
    )
    bands_w2_raPM = side_bands(
        rapm_arrays["head"],
        rapm_arrays["ref"],
        rapm_exposures,
        np.asarray(rapm_seasons, dtype=np.int64),
    )
    bands_w2_prior = {
        side: band_table(prior_head[side] - prior_ref[side], prior_minutes, prior_seasons)
        for side in SIDES
    }
    k0_bands: dict[str, Any] = {}
    pooled_exposure = np.concatenate([f["exposure"] for f in folds])
    pooled_k0_seasons = np.concatenate([np.full(len(f["players"]), f["season"]) for f in folds])
    for arm in ("box", "shrunk"):
        diffs = {
            side: np.concatenate([f["errors"][arm][:, i] for f in folds])
            for i, side in enumerate(SIDES)
        }
        k0_bands[arm] = {
            side: band_table(diffs[side], pooled_exposure, pooled_k0_seasons) for side in SIDES
        }

    ratio_pbp = _band_ratio(bands_w1, bands_w2_raPM)
    ratio_tracking_k0 = _band_ratio(k0_bands["box"], k0_bands["shrunk"])

    # Common-target PBP-withheld comparison (#507 review): Era-1 box and Era-2 PBP
    # (classic_A) scored against the same #28 K0 labels (extended origin seasons),
    # same cohort/deciles - the apples-to-apples widening test.
    ct_labels = load_k0_labels(data_root, manifest, origin="extended@2023-06-13")
    ct = common_target_arrays(bpm, lebron["classic_A"], ct_labels)
    ct_bands_box = side_bands(ct["box"], ct["target"], ct["exposures"], ct["seasons"])
    ct_bands_pbp = side_bands(ct["pbp"], ct["target"], ct["exposures"], ct["seasons"])
    ct_ratio = _band_ratio(ct_bands_box, ct_bands_pbp)
    ct_low_cells = [
        c
        for side in SIDES
        for c in ct_ratio[side]["cells"]
        if c["exposure_max"] is not None and c["exposure_max"] < 2000
    ]
    low_poss_cells = [
        c
        for side in SIDES
        for c in ratio_pbp[side]["cells"]
        if c["exposure_max"] is not None and c["exposure_max"] < 2000
    ]
    uncertainty = {
        "bands_w1_box_vs_classic_A": bands_w1,
        "bands_w2_classic_A_vs_shrunk_tracking": bands_w2_raPM,
        "bands_w2_box_prior_vs_shrunk_tracking": bands_w2_prior,
        "bands_vs_k0_labels": k0_bands,
        "band_ratio_pbp_withheld_w1_over_w2raPM": ratio_pbp,
        "band_ratio_tracking_withheld_box_over_shrunk_vs_k0": ratio_tracking_k0,
        "common_target_pbp_withheld": {
            "cohort": {
                "n_player_seasons": int(len(ct["players"])),
                "n_unique_players": int(len(np.unique(ct["players"]))),
                "seasons_used": sorted({int(s) for s in ct["seasons"]}),
                "target": "#28 K0 labels, extended@2023-06-13 origin, min exposure >= 250",
                "primary_filter": "BPM poss >= 1000, all head values non-null",
            },
            "bands_box_vs_k0": ct_bands_box,
            "bands_pbp_vs_k0": ct_bands_pbp,
            "band_ratio_box_over_pbp": ct_ratio,
        },
        "gate_assessment": {
            # Gated quantity is leave-one-season-out coverage (#507 review); in-sample
            # coverage is reported alongside as a diagnostic only.
            "coverage_pm196_loso_in_[0.90,0.98]": {
                side: {
                    comp: {
                        "value_loso": table["coverage_pm196_pooled_loso"],
                        "value_in_sample": table["coverage_pm196_pooled_in_sample"],
                        "pass": bool(
                            table["coverage_pm196_pooled_loso"] is not None
                            and 0.90 <= table["coverage_pm196_pooled_loso"] <= 0.98
                        ),
                    }
                    for comp, table in (
                        ("w1", bands_w1[side]),
                        ("w2_raPM", bands_w2_raPM[side]),
                        ("w2_prior", bands_w2_prior[side]),
                        ("vs_k0_box", k0_bands["box"][side]),
                        ("vs_k0_shrunk", k0_bands["shrunk"][side]),
                        ("common_target_box", ct_bands_box[side]),
                        ("common_target_pbp", ct_bands_pbp[side]),
                    )
                }
                for side in SIDES
            },
            "band_ratio_common_target_pbp_withheld_all_pooled_ge_1.00": {
                side: {
                    "ratio": ct_ratio[side]["pooled_ratio"],
                    "pass": bool(ct_ratio[side]["pooled_ratio"] >= 1.00),
                }
                for side in SIDES
            },
            "band_ratio_common_target_pbp_withheld_below_2000_poss_ge_1.15": {
                "cells_below_2000": ct_low_cells,
                "all_such_cells_ge_1.15": bool(
                    ct_low_cells and all((c["ratio"] or 0) >= 1.15 for c in ct_low_cells)
                ),
            },
            "band_ratio_pbp_withheld_all_pooled_ge_1.00": {
                side: {
                    "ratio": ratio_pbp[side]["pooled_ratio"],
                    "pass": bool(ratio_pbp[side]["pooled_ratio"] >= 1.00),
                }
                for side in SIDES
            },
            "band_ratio_pbp_withheld_below_2000_poss_ge_1.15": {
                "cells_below_2000": low_poss_cells,
                "all_such_cells_ge_1.15": bool(
                    low_poss_cells and all((c["ratio"] or 0) >= 1.15 for c in low_poss_cells)
                ),
            },
            "band_ratio_tracking_withheld_vs_k0_pooled_ge_1.00": {
                side: {
                    "ratio": ratio_tracking_k0[side]["pooled_ratio"],
                    "pass": bool(ratio_tracking_k0[side]["pooled_ratio"] >= 1.00),
                }
                for side in SIDES
            },
        },
    }

    document: dict[str, Any] = {
        "task": "Era bridges (ADR-0069 section 6): W1 Era1 box (BPM v4 lead_off) vs Era2 PBP "
        "(LEBRON RAPM v3 classic_A) with zero-prior strengthened arms; W2 Era2 vs Era3 "
        "(frozen box/tracking opening priors vs #28 K0, #249 guardrail); empirical "
        "uncertainty bands/coverage/band ratios. Frozen artifacts; zero-prior descriptive "
        "refits at frozen alpha on seasons <= 2022 only (see disclosures).",
        "schema_notes": {
            "bpm_source": "data/processed/bpm-rating-v4/*.season.parquet, clock='season', "
            "lead_off_obpm/dbpm/bpm, weight poss",
            "rapm_source": "data/processed/lebron-rapm-v3/descriptive.parquet classic_A/classic_N",
            "zero_prior_arms": "own-season ridge-to-zero fits replicating "
            "lebron/agreement.zero_prior_ratings (classic only), frozen zero_prior_alphas "
            f"classic={zero_alpha:g} from lebron-freeze-v2 selection; variants A (luck "
            "targets) and N (raw points); centered on own-season possessions",
            "join": "inner on (season, player); primary cohort BPM poss >= 1000 and all six side values non-null",
            "sign_convention": "offense/defense/total positive = better on both heads; diffs are head - reference",
            "w2_guardrail": "delta = RMSE(tracking arm) - RMSE(box) vs #28 K0 labels on "
            "opening players with min(off,def) K0 exposure >= 250; #249 evaluation "
            "recomputed at its protocol bootstrap parameters (2,000 draws, seed 221; "
            "the repo's current spm_evaluation defaults 1,000/30 shift CIs by <=0.003 "
            "and do not change gate verdicts); gate defense delta <= +0.05 and CI "
            "upper <= +0.10. SIGN CORRECTION: contract section 6's parenthetical "
            "'(box - tracking)' contradicts its own cited evidence (unshrunk +0.089 "
            "deterioration in tracking-spm.md; the #249 protocol gates candidate - box). "
            "Both signed deltas are reported in w2.guardrail_gate; verdicts use the "
            "#249 candidate-minus-box convention. The pooled pass does not override "
            "#249's low-minute (<15 min) stratum, where shrunk - box defense RMSE "
            "was +0.079 with CI to +0.141 in the frozen scores.",
            "band_definitions": {
                "bands_w1": "RMSE(BPM box - classic_A) by side x classic_A-possession decile (poss_off/poss_def per side; 2004-13 primary cohort filtered on BPM poss >= 1000)",
                "bands_w2_raPM": "RMSE(classic_A - shrunk tracking prior) by side x own-possession decile (2019-22 join)",
                "bands_w2_prior": "RMSE(box SPM prior - shrunk tracking prior) by side x minutes decile (2019-22 folds)",
                "bands_vs_k0": "RMSE(prior - K0 label) by side x K0-exposure decile, per arm",
                "coverage": "pooled per side fraction |head - reference| <= 1.96 * band(decile of row); "
                "gated coverage_pm196_pooled_loso fits decile edges/bands on other seasons and "
                "evaluates on the held-out season (leave-one-season-out) - in-sample coverage is "
                "a near-tautology (~0.95 for any bell-shaped residuals) and is diagnostic only",
                "common_target_ratio": "RMSE bands of Era-1 box vs Era-2 classic_A, both scored "
                "against the same #28 K0 labels (extended origin) on the same cohort/deciles "
                "(apples-to-apples PBP-withholding test; ratio = box band / PBP band)",
                "ratio_pbp_withheld": "bands_w1 / bands_w2_raPM per side with decile RANKS aligned across "
                "mismatched cohorts/exposures/levels: W1 deciles are classic_A possessions in the "
                "poss>=1000 primary cohort (2004-13) while the denominator deciles are K0-eligible "
                ">=250 exposures incl. cold-fallback rows (2019-22), and descriptive-vs-prior scale "
                "mismatch (SD ratio ~3.4) inflates the denominator. The chain ratio therefore does "
                "not isolate the PBP-withholding effect; it is reported exactly against the gates "
                "with this caveat, not tuned into a pass.",
                "ratio_tracking_withheld": "RMSE bands of box prior vs shrunk tracking prior, "
                "both scored against the same #28 K0 labels (common-reference ratio)",
            },
            "disclosures": [
                "Zero-prior hyperparameter (classic alpha 3000, selected on SELECT folds incl. 2005-10/2012/2018-19) is frozen pre-2023; the 2020-22 subwindow is the strict hyperparameter-OOS bound. No fit uses 2023+ outcomes; fitted seasons are <= 2022 (loader reads later archives but season windows never select them).",
                "classic_A itself is box-prior-centered (the confound): agreement of BPM with classic_A is inflated through the box prior and luck targets; classic_N removes luck targets, zero-prior arms remove both channels.",
                "2011-12 has BPM rows but no RAPM-side artifact (no luck rows; descriptive gap) and is excluded from every arm here - see deferred.",
                "2017-18 has no canonical/luck rows and is excluded everywhere (contract section 6).",
                "W2 prior-level box arm is the frozen #30 Full opening prior as carried in the #249 bundle (box); its equality with spm issue-30-v2 full priors on common players is recorded in w2.prior_bridge_notes.",
                "The prior-level bridge (box vs shrunk) is weighted by opening minutes on all sides (the bundles carry no possession exposure); its cohort is opening-history players (finite minutes), cold-fallback rows excluded.",
            ],
        },
        "metric_definitions": {
            "pooled": "all primary player-season rows concatenated, no within-season demeaning",
            "weighted_mean_diff": "sum(w*(head-ref))/sum(w)",
            "weighted_sd_ratio": "population weighted SD head / reference",
            "weighted_pearson_r": "weighted population Pearson",
            "ols_slope_head_on_ref": "weighted cov(head,ref)/var(ref) (contract section 4 scale evidence, absent in v1)",
            "spearman_rho": "unweighted tie-aware ranks Pearson",
            "rmse_primary_reported": "unweighted RMSE head vs ref and zero baseline (weighted stored)",
            "bootstrap": "player-cluster, pooled only, 2000 draws, seed 2023, percentile 95% CI",
        },
        "thresholds_stated": {
            "abs_weighted_mean_diff_max": 0.25,
            "sd_ratio_range": [0.85, 1.18],
            "weighted_pearson_min": {"offense": 0.75, "defense": 0.5, "total": 0.8},
            "w2_defense_rmse_delta_max": 0.05,
            "w2_defense_ci95_upper_max": 0.10,
            "coverage_pm196_range": [0.90, 0.98],
            "band_ratio_below_2000_poss_min": 1.15,
            "band_ratio_all_min": 1.00,
        },
        "inputs_sha256": manifest.entries,
        "w1_reproduction_classic_A_2004_13": {
            "cohort": w1_pop["cohort"],
            "pooled": w1_pop["pooled"],
            "per_season": w1_pop["per_season"],
            "threshold_assessment_pooled": w1_pop["threshold_assessment_pooled"],
            "v1_reference": "docs/research/bridge-validation-v1.json pooled_primary (point estimates must match)",
        },
        "w1_strengthened": {
            "classic_A_post2016_2018_22": {
                "cohort": post2016_a["cohort"],
                "pooled": post2016_a["pooled"],
                "threshold_assessment_pooled": post2016_a["threshold_assessment_pooled"],
            },
            "classic_A_strict_oos_2020_22": {
                "cohort": strict_a["cohort"],
                "pooled": strict_a["pooled"],
                "threshold_assessment_pooled": strict_a["threshold_assessment_pooled"],
            },
            "arms": strengthened,
        },
        "w2": {
            "guardrail_recomputation_vs_k0": guardrail,
            "frozen_249_scores_crosscheck_max_abs_delta_or_ci_diff": float(max(crosscheck_diffs)),
            "prior_bridge_box_vs_shrunk": prior_bridge,
            "prior_bridge_notes": {
                "cohort": "opening-history players (finite opening minutes); cold-fallback rows excluded",
                "spm30_full_vs_249_box_max_abs_gap_common_players": spm30_max_gap,
            },
            "rapm_vs_shrunk_tracking_bridge": rapm_bridge,
        },
        "uncertainty": uncertainty,
        "deferred": {
            "bronze_1996_2002": {
                "status": "deferred_blocking_prerequisite",
                "prerequisite": "No BPM ratings exist before 2003-04 (bpm-rating-v4 build floor "
                "BOX_PINS >= 2003; the frozen BPM package is read-only under ADR-0055). The "
                "contract section 6 bronze extension requires a new versioned BPM bronze build "
                "(pos3 arm primary) plus bronze canonical rows (issue-491-rows-v1, which exist) "
                "and per-season descriptive RAPM fits - issue-sized follow-up work, not a "
                "prerequisite the bridge script can compute from frozen artifacts.",
            },
            "season_2011_12": {
                "status": "deferred_blocking_prerequisite",
                "prerequisite": "BPM lead_off rows exist for 2011-12, but every RAPM-side artifact "
                "lacks the season (no lebron-luck rows; descriptive gap). A regular-only "
                "raw-target fit via the #490 continuous-inputs loader is possible glue, but it "
                "changes solver/penalties/window relative to the ceteris-paribus zero-prior "
                "toggle and would need preregistered penalties - scoped as a follow-up.",
            },
            "season_2017_18": {
                "status": "excluded_no_rows",
                "detail": "No canonical rows / no luck rows; excluded with stated sensitivity note per contract section 6.",
            },
        },
        "reproduction_command": "uv run python scripts/historical_bridge_validate.py "
        "--data-root data --out docs/research/bridge-validation-v2.json",
        "script": "scripts/historical_bridge_validate.py",
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(document, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8"
    )
    print(f"wrote {args.out} ({len(manifest.entries)} input artifacts recorded)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
