"""M11 final ten-arm comparative study (#349): freeze, shared run, analysis and report.

The registered harness (``bil.evaluation.m11_run``) is not edited. ``shared`` runs it on one
reference arm per family: the seven M11 v1 arms plus ``xpm`` (M11a), ``current_pulse`` (M11b)
and ``arc`` (M11c). Each arm keeps the loader and game replacement value of its own frozen
shared run, so every arm reproduces its validation. ``analysis`` adds the registered
head-to-head, regime error-correlation and disagreement statistics and the leak-free
meta-ensemble of ``docs/research/m11-final-plan.md``. ``report`` writes
``docs/research/m11-final-benchmark.json`` with the promotion verdicts of plan section 6.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import subprocess
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import date
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.data.pilot_sources import sha256_file, write_json
from bil.evaluation import m11_inputs, m11_run, m11_v1
from bil.evaluation.m11 import (
    DEV_END,
    ContextHead,
    MinutesView,
    calibrate,
    daily_head,
    development_possessions,
    game_raw,
    mse_decomposition,
    possession_ratings,
)
from bil.evaluation.m11_inputs import (
    BASELINES,
    COHORTS,
    RESEARCH,
    archived_inputs,
    load_rating_adapter,
    load_rows,
    match_games,
    match_possessions,
)
from bil.evaluation.m11_ratings import DailyRatings, HeldRatings
from bil.models.rapm.baseline import BOOTSTRAP_RESAMPLES, BOOTSTRAP_SEED
from bil.models.rapm.multiseason import CONTEXT_COLUMNS, _reindex, paired_delta, week_clusters
from bil.models.spm_build import checked_file, read_json

FloatArray = NDArray[np.float64]
BoolArray = NDArray[np.bool_]
ROOT = RESEARCH.parents[1]
FREEZE = RESEARCH / "m11-final-freeze.json"
PLAN = RESEARCH / "m11-final-plan.md"
REPORT = RESEARCH / "m11-final-benchmark.json"
V1_REPORT = RESEARCH / "m11-v1-benchmark.json"
OUTPUT = Path("data/processed/m11/issue-349-m11-final")
# One registered reference arm per family (plan section 1). Pair signs follow this order.
ARMS = (
    "epm_v2",
    "ei_daily",
    "darko_dpm",
    "lebron",
    "openrapm",
    "pipm_classic",
    "bpm_bpm2",
    "xpm",
    "current_pulse",
    "arc",
)
ALL = (*ARMS, *BASELINES)
V1_ARMS = m11_v1.ARMS
FRONTIER = ("xpm", "current_pulse", "arc")
CANONICAL = ("epm_v2", "pipm_classic", "bpm_bpm2", *FRONTIER)
BASE = ("darko_dpm", "epm_v2")
PATHS = {
    **m11_v1.PATHS,
    "xpm_exports": "processed/xpm-validation-v2/native",
    "pulse_exports": "processed/pulse-validation-v1/native-rebind",
    "arc_exports": "processed/arc_loki/validation-v3/canonical",
    "xpm_shared": "processed/xpm-validation-v2/shared",
    "pulse_shared": "processed/pulse-validation-v1/shared-rebind",
    "arc_shared": "processed/arc_loki/validation-v3/m11_results",
}
FREEZES = {
    **m11_v1.FREEZES,
    "bpm_bpm2": "bpm-freeze-v3.json (exports made under bpm-freeze-v2.json; ADR-0071)",
    "xpm": "xpm-freeze-v2.json",
    "current_pulse": "pulse-freeze-v2.json (exports made under pulse-freeze-v1.json; ADR-0074)",
    "arc": "arc-loki-freeze-v2.json",
}
FREEZE_FILES = {
    "epm_v2": "epm-freeze-v3.json",
    "lebron": "lebron-freeze-v2.json",
    "openrapm": "openrapm-freeze-v3.json",
    "pipm_classic": "pipm-freeze-v1.json",
    "bpm_bpm2": "bpm-freeze-v3.json",
    "xpm": "xpm-freeze-v2.json",
    "current_pulse": "pulse-freeze-v2.json",
    "arc": "arc-loki-freeze-v2.json",
}
# The #349 binding of PULSE (ADR-0072): exports made, and the shared run frozen, under
# pulse-freeze-v1. pulse-freeze-v2 (ADR-0074) is its mechanical rebind and the live freeze.
# A historical replay (``record(data, historical=True)``) binds the archived exports to v1 by
# digest and does not run check_freeze: its freeze_status is the text recorded at the #349
# freeze, copied so the record equals the committed manifest, not re-verified. Live use
# validates v2 with check_freeze.
PULSE_HISTORICAL = {
    "freeze": "pulse-freeze-v1.json",
    "freeze_sha256": "9498f663c8c8afe049d878b4e7bc7336ce1051532e3ec6eba83ea35d59632948",
    "freeze_status": "passes pulse_validation.check_freeze at HEAD",
}
# Documented drift of freezes that are historical at HEAD; anything else refuses the freeze.
XPM_DRIFT = frozenset({"b2b_matched", "code_sha256", "inputs_sha256"})  # ADR-0063, #465
ARC_DRIFT = frozenset(  # #470 housekeeping after the #468 replay at 25eed2c
    {
        "src/bil/models/arc_loki/arc.py",
        "src/bil/models/arc_loki/loki.py",
        "src/bil/models/arc_loki/validation.py",
        "docs/research/arc-loki-methodology.md",
    }
)
EXCLUDED = {
    **m11_v1.EXCLUDED,
    "loki": "does not advance (#349 maintainer note, 2026-12-10); arc is the M11c reference",
    "season_pulse_ahead": "second PULSE estimand; current_pulse is the daily reference arm",
    "xpm, pulse and arc/loki ablation arms": "ablations of their own validations",
}
# Plan section 4 regime constants (Original definitions).
SPECIALIST_MINUTES = 1000.0
SPECIALIST_QUANTILE = 0.9
STARTER_MINUTES = 28.0
STARTER_HEAVY = 8
BENCH_HEAVY = 3
CLUTCH_MARGIN = 5.0
BLOWOUT_MARGIN = 20.0
SEGMENTS = ("rookie", "established", "low_minute", "traded")
REGIMES = ("all", *SEGMENTS, "def_specialist", "starter_heavy", "bench_heavy", "clutch", "blowout")
ROLES = ("total", "offense_only", "defense_only")
TOLERANCE = 1e-9
# Plan section 6: mechanism -> carrying arm, decisive frozen Gold ablation and whether it is a gain.
MECHANISMS: dict[str, dict[str, Any]] = {
    "2pa_luck_adjustment": {
        "arm": "xpm",
        "ablation": "xpm w2-0 (25% vs 0%), possession -0.23 [-0.55, +0.08]",
        "ablation_gain": False,
    },
    "luck_adjusted_targets": {
        "arm": "xpm",
        "ablation": "xpm raw, possession +1.99 [+0.92, +3.07]",
        "ablation_gain": True,
    },
    "future_margin_stack_tuning": {
        "arm": "xpm",
        "ablation": "xpm stack-poss, game +1.24 [+0.27, +2.26]",
        "ablation_gain": True,
    },
    "box_adj_teammate_reallocation": {
        "arm": "openrapm",
        "ablation": "OpenRAPM v3 Box Adj, possession +0.55 [-0.92, +2.04] (full minus ablated)",
        "ablation_gain": False,
    },
    "stint_level_kalman_filter": {
        "arm": "current_pulse",
        "ablation": "PULSE kalman-off, possession +11.33 [+8.87, +13.86]",
        "ablation_gain": True,
    },
    "full_block_covariance": {
        "arm": "current_pulse",
        "ablation": "PULSE kalman-diag, possession -0.14 [-0.69, +0.38]",
        "ablation_gain": False,
    },
    "four_model_gbdt_prior_stack": {
        "arm": "current_pulse",
        "ablation": "PULSE current-ridge-lgbm, possession -0.21 [-0.39, -0.04] (ablation better)",
        "ablation_gain": False,
    },
    "possession_scarcity_action_ev": {
        "arm": "arc",
        "ablation": "arc minus arc_box_reg, calibrated possession +0.65 [-0.83, +2.06]",
        "ablation_gain": False,
    },
}


def _path(data: Path, key: str) -> Path:
    return data / PATHS[key]


# --- freeze manifest ---------------------------------------------------------------------------


def _git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


BOUND_DOCS = (
    "src",
    "docs/research/m11-benchmark-protocol.md",
    "docs/research/m11-context-freeze.json",
    "docs/research/m11-final-plan.md",
)


def _clean_src() -> str:
    if _git("status", "--porcelain", "--", *BOUND_DOCS):
        raise ValueError("Commit the source tree, protocol and plan before freezing or scoring")
    return _git("rev-parse", "HEAD")


def _parquet_config_hash(model: str, path: Path) -> str:
    import duckdb

    with duckdb.connect() as db:
        rows = db.execute(
            "SELECT DISTINCT config_hash FROM read_parquet(?)", [str(path)]
        ).fetchall()
    if len(rows) != 1:
        raise ValueError(f"{model}: expected one config hash, found {rows}")
    return str(rows[0][0])


def file_drift(hashes: Mapping[str, str], root: Path = ROOT) -> list[str]:
    """Paths whose current SHA-256 differs from a freeze's recorded hash (missing counts)."""
    drift = []
    for name, expected in hashes.items():
        path = root / name
        if not path.is_file() or sha256_file(path) != expected:
            drift.append(name)
    return sorted(drift)


def pulse_binding(data: Path, cache: Path, *, historical: bool = False) -> dict[str, Any]:
    """PULSE export binding: live under pulse-freeze-v2, historical under the #349 v1 freeze."""
    if historical:
        digest = sha256_file(RESEARCH / PULSE_HISTORICAL["freeze"])
        if digest != PULSE_HISTORICAL["freeze_sha256"]:
            raise ValueError("pulse-freeze-v1 differs from the M11 final (#349) binding")
        status = PULSE_HISTORICAL["freeze_status"]
    else:
        from bil.models.pulse import validation as pulse_validation

        digest = pulse_validation.check_freeze(data / "processed", cache)
        status = "passes pulse_validation.check_freeze at HEAD"
    exports = _path(data, "pulse_exports")
    return {
        "family": "PULSE current (M11b, #357)",
        "config_hash": _parquet_config_hash("current_pulse", exports / "current_pulse.parquet"),
        **m11_v1._native_export(exports, "current_pulse", digest),
        "freeze_status": status,
    }


def _frontier(data: Path, cache: Path, *, historical: bool = False) -> dict[str, Any]:
    """xPM, PULSE and ARC bindings: exports by hash, freeze status at HEAD by documented drift."""
    from bil.models.xpm import validation as xpm_validation

    processed = data / "processed"
    xpm_frozen = read_json(RESEARCH / "xpm-freeze-v2.json")
    xpm_current = json.loads(json.dumps(xpm_validation.record(processed, cache)))
    xpm_drift = sorted(
        k
        for k in xpm_frozen
        if k not in xpm_validation.IGNORED_IN_CHECK and xpm_frozen[k] != xpm_current.get(k)
    )
    if not set(xpm_drift) <= XPM_DRIFT:
        raise ValueError(f"xpm-freeze-v2 drifted beyond its documented fields: {xpm_drift}")
    xpm_digest = sha256_file(RESEARCH / "xpm-freeze-v2.json")
    xpm_export = m11_v1._native_export(_path(data, "xpm_exports"), "xpm", xpm_digest)

    arc_freeze = read_json(RESEARCH / "arc-loki-freeze-v2.json")
    arc_digest = sha256_file(RESEARCH / "arc-loki-freeze-v2.json")
    arc_drift = file_drift({**arc_freeze["code_sha256"], **arc_freeze["docs_sha256"]})
    if not set(arc_drift) <= ARC_DRIFT:
        raise ValueError(f"arc-loki-freeze-v2 drifted beyond #470: {arc_drift}")
    if read_json(RESEARCH / "arc-loki-validation-v3.json")["freeze_sha256"] != arc_digest:
        raise ValueError("arc-loki-validation-v3 was made under a different freeze")
    arc_shared = read_json(_path(data, "arc_shared") / "manifest.json")
    arc_path = _path(data, "arc_exports") / "arc.parquet"
    checked_file(arc_path, arc_shared["canonical_artifact_hashes"]["arc"])
    if arc_shared["adapter_config_hashes"]["arc"] != arc_digest:
        raise ValueError("arc: the validated run bound a different freeze")

    out: dict[str, Any] = {
        "xpm": {
            "family": "xPM v2 (M11a, #350; outcome-informed after v1)",
            "config_hash": _parquet_config_hash("xpm", _path(data, "xpm_exports") / "xpm.parquet"),
            **xpm_export,
            "game_cold": float(xpm_validation.GAME_COLD),
            "freeze_status": "historical at HEAD (ADR-0063, ADR-0071); provenance verified at "
            "4278667 (#465). Bound here by export hash.",
            "freeze_drift_at_head": xpm_drift,
        },
        "current_pulse": pulse_binding(data, cache, historical=historical),
        "arc": {
            "family": "ARC v2 (M11c, #362; outcome-informed after v1)",
            "config_hash": arc_digest,
            "artifact": str(arc_path),
            "artifact_sha256": arc_shared["canonical_artifact_hashes"]["arc"],
            "validated_run_manifest_sha256": sha256_file(
                _path(data, "arc_shared") / "manifest.json"
            ),
            "freeze_status": "historical at HEAD after #470 housekeeping; replay verified "
            "byte for byte at 25eed2c (#468). Bound here by export hash.",
            "freeze_drift_at_head": arc_drift,
        },
    }
    out["xpm"]["shared_benchmark_sha256"] = sha256_file(
        _path(data, "xpm_shared") / "benchmark.json"
    )
    out["current_pulse"]["shared_benchmark_sha256"] = sha256_file(
        _path(data, "pulse_shared") / "benchmark.json"
    )
    out["arc"]["shared_benchmark_sha256"] = sha256_file(
        _path(data, "arc_shared") / "benchmark.json"
    )
    return out


def record(data: Path, *, historical: bool = False) -> dict[str, Any]:
    """Everything the shared run binds, recomputed from the checked-out freezes and artifacts.

    ``historical`` replays the #349 binding: PULSE exports are checked against the frozen
    pulse-freeze-v1 rather than the live pulse-freeze-v2 (ADR-0074).
    """
    from bil.models.bpm import validation as bpm_validation
    from bil.models.epm import v2_outer, v2_validate
    from bil.models.lebron import validation as lebron
    from bil.models.pipm import validation as pipm_validation

    cache = _path(data, "cache")
    receipt = m11_inputs.verify_cache(cache, required={"outer", "development", "lebron"})
    bpm_v3 = bpm_validation.check_freeze(_path(data, "bpm_build"), _path(data, "pipm_build"), cache)
    bpm_v2 = sha256_file(RESEARCH / "bpm-freeze-v2.json")
    bpm_record = read_json(bpm_validation.FREEZE)
    if "bpm-freeze-v2" not in bpm_record.get("mechanical_rebind", ""):
        raise ValueError("bpm-freeze-v3 is no longer the mechanical rebind of bpm-freeze-v2")
    pipm_frozen = read_json(RESEARCH / "pipm-freeze-v1.json")
    pipm_current = json.loads(json.dumps(pipm_validation.record(_path(data, "pipm_build"), cache)))
    pipm_drift = m11_v1.pipm_harness_drift(pipm_frozen, pipm_current)
    pipm_digest = sha256_file(RESEARCH / "pipm-freeze-v1.json")
    epm = v2_outer.check_freeze()
    epm_exports = _path(data, "epm_exports")
    epm_index = v2_validate.verify_exports(epm_exports)
    epm_config = v2_validate.canonical(epm_exports)["epm_v2"][1]
    if epm_config != epm["configuration_sha256"]:
        raise ValueError("epm_v2 export config hash differs from the freeze")
    if epm_index != read_json(RESEARCH / "epm-validation-v2.json")["exports"]["index"]:
        raise ValueError("epm_v2 exports differ from the #438 validated exports")
    lebron.check_freeze(read_json(RESEARCH / "lebron-freeze-v2.json"))
    checked_file(data / "processed" / lebron.DARKO_ARCHIVE, lebron.DARKO_ARCHIVE_SHA256)
    openrapm_release = read_json(RESEARCH / "openrapm-validation-v3-results.json")
    if openrapm_release["freeze_sha256"] != sha256_file(RESEARCH / "openrapm-freeze-v3.json"):
        raise ValueError("OpenRAPM release/freeze mismatch")
    checked_file(_path(data, "baseline"), openrapm_release["baseline_export"])
    cold = {
        "pipm_classic": [float(x) for x in pipm_frozen["predictor"]["cold_prior"]],
        "bpm_bpm2": [float(x) for x in bpm_record["predictor"]["cold_prior"]],
    }
    v1 = read_json(m11_v1.FREEZE)["models"]
    models: dict[str, Any] = {
        name: {k: v1[name][k] for k in ("family", "source", "config_hash")}
        for name in ("ei_daily", "darko_dpm", "lebron")
    }
    models["openrapm"] = {
        "family": "OpenRAPM v3",
        "source": "processed/openrapm/v3/asof/<season>/ratings.parquet",
        "config_hash": sha256_file(RESEARCH / "openrapm-freeze-v3.json"),
        "release_sha256": sha256_file(RESEARCH / "openrapm-validation-v3-results.json"),
        "partitions_sha256": {
            k: v["ratings_sha256"]
            for k, v in openrapm_release["health"]["partitions"].items()
            if k.startswith("asof/")
        },
    }
    models["epm_v2"] = {
        "family": "EPM v2 (#438)",
        "config_hash": epm_config,
        "artifact": str(epm_exports / "epm_v2.parquet"),
        "artifact_sha256": epm_index["files"]["epm_v2.parquet"],
        "heads_sha256": epm_index["files"]["heads.parquet"],
        "exports_index_sha256": sha256_file(epm_exports / "index.json"),
        "loader": "bil.models.epm.v2_validate.native_heads: native head and #218 cold proxy",
    }
    models["pipm_classic"] = {
        "family": "PIPM classic (#332)",
        "config_hash": pipm_digest,
        **m11_v1._native_export(_path(data, "pipm_exports"), "pipm_classic", pipm_digest),
        "cold_prior": cold["pipm_classic"],
        "freeze_status": "historical for the M11 harness only (ADR-0058)",
        "freeze_drift_at_head": pipm_drift,
    }
    models["bpm_bpm2"] = {
        "family": "BPM 2.0 (#338)",
        "config_hash": bpm_v2,
        **m11_v1._native_export(_path(data, "bpm_exports"), "bpm_bpm2", bpm_v2),
        "cold_prior": cold["bpm_bpm2"],
        "freeze_status": "bpm-freeze-v3 passes check_freeze at HEAD; it is the mechanical "
        "rebind of bpm-freeze-v2, under which these exports were made (ADR-0071)",
        "binding_freeze_sha256": bpm_v3,
    }
    models.update(_frontier(data, cache, historical=historical))
    for name in ("pipm_classic", "bpm_bpm2"):
        if (
            _parquet_config_hash(name, Path(models[name]["artifact"]))
            != models[name]["config_hash"]
        ):
            raise ValueError(f"{name}: parquet config hash differs from the binding")
    for name, entry in models.items():
        entry["freeze"] = FREEZES[name]
        if name in FREEZE_FILES:
            entry["freeze_sha256"] = sha256_file(RESEARCH / FREEZE_FILES[name])
        if "artifact" in entry:
            entry["artifact"] = str(Path(entry["artifact"]).relative_to(data))
    if historical:
        models["current_pulse"]["freeze"] = PULSE_HISTORICAL["freeze"]
        models["current_pulse"]["freeze_sha256"] = PULSE_HISTORICAL["freeze_sha256"]
    return {
        "version": "m11-final-freeze",
        "issue": 349,
        "evidence": "Experimental. Gold 2023-25 previously inspected; Silver 2025-26 "
        "development-exposed (ADR-0051). No untouched cohort is admitted.",
        "plan_sha256": sha256_file(PLAN),
        "decisions": {
            "primary_possession_view": "context_matched (ADR-0058, ADR-0065)",
            "co_reported": "var_mse with mean_error and bias_sq; context_calibrated; team-game "
            "margin RMSE, log loss and calibration; stability; next-season RAPM",
            "arms": "one reference arm per family (ADR-0065), plus xpm, current_pulse and arc",
            "game_replacement": "each arm's value from its own frozen shared run",
            "analysis": "plan sections 3-6: head-to-head, regimes, meta-ensemble, promotion",
            "references": "every arm is a paired reference (head-to-head)",
        },
        "arms": list(ARMS),
        "base_references": list(BASE),
        "baselines": list(BASELINES),
        "models": {name: models[name] for name in ARMS},
        "game_replacement_total": {
            **read_json(m11_v1.FREEZE)["game_replacement_total"],
            "pipm_classic": sum(cold["pipm_classic"]),
            "bpm_bpm2": sum(cold["bpm_bpm2"]),
            "xpm": models["xpm"]["game_cold"],
            "current_pulse": 0.0,
            "arc": 0.0,
        },
        "excluded": EXCLUDED,
        "paths": PATHS,
        "rating_cache": {
            "receipt_sha256": sha256_file(cache / "rating-cache.json"),
            "replay_duckdb_sha256": receipt["ratings_sha256"],
        },
        "baseline_sha256": openrapm_release["baseline_export"],
        "parity_and_config_inputs_sha256": {
            name: sha256_file(RESEARCH / name)
            for name in (
                "expected-impact-outer-addendum.md",
                "lebron-validation-v2.json",
                "openrapm-validation-v3-results.json",
                "epm-validation-v2.json",
                "m11-v1-benchmark.json",
                "xpm-validation-v2.json",
                "pulse-validation-v1.json",
                "arc-loki-validation-v3.json",
            )
        },
        "m96_archive": read_json(m11_v1.FREEZE)["m96_archive"],
        "protocol_sha256": sha256_file(m11_run.PROTOCOL),
        "context_sha256": sha256_file(m11_run.CONTEXT_FREEZE),
        "cohorts": {label: [list(s), e] for label, (s, e) in COHORTS.items()},
        "playoffs": "each cohort's playoffs, ratings held at the last regular-season game "
        "date's pregame checkpoint",
        "unadmitted": {
            "silver_preliminary_2026_27": "no cohort pin and no 2026-27 daily exports",
            "future_untouched": "awaiting an authorized cohort pin (M12, #48)",
        },
        "regimes": {
            "specialist_minutes": SPECIALIST_MINUTES,
            "specialist_quantile": SPECIALIST_QUANTILE,
            "starter_minutes": STARTER_MINUTES,
            "starter_heavy_min_players": STARTER_HEAVY,
            "bench_heavy_max_players": BENCH_HEAVY,
            "clutch_margin": CLUTCH_MARGIN,
            "blowout_margin": BLOWOUT_MARGIN,
        },
        "mechanisms": MECHANISMS,
        "amendments": [
            "r2 (before any analysis output): the first freeze (d11d4f2, code 6eb2781) ran the "
            "shared scorer, which reproduced every arm's own record exactly, but `analysis` "
            "stopped at its first step because ContextHead.offset refuses the head's own fit "
            "set. The development target now applies the frozen gamma directly, as "
            "m11.development_intercepts does. No analysis statistic had been computed; the "
            "shared run was repeated under this freeze."
        ],
        "bootstrap": {"resamples": BOOTSTRAP_RESAMPLES, "seed": BOOTSTRAP_SEED},
        "clusters": {"game": "game_id", "week": "ISO calendar week of the game date"},
    }


def freeze(data: Path) -> None:
    commit = _clean_src()
    write_json(FREEZE, {"code_commit": commit, **record(data)})


def check(data: Path) -> dict[str, Any]:
    """The committed freeze manifest, refusing if code, protocol, plan or any binding moved."""
    head = _clean_src()
    committed = subprocess.check_output(
        ["git", "show", f"HEAD:{FREEZE.relative_to(ROOT)}"], cwd=ROOT
    )
    if committed != FREEZE.read_bytes():
        raise ValueError("Commit the M11 final freeze manifest before scoring")
    frozen: dict[str, Any] = json.loads(committed)
    moved = _git("diff", "--name-only", frozen["code_commit"], head, "--", *BOUND_DOCS)
    if moved:
        raise ValueError(f"Code changed since the freeze commit: {moved}")
    current = json.loads(json.dumps(record(data)))
    changed = [key for key in current if frozen.get(key) != current[key]]
    if changed:
        raise ValueError(f"Bindings differ from the freeze manifest: {changed}")
    return frozen


# --- loaders -----------------------------------------------------------------------------------


def with_cold(
    ratings: DailyRatings, cold: tuple[float, float] | None, game_cold: float | None
) -> DailyRatings:
    """Attach a frozen native cold split and/or game replacement value to every snapshot."""
    days = {
        key: dataclasses.replace(
            s,
            cold=s.cold if cold is None else cold,
            game_cold=s.game_cold if game_cold is None else game_cold,
        )
        for key, s in ratings.days.items()
    }
    return dataclasses.replace(ratings, days=days)


@contextmanager
def frozen_values(
    cold: Mapping[str, tuple[float, float]], game_cold: Mapping[str, float]
) -> Iterator[None]:
    """Wrap M11's canonical loader with each arm's frozen values; widen references to all."""
    loader = getattr(m11_inputs, "canonical_parquet")  # noqa: B009
    references = m11_run.REFERENCES

    def wrapped(model: str, config_hash: str, path: Path) -> DailyRatings:
        ratings: DailyRatings = loader(model, config_hash, path)
        if model in cold or model in game_cold:
            return with_cold(ratings, cold.get(model), game_cold.get(model))
        return ratings

    setattr(m11_inputs, "canonical_parquet", wrapped)  # noqa: B010
    setattr(m11_run, "REFERENCES", ALL)  # noqa: B010
    try:
        yield
    finally:
        setattr(m11_inputs, "canonical_parquet", loader)  # noqa: B010
        setattr(m11_run, "REFERENCES", references)  # noqa: B010


@contextmanager
def loaders(data: Path, frozen: Mapping[str, Any]) -> Iterator[None]:
    from bil.models.epm.v2_validate import native_heads

    models = frozen["models"]
    cold = {
        name: (float(models[name]["cold_prior"][0]), float(models[name]["cold_prior"][1]))
        for name in ARMS
        if "cold_prior" in models[name]
    }
    game = {name: float(models[name]["game_cold"]) for name in ARMS if "game_cold" in models[name]}
    with native_heads(_path(data, "epm_exports")), frozen_values(cold, game):
        yield


def canonical(data: Path, frozen: Mapping[str, Any]) -> dict[str, tuple[Path, str]]:
    return {
        name: (data / frozen["models"][name]["artifact"], frozen["models"][name]["config_hash"])
        for name in CANONICAL
    }


def shared(data: Path, output: Path) -> None:
    frozen = check(data)
    with loaders(data, frozen):
        m11_run.run(
            data,
            _path(data, "cache"),
            _path(data, "baseline"),
            output,
            canonical=canonical(data, frozen),
        )
    write_json(
        output / "m11-final-binding.json",
        {"freeze_sha256": sha256_file(FREEZE), "code_commit": frozen["code_commit"]},
    )


# --- statistics (plan sections 3-5) ------------------------------------------------------------


def pairs(names: Sequence[str]) -> list[tuple[str, str]]:
    """Unordered head-to-head pairs in registered order."""
    return list(combinations(names, 2))


def head_to_head(
    y: FloatArray,
    predictions: Mapping[str, FloatArray],
    clusters: Mapping[str, NDArray[np.int64]],
) -> dict[str, Any]:
    return {
        f"{a}_minus_{b}": {
            "mse": paired_delta(y, predictions[a], predictions[b], dict(clusters)),
            "var_mse": m11_v1.paired_var_delta(y, predictions[a], predictions[b], clusters),
        }
        for a, b in pairs([n for n in ALL if n in predictions])
    }


def blend_slope(
    y: FloatArray,
    model: FloatArray,
    reference: FloatArray,
    cluster: NDArray[np.int64],
    *,
    resamples: int = BOOTSTRAP_RESAMPLES,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Least-squares slope of ``y - midpoint`` on the half-disagreement ``(model - reference)/2``.

    +1 means the model alone is right, -1 the reference alone, 0 an even blend. The implied
    optimal weight on the model is ``(1 + slope) / 2``. Outer-sample diagnostic only.
    """
    half = (model - reference) / 2
    residual = y - (model + reference) / 2
    index = _reindex(cluster)
    size = int(np.max(index)) + 1
    cross = np.bincount(index, weights=half * residual, minlength=size)
    square = np.bincount(index, weights=half * half, minlength=size)
    if square.sum() <= 0:
        return {"slope": None, "weight_on_model": None, "ci95_game": None}
    slope = float(cross.sum() / square.sum())
    pick = np.random.default_rng(seed).integers(0, size, size=(resamples, size))
    values = cross[pick].sum(axis=1) / np.maximum(square[pick].sum(axis=1), 1e-300)
    low, high = np.percentile(values, [2.5, 97.5])
    return {
        "slope": slope,
        "weight_on_model": (1 + slope) / 2,
        "ci95_game": [float(low), float(high)],
    }


def correlation_matrix(values: Mapping[str, FloatArray]) -> dict[str, dict[str, float | None]]:
    """Pearson correlations; None where either series is constant."""
    names = list(values)
    out: dict[str, dict[str, float | None]] = {a: {} for a in names}
    for a in names:
        for b in names:
            x, z = values[a], values[b]
            if np.std(x) == 0 or np.std(z) == 0:
                out[a][b] = None
            else:
                out[a][b] = float(np.corrcoef(x, z)[0, 1])
    return out


def ensembles() -> dict[str, tuple[str, ...]]:
    """Plan section 5's registered member sets."""
    out: dict[str, tuple[str, ...]] = {f"single:{n}": (n,) for n in ARMS}
    out["base"] = BASE
    out |= {f"base+{n}": (*BASE, n) for n in ARMS if n not in BASE}
    out["all"] = ARMS
    out |= {f"all-{n}": tuple(a for a in ARMS if a != n) for n in ARMS}
    return out


def _columns(
    features: Mapping[str, Sequence[FloatArray]], members: Sequence[str]
) -> list[FloatArray]:
    return [column for name in members for column in features[name]]


def fit_weights(columns: Sequence[FloatArray], target: FloatArray) -> FloatArray:
    """Unit-weight OLS of ``target`` on an intercept plus ``columns``."""
    design = np.column_stack([np.ones(target.size), *columns])
    coef, *_ = np.linalg.lstsq(design, target, rcond=None)
    return np.asarray(coef, dtype=np.float64)


def apply_weights(coef: FloatArray, columns: Sequence[FloatArray]) -> FloatArray:
    if coef.size != len(columns) + 1:
        raise ValueError("Ensemble weights and columns differ in length")
    out = np.full(columns[0].shape, float(coef[0]))
    for weight, column in zip(coef[1:], columns, strict=True):
        out += weight * column
    return out


def ensemble_tests(
    y: FloatArray,
    predictions: Mapping[str, FloatArray],
    clusters: Mapping[str, NDArray[np.int64]],
    *,
    var_mse: bool = True,
) -> dict[str, Any]:
    """Increment (base+X - base), unique (all - all-X) and gain (all - base) paired tests."""

    def test(a: str, b: str) -> dict[str, Any]:
        out = {"mse": paired_delta(y, predictions[a], predictions[b], dict(clusters))}
        if var_mse:
            out["var_mse"] = m11_v1.paired_var_delta(y, predictions[a], predictions[b], clusters)
        return out

    return {
        "increment": {n: test(f"base+{n}", "base") for n in ARMS if n not in BASE},
        "unique": {n: test("all", f"all-{n}") for n in ARMS},
        "gain": test("all", "base"),
    }


def prior_profiles(logs: Mapping[int, Sequence[Any]], season: int) -> tuple[set[int], set[int]]:
    """Starter-grade players and defensive specialists from one regular season's box logs."""
    minutes: dict[int, float] = {}
    games: dict[int, int] = {}
    stocks: dict[int, float] = {}
    for row in logs.get(season, ()):
        if row.season_type != "regular" or row.minutes_ms <= 0:
            continue
        player = int(row.player_id)
        minutes[player] = minutes.get(player, 0.0) + row.minutes_ms / 60_000
        games[player] = games.get(player, 0) + 1
        stocks[player] = stocks.get(player, 0.0) + (row.stl or 0) + (row.blk or 0)
    starters = {p for p, m in minutes.items() if m / games[p] >= STARTER_MINUTES}
    eligible = {p: 36 * stocks[p] / m for p, m in minutes.items() if m >= SPECIALIST_MINUTES}
    if not eligible:
        return starters, set()
    cut = float(np.quantile(list(eligible.values()), SPECIALIST_QUANTILE))
    return starters, {p for p, rate in eligible.items() if rate >= cut}


def lineup_regimes(
    season: NDArray[np.int64],
    offense: NDArray[np.int64],
    defense: NDArray[np.int64],
    context: FloatArray,
    logs: Mapping[int, Sequence[Any]],
) -> dict[str, BoolArray]:
    """Plan section 4's Original regime masks (prior-season box logs and context columns only)."""
    column = {name: i for i, name in enumerate(CONTEXT_COLUMNS)}
    specialist = np.zeros(season.size, dtype=bool)
    starters_on = np.zeros(season.size, dtype=np.int64)
    for year in np.unique(season):
        at = season == year
        starters, specialists = prior_profiles(logs, int(year) - 1)
        starter_ids = list(starters)
        starters_on[at] = np.isin(offense[at], starter_ids).sum(axis=1) + np.isin(
            defense[at], starter_ids
        ).sum(axis=1)
        specialist[at] = np.isin(defense[at], list(specialists)).any(axis=1)
    margin = np.abs(context[:, column["margin_clipped"]])
    late = (context[:, column["period_4"]] > 0) | (context[:, column["overtime"]] > 0)
    return {
        "def_specialist": specialist,
        "starter_heavy": starters_on >= STARTER_HEAVY,
        "bench_heavy": starters_on <= BENCH_HEAVY,
        "clutch": late & (context[:, column["final_two_minutes"]] > 0) & (margin <= CLUTCH_MARGIN),
        "blowout": margin >= BLOWOUT_MARGIN,
    }


def regime_block(
    y: FloatArray,
    cluster: NDArray[np.int64],
    predictions: Mapping[str, Mapping[str, FloatArray]],
) -> dict[str, Any]:
    """Per role: MSE decomposition per arm, and paired/disagreement statistics vs each base."""
    out: dict[str, Any] = {"possessions": int(y.size), "games": int(np.unique(cluster).size)}
    for role, preds in predictions.items():
        entry: dict[str, Any] = {
            "mse": {n: float(np.mean((y - p) ** 2)) for n, p in preds.items()},
            "decomposition": {n: mse_decomposition(y, p) for n, p in preds.items()},
            "versus": {},
        }
        for ref in BASE:
            entry["versus"][ref] = {
                n: {
                    "mse": paired_delta(y, p, preds[ref], {"game": cluster}),
                    "var_mse": m11_v1.paired_var_delta(y, p, preds[ref], {"game": cluster}),
                    "signal_correlation": float(np.corrcoef(p, preds[ref])[0, 1]),
                    "rms_disagreement": float(np.sqrt(np.mean((p - preds[ref]) ** 2))),
                    "blend": blend_slope(y, p, preds[ref], cluster),
                }
                for n, p in preds.items()
                if n != ref and n in ARMS
            }
        out[role] = entry
    return out


# --- analysis ----------------------------------------------------------------------------------


def _reproduce(observed: float, published: float, what: str) -> float:
    gap = abs(observed - published)
    if gap > TOLERANCE:
        raise ValueError(f"{what}: {observed} does not reproduce {published} (gap {gap})")
    return gap


def analysis(data: Path, benchmark: Path, output: Path) -> None:
    from bil.models.darko import validation as darko
    from bil.models.expected_impact_outer import ADDENDUM, parse_config
    from bil.models.refresh_cadence import _published_games
    from bil.models.team_outcomes import BoxIndex

    frozen = check(data)
    binding = read_json(benchmark / "m11-final-binding.json")
    if binding["freeze_sha256"] != sha256_file(FREEZE):
        raise ValueError("The benchmark was run under a different freeze manifest")
    bench = read_json(benchmark / "benchmark.json")["cohorts"]
    manifest = read_json(benchmark / "manifest.json")
    intercepts = manifest["development_intercepts"]
    heads = manifest["heads"]
    context = read_json(m11_run.CONTEXT_FREEZE)
    head = ContextHead(
        context["level"], np.asarray(context["gamma"]), date.fromisoformat(context["fit_through"])
    )
    _, captures = archived_inputs(data, _path(data, "baseline"))
    logs, games = darko._load_all_logs_and_games(data / "raw", parse_config(ADDENDUM.read_text()))
    index = BoxIndex.build(logs)
    published, _ = _published_games(data / "processed")
    pace = float(published["pace"])
    team = published["selected_team_config"]
    sources = canonical(data, frozen)
    replay = _path(data, "cache") / "replay.duckdb"

    def adapters(seasons: Sequence[int]) -> dict[str, Any]:
        with loaders(data, frozen):
            return {
                n: load_rating_adapter(n, data, replay, seasons, canonical=sources.get(n))
                for n in ARMS
            }

    gaps: dict[str, float] = {}
    sets = ensembles()

    # Development: the shared head's fit set and M11's walk-forward calibration games.
    dev_adapters = adapters(m11_run.DEV_YEARS)
    with TemporaryDirectory(prefix="m11-final-dev-") as tmp:
        dev_rows = load_rows(data / "processed", m11_run.DEV_YEARS, Path(tmp))
    dev_selected = development_possessions(dev_rows)
    if dev_selected.size != manifest["development_possessions"]:
        raise ValueError("Development possessions differ from the shared run")
    # ContextHead.offset refuses its own fit set by design; apply the frozen gamma directly, as
    # m11.development_intercepts does.
    if head.fit_through >= DEV_END:
        raise ValueError("The context head must be fit before 2023-07-01")
    target = dev_rows.y[dev_selected] - head.level - dev_rows.context[dev_selected] @ head.gamma
    dev_features: dict[str, tuple[FloatArray, FloatArray]] = {}
    for name, adapter in dev_adapters.items():
        pred = possession_ratings(dev_rows, dev_selected, adapter)
        dev_features[name] = (pred.offense_signal, pred.defense_signal)
        alpha = float(np.mean(target - pred.signal))
        gaps[f"development_intercept:{name}"] = _reproduce(
            alpha, intercepts[name], f"{name} development intercept"
        )
    poss_weights = {k: fit_weights(_columns(dev_features, m), target) for k, m in sets.items()}
    dev_mse = {
        k: float(np.mean((target - apply_weights(w, _columns(dev_features, sets[k]))) ** 2))
        for k, w in poss_weights.items()
    }
    del dev_rows, dev_features, target
    dev_games = sorted(
        (
            g
            for g in games
            if g.season in m11_run.DEV_YEARS
            and not g.playoff
            and g.home is not None
            and g.away is not None
            and g.margin is not None
        ),
        key=lambda g: (g.day, g.game_id),
    )
    if len(dev_games) != manifest["calibration_games"]:
        raise ValueError("Development games differ from the shared run")
    dev_margin = np.asarray([g.margin for g in dev_games], dtype=np.float64)
    dev_raw: dict[str, tuple[FloatArray]] = {}
    for name, adapter in dev_adapters.items():
        raw, _ = game_raw(dev_games, index, adapter, pace, view="projected")
        dev_raw[name] = (raw,)
        refit = daily_head(dev_games, raw)
        for key in ("a", "b", "sigma"):
            gaps[f"projected_head:{name}:{key}"] = _reproduce(
                refit[key], heads["projected"][name][key], f"{name} projected head {key}"
            )
    game_weights = {k: fit_weights(_columns(dev_raw, m), dev_margin) for k, m in sets.items()}
    dev_game_mse = {
        k: float(np.mean((dev_margin - apply_weights(w, _columns(dev_raw, sets[k]))) ** 2))
        for k, w in game_weights.items()
    }
    del dev_adapters, dev_raw
    print("analysis development", flush=True)

    cohorts: dict[str, Any] = {}
    for label, (seasons, _) in COHORTS.items():
        with TemporaryDirectory(prefix="m11-final-rows-") as tmp:
            rows = load_rows(data / "processed", seasons, Path(tmp))
        selected = match_possessions(rows, captures[label])
        actual_games = match_games(games, captures[label], seasons)
        checkpoints = {s: max(g.day for g in actual_games if g.season == s) for s in seasons}
        playoff = np.flatnonzero(rows.playoff)
        playoff_games = [
            g
            for g in games
            if g.season in seasons and g.playoff and g.home is not None and g.away is not None
        ]
        arms = adapters(seasons)
        cuts: dict[str, Any] = {"regular": (selected, actual_games, None)}
        if playoff.size and playoff_games:
            cuts["playoffs"] = (playoff, playoff_games, checkpoints)
        for cut, (keys, cut_games, held) in cuts.items():
            key = label if cut == "regular" else f"{label}_playoffs"
            raw_team = m11_run.team_raw(
                cut_games, games, team["half_life"], team["ridge"], checkpoints=held
            )
            by_game = {g.game_id: x for g, x in zip(cut_games, raw_team, strict=True)}
            team_signal = np.array([by_game.get(rows.game_ids[i], 0.0) for i in rows.game[keys]])
            offense: dict[str, FloatArray] = {
                "team_daily": team_signal * rows.context[keys, 0] * 50 / pace,
                "hca": np.zeros(keys.size),
            }
            defense: dict[str, FloatArray] = {n: np.zeros(keys.size) for n in BASELINES}
            for name, adapter in arms.items():
                source = adapter if held is None else HeldRatings(adapter, held)
                pred = possession_ratings(rows, keys, source)
                offense[name], defense[name] = pred.offense_signal, pred.defense_signal
            y = rows.y[keys]
            game_cluster = rows.game[keys]
            clusters = {"game": game_cluster, "week": week_clusters(rows.day[keys])}
            base = head.level + head.offset(rows, keys)
            matched = {n: base + offense[n] + defense[n] for n in ALL}
            calibrated = {n: matched[n] + intercepts[n] for n in ALL}
            views = bench[key]["possessions"]
            for n in ALL:
                gaps[f"{key}:context_matched:{n}"] = _reproduce(
                    float(np.mean((y - matched[n]) ** 2)),
                    views["context_matched"]["mse"][n],
                    f"{key} {n} matched",
                )
                gaps[f"{key}:context_calibrated:{n}"] = _reproduce(
                    float(np.mean((y - calibrated[n]) ** 2)),
                    views["context_calibrated"]["mse"][n],
                    f"{key} {n} calibrated",
                )
            roles = {
                "total": {n: matched[n] for n in ARMS},
                "offense_only": {n: base + offense[n] for n in ARMS},
                "defense_only": {n: base + defense[n] for n in ARMS},
            }
            masks: dict[str, BoolArray] = {"all": np.ones(keys.size, dtype=bool)}
            if cut == "regular":
                segments = m11_run._segments(
                    rows.season[keys], rows.day[keys], rows.offense[keys], rows.defense[keys], index
                )
                masks |= {s: segments[s] for s in SEGMENTS}
                masks |= lineup_regimes(
                    rows.season[keys],
                    rows.offense[keys],
                    rows.defense[keys],
                    rows.context[keys],
                    logs,
                )
            regimes = {
                regime: regime_block(
                    y[mask],
                    game_cluster[mask],
                    {r: {n: p[mask] for n, p in preds.items()} for r, preds in roles.items()},
                )
                for regime, mask in masks.items()
                if mask.any()
            }
            columns = {n: (offense[n], defense[n]) for n in ARMS}
            stacked = {k: base + apply_weights(w, _columns(columns, sets[k])) for k, w in
                       poss_weights.items()}  # fmt: skip
            entry: dict[str, Any] = {
                "possessions": int(y.size),
                "head_to_head": {
                    "context_matched": head_to_head(y, matched, clusters),
                    "context_calibrated": head_to_head(y, calibrated, clusters),
                },
                "signal_correlation": {
                    "total": correlation_matrix({n: offense[n] + defense[n] for n in ARMS}),
                    "offense": correlation_matrix({n: offense[n] for n in ARMS}),
                    "defense": correlation_matrix({n: defense[n] for n in ARMS}),
                },
                "regimes": regimes,
                "ensembles": {
                    "scores": {
                        k: mse_decomposition(y, p) | {"mse": float(np.mean((y - p) ** 2))}
                        for k, p in stacked.items()
                    },  # fmt: skip
                    "tests": ensemble_tests(y, stacked, clusters),
                },
            }
            if cut == "regular":
                entry["games"] = _games(
                    cut_games, arms, index, pace, heads, bench[key]["games"], gaps, key,
                    game_weights, sets,
                )  # fmt: skip
            cohorts[key] = entry
            print(f"analysis {key}", flush=True)
        del rows
    write_json(
        output,
        {
            "freeze_sha256": sha256_file(FREEZE),
            "benchmark_sha256": sha256_file(benchmark / "benchmark.json"),
            "reproduction_max_gap": max(gaps.values()),
            "reproduction_checks": len(gaps),
            "development": {
                "possessions": int(manifest["development_possessions"]),
                "games": int(manifest["calibration_games"]),
                "possession_weights": {k: w.tolist() for k, w in poss_weights.items()},
                "possession_mse": dev_mse,
                "game_weights": {k: w.tolist() for k, w in game_weights.items()},
                "game_margin_mse": dev_game_mse,
                "members": {k: list(m) for k, m in sets.items()},
                "columns": "possessions: intercept, then offense and defense signal per member; "
                "games: intercept, then raw projected margin per member",
            },
            "cohorts": cohorts,
        },
    )


def _games(
    cut_games: Sequence[Any],
    arms: Mapping[str, Any],
    index: Any,
    pace: float,
    heads: Mapping[str, Any],
    published: Mapping[str, Any],
    gaps: dict[str, float],
    key: str,
    game_weights: Mapping[str, FloatArray],
    sets: Mapping[str, Sequence[str]],
) -> dict[str, Any]:
    margin = np.asarray([g.margin for g in cut_games], dtype=np.float64)
    clusters = {
        "game": np.arange(margin.size, dtype=np.int64),
        "week": week_clusters(np.asarray([g.day.toordinal() for g in cut_games], dtype=np.int64)),
    }
    out: dict[str, Any] = {"games": int(margin.size)}
    raws: dict[str, tuple[FloatArray]] = {}
    slots: tuple[MinutesView, ...] = ("projected", "actual")
    for slot in slots:
        predictions = {}
        for name, adapter in arms.items():
            raw, _ = game_raw(cut_games, index, adapter, pace, view=slot)
            if slot == "projected":
                raws[name] = (raw,)
            predictions[name] = calibrate(raw, heads[slot][name])[0]
            rmse = float(np.sqrt(np.mean((margin - predictions[name]) ** 2)))
            gaps[f"{key}:{slot}:{name}"] = _reproduce(
                rmse, published[slot]["arms"][name]["margin_rmse"], f"{key} {name} {slot} RMSE"
            )
        out[slot] = {
            "error_correlation": correlation_matrix(
                {n: margin - p for n, p in predictions.items()}
            ),
            "prediction_correlation": correlation_matrix(predictions),
        }
    stacked = {k: apply_weights(w, _columns(raws, sets[k])) for k, w in game_weights.items()}
    out["ensembles"] = {
        "scores": {
            k: {"margin_mse": float(np.mean((margin - p) ** 2))} for k, p in stacked.items()
        },
        "tests": ensemble_tests(margin, stacked, clusters, var_mse=False),
    }
    return out


# --- reproduction against each arm's own record ------------------------------------------------


def reproduction(data: Path, bench: Mapping[str, Any]) -> dict[str, Any]:
    """Each arm's shared-view numbers must equal its own frozen run (plan section 2)."""
    v1 = read_json(V1_REPORT)["results"]["cohorts"]
    own = {
        "xpm": read_json(_path(data, "xpm_shared") / "benchmark.json")["cohorts"],
        "current_pulse": read_json(_path(data, "pulse_shared") / "benchmark.json")["cohorts"],
        "arc": read_json(_path(data, "arc_shared") / "benchmark.json")["cohorts"],
    }
    gaps: dict[str, float] = {}
    for label, block in bench.items():
        for name in ARMS:
            source = v1[label] if name in V1_ARMS else own[name][label]
            for view in ("context_matched", "context_calibrated", "context_free"):
                gaps[f"{label}:{view}:{name}"] = _reproduce(
                    block["possessions"][view]["mse"][name],
                    source["possessions"][view]["mse"][name],
                    f"{label} {view} {name}",
                )
            for slot in m11_run.SLOTS:
                for measure in ("margin_rmse", "log_loss"):
                    gaps[f"{label}:{slot}:{measure}:{name}"] = _reproduce(
                        block["games"][slot]["arms"][name][measure],
                        source["games"][slot]["arms"][name][measure],
                        f"{label} {slot} {measure} {name}",
                    )
    return {"checks": len(gaps), "max_gap": max(gaps.values())}


# --- promotion (plan section 6) ----------------------------------------------------------------

GOLD, SILVER = "outer_gold_2023_25", "silver_2025_26"


def _below(test: Mapping[str, Any]) -> bool:
    return bool(test["ci95_game"][1] < 0)


def orthogonality(cohorts: Mapping[str, Any]) -> dict[str, Any]:
    """Model-level orthogonal and unique signal under plan section 6's registered rule."""
    out: dict[str, Any] = {}
    gold, silver = cohorts[GOLD], cohorts[SILVER]
    for name in ARMS:
        poss = game = False
        if name not in BASE:
            g = gold["ensembles"]["tests"]["increment"][name]
            s = silver["ensembles"]["tests"]["increment"][name]
            poss = (
                _below(g["mse"])
                and _below(g["var_mse"])
                and s["mse"]["delta"] < 0
                and s["var_mse"]["delta"] < 0
            )
            gg = gold["games"]["ensembles"]["tests"]["increment"][name]["mse"]
            sg = silver["games"]["ensembles"]["tests"]["increment"][name]["mse"]
            game = _below(gg) and sg["delta"] < 0
        unique = _below(gold["ensembles"]["tests"]["unique"][name]["mse"]) or _below(
            gold["games"]["ensembles"]["tests"]["unique"][name]["mse"]
        )
        out[name] = {
            "possession_orthogonal": poss,
            "game_orthogonal": game,
            "orthogonal": poss or game,
            "unique": (poss or game or name in BASE) and unique,
        }
    return out


def mechanism_verdicts(signal: Mapping[str, Any]) -> dict[str, Any]:
    out = {}
    for mechanism, spec in MECHANISMS.items():
        orthogonal = bool(signal[spec["arm"]]["orthogonal"])
        gain = bool(spec["ablation_gain"])
        if orthogonal and gain:
            verdict = "promote"
        elif orthogonal or gain:
            verdict = "test_in_m12"
        else:
            verdict = "do_not_promote"
        out[mechanism] = {**spec, "carrying_arm_orthogonal": orthogonal, "verdict": verdict}
    return out


def report(data: Path, benchmark: Path, analysis_path: Path) -> dict[str, Any]:
    bench = read_json(benchmark / "benchmark.json")
    manifest = read_json(benchmark / "manifest.json")
    extra = read_json(analysis_path)
    binding = read_json(benchmark / "m11-final-binding.json")
    digest = sha256_file(FREEZE)
    if {binding["freeze_sha256"], extra["freeze_sha256"]} != {digest}:
        raise ValueError("The benchmark or analysis was run under a different freeze manifest")
    if extra["benchmark_sha256"] != sha256_file(benchmark / "benchmark.json"):
        raise ValueError("The analysis was computed on a different benchmark")
    if set(manifest["adapter_config_hashes"]) != set(ARMS):
        raise ValueError("The benchmark arms differ from the registered M11 final arms")
    signal = orthogonality(extra["cohorts"])
    return {
        "version": "m11-final-benchmark",
        "issue": 349,
        "evidence": "Experimental. Gold 2023-25 previously inspected; Silver 2025-26 "
        "development-exposed (ADR-0051). No untouched cohort was scored.",
        "freeze_sha256": digest,
        "code_commit": binding["code_commit"],
        "plan_sha256": sha256_file(PLAN),
        "arms": list(ARMS),
        "baselines": list(BASELINES),
        "m11": {
            "commit": manifest["commit"],
            "protocol_sha256": manifest["protocol_sha256"],
            "context_sha256": manifest["context_sha256"],
            "adapter_config_hashes": manifest["adapter_config_hashes"],
            "canonical_artifact_hashes": manifest["canonical_artifact_hashes"],
            "development_intercepts": m11_v1._pick(manifest["development_intercepts"], ALL),
            "development_possessions": manifest["development_possessions"],
            "calibration_games": manifest["calibration_games"],
            "heads": manifest["heads"],
            "runtime_seconds": manifest["runtime_seconds"],
            "peak_memory_mib": manifest["peak_memory_mib"],
            "outputs_sha256": manifest["outputs_sha256"],
        },
        "reproduction": {
            "own_records": reproduction(data, bench["cohorts"]),
            "analysis": {
                "checks": extra["reproduction_checks"],
                "max_gap": extra["reproduction_max_gap"],
            },
        },
        "results": m11_v1.summarize(bench, ALL),
        "analysis": {"development": extra["development"], "cohorts": extra["cohorts"]},
        "orthogonality": signal,
        "mechanisms": mechanism_verdicts(signal),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("freeze", "shared", "analysis", "report"))
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--benchmark", type=Path, default=OUTPUT / "m11")
    parser.add_argument("--analysis", type=Path, default=OUTPUT / "analysis.json")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    data = args.data.resolve()
    if args.command == "freeze":
        freeze(data)
    elif args.command == "shared":
        shared(data, args.benchmark)
    elif args.command == "analysis":
        analysis(data, args.benchmark, args.analysis)
    else:
        write_json(args.output or REPORT, report(data, args.benchmark, args.analysis))


if __name__ == "__main__":
    main()
