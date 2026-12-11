"""M11 v1 six-model benchmark (#348): freeze manifest, shared run, supplement and report.

The registered harness (``bil.evaluation.m11_run``) is not edited. ``shared`` runs it with
three canonical models, loaded through a thin wrapper:

- ``epm_v2`` with its native head and #218 cold-proxy replacement
  (``bil.models.epm.v2_validate.native_heads``; ADR-0062, maintainer decision of 2026-12-09);
- ``pipm_classic`` and ``bpm_bpm2`` with their frozen replacement split as the cold prior, so
  game predictions use each frozen model's game replacement value (-2.0), as the protocol's
  "Rating contract and clocks" section requires. The #332 and #338 shared tables used 0.

The wrapper also widens ``m11_run.REFERENCES`` to every arm, so every possession, segment
and game view carries head-to-head paired intervals. ``supplement`` adds week-clustered
possession intervals and paired ``var_mse`` intervals on the same keys. ``report`` writes
``docs/research/m11-v1-benchmark.json``.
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
from bil.evaluation import m11_inputs, m11_run
from bil.evaluation.m11 import ContextHead, possession_ratings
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
from bil.models.rapm.multiseason import _reindex, paired_delta, week_clusters
from bil.models.spm_build import checked_file, read_json

FloatArray = NDArray[np.float64]
ROOT = RESEARCH.parents[1]
FREEZE = RESEARCH / "m11-v1-freeze.json"
REPORT = RESEARCH / "m11-v1-benchmark.json"
# One registered arm per family: each family's documented reference arm (#348 scope).
# Pair signs follow this order, so contrasts read epm_v2 - ei_daily as in #438.
ARMS = ("epm_v2", "ei_daily", "darko_dpm", "lebron", "openrapm", "pipm_classic", "bpm_bpm2")
ALL = (*ARMS, *BASELINES)
CANONICAL = ("epm_v2", "pipm_classic", "bpm_bpm2")
PATHS = {
    "cache": "processed/m11/issue-347-four-model-v1/rating-cache",
    "baseline": "processed/openrapm/v3-run/baseline.npz",
    "epm_exports": "processed/epm_v2/outer-v1/combined",
    "pipm_exports": "processed/pipm-validation-v1/native",
    "bpm_exports": "processed/bpm-validation-v2/native",
    "pipm_build": "processed/pipm-rating-v2",
    "bpm_build": "processed/bpm-rating-v4",
}
FREEZES = {
    "ei_daily": "darko/m9_dpm_validation_v2.json (M9.6 archive)",
    "darko_dpm": "darko/m9_dpm_validation_v2.json (M9.6 archive)",
    "epm_v2": "epm-freeze-v3.json",
    "lebron": "lebron-freeze-v2.json",
    "openrapm": "openrapm-freeze-v3.json",
    "pipm_classic": "pipm-freeze-v1.json",
    "bpm_bpm2": "bpm-freeze-v3.json",
}
# ADR-0058: the #403 harness amendment changed these PIPM-hashed files, so pipm-freeze-v1 is
# historical for the harness. Its rating code and inputs are otherwise checked unchanged.
PIPM_HARNESS_DRIFT = frozenset(
    {
        "code_sha256:src/bil/evaluation/m11.py",
        "code_sha256:src/bil/evaluation/m11_run.py",
        "inputs_sha256:m11_protocol",
    }
)
EXCLUDED = {
    "pipm_refit": "second #332 primary arm; pipm_classic is PIPM's documented reference arm",
    "epm_v1_replay": "#438 parity arm; ei_daily stays as the EPM v1 continuity arm",
    "lebron-2026": "not in the M11 rating cache (bpm-freeze-v3 comparators)",
    "pipm and bpm ablation arms": "ablations of their own validations, not reference arms",
    "lebron_native": "same-day LEBRON v2 release parity export, scored inside m11_run only",
}


def _path(data: Path, key: str) -> Path:
    return data / PATHS[key]


# --- freeze manifest ---------------------------------------------------------------------------


def _git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def _clean_src() -> str:
    if _git("status", "--porcelain", "--", "src", "docs/research/m11-benchmark-protocol.md"):
        raise ValueError("Commit the source tree and protocol before freezing or scoring")
    return _git("rev-parse", "HEAD")


def pipm_harness_drift(frozen: Mapping[str, Any], current: Mapping[str, Any]) -> list[str]:
    """Entries of the PIPM freeze that differ at HEAD; only the ADR-0058 harness may drift."""
    if set(frozen) != set(current):
        raise ValueError("PIPM freeze record keys changed")
    drift = []
    for key in frozen:
        if frozen[key] == current[key]:
            continue
        if key not in ("code_sha256", "inputs_sha256") or set(frozen[key]) != set(current[key]):
            raise ValueError(f"PIPM freeze drifted outside the harness: {key}")
        drift += [f"{key}:{n}" for n in frozen[key] if frozen[key][n] != current[key][n]]
    if not set(drift) <= PIPM_HARNESS_DRIFT:
        raise ValueError(f"PIPM freeze drifted outside the harness: {sorted(drift)}")
    return sorted(drift)


def _native_export(exports: Path, model: str, freeze_digest: str) -> dict[str, Any]:
    native = read_json(exports / "native.json")
    if native["freeze_sha256"] != freeze_digest:
        raise ValueError(f"{model}: exports were made under a different freeze")
    path = exports / f"{model}.parquet"
    checked_file(path, native["exports_sha256"][model])
    return {
        "artifact": str(path),
        "artifact_sha256": native["exports_sha256"][model],
        "native_json_sha256": sha256_file(exports / "native.json"),
        "export_git_commit": native["git_commit"],
    }


def record(data: Path) -> dict[str, Any]:
    """Everything the shared run binds, recomputed from the checked-out freezes and artifacts."""
    from bil.models.bpm import validation as bpm_validation
    from bil.models.epm import v2_outer, v2_validate
    from bil.models.lebron import validation as lebron
    from bil.models.pipm import validation as pipm_validation

    cache = _path(data, "cache")
    receipt = m11_inputs.verify_cache(cache, required={"outer", "development", "lebron"})
    bpm_digest = bpm_validation.check_freeze(
        _path(data, "bpm_build"), _path(data, "pipm_build"), cache
    )
    pipm_frozen = read_json(RESEARCH / "pipm-freeze-v1.json")
    pipm_current = json.loads(json.dumps(pipm_validation.record(_path(data, "pipm_build"), cache)))
    pipm_drift = pipm_harness_drift(pipm_frozen, pipm_current)
    pipm_digest = sha256_file(RESEARCH / "pipm-freeze-v1.json")
    epm = v2_outer.check_freeze()
    epm_exports = _path(data, "epm_exports")
    epm_index = v2_validate.verify_exports(epm_exports)
    epm_config = v2_validate.canonical(epm_exports)["epm_v2"][1]
    if epm_config != epm["configuration_sha256"]:
        raise ValueError("epm_v2 export config hash differs from the freeze")
    if epm_index != read_json(RESEARCH / "epm-validation-v2.json")["exports"]["index"]:
        raise ValueError("epm_v2 exports differ from the #438 validated exports")
    lebron_freeze = read_json(RESEARCH / "lebron-freeze-v2.json")
    lebron.check_freeze(lebron_freeze)
    darko = data / "processed" / lebron.DARKO_ARCHIVE
    checked_file(darko, lebron.DARKO_ARCHIVE_SHA256)
    openrapm_release = read_json(RESEARCH / "openrapm-validation-v3-results.json")
    if openrapm_release["freeze_sha256"] != sha256_file(RESEARCH / "openrapm-freeze-v3.json"):
        raise ValueError("OpenRAPM release/freeze mismatch")
    baseline = _path(data, "baseline")
    checked_file(baseline, openrapm_release["baseline_export"])
    cold = {
        "pipm_classic": [float(x) for x in pipm_frozen["predictor"]["cold_prior"]],
        "bpm_bpm2": [float(x) for x in read_json(bpm_validation.FREEZE)["predictor"]["cold_prior"]],
    }
    models: dict[str, Any] = {
        "ei_daily": {
            "family": "EPM v1 (BIL incumbent, M9.6 daily replay; continuity arm)",
            "source": "M11 rating cache, model_id ei_daily",
            "config_hash": lebron.DARKO_ARCHIVE_SHA256,
        },
        "darko_dpm": {
            "family": "DARKO (internal M9.6 v2 DPM)",
            "source": "M11 rating cache, model_id darko_dpm",
            "config_hash": lebron.DARKO_ARCHIVE_SHA256,
        },
        "lebron": {
            "family": "LEBRON v2 classic_A, lag-1 benchmark rater",
            "source": "M11 rating cache, model_id lebron",
            "config_hash": sha256_file(RESEARCH / "lebron-freeze-v2.json"),
        },
        "openrapm": {
            "family": "OpenRAPM v3",
            "source": "processed/openrapm/v3/asof/<season>/ratings.parquet",
            "config_hash": sha256_file(RESEARCH / "openrapm-freeze-v3.json"),
            "release_sha256": sha256_file(RESEARCH / "openrapm-validation-v3-results.json"),
            "partitions_sha256": {
                k: v["ratings_sha256"]
                for k, v in openrapm_release["health"]["partitions"].items()
                if k.startswith("asof/")
            },
        },
        "epm_v2": {
            "family": "EPM v2 (#438)",
            "config_hash": epm_config,
            "artifact": str(epm_exports / "epm_v2.parquet"),
            "artifact_sha256": epm_index["files"]["epm_v2.parquet"],
            "heads_sha256": epm_index["files"]["heads.parquet"],
            "exports_index_sha256": sha256_file(epm_exports / "index.json"),
            "loader": "bil.models.epm.v2_validate.native_heads: native head and #218 cold proxy",
        },
        "pipm_classic": {
            "family": "PIPM classic (#332)",
            "config_hash": pipm_digest,
            **_native_export(_path(data, "pipm_exports"), "pipm_classic", pipm_digest),
            "cold_prior": cold["pipm_classic"],
            "freeze_status": "historical for the M11 harness only (ADR-0058)",
            "freeze_drift_at_head": pipm_drift,
        },
        "bpm_bpm2": {
            "family": "BPM 2.0 (#338)",
            "config_hash": bpm_digest,
            **_native_export(_path(data, "bpm_exports"), "bpm_bpm2", bpm_digest),
            "cold_prior": cold["bpm_bpm2"],
        },
    }
    for name, entry in models.items():
        entry["freeze"] = FREEZES[name]
        if FREEZES[name].endswith(".json"):
            entry["freeze_sha256"] = sha256_file(RESEARCH / FREEZES[name])
    for entry in models.values():
        if "artifact" in entry:
            entry["artifact"] = str(Path(entry["artifact"]).relative_to(data))
    return {
        "version": "m11-v1-freeze",
        "issue": 348,
        "evidence": "Experimental. Gold 2023-25 previously inspected; Silver 2025-26 "
        "development-exposed (ADR-0051).",
        "decisions": {
            "primary_possession_view": "context_matched (ADR-0058; #348 decision of 2026-12-09, "
            "option 1)",
            "co_reported": "var_mse with mean_error and bias_sq beside context_matched; team-game "
            "margin RMSE and win log loss",
            "secondary": "context_calibrated (ADR-0058 snapshot-composition drift caveat), "
            "context_free, native diagnostic",
            "epm": "epm_v2 with native head and #218 cold proxy; ei_daily kept for continuity "
            "(ADR-0062; #348 decision of 2026-12-09)",
            "game_replacement": "pipm_classic and bpm_bpm2 use their frozen cold prior for game "
            "predictions (protocol: the frozen model's game replacement value). Outcome "
            "exposure: chosen after the #332/#338 shared game tables (cold 0, a registered "
            "known deviation of those freezes) were seen. A Gemini review the maintainer shared on "
            "2026-12-10 reported the effect as about 0.007-0.010 actual-minutes and <= 0.00002 "
            "projected-minutes margin RMSE; BIL did not reproduce that measurement",
            "references": "every arm is a paired reference (head-to-head)",
        },
        "arms": list(ARMS),
        "baselines": list(BASELINES),
        "models": models,
        "game_replacement_total": {
            "ei_daily": "M9.6 replay cold pair per date",
            "darko_dpm": "M9.6 replay cold pair per date",
            "lebron": -2.7,
            "openrapm": 0.0,
            "epm_v2": "#218 cold proxy per origin",
            "pipm_classic": sum(cold["pipm_classic"]),
            "bpm_bpm2": sum(cold["bpm_bpm2"]),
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
            )
        },
        "m96_archive": {
            "path": str(lebron.DARKO_ARCHIVE),
            "sha256": lebron.DARKO_ARCHIVE_SHA256,
        },
        "protocol_sha256": sha256_file(m11_run.PROTOCOL),
        "context_sha256": sha256_file(m11_run.CONTEXT_FREEZE),
        "cohorts": {label: [list(s), e] for label, (s, e) in COHORTS.items()},
        "playoffs": "each cohort's playoffs, ratings held at the last regular-season game "
        "date's pregame checkpoint",
        "unadmitted": {
            "silver_preliminary_2026_27": "no cohort pin and no 2026-27 daily exports for any of "
            "the six models",
            "future_untouched": "awaiting an authorized cohort pin (#349)",
        },
        "bootstrap": {"resamples": BOOTSTRAP_RESAMPLES, "seed": BOOTSTRAP_SEED},
        "clusters": {"game": "game_id", "week": "ISO calendar week of the game date"},
    }


def freeze(data: Path) -> None:
    commit = _clean_src()
    write_json(FREEZE, {"code_commit": commit, **record(data)})


def check(data: Path) -> dict[str, Any]:
    """The committed freeze manifest, refusing if code, protocol or any binding moved."""
    head = _clean_src()
    committed = subprocess.check_output(
        ["git", "show", f"HEAD:{FREEZE.relative_to(ROOT)}"], cwd=ROOT
    )
    if committed != FREEZE.read_bytes():
        raise ValueError("Commit the M11 v1 freeze manifest before scoring")
    frozen: dict[str, Any] = json.loads(committed)
    moved = _git(
        "diff",
        "--name-only",
        frozen["code_commit"],
        head,
        "--",
        "src",
        "docs/research/m11-benchmark-protocol.md",
        "docs/research/m11-context-freeze.json",
    )
    if moved:
        raise ValueError(f"Code changed since the freeze commit: {moved}")
    current = json.loads(json.dumps(record(data)))
    changed = [key for key in current if frozen.get(key) != current[key]]
    if changed:
        raise ValueError(f"Bindings differ from the freeze manifest: {changed}")
    return frozen


# --- loaders -----------------------------------------------------------------------------------


def with_cold(ratings: DailyRatings, cold: tuple[float, float]) -> DailyRatings:
    """Attach a frozen replacement split; it reaches only game totals and native views."""
    days = {key: dataclasses.replace(s, cold=cold) for key, s in ratings.days.items()}
    return dataclasses.replace(ratings, days=days)


@contextmanager
def cold_priors(cold: Mapping[str, tuple[float, float]]) -> Iterator[None]:
    """Wrap M11's canonical loader and widen its paired references to every arm."""
    loader = getattr(m11_inputs, "canonical_parquet")  # noqa: B009
    references = m11_run.REFERENCES

    def wrapped(model: str, config_hash: str, path: Path) -> DailyRatings:
        ratings = loader(model, config_hash, path)
        return with_cold(ratings, cold[model]) if model in cold else ratings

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

    cold = {
        name: (
            float(frozen["models"][name]["cold_prior"][0]),
            float(frozen["models"][name]["cold_prior"][1]),
        )
        for name in ("pipm_classic", "bpm_bpm2")
    }
    with native_heads(_path(data, "epm_exports")), cold_priors(cold):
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
        output / "m11-v1-binding.json",
        {"freeze_sha256": sha256_file(FREEZE), "code_commit": frozen["code_commit"]},
    )


# --- supplement --------------------------------------------------------------------------------


def paired_var_delta(
    y: FloatArray,
    model: FloatArray,
    reference: FloatArray,
    clusters: Mapping[str, NDArray[np.int64]],
    *,
    resamples: int = BOOTSTRAP_RESAMPLES,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Paired ``var_mse`` difference (model minus reference) with cluster-bootstrap intervals.

    ``var_mse = MSE - mean_error²`` per arm, recomputed on every resample from cluster sums.
    """
    a, b = y - model, y - reference
    weights = (a**2 - b**2, a, b)

    def stat(n: Any, d: Any, ea: Any, eb: Any) -> Any:
        return d / n - (ea / n) ** 2 + (eb / n) ** 2

    out: dict[str, Any] = {"delta": float(stat(y.size, *(w.sum() for w in weights)))}
    for name, cluster in clusters.items():
        index = _reindex(cluster)
        size = int(np.max(index)) + 1
        sums = [np.bincount(index, weights=w, minlength=size) for w in weights]
        counts = np.bincount(index, minlength=size).astype(np.float64)
        pick = np.random.default_rng(seed).integers(0, size, size=(resamples, size))
        values = stat(counts[pick].sum(axis=1), *(s[pick].sum(axis=1) for s in sums))
        low, high = np.percentile(values, [2.5, 97.5])
        out[f"ci95_{name}"] = [float(low), float(high)]
    return out


def pairs(names: Sequence[str]) -> list[tuple[str, str]]:
    """Unordered head-to-head pairs in registered arm order."""
    return list(combinations(names, 2))


def head_to_head(
    y: FloatArray, predictions: Mapping[str, FloatArray], clusters: Mapping[str, Any]
) -> dict[str, Any]:
    return {
        f"{a}_minus_{b}": {
            "mse": paired_delta(y, predictions[a], predictions[b], dict(clusters)),
            "var_mse": paired_var_delta(y, predictions[a], predictions[b], clusters),
        }
        for a, b in pairs([n for n in ALL if n in predictions])
    }


def _reproduces(
    y: FloatArray, predictions: Mapping[str, FloatArray], published: Mapping[str, float]
) -> float:
    if set(predictions) != set(published):
        raise ValueError("The supplement arms differ from the M11 run")
    gaps = [abs(float(np.mean((y - p) ** 2)) - published[n]) for n, p in predictions.items()]
    if max(gaps) > 1e-9:
        raise ValueError(f"The supplement does not reproduce the M11 run (max gap {max(gaps)})")
    return max(gaps)


def supplement(data: Path, benchmark: Path, output: Path) -> None:
    from bil.models.darko import validation as darko
    from bil.models.expected_impact_outer import ADDENDUM, parse_config
    from bil.models.refresh_cadence import _published_games

    frozen = check(data)
    binding = read_json(benchmark / "m11-v1-binding.json")
    if binding["freeze_sha256"] != sha256_file(FREEZE):
        raise ValueError("The benchmark was run under a different freeze manifest")
    result = read_json(benchmark / "benchmark.json")["cohorts"]
    intercepts = read_json(benchmark / "manifest.json")["development_intercepts"]
    context = read_json(m11_run.CONTEXT_FREEZE)
    head = ContextHead(
        context["level"], np.asarray(context["gamma"]), date.fromisoformat(context["fit_through"])
    )
    _, captures = archived_inputs(data, _path(data, "baseline"))
    _, games = darko._load_all_logs_and_games(data / "raw", parse_config(ADDENDUM.read_text()))
    published, _ = _published_games(data / "processed")
    pace = float(published["pace"])
    team = published["selected_team_config"]
    sources = canonical(data, frozen)
    out: dict[str, Any] = {}
    for label, (seasons, _) in COHORTS.items():
        with TemporaryDirectory(prefix="m11-v1-supplement-") as tmp:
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
        cuts: dict[str, Any] = {"regular": (selected, actual_games, None)}
        if playoff.size and playoff_games:
            cuts["playoffs"] = (playoff, playoff_games, checkpoints)
        with loaders(data, frozen):
            adapters = {
                n: load_rating_adapter(
                    n,
                    data,
                    _path(data, "cache") / "replay.duckdb",
                    seasons,
                    canonical=sources.get(n),
                )
                for n in ARMS
            }
        for cut, (keys, cut_games, held) in cuts.items():
            raw = m11_run.team_raw(
                cut_games, games, team["half_life"], team["ridge"], checkpoints=held
            )
            by_game = {g.game_id: x for g, x in zip(cut_games, raw, strict=True)}
            team_signal = np.array([by_game.get(rows.game_ids[i], 0.0) for i in rows.game[keys]])
            signal = {
                "team_daily": team_signal * rows.context[keys, 0] * 50 / pace,
                "hca": np.zeros(keys.size),
            }
            for name, adapter in adapters.items():
                source = adapter if held is None else HeldRatings(adapter, held)
                signal[name] = possession_ratings(rows, keys, source).signal
            y = rows.y[keys]
            clusters = {"game": rows.game[keys], "week": week_clusters(rows.day[keys])}
            base = head.level + head.offset(rows, keys)
            matched = {n: base + signal[n] for n in ALL}
            calibrated = {n: matched[n] + intercepts[n] for n in ALL}
            key = label if cut == "regular" else f"{label}_playoffs"
            views = result[key]["possessions"]
            out[key] = {
                "possessions": int(y.size),
                "m11_mse_max_gap": max(
                    _reproduces(y, matched, views["context_matched"]["mse"]),
                    _reproduces(y, calibrated, views["context_calibrated"]["mse"]),
                ),
                "context_matched": head_to_head(y, matched, clusters),
                "context_calibrated": head_to_head(y, calibrated, clusters),
            }
            print(f"supplement {key}", flush=True)
    write_json(
        output,
        {
            "benchmark_sha256": sha256_file(benchmark / "benchmark.json"),
            "freeze_sha256": sha256_file(FREEZE),
            "cohorts": out,
        },
    )


# --- public report -----------------------------------------------------------------------------


def _pick(mapping: Mapping[str, Any], names: Sequence[str] = ALL) -> dict[str, Any]:
    return {n: mapping[n] for n in names if n in mapping}


def _unordered(paired: Mapping[str, Any], names: Sequence[str] = ALL) -> dict[str, Any]:
    keys = {f"{a}_minus_{b}" for a, b in pairs(names)}
    return {k: v for k, v in paired.items() if k in keys}


def _possessions(
    block: Mapping[str, Any], segments: bool, names: Sequence[str] = ALL
) -> dict[str, Any]:
    out = {
        "possessions": block["possessions"],
        "games": block["games"],
        "mse": _pick(block["mse"], names),
        "decomposition": _pick(block["decomposition"], names),
        "paired": _unordered(block["paired"], names),
    }
    if segments:
        out["segments"] = {
            key: {
                "possessions": seg["possessions"],
                "games": seg["games"],
                "mse": _pick(seg["mse"], names),
                "decomposition": _pick(seg["decomposition"], names),
                "paired": _unordered(seg["paired"], names),
            }
            for key, seg in block["segments"].items()
        }
    return out


def _games(block: Mapping[str, Any], names: Sequence[str] = ALL) -> dict[str, Any]:
    return {
        slot: {
            "games": scores["games"],
            "arms": {
                n: {k: v for k, v in m.items() if k != "calibration"}
                | {
                    "calibration_slope": m["calibration"]["slope"],
                    "calibration_intercept": m["calibration"]["intercept"],
                }
                for n, m in _pick(scores["arms"], names).items()
            },
            "paired": _unordered(scores["paired"], names),
        }
        for slot, scores in block.items()
    }


def leaderboard(scores: Mapping[str, float]) -> list[str]:
    return sorted(scores, key=lambda n: (scores[n], n))


def summarize(benchmark: Mapping[str, Any], names: Sequence[str] = ALL) -> dict[str, Any]:
    cohorts: dict[str, Any] = {}
    for label, block in benchmark["cohorts"].items():
        playoff = label.endswith("_playoffs")
        entry: dict[str, Any] = {
            "exposure": block["exposure"],
            "possessions": {
                view: _possessions(
                    scores, segments=not playoff and view != "context_free", names=names
                )
                for view, scores in block["possessions"].items()
            },
            "games": _games(block["games"], names),
        }
        entry["leaderboards"] = {
            "context_matched_mse": leaderboard(entry["possessions"]["context_matched"]["mse"]),
            "var_mse": leaderboard(
                {
                    n: d["var_mse"]
                    for n, d in entry["possessions"]["context_matched"]["decomposition"].items()
                }
            ),
            **{
                f"{slot}_{measure}": leaderboard(
                    {n: m[measure] for n, m in entry["games"][slot]["arms"].items()}
                )
                for slot in m11_run.SLOTS
                for measure in ("margin_rmse", "log_loss")
            },
        }
        if playoff:
            entry["rating_checkpoints"] = block["rating_checkpoints"]
        else:
            entry["native"] = {
                "mse": _pick(block["native"]["mse"], names),
                "paired": block["native"]["paired"],
            }
            entry["native_minus_shared_mse"] = _pick(block["native_minus_shared_mse"], names)
            entry["native_context_only_minus_shared"] = _pick(
                block["native_context_only_minus_shared"], names
            )
            entry["coverage"] = _pick(block["coverage"], names)
            entry["role_only_context_matched"] = {
                role: {
                    "mse": _pick(s["mse"], names),
                    "decomposition": _pick(s["decomposition"], names),
                    "paired": s["paired"],
                }
                for role, s in block["role_only_context_matched"].items()
            }
            entry["rookie_possessions"] = block["rookie_possessions"]
            entry["m9_parity_absolute_error"] = block["m9_parity_absolute_error"]
            entry["reference_native_possession_mse"] = block["reference_native_possession_mse"]
        cohorts[label] = entry
    return {"cohorts": cohorts, "player_diagnostics": benchmark["player_diagnostics"]}


def report(benchmark: Path, supplement_path: Path) -> dict[str, Any]:
    bench = read_json(benchmark / "benchmark.json")
    manifest = read_json(benchmark / "manifest.json")
    supp = read_json(supplement_path)
    if supp["freeze_sha256"] != sha256_file(FREEZE):
        raise ValueError("The supplement was computed under a different freeze manifest")
    if supp["benchmark_sha256"] != sha256_file(benchmark / "benchmark.json"):
        raise ValueError("The supplement was computed on a different benchmark")
    binding = read_json(benchmark / "m11-v1-binding.json")
    if binding["freeze_sha256"] != sha256_file(FREEZE):
        raise ValueError("The benchmark was run under a different freeze manifest")
    if set(manifest["adapter_config_hashes"]) != set(ARMS):
        raise ValueError("The benchmark arms differ from the registered M11 v1 arms")
    return {
        "version": "m11-v1-benchmark",
        "issue": 348,
        "evidence": "Experimental. Gold 2023-25 previously inspected; Silver 2025-26 "
        "development-exposed (ADR-0051). No untouched cohort was scored.",
        "freeze_sha256": binding["freeze_sha256"],
        "code_commit": binding["code_commit"],
        "arms": list(ARMS),
        "baselines": list(BASELINES),
        "m11": {
            "commit": manifest["commit"],
            "protocol_sha256": manifest["protocol_sha256"],
            "context_sha256": manifest["context_sha256"],
            "adapter_config_hashes": manifest["adapter_config_hashes"],
            "canonical_artifact_hashes": manifest["canonical_artifact_hashes"],
            "development_intercepts": _pick(manifest["development_intercepts"]),
            "development_possessions": manifest["development_possessions"],
            "calibration_games": manifest["calibration_games"],
            "heads": manifest["heads"],
            "runtime_seconds": manifest["runtime_seconds"],
            "peak_memory_mib": manifest["peak_memory_mib"],
            "outputs_sha256": manifest["outputs_sha256"],
        },
        "results": summarize(bench),
        "head_to_head": supp["cohorts"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("freeze", "shared", "supplement", "report"))
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument(
        "--benchmark", type=Path, default=Path("data/processed/m11/issue-348-m11-v1/m11")
    )
    parser.add_argument(
        "--supplement",
        type=Path,
        default=Path("data/processed/m11/issue-348-m11-v1/supplement.json"),
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    data = args.data.resolve()
    if args.command == "freeze":
        freeze(data)
    elif args.command == "shared":
        shared(data, args.benchmark)
    elif args.command == "supplement":
        supplement(data, args.benchmark, args.supplement)
    else:
        write_json(args.output or REPORT, report(args.benchmark, args.supplement))


if __name__ == "__main__":
    main()
