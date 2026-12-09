"""Outer validation of the frozen EPM v2 on the M11 harness (#438, protocol §8–§9, addendum 2).

- ``shared`` runs ``m11_run.run`` with the canonical ``epm_v2`` and ``epm_v1_replay`` exports.
  A loader wrapper attaches each origin's native head (residual intercept, context and the
  role cold pair), as the M9.6 replay does for ``ei_daily``. The harness is not edited.
- ``supplement`` recomputes the key possession contrasts with M11's own functions on the same
  keys, adds Monday-week cluster intervals and scores the outer opening K0.
- ``report`` writes the public summary, ``docs/research/epm-validation-v2.json``.
- ``diagnostic`` is the post-freeze descriptive #225 agreement (§9). It runs only after the
  report exists.
"""

from __future__ import annotations

import argparse
import dataclasses
import subprocess
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import replace
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.data.pilot_sources import sha256_file, write_json
from bil.evaluation import m11_inputs, m11_ratings, m11_run
from bil.evaluation.m11 import ContextHead, possession_ratings
from bil.evaluation.m11_inputs import (
    COHORTS,
    archived_inputs,
    load_rating_adapter,
    load_rows,
    match_possessions,
)
from bil.evaluation.m11_ratings import DailyRatings, HeldRatings, RatingAdapter
from bil.models.epm.v2_outer import (
    FREEZE_SHA256,
    GAMMA,
    MODELS,
    SILVER,
    SILVER_END,
    check_freeze,
    season_dates,
    silver_points,
    silver_view,
)
from bil.models.epm.v2_select import K0_MIN_POSSESSIONS, K0_PENALTIES, k0_guardrail
from bil.models.rapm.final_history_inner_score import _scored_points
from bil.models.rapm.final_history_inputs import HistorySource, _forecast, _subset
from bil.models.rapm.multiseason import (
    REPO_ROOT,
    assemble,
    build_matrix,
    paired_delta,
    week_clusters,
)
from bil.models.rapm.targets import fit_joint
from bil.models.spm_build import checked_file, read_json

FloatArray = NDArray[np.float64]
RESEARCH = REPO_ROOT / "docs" / "research"
REPORT = RESEARCH / "epm-validation-v2.json"
OUTER = (2023, 2024, 2025)
SHOWN = ("ei_daily", "epm_v2", "epm_v1_replay", "darko_dpm", "team_daily", "hca")
CONTRASTS = (
    ("epm_v2", "ei_daily"),
    ("epm_v2", "epm_v1_replay"),
    ("epm_v1_replay", "ei_daily"),
)


# --- exports and native heads ------------------------------------------------------------------


def verify_exports(exports: Path) -> dict[str, Any]:
    index: dict[str, Any] = read_json(exports / "index.json")
    for name, digest in index["files"].items():
        checked_file(exports / name, digest)
    return index


def canonical(exports: Path) -> dict[str, tuple[Path, str]]:
    """M11 canonical sources: one Parquet per model, under its recorded config hash."""
    out = {}
    with duckdb.connect() as db:
        for model in MODELS:
            path = exports / f"{model}.parquet"
            rows = db.execute(
                f"SELECT DISTINCT config_hash FROM read_parquet('{_quote(path)}')"
            ).fetchall()
            if len(rows) != 1:
                raise ValueError(f"{model}: expected one config hash")
            out[model] = (path, str(rows[0][0]))
    return out


def _quote(path: Path) -> str:
    return str(path).replace("'", "''")


def load_heads(path: Path) -> dict[tuple[str, int, date], tuple[float, FloatArray, float, float]]:
    with duckdb.connect() as db:
        rows = db.execute(
            f"SELECT model_id, season, as_of_date, level, {', '.join(GAMMA)}, cold_o, cold_d "
            f"FROM read_parquet('{_quote(path)}')"
        ).fetchall()
    heads = {}
    for model, season, day, level, *rest in rows:
        gamma = np.asarray(rest[: len(GAMMA)], dtype=np.float64)
        heads[str(model), int(season), day] = (
            float(level),
            gamma,
            float(rest[-2]),
            float(rest[-1]),
        )
    return heads


def with_heads(
    ratings: DailyRatings,
    heads: Mapping[tuple[str, int, date], tuple[float, FloatArray, float, float]],
) -> DailyRatings:
    days = {}
    for (season, day), snapshot in ratings.days.items():
        level, gamma, cold_o, cold_d = heads[ratings.model_id, season, day]
        days[season, day] = dataclasses.replace(
            snapshot, native_level=level, native_gamma=gamma, cold=(cold_o, cold_d)
        )
    return DailyRatings(ratings.model_id, ratings.config_hash, days, ratings.carry)


@contextmanager
def native_heads(exports: Path) -> Iterator[None]:
    """Attach EPM v2 native heads in M11's canonical loader; other models stay untouched."""
    heads = load_heads(exports / "heads.parquet")
    loader = m11_ratings.canonical_parquet
    previous = getattr(m11_inputs, "canonical_parquet")  # noqa: B009

    def wrapped(model: str, config_hash: str, path: Path) -> DailyRatings:
        ratings = loader(model, config_hash, path)
        return with_heads(ratings, heads) if model in MODELS else ratings

    setattr(m11_inputs, "canonical_parquet", wrapped)  # noqa: B010
    try:
        yield
    finally:
        setattr(m11_inputs, "canonical_parquet", previous)  # noqa: B010


def _clean_tree() -> str:
    if subprocess.check_output(["git", "status", "--porcelain", "--", "src"], cwd=REPO_ROOT):
        raise ValueError("Commit the source tree before scoring")
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, text=True).strip()


def shared(data: Path, cache: Path, baseline: Path, exports: Path, output: Path) -> None:
    _clean_tree()
    check_freeze()
    index = verify_exports(exports)
    sources = canonical(exports)
    with native_heads(exports):
        m11_run.run(data, cache, baseline, output, canonical=sources)
    write_json(
        output / "epm-v2-binding.json",
        {
            "freeze_sha256": FREEZE_SHA256,
            "exports_index_sha256": sha256_file(exports / "index.json"),
            "exports": index,
            "config_hashes": {m: h for m, (_, h) in sources.items()},
        },
    )


# --- week-cluster supplement -------------------------------------------------------------------


def _adapter(name: str, data: Path, cache: Path, seasons: Sequence[int], exports: Path) -> Any:
    sources = canonical(exports)
    with native_heads(exports):
        return load_rating_adapter(
            name, data, cache / "replay.duckdb", seasons, canonical=sources.get(name)
        )


def _contrasts(
    y: FloatArray, predictions: Mapping[str, FloatArray], clusters: dict[str, NDArray[np.int64]]
) -> dict[str, Any]:
    return {
        f"{a}_minus_{b}": paired_delta(y, predictions[a], predictions[b], clusters)
        for a, b in CONTRASTS
    }


def week_supplement(
    data: Path, cache: Path, baseline: Path, exports: Path, benchmark: Path
) -> dict[str, Any]:
    """Game- and week-clustered contrasts on M11's keys, checked against its context_matched MSE."""
    result = read_json(benchmark / "benchmark.json")["cohorts"]
    manifest = read_json(benchmark / "manifest.json")
    intercepts = manifest["development_intercepts"]
    context = read_json(m11_run.CONTEXT_FREEZE)
    head = ContextHead(
        context["level"], np.asarray(context["gamma"]), date.fromisoformat(context["fit_through"])
    )
    _, captures = archived_inputs(data, baseline)
    arms = ("ei_daily", *MODELS)
    out: dict[str, Any] = {}
    for label, (seasons, _) in COHORTS.items():
        with TemporaryDirectory(prefix="epm-v2-supplement-") as tmp:
            rows = load_rows(data / "processed", seasons, Path(tmp))
        selected = match_possessions(rows, captures[label])
        y = rows.y[selected]
        clusters = {"game": rows.game[selected], "week": week_clusters(rows.day[selected])}
        offset = head.offset(rows, selected)
        adapters = {name: _adapter(name, data, cache, seasons, exports) for name in arms}
        matched, calibrated, native = {}, {}, {}
        for name, adapter in adapters.items():
            pred = possession_ratings(rows, selected, adapter)
            matched[name] = head.level + offset + pred.signal
            calibrated[name] = matched[name] + intercepts[name]
            if pred.native is None:
                raise ValueError(f"{name} has no native head")
            native[name] = pred.native
        gaps = {
            name: abs(
                float(np.mean((y - matched[name]) ** 2))
                - result[label]["possessions"]["context_matched"]["mse"][name]
            )
            for name in arms
        }
        if max(gaps.values()) > 1e-9:
            raise ValueError(f"{label}: the supplement does not reproduce M11 ({gaps})")
        playoff = np.flatnonzero(rows.playoff)
        checkpoints = {
            int(s): date.fromisoformat(d)
            for s, d in result[f"{label}_playoffs"]["rating_checkpoints"].items()
        }
        po_offset = head.offset(rows, playoff)
        po_pred = {
            name: head.level
            + po_offset
            + possession_ratings(rows, playoff, HeldRatings(adapter, checkpoints)).signal
            for name, adapter in adapters.items()
        }
        po_y = rows.y[playoff]
        po_gaps = {
            name: abs(
                float(np.mean((po_y - po_pred[name]) ** 2))
                - result[f"{label}_playoffs"]["possessions"]["context_matched"]["mse"][name]
            )
            for name in arms
        }
        if max(po_gaps.values()) > 1e-9:
            raise ValueError(f"{label} playoffs: the supplement does not reproduce M11")
        po_clusters = {"game": rows.game[playoff], "week": week_clusters(rows.day[playoff])}
        out[label] = {
            "possessions": int(y.size),
            "m11_mse_max_gap": max(gaps.values()),
            "context_matched": _contrasts(y, matched, clusters),
            "context_calibrated": _contrasts(y, calibrated, clusters),
            "native": {
                "mse": {n: float(np.mean((y - p) ** 2)) for n, p in native.items()},
                **_contrasts(y, native, clusters),
            },
        }
        out[f"{label}_playoffs"] = {
            "possessions": int(po_y.size),
            "m11_mse_max_gap": max(po_gaps.values()),
            "context_matched": _contrasts(po_y, po_pred, po_clusters),
        }
    return out


# --- outer opening K0 --------------------------------------------------------------------------


def surrogate(data: Path, season: int, temp: Path) -> dict[str, Any]:
    """The §6 surrogate on an outer season's regular-season common-universe rows."""
    opening = date(season, 10, 1)
    if season < SILVER:
        source = HistorySource(data, temp)
        view = _forecast(source._project(season, matched=True), opening, None, "regular")
        path = data / "processed" / view.pin.label / view.pin.row_set / "model_row.parquet"
        points, digest = _scored_points(path, view, opening, None)
    else:
        load, _ = silver_view(data, temp)
        days = season_dates(load)
        keep = (load.data["season_type"] == "regular") & (days >= np.datetime64(opening))
        view = _subset(load, keep)
        points = silver_points(data, view, opening, SILVER_END, "regular")
        digest = next(
            a["sha256"]
            for a in view.row_manifest["output_artifacts"]
            if a["filename"] == "model_row.parquet"
        )
    rows = assemble([replace(view, data={**view.data, "model_points": np.zeros(points.size)})])
    design = build_matrix(rows.offense, rows.defense)
    k0, _ = fit_joint(
        design,
        np.arange(points.size, dtype=np.int64),
        points,
        np.ones(points.size),
        rows.context,
        *K0_PENALTIES,
    )
    if not k0.info["converged"]:
        raise RuntimeError(f"K0 {season} did not converge")
    exposure = np.asarray(design.on_court.sum(axis=0)).reshape((2, -1)).T
    eligible = (exposure >= K0_MIN_POSSESSIONS).all(axis=1)
    return {
        "players": np.asarray(design.player_ids, dtype=np.int64)[eligible],
        "target": k0.effects.reshape((2, -1)).T[eligible],
        "model_row_sha256": digest,
        "regular_possessions": int(points.size),
    }


def opening_values(adapter: RatingAdapter, season: int, day: date, cohort: Any) -> FloatArray:
    snapshot = adapter.snapshot(season, day)
    out = np.broadcast_to(np.asarray(snapshot.cold), (cohort.size, 2)).copy()
    at = np.searchsorted(snapshot.player_id, cohort)
    inside = at < snapshot.player_id.size
    inside[inside] = snapshot.player_id[at[inside]] == cohort[inside]
    out[inside, 0] = snapshot.o_impact[at[inside]]
    out[inside, 1] = snapshot.d_impact[at[inside]]
    return out


def outer_k0(data: Path, cache: Path, exports: Path) -> dict[str, Any]:
    errors: dict[str, dict[str, FloatArray]] = {}
    players: dict[str, Any] = {}
    receipts = {}
    for season in OUTER:
        with TemporaryDirectory(prefix="epm-v2-k0-") as tmp:
            target = surrogate(data, season, Path(tmp))
        cohort = target["players"]
        players[str(season)] = cohort
        errors[str(season)] = {}
        for name in ("ei_daily", *MODELS):
            adapter = _adapter(name, data, cache, (season,), exports)
            days = sorted(d for s, d in adapter.days if s == season)
            day = date(season, 10, 1) if name in MODELS else days[0]
            values = opening_values(adapter, season, day, cohort)
            errors[str(season)][name] = values - target["target"]
        receipts[str(season)] = {
            "model_row_sha256": target["model_row_sha256"],
            "regular_possessions": target["regular_possessions"],
            "players": int(cohort.size),
        }
    return {
        "surrogates": receipts,
        "contrasts": {f"{a}_minus_{b}": k0_guardrail(errors, players, a, b) for a, b in CONTRASTS},
        "rmse": {
            name: float(
                np.sqrt(
                    np.mean(
                        np.concatenate(
                            [
                                ((e[name] - e[name].mean(axis=0)).sum(axis=1)) ** 2
                                for e in errors.values()
                            ]
                        )
                    )
                )
            )
            for name in ("ei_daily", *MODELS)
        },
    }


def supplement(
    data: Path, cache: Path, baseline: Path, exports: Path, benchmark: Path, output: Path
) -> None:
    _clean_tree()
    check_freeze()
    verify_exports(exports)
    binding = read_json(benchmark / "epm-v2-binding.json")
    if binding["exports_index_sha256"] != sha256_file(exports / "index.json"):
        raise ValueError("the benchmark was run on different exports")
    write_json(
        output,
        {
            "benchmark_sha256": sha256_file(benchmark / "benchmark.json"),
            "week": week_supplement(data, cache, baseline, exports, benchmark),
            "k0": outer_k0(data, cache, exports),
        },
    )


# --- public report -----------------------------------------------------------------------------


def _pick(mapping: Mapping[str, Any], names: Sequence[str]) -> dict[str, Any]:
    return {n: mapping[n] for n in names if n in mapping}


def _paired(mapping: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in mapping.items() if k.startswith("epm_")}


def _possessions(block: Mapping[str, Any], segments: bool) -> dict[str, Any]:
    out = {
        "possessions": block["possessions"],
        "mse": _pick(block["mse"], SHOWN),
        "decomposition": _pick(block.get("decomposition", {}), SHOWN),
        "paired": _paired(block["paired"]),
    }
    if segments:
        out["segments"] = {
            key: {
                "possessions": seg["possessions"],
                "mse": _pick(seg["mse"], SHOWN),
                "paired": _paired(seg["paired"]),
            }
            for key, seg in block["segments"].items()
        }
    return out


def _games(block: Mapping[str, Any]) -> dict[str, Any]:
    return {
        slot: {
            "games": scores["games"],
            "arms": _pick(scores["arms"], SHOWN),
            "paired": _paired(scores["paired"]),
        }
        for slot, scores in block.items()
    }


def summarize(benchmark: Mapping[str, Any]) -> dict[str, Any]:
    cohorts = {}
    for label, block in benchmark["cohorts"].items():
        playoff = label.endswith("_playoffs")
        entry: dict[str, Any] = {
            "exposure": block["exposure"],
            "possessions": {
                view: _possessions(scores, not playoff)
                for view, scores in block["possessions"].items()
            },
            "games": _games(block["games"]),
        }
        if not playoff:
            entry["native"] = {
                "mse": _pick(block["native"]["mse"], SHOWN),
                "paired": _paired(block["native"]["paired"]),
            }
            entry["native_minus_shared_mse"] = _pick(block["native_minus_shared_mse"], SHOWN)
            entry["coverage"] = _pick(block["coverage"], SHOWN)
            entry["role_only_context_matched"] = {
                role: {"mse": _pick(s["mse"], SHOWN), "paired": _paired(s["paired"])}
                for role, s in block["role_only_context_matched"].items()
            }
        else:
            entry["rating_checkpoints"] = block["rating_checkpoints"]
        cohorts[label] = entry
    players: dict[str, Any] = {}
    for season, block in benchmark["player_diagnostics"].items():
        players[season] = {}
        if "next_season_rapm" in block:
            pairs = block["next_season_rapm"]["pairs"]
            players[season]["next_season_rapm"] = {
                k: v
                for k, v in pairs.items()
                if "independent_rapm" in k and k.split("__")[0] in SHOWN
            }
        if "year_to_year" in block:
            players[season]["year_to_year"] = _pick(block["year_to_year"], SHOWN)
    return {"cohorts": cohorts, "player_diagnostics": players}


def report(benchmark: Path, supplement_path: Path, exports: Path, gate: Path) -> dict[str, Any]:
    record = check_freeze()
    bench = read_json(benchmark / "benchmark.json")
    manifest = read_json(benchmark / "manifest.json")
    supp = read_json(supplement_path)
    if supp["benchmark_sha256"] != sha256_file(benchmark / "benchmark.json"):
        raise ValueError("the supplement was computed on a different benchmark")
    index = verify_exports(exports)
    seasons = {}
    for season, digest in index["season_indexes"].items():
        entry = read_json(checked_file(exports.parent / season / "index.json", digest))
        proxy = [a["cold_proxy"] for a in entry["audit"]]
        seasons[season] = {
            "origins": entry["origins"],
            "first_origin": entry["first_origin"],
            "last_origin": entry["last_origin"],
            "universe_rows": entry["universe_rows"],
            "season_rows": entry["season_rows"],
            "archive_parity": entry["archive_parity"],
            "silver": entry["silver"],
            "cold_proxy_supported_origins": sum(bool(p["supported"]) for p in proxy),
            "treated_possessions": sum(int(p["treated_possessions"]) for p in proxy),
            "seconds": entry["seconds"],
            "peak_rss_mib": entry["peak_rss_mib"],
        }
    return {
        "version": "epm-validation-v2",
        "issue": 438,
        "evidence": "Experimental. Gold 2023-25 previously inspected; Silver 2025-26 "
        "development-exposed (ADR-0051).",
        "freeze_sha256": FREEZE_SHA256,
        "configuration_sha256": record["configuration_sha256"],
        "m11": {
            "commit": manifest["commit"],
            "protocol_sha256": manifest["protocol_sha256"],
            "context_sha256": manifest["context_sha256"],
            "adapter_config_hashes": manifest["adapter_config_hashes"],
            "development_intercepts": _pick(manifest["development_intercepts"], SHOWN),
            "runtime_seconds": manifest["runtime_seconds"],
            "peak_memory_mib": manifest["peak_memory_mib"],
        },
        "exports": {"index": index, "seasons": seasons},
        "outer_v1_gate": read_json(gate),
        "m11_results": summarize(bench),
        "week_supplement": supp["week"],
        "opening_k0": supp["k0"],
    }


# --- post-freeze #225 diagnostic (§9) ----------------------------------------------------------


def diagnostic(data: Path, exports: Path) -> dict[str, Any]:
    from bil.models.epm_agreement import PINS, agreement, load_capture, load_ei, top_overlap

    check_freeze()
    if not REPORT.is_file():
        raise ValueError("the §9 diagnostic runs only after the outer validation report")
    verify_exports(exports)
    pin = PINS[2024]
    epm, capture = load_capture(data / "raw", 2024)
    ei_tables, ei_inputs = load_ei(data / "processed")
    ei = ei_tables[pin.ei_run, pin.ei_as_of]
    terminal = date(2025, 7, 1)
    tables: dict[str, dict[int, tuple[float, float]]] = {
        "ei_v1_original": {p: r.rating for p, r in ei.items()}
    }
    with duckdb.connect() as db:
        for model in MODELS:
            rows = db.execute(
                f"SELECT player_id, o_impact, d_impact FROM "
                f"read_parquet('{_quote(exports / f'{model}.parquet')}') "
                "WHERE season = 2024 AND as_of_date = ?",
                [terminal],
            ).fetchall()
            if not rows:
                raise ValueError(f"{model} has no 2025-07-01 snapshot")
            tables[model] = {int(p): (float(o), float(d)) for p, o, d in rows}
    cohort = sorted(
        p
        for p in epm
        if p in ei
        and ei[p].window_possessions >= 1000
        and all(p in table for table in tables.values())
    )
    target = np.asarray([[epm[p].offense, epm[p].defense, epm[p].total] for p in cohort])
    out = {}
    for name, table in tables.items():
        values = np.asarray([[*table[p], sum(table[p])] for p in cohort])
        out[name] = {
            **agreement(values, target),
            "top25_overlap": top_overlap(values[:, 2], target[:, 2], 25),
            "top50_overlap": top_overlap(values[:, 2], target[:, 2], 50),
        }
    return {
        "evidence": "Post-freeze descriptive external agreement (ADR-0001). Selects nothing.",
        "capture": capture,
        "ei_inputs": ei_inputs,
        "ei_snapshot": {"run": pin.ei_run, "as_of": pin.ei_as_of},
        "v2_snapshot": terminal.isoformat(),
        "cohort": {"players": len(cohort), "rule": "matched in every table; EI window >= 1,000"},
        "agreement": out,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("shared", "supplement", "report", "diagnostic"))
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument(
        "--cache",
        type=Path,
        default=Path("data/processed/m11/issue-347-four-model-v1/rating-cache"),
    )
    parser.add_argument(
        "--baseline", type=Path, default=Path("data/processed/openrapm/v3-run/baseline.npz")
    )
    parser.add_argument(
        "--exports", type=Path, default=Path("data/processed/epm_v2/outer-v1/combined")
    )
    parser.add_argument(
        "--benchmark", type=Path, default=Path("data/processed/epm_v2/validation-v1/m11")
    )
    parser.add_argument(
        "--supplement",
        type=Path,
        default=Path("data/processed/epm_v2/validation-v1/supplement.json"),
    )
    parser.add_argument(
        "--gate", type=Path, default=Path("data/processed/epm_v2/outer-v1-gate.json")
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.command == "shared":
        shared(args.data, args.cache, args.baseline, args.exports, args.benchmark)
    elif args.command == "supplement":
        supplement(
            args.data, args.cache, args.baseline, args.exports, args.benchmark, args.supplement
        )
    elif args.command == "report":
        write_json(
            args.output or REPORT, report(args.benchmark, args.supplement, args.exports, args.gate)
        )
    else:
        write_json(
            args.output or RESEARCH / "epm-v2-external-diagnostic.json",
            diagnostic(args.data, args.exports),
        )


if __name__ == "__main__":
    main()
