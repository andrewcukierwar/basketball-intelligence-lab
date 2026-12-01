"""Post-freeze external EPM agreement diagnostics for #227 (governed by #225 and ADR-0001).

Strictly post-freeze diagnostic only: verifies the frozen #226 candidate manifest digest BEFORE
reading permitted archived public dunksandthrees.com/epm captures. Never feeds any model, feature,
calibration, or selection decision.
"""

from __future__ import annotations

from datetime import date, datetime, time
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.data.pilot_sources import sha256_file, write_json
from bil.data.player_identity import (
    EASTERN,
    IdentityError,
    age_at_origin,
    load_pinned_age_records,
)
from bil.features.box_build import load_appearances
from bil.models.epm_agreement import (
    ATTRIBUTION,
    PINS,
    SIDES,
    EiRow,
    Epm,
    agreement,
    load_capture,
    load_ei,
    ranks,
    top_overlap,
    with_total,
)
from bil.models.rapm.multiseason import REPO_ROOT, SEASON_PINS
from bil.models.spm import CODES, completed_history, feature_matrix
from bil.models.spm_build import checked_file, read_json

CANDIDATE_MANIFEST = REPO_ROOT / "docs/research/epm-candidate-manifest-v1.json"
CANDIDATE_MANIFEST_PIN = "9a4a60be9bfbdf580153aac75557780b3cc38a7970c4d79f2159cb1164f8caf0"
REGISTRATION = REPO_ROOT / "docs/research/final-rapm-history-inputs-v1.json"
REGISTRATION_PIN = "36cee3a185b5c581fe5ec7343928a035c25840b96012eca013ea7fef6063807f"

SEED = 227
DRAWS = 2000


def _bootstrap_player_ci(
    players: NDArray[np.int64],
    ei: NDArray[np.float64],
    prior: NDArray[np.float64],
    epm: NDArray[np.float64],
) -> dict[str, Any]:
    """2,000-draw player-cluster bootstrap (seed 227) for Pearson r, Spearman rho, RMSE, and EI-SPM."""
    ids, inv = np.unique(players, return_inverse=True)
    members = [np.flatnonzero(inv == k) for k in range(len(ids))]
    rng = np.random.default_rng(SEED)
    r_ei = np.empty((DRAWS, 3))
    rho_ei = np.empty((DRAWS, 3))
    rmse_ei = np.empty((DRAWS, 3))
    r_delta = np.empty((DRAWS, 3))
    for b in range(DRAWS):
        rows = np.concatenate([members[k] for k in rng.integers(0, len(ids), len(ids))])
        for s in range(3):
            a, p, e = ei[rows, s], prior[rows, s], epm[rows, s]
            re = float(np.corrcoef(a, e)[0, 1])
            rp = float(np.corrcoef(p, e)[0, 1])
            r_ei[b, s] = re
            rho_ei[b, s] = float(np.corrcoef(ranks(a), ranks(e))[0, 1])
            rmse_ei[b, s] = float(np.sqrt(np.mean((a - e) ** 2)))
            r_delta[b, s] = re - rp
    return {
        "draws": DRAWS,
        "seed": SEED,
        "unique_players": int(len(ids)),
        **{
            side: {
                "pearson_ci95": np.nanquantile(r_ei[:, s], [0.025, 0.975]).tolist(),
                "spearman_ci95": np.nanquantile(rho_ei[:, s], [0.025, 0.975]).tolist(),
                "rmse_ci95": np.nanquantile(rmse_ei[:, s], [0.025, 0.975]).tolist(),
                "ei_minus_prior_pearson_ci95": np.nanquantile(
                    r_delta[:, s], [0.025, 0.975]
                ).tolist(),
            }
            for s, side in enumerate(SIDES)
        },
    }


def _summarize_cohort(
    pids: list[int],
    ei_map: dict[int, EiRow],
    epm_map: dict[int, Epm],
    *,
    with_ci: bool = False,
) -> dict[str, Any]:
    if len(pids) < 3:
        return {"players": len(pids)}
    ei_arr = with_total(np.asarray([ei_map[p].rating for p in pids], dtype=np.float64))
    pr_arr = with_total(np.asarray([ei_map[p].prior for p in pids], dtype=np.float64))
    epm_arr = with_total(
        np.asarray([(epm_map[p].offense, epm_map[p].defense) for p in pids], dtype=np.float64)
    )
    out: dict[str, Any] = {
        "players": len(pids),
        "ei": agreement(ei_arr, epm_arr),
        "spm_prior": agreement(pr_arr, epm_arr),
        "top25_overlap": {
            side: top_overlap(ei_arr[:, s], epm_arr[:, s], 25) for s, side in enumerate(SIDES)
        },
        "top50_overlap": {
            side: top_overlap(ei_arr[:, s], epm_arr[:, s], 50) for s, side in enumerate(SIDES)
        },
        "ei_minus_prior_pearson": {
            side: float(
                agreement(ei_arr, epm_arr)[side]["pearson"]
                - agreement(pr_arr, epm_arr)[side]["pearson"]
            )
            for side in SIDES
        },
    }
    if with_ci:
        out["bootstrap"] = _bootstrap_player_ci(
            np.asarray(pids, dtype=np.int64), ei_arr, pr_arr, epm_arr
        )
    return out


def _age_band(age_val: float | None) -> str:
    if age_val is None or not np.isfinite(age_val):
        return "missing_age"
    if age_val < 23.0:
        return "lt_23"
    if age_val < 27.0:
        return "23_to_27"
    if age_val < 31.0:
        return "27_to_31"
    return "ge_31"


def _fga_band(fga36: float | None) -> str:
    if fga36 is None or not np.isfinite(fga36):
        return "missing"
    if fga36 < 8.0:
        return "lt_8"
    if fga36 < 16.0:
        return "8_to_16"
    return "ge_16"


def run_external_diagnostics(
    data: Path,
    output: Path,
    manifest_path: Path = CANDIDATE_MANIFEST,
    manifest_pin: str = CANDIDATE_MANIFEST_PIN,
) -> tuple[str, dict[str, Any]]:
    """Verify frozen #226 manifest first, then run #227 post-freeze EPM diagnostics."""
    if output.exists():
        raise FileExistsError(output)
    # ADR-0001 strict one-way barrier: verify frozen #226 candidate manifest BEFORE reading EPM
    checked_file(manifest_path, manifest_pin)
    manifest = read_json(manifest_path)
    if manifest.get("candidate_id") != "ei-v1-daily-r1pp-frozen":
        raise ValueError("unexpected candidate_id for #227 post-freeze diagnostic")

    raw = data / "raw"
    processed = data / "processed"
    ei_snapshots, ei_inputs = load_ei(processed)
    ages = load_pinned_age_records(processed / "player-age-v2-2026-11-29")

    # Pre-cutoff 2024-25 box appearances for FGA/36 role bands
    reg = read_json(checked_file(REGISTRATION, REGISTRATION_PIN))
    pin24 = reg["box"]["2024"]
    box24_dir = raw / SEASON_PINS[2024].label / str(pin24["snapshot"])
    with duckdb.connect() as db:
        apps24, _ = load_appearances(db, box24_dir, season_start_year=2024, before=date(2025, 7, 1))

    # 1. Primary like-for-like Expected EPM comparison: 2024-25 (game_dt = 2025-06-22 vs BIL 2025-07-01)
    epm24, info24 = load_capture(raw, 2024)
    pin = PINS[2024]
    ei24 = ei_snapshots[(pin.ei_run, pin.ei_as_of)]
    matched_all = sorted(set(ei24) & set(epm24))
    matched_ge1000 = [p for p in matched_all if ei24[p].window_possessions >= 1000.0]
    matched_1000_2999 = [p for p in matched_all if 1000.0 <= ei24[p].window_possessions < 3000.0]
    matched_ge3000 = [p for p in matched_all if ei24[p].window_possessions >= 3000.0]
    matched_cold = [p for p in matched_all if not ei24[p].box_history]

    # Age bands at 2025-07-01 (using #217 pinned birthdates)
    origin24 = datetime.combine(date(2025, 7, 1), time.min, tzinfo=EASTERN)
    age_groups: dict[str, list[int]] = {
        "lt_23": [],
        "23_to_27": [],
        "27_to_31": [],
        "ge_31": [],
        "missing_age": [],
    }
    for p in matched_ge1000:
        try:
            aval: float | None = age_at_origin(ages, p, origin24, strict=False)
        except IdentityError:
            aval = None
        age_groups[_age_band(aval)].append(p)

    # Pre-cutoff FGA/36 role bands on matched_ge1000
    fmat, _ = feature_matrix(completed_history(apps24, date(2025, 7, 1)), matched_ge1000)
    fga_idx = CODES.index("fga_per_36")
    role_groups: dict[str, list[int]] = {"lt_8": [], "8_to_16": [], "ge_16": [], "missing": []}
    for i, p in enumerate(matched_ge1000):
        role_groups[_fga_band(float(fmat[i, fga_idx]))].append(p)

    epm_dt = info24["data_dates"][0] if info24["data_dates"] else "unknown"
    lag_days = (date(2025, 7, 1) - date.fromisoformat(epm_dt)).days if epm_dt != "unknown" else None

    expected_2024_25: dict[str, Any] = {
        "variant": "expected_epm_like_for_like",
        "epm_capture": info24,
        "epm_data_date": epm_dt,
        "bil_as_of": pin.ei_as_of,
        "lag_days": lag_days,
        "alignment_note": "date_offset (9 days post-Finals Game 7; zero NBA games played between 2025-06-22 and 2025-07-01)",
        "missingness": {
            "matched_all": len(matched_all),
            "matched_ge_1000": len(matched_ge1000),
            "epm_only": len(set(epm24) - set(ei24)),
            "bil_only": len(set(ei24) - set(epm24)),
            "epm_dropped_missing": info24["dropped_missing"],
            "epm_multi_stint": info24["multi_stint_players"],
        },
        "primary_ge_1000": _summarize_cohort(matched_ge1000, ei24, epm24, with_ci=True),
        "slices": {
            "all_matched": _summarize_cohort(matched_all, ei24, epm24, with_ci=True),
            "exposure_1000_2999": _summarize_cohort(matched_1000_2999, ei24, epm24),
            "exposure_ge_3000": _summarize_cohort(matched_ge3000, ei24, epm24),
            "cold_no_box_history": _summarize_cohort(matched_cold, ei24, epm24),
            "age_bands_ge_1000": {
                k: _summarize_cohort(v, ei24, epm24) for k, v in age_groups.items()
            },
            "fga_per_36_bands_ge_1000": {
                k: _summarize_cohort(v, ei24, epm24) for k, v in role_groups.items()
            },
        },
    }

    # 2. Separate cross-variant retrospective reference: 2021-24 Season (Actual) EPM
    retro_seasons: dict[str, Any] = {}
    for year in (2021, 2022, 2023):
        epm_y, info_y = load_capture(raw, year)
        p_y = PINS[year]
        ei_y = ei_snapshots[(p_y.ei_run, p_y.ei_as_of)]
        m_y = sorted(p for p in (set(ei_y) & set(epm_y)) if ei_y[p].window_possessions >= 1000.0)
        retro_seasons[str(year)] = {
            "epm_capture": info_y,
            "bil_as_of": p_y.ei_as_of,
            "variant_note": "cross_variant (Season Actual EPM regular-only vs BIL Expected Impact)",
            "epm_only": len(set(epm_y) - set(ei_y)),
            "bil_only": len(set(ei_y) - set(epm_y)),
            "ge_1000": _summarize_cohort(m_y, ei_y, epm_y, with_ci=True),
        }

    payload: dict[str, Any] = {
        "issue": 227,
        "candidate_id": manifest["candidate_id"],
        "candidate_manifest_sha256": manifest_pin,
        "attribution": ATTRIBUTION,
        "adr_0001_notice": "Post-freeze diagnostic only; correlation is not predictive validity.",
        "ei_inputs": ei_inputs,
        "expected_epm_2024_25": expected_2024_25,
        "retrospective_season_epm_2021_24_cross_variant": retro_seasons,
        "game_forecast_head_to_head": {
            "status": "UNAVAILABLE",
            "reason": "Per #225 (epm-benchmark-inventory.md §3), zero permitted contemporaneous pre-tip EPM game-prediction captures exist in BIL.",
        },
    }
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_json(output, payload)
    return sha256_file(output), payload
