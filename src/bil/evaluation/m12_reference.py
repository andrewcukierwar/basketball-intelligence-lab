"""M12 locked historical reference (#536): reproduce and pin the frozen M11 ensemble.

The M11 final ten-arm study (#349) and its supplement (#520/#522/#525, runner
``bil.evaluation.m11_final_supplement``) are not rescored, refit or edited. This module binds
their frozen outputs by hash, replays the archived PULSE path
(``m11_final.record(..., historical=True)``), recomputes possession signals and game
projections under the frozen context head, development intercepts, game heads, pace and
pre-2023 ensemble weights, and exports keyed predictions as paired scoring fixtures.

The regular-season hurdle is the ten-arm ensemble over the two-model reference
``darko_dpm + epm_v2`` (``base``). Gold 2023-25 was previously inspected and Silver 2025-26
is development-exposed, so this is development evidence under
``docs/research/m12-contract.md``. A reconstructed approximation cannot stand in for the
frozen reference: counts, weights and scores are pinned, missing keys fail closed, and any
drift raises instead of passing silently. The actual-minutes game view is an explicitly
labelled oracle diagnostic, never the primary pregame view.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.data.pilot_sources import sha256_file, write_json
from bil.evaluation import m11_final, m11_run
from bil.evaluation import m11_final_supplement as supp
from bil.evaluation.m11 import (
    ContextHead,
    MinutesView,
    align,
    calibrate,
    game_raw,
    possession_ratings,
)
from bil.evaluation.m11_inputs import (
    BASELINES,
    COHORTS,
    archived_inputs,
    load_rating_adapter,
    load_rows,
    match_games,
    match_possessions,
)
from bil.evaluation.m11_ratings import HeldRatings
from bil.models.spm_build import checked_file, read_json

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]
BoolArray = NDArray[np.bool_]

ARMS: tuple[str, ...] = m11_final.ARMS
BASE: tuple[str, ...] = m11_final.BASE
ALL_ARMS: tuple[str, ...] = (*ARMS, *BASELINES)
GOLD, SILVER = m11_final.GOLD, m11_final.SILVER
GOLD_PLAYOFFS, SILVER_PLAYOFFS = f"{GOLD}_playoffs", f"{SILVER}_playoffs"
COHORT_LABELS: tuple[str, ...] = (GOLD, GOLD_PLAYOFFS, SILVER, SILVER_PLAYOFFS)
REGULAR_LABELS: tuple[str, ...] = (GOLD, SILVER)
PLAYOFF_LABELS: tuple[str, ...] = (GOLD_PLAYOFFS, SILVER_PLAYOFFS)
# Registered counts (m11-final-comparative-study.md). Possession and game tables have their
# own cohorts because row-quality and home/away eligibility checks differ (protocol).
EXPECTED_GAME_COUNTS: dict[str, int] = {
    GOLD: 2455,
    GOLD_PLAYOFFS: 166,
    SILVER: 1225,
    SILVER_PLAYOFFS: 85,
}
EXPECTED_POSSESSION_COUNTS: dict[str, int] = {
    GOLD: 418_479,
    GOLD_PLAYOFFS: 26_725,
    SILVER: 210_318,
    SILVER_PLAYOFFS: 13_678,
}
EXPECTED_POSSESSION_GAME_COUNTS: dict[str, int] = {
    GOLD: 2423,
    GOLD_PLAYOFFS: 165,
    SILVER: 1221,
    SILVER_PLAYOFFS: 84,
}
# Full-precision frozen ensemble margin MSEs (issue #536 acceptance: 194.16896247 and
# 207.76355698). Playoff projected-game values come from supplement v1 section 3.
PINNED_ENSEMBLE_MARGIN_MSE: dict[str, float] = {
    GOLD: 194.1689624726805,
    SILVER: 207.76355697521564,
    GOLD_PLAYOFFS: 266.49243386450297,
    SILVER_PLAYOFFS: 279.67054106877805,
}
PINNED_BASE_MARGIN_MSE: dict[str, float] = {
    GOLD: 196.51628232240037,
    SILVER: 214.9583352040296,
    GOLD_PLAYOFFS: 266.8793491039867,
    SILVER_PLAYOFFS: 285.45765924982726,
}
PINNED_POSSESSION_ENSEMBLE: dict[str, dict[str, dict[str, float]]] = {
    GOLD: {
        "all": {"mse": 14251.688727229193, "var_mse": 14251.657979755519},
        "base": {"mse": 14254.998948996916, "var_mse": 14254.706890929065},
    },
    SILVER: {
        "all": {"mse": 14277.672123209999, "var_mse": 14277.482709396038},
        "base": {"mse": 14282.683673307612, "var_mse": 14281.119904076364},
    },
    GOLD_PLAYOFFS: {
        "all": {"mse": 14157.84322005337, "var_mse": 14140.558878298087},
        "base": {"mse": 14158.719233672728, "var_mse": 14143.32207066773},
    },
    SILVER_PLAYOFFS: {
        "all": {"mse": 14098.672313199875, "var_mse": 14081.055593023022},
        "base": {"mse": 14097.256623409265, "var_mse": 14083.845585891526},
    },
}
EXPECTED_PACE = 99.92825203252032
EXPECTED_COMMON_PANELS: dict[str, int] = {"2023_to_2024": 507, "2024_to_2025": 517}
SCORE_TOLERANCE = 1e-6
PRIMARY_POSSESSION_VIEW = "context_matched"
CALIBRATED_POSSESSION_VIEW = "context_calibrated"
PRIMARY_GAME_VIEW: MinutesView = "projected"
DIAGNOSTIC_GAME_VIEWS: tuple[MinutesView, ...] = ("actual",)
REFERENCE_VERSION = "m12-reference-v1"
FREEZE = m11_final.FREEZE
CONTEXT_SHA256 = "de1fd9afedadb5ee05df04e8a9d194d3f70558f856913d48c675626625e8226a"


def context_path() -> Path:
    """Find the pinned document in a source checkout or the installed caller's repo."""
    path = m11_run.CONTEXT_FREEZE
    if not path.is_file():
        path = Path.cwd() / "docs" / "research" / path.name
    if sha256_file(path) != CONTEXT_SHA256:
        raise ValueError("M11 context freeze digest mismatch")
    return path


def _require(payload: Mapping[str, Any], *path: str) -> Any:
    node: Any = payload
    for key in path:
        if not isinstance(node, Mapping) or key not in node:
            raise ValueError(f"Frozen record is missing {'.'.join(path)}")
        node = node[key]
    return node


def _gap(observed: float, expected: float, what: str, gaps: dict[str, float]) -> None:
    if not np.isfinite(observed) or not np.isfinite(expected):
        raise ValueError(f"{what}: non-finite score observed={observed} expected={expected}")
    gap = abs(float(observed) - float(expected))
    gaps[what] = gap
    if gap > SCORE_TOLERANCE:
        raise ValueError(f"{what}: {observed} does not reproduce {expected} (gap {gap})")


def records_digest(payload: Any) -> str:
    """SHA-256 of a canonical JSON encoding, for pinning weights and intercepts."""
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode()).hexdigest()


def game_id_digest(game_ids: Sequence[int]) -> str:
    """SHA-256 of the sorted int64 game-ID sequence (order-independent drift pin)."""
    ordered = np.asarray(sorted(int(g) for g in game_ids), dtype=np.int64)
    return hashlib.sha256(ordered.tobytes()).hexdigest()


# --- pins: ten exports, weights, intercepts, context, pace ------------------------------------


def pin_exports(freeze: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The ten pinned input exports from the #349 freeze manifest, in registered order."""
    if list(_require(freeze, "arms")) != list(ARMS):
        raise ValueError("Freeze arms differ from the registered ten-arm order")
    models = _require(freeze, "models")
    if set(models) != set(ARMS):
        missing = sorted(set(ARMS) - set(models))
        extra = sorted(set(models) - set(ARMS))
        raise ValueError(f"Freeze models differ from the ten arms: missing={missing} extra={extra}")
    replacements = freeze.get("game_replacement_total", {})
    pins: list[dict[str, Any]] = []
    for name in ARMS:
        entry = models[name]
        config = str(_require(entry, "config_hash"))
        if len(config) != 64 or any(c not in "0123456789abcdef" for c in config):
            raise ValueError(f"{name}: config hash is not a SHA-256 digest")
        _require(entry, "family")
        _require(entry, "freeze")
        pin: dict[str, Any] = {
            "arm": name,
            "family": entry["family"],
            "config_hash": config,
            "freeze": entry["freeze"],
            "game_replacement_total": replacements.get(name),
        }
        for key in ("source", "artifact", "artifact_sha256", "cold_prior", "game_cold"):
            if key in entry:
                pin[key] = entry[key]
        if "artifact" in entry and "artifact_sha256" not in entry:
            raise ValueError(f"{name}: artifact without a pinned digest")
        partitions = entry.get("partitions_sha256")
        if partitions is not None:
            pin["partitions_sha256"] = dict(partitions)
        pins.append(pin)
    return pins


def verify_export_files(data: Path, freeze: Mapping[str, Any]) -> dict[str, Any]:
    """Read-only check that every pinned export under ``data`` matches its digest."""
    from bil.evaluation import m11_inputs

    pins = pin_exports(freeze)
    verified: list[str] = []
    for pin in pins:
        if "artifact" in pin:
            checked_file(data / str(pin["artifact"]), str(pin["artifact_sha256"]))
            verified.append(pin["arm"])
        partitions = pin.get("partitions_sha256")
        if partitions:
            for key, digest in sorted(partitions.items()):
                checked_file(
                    data / "processed" / "openrapm" / "v3" / key / "ratings.parquet", digest
                )
            verified.append("openrapm_partitions")
    cache = m11_final._path(data, "cache")
    receipt = m11_inputs.verify_cache(cache, required={"outer", "development", "lebron"})
    receipt_sha = sha256_file(cache / "rating-cache.json")
    pinned_receipt = _require(freeze, "rating_cache", "receipt_sha256")
    if receipt_sha != pinned_receipt:
        raise ValueError("Rating-cache receipt differs from the #349 freeze")
    if receipt.get("ratings_sha256") != _require(freeze, "rating_cache", "replay_duckdb_sha256"):
        raise ValueError("Rating-cache replay digest differs from the #349 freeze")
    return {
        "pins": pins,
        "pins_sha256": records_digest(pins),
        "verified": verified,
        "rating_cache_receipt_sha256": receipt_sha,
    }


def historical_record(data: Path, freeze: Mapping[str, Any]) -> dict[str, Any]:
    """Recompute the #349 binding on the archived path and require equality with the freeze.

    This reuses the supplement's historical path: PULSE exports are bound to
    ``pulse-freeze-v1`` by digest (see #525), never rewritten under the live v2 freeze.
    """
    current = m11_final.record(data, historical=True)
    supp.verify_record(freeze, current)
    return current


def context_head() -> tuple[ContextHead, dict[str, Any]]:
    """The frozen shared context head (level, eight gamma coefficients, fit-through date)."""
    payload = read_json(context_path())
    head = ContextHead(
        float(payload["level"]),
        np.asarray(payload["gamma"], dtype=np.float64),
        date.fromisoformat(str(payload["fit_through"])),
    )
    if int(payload["regular_possessions"]) != 418731 or head.fit_through >= date(2023, 7, 1):
        raise ValueError("Context freeze is not the pre-2023-07-01 development head")
    return head, payload


# --- frozen-record verification (pure; also exercised on synthetic records in tests) ----------


def verify_frozen_scores(
    bench: Mapping[str, Any],
    report: Mapping[str, Any],
    analysis: Mapping[str, Any],
    manifest: Mapping[str, Any],
) -> dict[str, Any]:
    """Require private #349 outputs to equal the published report and the pinned scores.

    Checks the registered game and possession counts, every arm's possession MSE in all
    three views (including ``team_daily``) and game RMSE/log loss in every slot, the
    development intercepts and game heads, the ensemble weights, and the full-ensemble and
    two-model (``base``) margin MSEs. Regular-season ensemble MSEs must land within
    ``SCORE_TOLERANCE`` of the pinned constants; anything else fails closed.
    """
    gaps: dict[str, float] = {}
    if json.loads(json.dumps(analysis.get("development"))) != json.loads(
        json.dumps(_require(report, "analysis", "development"))
    ):
        raise ValueError("Development weights differ from the published M11 final report")
    if json.loads(json.dumps(manifest.get("development_intercepts"))) != json.loads(
        json.dumps(_require(report, "m11", "development_intercepts"))
    ):
        raise ValueError("Development intercepts differ from the published report")
    if json.loads(json.dumps(manifest.get("heads"))) != json.loads(
        json.dumps(_require(report, "m11", "heads"))
    ):
        raise ValueError("Game heads differ from the published report")
    sets = m11_final.ensembles()
    members = _require(analysis, "development", "members")
    if {k: list(v) for k, v in sets.items()} != {k: list(v) for k, v in members.items()}:
        raise ValueError("Ensemble members differ from the registered sets")

    published = _require(report, "results", "cohorts")
    cohorts = _require(bench, "cohorts")
    if set(cohorts) != set(COHORT_LABELS):
        raise ValueError(f"Benchmark cohorts differ: {sorted(cohorts)}")
    for label in COHORT_LABELS:
        block, ref_block = cohorts[label], published[label]
        for view in ("context_matched", "context_calibrated", "context_free"):
            poss = _require(block, "possessions", view)
            if int(poss["possessions"]) != EXPECTED_POSSESSION_COUNTS[label]:
                raise ValueError(f"{label} {view}: possession count differs from the frozen record")
            if int(poss["games"]) != EXPECTED_POSSESSION_GAME_COUNTS[label]:
                raise ValueError(
                    f"{label} {view}: possession game count differs from the frozen record"
                )
            for arm in ALL_ARMS:
                _gap(
                    float(poss["mse"][arm]),
                    float(_require(ref_block, "possessions", view, "mse", arm)),
                    f"{label}:{view}:{arm}",
                    gaps,
                )
        for slot in ("projected", "actual", "actual_established"):
            slot_block = _require(block, "games", slot)
            if int(slot_block["games"]) != EXPECTED_GAME_COUNTS[label]:
                raise ValueError(f"{label} {slot}: game count differs from the frozen record")
            for arm in ALL_ARMS:
                for measure in ("margin_rmse", "log_loss"):
                    _gap(
                        float(slot_block["arms"][arm][measure]),
                        float(_require(ref_block, "games", slot, "arms", arm, measure)),
                        f"{label}:{slot}:{arm}:{measure}",
                        gaps,
                    )
        # The regular-season game ensembles are in the frozen analysis; the playoff ones
        # are in supplement v1. Both are pinned, so require the analysis entries where present.
        if label in REGULAR_LABELS:
            scores = _require(analysis, "cohorts", label, "games", "ensembles", "scores")
        else:
            continue
        _gap(
            float(scores["all"]["margin_mse"]),
            PINNED_ENSEMBLE_MARGIN_MSE[label],
            f"{label}:all",
            gaps,
        )
        _gap(
            float(scores["base"]["margin_mse"]),
            PINNED_BASE_MARGIN_MSE[label],
            f"{label}:base",
            gaps,
        )
        poss_scores = _require(analysis, "cohorts", label, "ensembles", "scores")
        for name in ("all", "base"):
            for measure in ("mse", "var_mse"):
                _gap(
                    float(poss_scores[name][measure]),
                    PINNED_POSSESSION_ENSEMBLE[label][name][measure],
                    f"{label}:possession:{name}:{measure}",
                    gaps,
                )
    for label in PLAYOFF_LABELS:
        poss_scores = _require(analysis, "cohorts", label, "ensembles", "scores")
        for name in ("all", "base"):
            for measure in ("mse", "var_mse"):
                _gap(
                    float(poss_scores[name][measure]),
                    PINNED_POSSESSION_ENSEMBLE[label][name][measure],
                    f"{label}:possession:{name}:{measure}",
                    gaps,
                )
    development = analysis["development"]
    return {
        "checks": len(gaps),
        "max_gap": max(gaps.values()) if gaps else 0.0,
        "games": dict(EXPECTED_GAME_COUNTS),
        "possessions": dict(EXPECTED_POSSESSION_COUNTS),
        "ensemble_margin_mse": {k: v for k, v in PINNED_ENSEMBLE_MARGIN_MSE.items()},
        "base_margin_mse": {k: v for k, v in PINNED_BASE_MARGIN_MSE.items()},
        "weights_sha256": records_digest(
            {
                "possession_weights": development["possession_weights"],
                "game_weights": development["game_weights"],
                "members": development["members"],
            }
        ),
        "intercepts_sha256": records_digest(manifest["development_intercepts"]),
        "team_daily_proj_rmse": {
            label: float(cohorts[label]["games"]["projected"]["arms"]["team_daily"]["margin_rmse"])
            for label in COHORT_LABELS
        },
    }


def verify_supplement_panels(supplement: Mapping[str, Any]) -> dict[str, Any]:
    """Require the supplement's common player panels and playoff game ensembles to match pins."""
    gaps: dict[str, float] = {}
    panels: dict[str, Any] = {}
    for transition, players in EXPECTED_COMMON_PANELS.items():
        panel = _require(supplement, "year_to_year", transition, "common_panel")
        if int(panel["players"]) != players:
            raise ValueError(f"{transition}: common panel size differs from the frozen supplement")
        panels[transition] = {
            "players": players,
            "ranking_by_total": list(panel["ranking_by_total"]),
        }
    for label in PLAYOFF_LABELS:
        scores = _require(supplement, "cohorts", label, "games", "ensembles", "scores")
        _gap(
            float(scores["all"]["margin_mse"]),
            PINNED_ENSEMBLE_MARGIN_MSE[label],
            f"{label}:all",
            gaps,
        )
        _gap(
            float(scores["base"]["margin_mse"]),
            PINNED_BASE_MARGIN_MSE[label],
            f"{label}:base",
            gaps,
        )
    return {"panels": panels, "checks": len(gaps), "max_gap": max(gaps.values()) if gaps else 0.0}


# --- scoring helpers (pure, fail closed) -------------------------------------------------------


ArrayLike = FloatArray | Sequence[float]


def _checked_arrays(y: ArrayLike, predictions: Mapping[str, ArrayLike]) -> dict[str, FloatArray]:
    target = np.asarray(y, dtype=np.float64)
    if target.ndim != 1 or not target.size or not np.isfinite(target).all():
        raise ValueError("Invalid outcomes")
    out: dict[str, FloatArray] = {}
    for name, values in predictions.items():
        array = np.asarray(values, dtype=np.float64)
        if array.shape != target.shape or not np.isfinite(array).all():
            raise ValueError(f"{name}: incomplete predictions")
        out[name] = array
    return out


def possession_scores(
    y: ArrayLike, predictions: Mapping[str, ArrayLike]
) -> dict[str, dict[str, float]]:
    """Per-arm matched MSE plus the level-free decomposition (``var_mse``)."""
    target = np.asarray(y, dtype=np.float64)
    out: dict[str, dict[str, float]] = {}
    for name, prediction in _checked_arrays(y, predictions).items():
        error = target - prediction
        mean_error = float(np.mean(error))
        mse = float(np.mean(error**2))
        out[name] = {
            "mse": mse,
            "mean_error": mean_error,
            "bias_sq": mean_error**2,
            "var_mse": mse - mean_error**2,
        }
    return out


def calibrated_predictions(
    matched: Mapping[str, ArrayLike], intercepts: Mapping[str, float]
) -> dict[str, FloatArray]:
    """Calibrated view: matched prediction plus the frozen per-arm development intercept."""
    arrays: dict[str, FloatArray] = {}
    for name, values in matched.items():
        if name not in intercepts:
            raise ValueError(f"{name}: missing development intercept")
        array = np.asarray(values, dtype=np.float64)
        if array.ndim != 1 or not np.isfinite(array).all() or not np.isfinite(intercepts[name]):
            raise ValueError(f"{name}: incomplete matched prediction or intercept")
        arrays[name] = array + float(intercepts[name])
    if not arrays:
        raise ValueError("Calibrated view needs at least one arm")
    return arrays


def game_scores(
    margin: ArrayLike, predictions: Mapping[str, ArrayLike]
) -> dict[str, dict[str, float]]:
    """Per-arm margin MSE/RMSE. The caller labels which minutes view produced them."""
    target = np.asarray(margin, dtype=np.float64)
    out: dict[str, dict[str, float]] = {}
    for name, prediction in _checked_arrays(margin, predictions).items():
        mse = float(np.mean((target - prediction) ** 2))
        out[name] = {"margin_mse": mse, "margin_rmse": float(np.sqrt(mse))}
    return out


def ensemble_prediction(
    base: ArrayLike | None,
    columns_by_arm: Mapping[str, Sequence[FloatArray]],
    weights: ArrayLike,
    members: Sequence[str],
) -> FloatArray:
    """Frozen-weight ensemble. Possessions pass (offense, defense) pairs; games pass (raw,)."""
    columns = m11_final._columns(dict(columns_by_arm), list(members))
    coef = np.asarray(weights, dtype=np.float64)
    if coef.size != len(columns) + 1 or not np.isfinite(coef).all():
        raise ValueError("Ensemble weights do not match the registered member columns")
    if base is None:
        reference = np.full(columns[0].shape, float(coef[0]))
        rest = columns
    else:
        reference = np.asarray(base, dtype=np.float64) + float(coef[0])
        rest = columns
        if reference.shape != columns[0].shape:
            raise ValueError("Ensemble base and signals differ in length")
    out = reference.copy()
    for weight, column in zip(coef[1:], rest, strict=True):
        if column.shape != out.shape or not np.isfinite(column).all():
            raise ValueError("Incomplete ensemble signal")
        out = out + weight * column
    return out


def require_primary_view(view: str) -> MinutesView:
    """Fail closed if a diagnostic minutes view is requested as the primary pregame view."""
    if view in DIAGNOSTIC_GAME_VIEWS:
        raise ValueError(f"{view} is an oracle diagnostic, not the primary pregame view")
    if view != PRIMARY_GAME_VIEW:
        raise ValueError(f"Unknown game-minutes view {view}")
    return PRIMARY_GAME_VIEW


def align_keys(expected: Sequence[Any], candidate: Sequence[Any]) -> IntArray:
    """Positions of ``expected`` in ``candidate``; missing, extra or duplicate keys fail."""
    expected_list, candidate_list = list(expected), list(candidate)
    duplicates = len(candidate_list) - len(set(candidate_list))
    if duplicates:
        raise ValueError(f"Candidate keys contain {duplicates} duplicates")
    missing = [k for k in expected_list if k not in set(candidate_list)]
    extra = [k for k in candidate_list if k not in set(expected_list)]
    if missing or extra:
        raise ValueError(
            f"Candidate and registered keys differ: {len(missing)} missing {missing[:3]}, "
            f"{len(extra)} unexpected {extra[:3]}"
        )
    return align(expected_list, candidate_list)


def common_player_ids(tables_by_arm: Mapping[str, Mapping[int, Any]]) -> list[int]:
    """Players rated by every arm (the supplement's common panel definition)."""
    if not tables_by_arm:
        raise ValueError("Common panel needs at least one arm")
    ids = sorted(set.intersection(*(set(table) for table in tables_by_arm.values())))
    if len(ids) < 2:
        raise ValueError("Common player panel has fewer than two players")
    return ids


# --- fixture export / verification ------------------------------------------------------------


@dataclass(frozen=True)
class ReferenceFixture:
    possessions: dict[str, NDArray[Any]]
    games: dict[str, NDArray[Any]]
    manifest: dict[str, Any]


def _digest_array(array: NDArray[Any]) -> str:
    payload = f"{array.dtype}|{array.shape}|".encode() + np.ascontiguousarray(array).tobytes()
    return hashlib.sha256(payload).hexdigest()


def _key_digests(
    possessions: Mapping[str, NDArray[Any]], games: Mapping[str, NDArray[Any]]
) -> dict[str, dict[str, str]]:
    """Per-cohort digests of the sorted possession keys and game IDs."""
    out: dict[str, dict[str, str]] = {"possessions": {}, "games": {}}
    for label in COHORT_LABELS:
        code = COHORT_LABELS.index(label)
        poss_mask = np.asarray(possessions["cohort"]) == code
        gid = np.asarray(possessions["game_id"])[poss_mask]
        seq = np.asarray(possessions["possession_seq"])[poss_mask]
        order = np.lexsort((seq, gid))
        pairs = np.stack([gid[order], seq[order]], axis=1).astype(np.int64)
        out["possessions"][label] = hashlib.sha256(pairs.tobytes()).hexdigest()
        game_mask = np.asarray(games["cohort"]) == code
        out["games"][label] = game_id_digest(np.asarray(games["game_id"])[game_mask].tolist())
    return out


# External anchor from the independently reproduced #349/#522 replay. Exclude
# container choices (NPZ compression, optional Parquet), but bind all logical
# columns, cohort keys, model parameters, input pins and frozen scores.
REFERENCE_CONTENT_SHA256 = "a2ac8b00f6cc26069b614cc6715c3037d1af81b7c1dee3a64c53599be884d43d"


def _content_digest(manifest: Mapping[str, Any]) -> str:
    return records_digest(
        {
            key: value
            for key, value in manifest.items()
            if key not in {"array_sha256", "parquet", "manifest_sha256"}
        }
    )


def _verify_reference(fixture: ReferenceFixture) -> None:
    manifest = fixture.manifest
    _verify_manifest_pins(manifest)
    _verify_fixture_keys(fixture.possessions, fixture.games, manifest)
    for arm in ALL_ARMS:
        expected = fixture.possessions[f"matched_{arm}"] + manifest["intercepts"][arm]
        if not np.array_equal(expected, fixture.possessions[f"calibrated_{arm}"]):
            raise ValueError(f"Calibration mismatch for {arm}")
    if _content_digest(manifest) != REFERENCE_CONTENT_SHA256:
        raise ValueError("Fixture differs from the external M11 reference pin")
    for section, arrays in (("possessions", fixture.possessions), ("games", fixture.games)):
        if {key: _digest_array(array) for key, array in arrays.items()} != manifest[
            "column_sha256"
        ][section]:
            raise ValueError(f"Fixture {section} column digest mismatch")


def _verify_manifest_pins(manifest: Mapping[str, Any]) -> None:
    """Require self-consistent weight digests and the frozen pace/context clock pins."""
    weights = manifest.get("weights")
    if not isinstance(weights, Mapping) or not {
        "possession_weights",
        "game_weights",
        "members",
        "sha256",
    } <= set(weights):
        raise ValueError("Fixture manifest is missing its pinned ensemble weights")
    expected = records_digest(
        {
            "possession_weights": weights["possession_weights"],
            "game_weights": weights["game_weights"],
            "members": weights["members"],
        }
    )
    if expected != weights["sha256"]:
        raise ValueError("Fixture ensemble weights differ from their pinned digest")
    context = manifest.get("context")
    if not isinstance(context, Mapping) or context.get("sha256") != CONTEXT_SHA256:
        raise ValueError("Fixture context pin differs from the frozen context head")
    if str(context.get("fit_through")) != "2023-04-09":
        raise ValueError("Fixture context clock differs from the frozen fit-through date")
    gamma = np.asarray(context.get("gamma", []), dtype=np.float64)
    if (
        gamma.shape != (8,)
        or not np.isfinite(gamma).all()
        or not np.isfinite(float(context.get("level", np.nan)))
    ):
        raise ValueError("Fixture context head is malformed")
    pace = manifest.get("pace")
    if pace is None or abs(float(pace) - EXPECTED_PACE) > 1e-9:
        raise ValueError("Fixture pace differs from the frozen pace pin")
    intercepts = manifest.get("intercepts", {})
    for arm in ALL_ARMS:
        if arm not in intercepts or not np.isfinite(float(intercepts[arm])):
            raise ValueError(f"Fixture manifest is missing the {arm} development intercept")


def write_fixture(
    fixture: ReferenceFixture, output: Path, *, parquet: bool = True
) -> dict[str, Any]:
    """Write keyed fixtures plus a digest-bound manifest. The leaf must be fresh.

    Refuses any existing output path so a replay can never overwrite a frozen fixture.
    The manifest binds the NPZ bytes, every column, the per-cohort key digests and its own
    canonical digest; ``read_fixture`` re-verifies all of them.
    """
    if output.exists():
        raise ValueError(f"Refusing to overwrite existing fixture output: {output}")
    output.mkdir(parents=True)
    np.savez_compressed(output / "possessions.npz", **fixture.possessions)  # type: ignore[arg-type]
    np.savez_compressed(output / "games.npz", **fixture.games)  # type: ignore[arg-type]
    written_parquet = False
    if parquet:
        try:
            import pyarrow as pa  # type: ignore[import-untyped]
            import pyarrow.parquet as pq  # type: ignore[import-untyped]

            pq.write_table(pa.table(fixture.possessions), output / "possessions.parquet")
            pq.write_table(pa.table(fixture.games), output / "games.parquet")
            written_parquet = True
        except ImportError:
            written_parquet = False
    manifest: dict[str, Any] = {**fixture.manifest, "parquet": written_parquet}
    manifest["array_sha256"] = {
        name: sha256_file(output / f"{name}.npz") for name in ("possessions", "games")
    }
    manifest["column_sha256"] = {
        section: {key: _digest_array(array) for key, array in arrays.items()}
        for section, arrays in (("possessions", fixture.possessions), ("games", fixture.games))
    }
    manifest["key_sha256"] = _key_digests(fixture.possessions, fixture.games)
    manifest.pop("manifest_sha256", None)
    manifest["manifest_sha256"] = records_digest(manifest)
    write_json(output / "reference.json", manifest)
    return {"output": str(output), "parquet": written_parquet}


def read_fixture(output: Path) -> ReferenceFixture:
    """Load a written fixture, failing closed on any digest, key, column or pin drift."""
    manifest_path = output / "reference.json"
    if not manifest_path.is_file():
        raise ValueError(f"Fixture manifest missing in {output}")
    manifest: dict[str, Any] = read_json(manifest_path)
    stored = manifest.pop("manifest_sha256", None)
    if stored is None or records_digest(manifest) != stored:
        raise ValueError("Fixture manifest differs from its canonical digest")
    manifest["manifest_sha256"] = stored
    _verify_manifest_pins(manifest)
    arrays: dict[str, dict[str, NDArray[Any]]] = {}
    for name in ("possessions", "games"):
        path = output / f"{name}.npz"
        if not path.is_file():
            raise ValueError(f"Fixture array file missing: {path}")
        with np.load(path, allow_pickle=False) as saved:
            arrays[name] = {key: saved[key] for key in saved.files}
    possessions, games = arrays["possessions"], arrays["games"]
    array_digests = manifest.get("array_sha256", {})
    for name in ("possessions", "games"):
        if array_digests.get(name) != sha256_file(output / f"{name}.npz"):
            raise ValueError(f"Fixture {name}.npz differs from its pinned digest")
    if manifest.get("key_sha256") != _key_digests(possessions, games):
        raise ValueError("Fixture possession/game keys differ from their pinned digests")
    for arm in ALL_ARMS:
        for prefix in ("matched_", "calibrated_"):
            if f"{prefix}{arm}" not in possessions:
                raise ValueError(f"Possession fixture missing {prefix}{arm}")
    for key in ("ensemble_all", "ensemble_base"):
        if key not in possessions:
            raise ValueError(f"Possession fixture missing {key}")
    for arm in ALL_ARMS:
        for prefix in ("projected_", "actual_"):
            if f"{prefix}{arm}" not in games:
                raise ValueError(f"Game fixture missing {prefix}{arm}")
    for key in ("ensemble_all_projected", "ensemble_base_projected"):
        if key not in games:
            raise ValueError(f"Game fixture missing {key}")
    fixture = ReferenceFixture(possessions=possessions, games=games, manifest=manifest)
    _verify_reference(fixture)
    return fixture


def _verify_fixture_keys(
    possessions: Mapping[str, NDArray[Any]],
    games: Mapping[str, NDArray[Any]],
    manifest: Mapping[str, Any],
) -> None:
    for arrays in (possessions, games):
        if not np.isin(arrays["cohort"], np.arange(len(COHORT_LABELS))).all():
            raise ValueError("Unregistered cohort in fixture")
    poss_keys = list(
        zip(possessions["game_id"].tolist(), possessions["possession_seq"].tolist(), strict=True)
    )
    if len(poss_keys) != len(set(poss_keys)):
        raise ValueError("Possession fixture keys are duplicated")
    game_ids = games["game_id"].tolist()
    if len(game_ids) != len(set(game_ids)):
        raise ValueError("Game fixture keys are duplicated")
    counts = manifest.get("counts", {})
    for label in COHORT_LABELS:
        code = COHORT_LABELS.index(label)
        n_poss = int(np.sum(possessions["cohort"] == code))
        n_games = int(np.sum(games["cohort"] == code))
        if counts.get(label, {}).get("possessions") != n_poss:
            raise ValueError(f"{label}: possession fixture count drifted ({n_poss})")
        if counts.get(label, {}).get("games") != n_games:
            raise ValueError(f"{label}: game fixture count drifted ({n_games})")
    for name, arrays in (("possessions", possessions), ("games", games)):
        for key, array in arrays.items():
            if array.dtype.kind == "f" and not np.isfinite(array).all():
                raise ValueError(f"{name}.{key}: non-finite values")


def verify_fixture(fixture: ReferenceFixture) -> dict[str, Any]:
    """Rescore a fixture and require the pinned ensemble and per-arm scores within tolerance."""
    manifest = fixture.manifest
    _verify_reference(fixture)
    gaps: dict[str, float] = {}
    summary: dict[str, Any] = {"cohorts": {}}
    for label in COHORT_LABELS:
        code = COHORT_LABELS.index(label)
        poss_mask = fixture.possessions["cohort"] == code
        game_mask = fixture.games["cohort"] == code
        if int(np.sum(poss_mask)) != EXPECTED_POSSESSION_COUNTS[label]:
            raise ValueError(f"{label}: possession fixture count differs from the frozen record")
        if int(np.sum(game_mask)) != EXPECTED_GAME_COUNTS[label]:
            raise ValueError(f"{label}: game fixture count differs from the frozen record")
        y = np.asarray(fixture.possessions["y"][poss_mask], dtype=np.float64)
        matched = {
            arm: np.asarray(fixture.possessions[f"matched_{arm}"][poss_mask], dtype=np.float64)
            for arm in ALL_ARMS
        }
        scores = possession_scores(y, matched)
        calibrated = calibrated_predictions(
            matched, {a: float(manifest["intercepts"][a]) for a in ALL_ARMS}
        )
        cal_scores = possession_scores(y, calibrated)
        for arm in ALL_ARMS:
            expected = manifest["scores"]["possessions"][label]["context_matched"][arm]["mse"]
            _gap(scores[arm]["mse"], float(expected), f"{label}:matched:{arm}", gaps)
            expected_cal = manifest["scores"]["possessions"][label]["context_calibrated"][arm][
                "mse"
            ]
            _gap(cal_scores[arm]["mse"], float(expected_cal), f"{label}:calibrated:{arm}", gaps)
        for name, key in (("ensemble_all", "ensemble_all"), ("ensemble_base", "ensemble_base")):
            pred = np.asarray(fixture.possessions[key][poss_mask], dtype=np.float64)
            got = possession_scores(y, {name: pred})[name]
            pinned = PINNED_POSSESSION_ENSEMBLE[label]["all" if name.endswith("all") else "base"]
            _gap(got["mse"], pinned["mse"], f"{label}:possession:{name}:mse", gaps)
            _gap(got["var_mse"], pinned["var_mse"], f"{label}:possession:{name}:var_mse", gaps)
        margin = np.asarray(fixture.games["margin"][game_mask], dtype=np.float64)
        projected = {
            arm: np.asarray(fixture.games[f"projected_{arm}"][game_mask], dtype=np.float64)
            for arm in ALL_ARMS
        }
        gscores = game_scores(margin, projected)
        for arm in ALL_ARMS:
            expected_rmse = manifest["scores"]["games"][label]["projected"][arm]["margin_rmse"]
            _gap(
                gscores[arm]["margin_rmse"], float(expected_rmse), f"{label}:projected:{arm}", gaps
            )
        for key, pin in (
            ("ensemble_all_projected", PINNED_ENSEMBLE_MARGIN_MSE[label]),
            ("ensemble_base_projected", PINNED_BASE_MARGIN_MSE[label]),
        ):
            pred = np.asarray(fixture.games[key][game_mask], dtype=np.float64)
            got_mse = game_scores(margin, {key: pred})[key]["margin_mse"]
            _gap(got_mse, pin, f"{label}:game:{key}", gaps)
        # Actual-minutes predictions must exist and stay labelled diagnostic.
        if manifest["minutes"]["actual"]["primary"] is not False:
            raise ValueError("Actual-minutes view must be labelled as a diagnostic, not primary")
        actual = {
            arm: np.asarray(fixture.games[f"actual_{arm}"][game_mask], dtype=np.float64)
            for arm in ALL_ARMS
        }
        actual_scores = game_scores(margin, _checked_arrays(margin, actual))
        for arm in ALL_ARMS:
            expected_rmse = manifest["scores"]["games"][label]["actual"][arm]["margin_rmse"]
            _gap(
                actual_scores[arm]["margin_rmse"],
                float(expected_rmse),
                f"{label}:actual:{arm}",
                gaps,
            )
        summary["cohorts"][label] = {
            "possessions": int(y.size),
            "games": int(margin.size),
            "ensemble_all_margin_mse": float(
                game_scores(
                    margin,
                    {
                        "all": np.asarray(
                            fixture.games["ensemble_all_projected"][game_mask], dtype=np.float64
                        )
                    },
                )["all"]["margin_mse"]
            ),
        }
    summary["checks"] = len(gaps)
    summary["max_gap"] = max(gaps.values()) if gaps else 0.0
    return summary


# --- replay: recompute signals under the frozen pins and export fixtures ----------------------


def _adapters(data: Path, frozen: Mapping[str, Any], seasons: Sequence[int]) -> dict[str, Any]:
    sources = m11_final.canonical(data, frozen)
    replay = m11_final._path(data, "cache") / "replay.duckdb"
    with m11_final.loaders(data, frozen):
        return {
            n: load_rating_adapter(n, data, replay, list(seasons), canonical=sources.get(n))
            for n in ARMS
        }


def replay(data: Path, benchmark: Path, analysis_path: Path, output: Path) -> dict[str, Any]:
    """Bind the frozen #349 outputs, recompute the reference, and write scoring fixtures."""
    if output.exists():
        raise ValueError(f"Refusing to overwrite existing fixture output: {output}")
    from bil.models.darko import validation as darko
    from bil.models.expected_impact_outer import ADDENDUM, parse_config
    from bil.models.refresh_cadence import _published_games
    from bil.models.team_outcomes import BoxIndex

    report = supp.verify_report()
    frozen: dict[str, Any] = json.loads(FREEZE.read_text())
    freeze_sha = sha256_file(FREEZE)
    if report["freeze_sha256"] != freeze_sha:
        raise ValueError("The M11 final report and freeze manifest differ")
    benchmark_sha = sha256_file(benchmark / "benchmark.json")
    if benchmark_sha != report["m11"]["outputs_sha256"]["benchmark.json"]:
        raise ValueError("benchmark.json differs from the frozen M11 final run")
    analysis: dict[str, Any] = read_json(analysis_path)
    manifest: dict[str, Any] = read_json(benchmark / "manifest.json")
    supp.verify_analysis(analysis, report, benchmark_sha, freeze_sha)
    supp.verify_record(frozen, m11_final.record(data, historical=True))
    exports = verify_export_files(data, frozen)
    bench: dict[str, Any] = read_json(benchmark / "benchmark.json")
    bench_cohorts: dict[str, Any] = bench["cohorts"]
    supplement: dict[str, Any] = read_json(supp.SUPPLEMENT)
    recorded = verify_frozen_scores(bench, report, analysis, manifest)
    panels = verify_supplement_panels(supplement)

    head, context_payload = context_head()
    _, captures = archived_inputs(data, m11_final._path(data, "baseline"))
    logs, all_games = darko._load_all_logs_and_games(
        data / "raw", parse_config(ADDENDUM.read_text())
    )
    index = BoxIndex.build(logs)
    published, _ = _published_games(data / "processed")
    pace = float(published["pace"])
    if abs(pace - EXPECTED_PACE) > 1e-9:
        raise ValueError(f"Frozen pace differs: {pace} vs {EXPECTED_PACE}")
    team = published["selected_team_config"]
    intercepts: dict[str, float] = {
        k: float(v) for k, v in manifest["development_intercepts"].items()
    }
    heads = manifest["heads"]
    sets = m11_final.ensembles()
    poss_weights = {
        k: np.asarray(w, dtype=np.float64)
        for k, w in analysis["development"]["possession_weights"].items()
    }
    game_weights = {
        k: np.asarray(w, dtype=np.float64)
        for k, w in analysis["development"]["game_weights"].items()
    }
    gaps: dict[str, float] = {}
    poss_parts: list[dict[str, NDArray[Any]]] = []
    game_parts: list[dict[str, NDArray[Any]]] = []
    annual: dict[int, dict[str, dict[int, tuple[float, float, float]]]] = {}
    recomputed_scores: dict[str, Any] = {}

    for label, (seasons, _) in COHORTS.items():
        arms = _adapters(data, frozen, seasons)
        with TemporaryDirectory(prefix="m12-reference-rows-") as tmp:
            rows = load_rows(data / "processed", list(seasons), Path(tmp))
        selected = match_possessions(rows, captures[label])
        actual_games = match_games(all_games, captures[label], list(seasons))
        checkpoints = {s: max(g.day for g in actual_games if g.season == s) for s in seasons}
        for season in seasons:
            annual[season] = {
                n: m11_run._player_table(a.snapshot(season, checkpoints[season]))
                for n, a in arms.items()
            }
        playoff = np.flatnonzero(rows.playoff)
        playoff_games = [
            g
            for g in all_games
            if g.season in seasons and g.playoff and g.home is not None and g.away is not None
        ]
        cuts: dict[str, Any] = {"regular": (selected, actual_games, None)}
        if playoff.size and playoff_games:
            cuts["playoffs"] = (playoff, playoff_games, checkpoints)
        for cut, (keys, cut_games, held) in cuts.items():
            key = label if cut == "regular" else f"{label}_playoffs"
            code = COHORT_LABELS.index(key)
            raw_team = m11_run.team_raw(
                cut_games,
                all_games,
                float(team["half_life"]),
                float(team["ridge"]),
                checkpoints=held,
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
            y = np.asarray(rows.y[keys], dtype=np.float64)
            base = head.level + head.offset(rows, keys)
            matched = {n: base + offense[n] + defense[n] for n in ALL_ARMS}
            calibrated = {n: matched[n] + intercepts[n] for n in ALL_ARMS}
            signals = {n: (offense[n], defense[n]) for n in ARMS}
            ens_all = ensemble_prediction(base, signals, poss_weights["all"], sets["all"])
            ens_base = ensemble_prediction(base, signals, poss_weights["base"], sets["base"])
            matched_scores = possession_scores(y, matched)
            cal_scores = possession_scores(y, calibrated)
            for arm in ALL_ARMS:
                _gap(
                    matched_scores[arm]["mse"],
                    float(bench_cohorts[key]["possessions"]["context_matched"]["mse"][arm]),
                    f"{key}:matched:{arm}",
                    gaps,
                )
                _gap(
                    cal_scores[arm]["mse"],
                    float(bench_cohorts[key]["possessions"]["context_calibrated"]["mse"][arm]),
                    f"{key}:calibrated:{arm}",
                    gaps,
                )
            for name, ens_pred in (("all", ens_all), ("base", ens_base)):
                got = possession_scores(y, {name: ens_pred})[name]
                _gap(
                    got["mse"],
                    PINNED_POSSESSION_ENSEMBLE[key][name]["mse"],
                    f"{key}:poss:{name}:mse",
                    gaps,
                )
                _gap(
                    got["var_mse"],
                    PINNED_POSSESSION_ENSEMBLE[key][name]["var_mse"],
                    f"{key}:poss:{name}:var_mse",
                    gaps,
                )
            margin = np.asarray([g.margin for g in cut_games], dtype=np.float64)
            game_preds: dict[MinutesView, dict[str, FloatArray]] = {"projected": {}, "actual": {}}
            game_probs: dict[str, FloatArray] = {}
            raws: dict[str, tuple[FloatArray]] = {}
            slots: tuple[MinutesView, ...] = ("projected", "actual")
            for slot in slots:
                for name, adapter in arms.items():
                    source = adapter if held is None else HeldRatings(adapter, dict(held))
                    raw, _ = game_raw(cut_games, index, source, pace, view=slot)
                    if slot == "projected":
                        raws[name] = (raw,)
                    pred_margin, prob = calibrate(raw, heads[slot][name])
                    game_preds[slot][name] = pred_margin
                    if slot == "projected":
                        game_probs[name] = prob
                    rmse = float(np.sqrt(np.mean((margin - pred_margin) ** 2)))
                    _gap(
                        rmse,
                        float(bench_cohorts[key]["games"][slot]["arms"][name]["margin_rmse"]),
                        f"{key}:{slot}:{name}",
                        gaps,
                    )
            # Baselines: team_daily raw margins are the same ridge team ratings used for
            # its possession signal; hca has a zero raw signal. Both use the frozen heads.
            baseline_raws = {
                "team_daily": np.asarray(raw_team, dtype=np.float64),
                "hca": np.zeros(margin.size),
            }
            for slot in slots:
                for arm, raw in baseline_raws.items():
                    pred_margin, prob = calibrate(raw, heads[slot][arm])
                    game_preds[slot][arm] = pred_margin
                    if slot == "projected":
                        game_probs[arm] = prob
                    rmse = float(np.sqrt(np.mean((margin - pred_margin) ** 2)))
                    _gap(
                        rmse,
                        float(bench_cohorts[key]["games"][slot]["arms"][arm]["margin_rmse"]),
                        f"{key}:{slot}:{arm}",
                        gaps,
                    )
            ens_game_all = ensemble_prediction(None, raws, game_weights["all"], sets["all"])
            ens_game_base = ensemble_prediction(None, raws, game_weights["base"], sets["base"])
            _gap(
                float(np.mean((margin - ens_game_all) ** 2)),
                PINNED_ENSEMBLE_MARGIN_MSE[key],
                f"{key}:game:all",
                gaps,
            )
            _gap(
                float(np.mean((margin - ens_game_base) ** 2)),
                PINNED_BASE_MARGIN_MSE[key],
                f"{key}:game:base",
                gaps,
            )
            recomputed_scores[key] = {
                "context_matched": matched_scores,
                "context_calibrated": cal_scores,
                "games": {
                    "projected": {
                        n: {"margin_rmse": float(np.sqrt(np.mean((margin - p) ** 2)))}
                        for n, p in game_preds["projected"].items()
                    }
                },
            }
            part: dict[str, NDArray[Any]] = {
                "game_id": np.asarray([rows.game_ids[rows.game[i]] for i in keys], dtype=np.int64),
                "possession_seq": np.asarray(rows.possession_seq[keys], dtype=np.int64),
                "season": np.asarray(rows.season[keys], dtype=np.int64),
                "day": np.asarray(rows.day[keys], dtype=np.int64),
                "y": y,
                "playoff": np.asarray(rows.playoff[keys], dtype=bool),
                "cohort": np.full(keys.size, code, dtype=np.int64),
                "ensemble_all": ens_all,
                "ensemble_base": ens_base,
            }
            for arm in ALL_ARMS:
                part[f"matched_{arm}"] = matched[arm]
                part[f"calibrated_{arm}"] = calibrated[arm]
            poss_parts.append(part)
            gpart: dict[str, NDArray[Any]] = {
                "game_id": np.asarray([g.game_id for g in cut_games], dtype=np.int64),
                "season": np.asarray([g.season for g in cut_games], dtype=np.int64),
                "day": np.asarray([g.day.toordinal() for g in cut_games], dtype=np.int64),
                "margin": margin,
                "playoff": np.full(margin.size, cut == "playoffs", dtype=bool),
                "cohort": np.full(margin.size, code, dtype=np.int64),
                "ensemble_all_projected": ens_game_all,
                "ensemble_base_projected": ens_game_base,
            }
            for arm in ALL_ARMS:
                gpart[f"projected_{arm}"] = game_preds["projected"][arm]
                gpart[f"actual_{arm}"] = game_preds["actual"][arm]
                gpart[f"projected_prob_{arm}"] = game_probs[arm]
            game_parts.append(gpart)
            print(f"m12 reference {key}", flush=True)
        del rows

    # Common player panels (supplement section 2), with IDs for reuse.
    panel_records: dict[str, Any] = {}
    for season in sorted(annual)[1:]:
        transition = f"{season - 1}_to_{season}"
        previous, current = annual[season - 1], annual[season]
        # Supplement definition: players every arm rates at BOTH endpoints.
        ids = sorted(set.intersection(*(set(previous[n]) & set(current[n]) for n in previous)))
        common = supp.common_panel(previous, current)
        if len(ids) != common["players"]:
            raise ValueError(f"{transition}: panel IDs differ from the common-panel definition")
        published_panel = supplement["year_to_year"][transition]["common_panel"]
        if common["players"] != published_panel["players"]:
            raise ValueError(f"{transition}: common panel size differs from the supplement")
        for arm in ARMS:
            for role in ("offense", "defense", "total"):
                _gap(
                    float(common["arms"][arm][role]),
                    float(published_panel["arms"][arm][role]),
                    f"{transition}:{arm}:{role}",
                    gaps,
                )
        panel_records[transition] = {"players": ids, "correlations": common["arms"]}

    possessions = {k: np.concatenate([p[k] for p in poss_parts]) for k in poss_parts[0]}
    games = {k: np.concatenate([p[k] for p in game_parts]) for k in game_parts[0]}
    counts = {
        label: {
            "possessions": int(np.sum(possessions["cohort"] == COHORT_LABELS.index(label))),
            "games": int(np.sum(games["cohort"] == COHORT_LABELS.index(label))),
            "game_id_sha256": game_id_digest(
                games["game_id"][games["cohort"] == COHORT_LABELS.index(label)].tolist()
            ),
        }
        for label in COHORT_LABELS
    }
    manifest_out: dict[str, Any] = {
        "version": REFERENCE_VERSION,
        "issue": 536,
        "evidence": "Experimental development evidence (Gold previously inspected, Silver "
        "development-exposed). Frozen #349 weights and heads applied unchanged; no refit.",
        "arms": list(ARMS),
        "base": list(BASE),
        "baselines": list(BASELINES),
        "exports": exports,
        "weights": {
            "possession_weights": analysis["development"]["possession_weights"],
            "game_weights": analysis["development"]["game_weights"],
            "members": analysis["development"]["members"],
            "sha256": recorded["weights_sha256"],
        },
        "intercepts": intercepts,
        "heads": heads,
        "context": {
            "level": head.level,
            "gamma": head.gamma.tolist(),
            "fit_through": str(head.fit_through),
            "columns": context_payload["columns"],
            "sha256": CONTEXT_SHA256,
        },
        "pace": pace,
        "team_config": {"half_life": float(team["half_life"]), "ridge": float(team["ridge"])},
        "minutes": {
            "projected": {
                "primary": True,
                "description": "#39 historical minutes projection (earlier games only), frozen pace",
            },
            "actual": {
                "primary": False,
                "diagnostic": True,
                "description": "Oracle actual minutes; diagnostic only, never the pregame view",
            },
        },
        "scoring": {
            "possession_primary": PRIMARY_POSSESSION_VIEW,
            "possession_calibrated": CALIBRATED_POSSESSION_VIEW,
            "level_free": "var_mse = mse - mean_error^2 (mean_error = mean(y - prediction))",
            "game_primary": PRIMARY_GAME_VIEW,
        },
        "counts": counts,
        "scores": {
            "possessions": {
                label: {
                    "context_matched": {
                        a: {
                            "mse": float(
                                bench_cohorts[label]["possessions"]["context_matched"]["mse"][a]
                            )
                        }
                        for a in ALL_ARMS
                    },
                    "context_calibrated": {
                        a: {
                            "mse": float(
                                bench_cohorts[label]["possessions"]["context_calibrated"]["mse"][a]
                            )
                        }
                        for a in ALL_ARMS
                    },
                }
                for label in COHORT_LABELS
            },
            "games": {
                label: {
                    "projected": {
                        a: {
                            "margin_rmse": float(
                                bench_cohorts[label]["games"]["projected"]["arms"][a]["margin_rmse"]
                            )
                        }
                        for a in ALL_ARMS
                    },
                    "actual": {
                        a: {
                            "margin_rmse": float(
                                bench_cohorts[label]["games"]["actual"]["arms"][a]["margin_rmse"]
                            )
                        }
                        for a in ALL_ARMS
                    },
                }
                for label in COHORT_LABELS
            },
        },
        "common_panels": panel_records,
        "input_hashes": {
            "freeze": freeze_sha,
            "report": supp.REPORT_SHA256,
            "benchmark": benchmark_sha,
            "analysis": sha256_file(analysis_path),
            "manifest": sha256_file(benchmark / "manifest.json"),
            "context": CONTEXT_SHA256,
            "calibration_game_key_sha256": manifest.get("calibration_game_key_sha256"),
        },
        "recorded_checks": recorded,
        "supplement_panels": panels,
        "recomputed_max_gap": max(gaps.values()) if gaps else 0.0,
        "recomputed_checks": len(gaps),
    }
    fixture = ReferenceFixture(possessions=possessions, games=games, manifest=manifest_out)
    paths = write_fixture(fixture, output)
    loaded = read_fixture(output)
    summary = verify_fixture(loaded)
    return {**paths, "summary": summary, "recorded": recorded}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--benchmark", type=Path, default=m11_final.OUTPUT / "m11")
    parser.add_argument("--analysis", type=Path, default=m11_final.OUTPUT / "analysis.json")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = replay(args.data.resolve(), args.benchmark, args.analysis, args.output)
    write_json(args.output / "replay-summary.json", result)


if __name__ == "__main__":
    main()
