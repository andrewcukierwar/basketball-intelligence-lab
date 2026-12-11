"""M11 final supplement v1 (#520): post hoc corrections and companion analyses.

The frozen M11 final study (#349, freeze ``m11-final-freeze.json`` at ``132aed6``) is not
rescored or edited. This runner binds its private outputs by hash, reproduces their
regular-season and playoff scores, and adds what the #520 review found missing:

- possession residual correlations (errors are actual minus predicted) and pairwise rating
  disagreement by regime, labelled separately from rating-signal and full-prediction
  correlations (the historical ``signal_correlation`` field is the last of these);
- year-to-year stability on one common player panel per transition;
- the registered playoff projected-game ensemble tests and playoff game-error correlations,
  with the fixed pre-2023 weights and regular-season heads;
- the ARC v2 mechanism evidence, replacing the superseded v1 number;
- offense and defense component swaps into a base reference (a component swap, unlike M11's
  role-only views, keeps the reference's other component).

Every number is Experimental and post hoc on inspected cohorts.
"""

from __future__ import annotations

import argparse
import json
import subprocess
from collections.abc import Mapping, Sequence
from datetime import date
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.data.pilot_sources import sha256_file, write_json
from bil.evaluation import m11_final, m11_run, m11_v1
from bil.evaluation.m11 import ContextHead, MinutesView, calibrate, game_raw, possession_ratings
from bil.evaluation.m11_inputs import (
    COHORTS,
    RESEARCH,
    archived_inputs,
    load_rating_adapter,
    load_rows,
    match_games,
    match_possessions,
)
from bil.evaluation.m11_ratings import HeldRatings
from bil.models.rapm.multiseason import paired_delta, week_clusters
from bil.models.spm_build import read_json

FloatArray = NDArray[np.float64]
BoolArray = NDArray[np.bool_]
ROOT = RESEARCH.parents[1]
SUPPLEMENT = RESEARCH / "m11-final-supplement-v1.json"
ARC_RESULTS = RESEARCH / "arc-loki-validation-v3.json"
ARMS = m11_final.ARMS
BASE = m11_final.BASE
ROLES = ("total", "offense_only", "defense_only")
GAME_SLOTS: tuple[MinutesView, ...] = ("projected", "actual")
TOLERANCE = m11_final.TOLERANCE
# The published #349 report (merge 9637217). Its freeze digest pins the freeze manifest in turn.
REPORT_SHA256 = "e2c3b3838f3071e1de483d4fc6d50310c05795b11ae52867fc99a594aca4cb14"
# The ARC v3 validation results the mechanism correction reads (#520 supplement binding).
ARC_RESULTS_SHA256 = "5d48a7011ce443919dd8d215c6c27f9ee1ed1595907f1eee892638e1dd958c88"
# Historical regime blocks the frozen analysis must cover: every regular-season regime and the
# postseason ``all`` block of each cohort.
HISTORICAL_REGIMES: dict[str, tuple[str, ...]] = {
    **{label: m11_final.REGIMES for label in COHORTS},
    **{f"{label}_playoffs": ("all",) for label in COHORTS},
}
Table = dict[int, tuple[float, float, float]]


# --- binding -----------------------------------------------------------------------------------


def _git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def verify_report(path: Path = m11_final.REPORT) -> dict[str, Any]:
    """Read the published M11 final report after checking it against its pinned digest."""
    digest = sha256_file(path)
    if digest != REPORT_SHA256:
        raise ValueError(f"The M11 final report differs from its published version ({digest})")
    report: dict[str, Any] = read_json(path)
    return report


def verify_arc_results(path: Path = ARC_RESULTS) -> dict[str, Any]:
    """Read the ARC v3 validation results after checking them against their pinned digest."""
    digest = sha256_file(path)
    if digest != ARC_RESULTS_SHA256:
        raise ValueError(f"The ARC validation results differ from their pinned version ({digest})")
    results: dict[str, Any] = read_json(path)
    return results


def verify_analysis(
    analysis: Mapping[str, Any], report: Mapping[str, Any], benchmark_sha: str, freeze_sha: str
) -> None:
    """Check the private analysis against the verified benchmark and the published report."""
    if benchmark_sha != report["m11"]["outputs_sha256"]["benchmark.json"]:
        raise ValueError("benchmark.json differs from the frozen M11 final run")
    if analysis.get("freeze_sha256") != freeze_sha:
        raise ValueError("analysis.json was made under a different freeze")
    if analysis.get("benchmark_sha256") != benchmark_sha:
        raise ValueError("analysis.json was made from a different benchmark.json")
    published = report["analysis"]
    for section in ("development", "cohorts"):
        if json.loads(json.dumps(analysis.get(section))) != published[section]:
            raise ValueError(f"analysis.json {section} differs from the published report")
    checks = report["reproduction"]["analysis"]
    if (analysis.get("reproduction_checks"), analysis.get("reproduction_max_gap")) != (
        checks["checks"],
        checks["max_gap"],
    ):
        raise ValueError("analysis.json reproduction record differs from the published report")


def verify_record(frozen: Mapping[str, Any], current: Mapping[str, Any]) -> None:
    """Require the recomputed historical binding to equal the committed #349 manifest."""
    current = json.loads(json.dumps(current))
    changed = [key for key in current if frozen.get(key) != current[key]]
    models = current.get("models", {})
    drifted = sorted(name for name in models if frozen.get("models", {}).get(name) != models[name])
    if changed:
        raise ValueError(f"Bindings differ from the M11 final freeze: {changed} {drifted}")


def bind(data: Path, benchmark: Path, analysis_path: Path) -> dict[str, Any]:
    """Check that the frozen study, its private outputs and every model binding are unchanged."""
    if _git("status", "--porcelain", "--", "src"):
        raise ValueError("Commit the source tree before running the supplement")
    report = verify_report()
    arc_results = verify_arc_results()
    freeze_sha = sha256_file(m11_final.FREEZE)
    if report["freeze_sha256"] != freeze_sha:
        raise ValueError("The M11 final report and freeze manifest differ")
    benchmark_sha = sha256_file(benchmark / "benchmark.json")
    analysis = read_json(analysis_path)
    verify_analysis(analysis, report, benchmark_sha, freeze_sha)
    frozen: dict[str, Any] = json.loads(m11_final.FREEZE.read_text())
    verify_record(frozen, m11_final.record(data, historical=True))
    return {
        "frozen": frozen,
        "analysis": analysis,
        "report": report,
        "arc_results": arc_results,
        "record": {
            "code_commit": _git("rev-parse", "HEAD"),
            "m11_final_freeze_sha256": freeze_sha,
            "m11_final_code_commit": frozen["code_commit"],
            "m11_final_report_sha256": REPORT_SHA256,
            "benchmark_sha256": benchmark_sha,
            "analysis_sha256": sha256_file(analysis_path),
            "arc_results_sha256": ARC_RESULTS_SHA256,
        },
    }


# --- statistics --------------------------------------------------------------------------------


def _corr(a: FloatArray, b: FloatArray) -> float | None:
    if a.size < 2 or np.std(a) == 0 or np.std(b) == 0:
        return None
    return float(np.corrcoef(a, b)[0, 1])


def pair_statistics(
    y: FloatArray, predictions: Mapping[str, FloatArray], signals: Mapping[str, FloatArray]
) -> dict[str, Any]:
    """Pairwise residual, rating-signal and prediction correlations and rating disagreement.

    Residuals are actual minus predicted. ``prediction_correlation`` reproduces the historical
    ``signal_correlation`` field of the frozen study, which includes the shared head.
    Disagreement is the first arm's signal minus the second's (points per 100 possessions).
    """
    names = list(predictions)
    residual = {n: y - predictions[n] for n in names}
    out: dict[str, Any] = {}
    for a, b in combinations(names, 2):
        gap = signals[a] - signals[b]
        out[f"{a}__{b}"] = {
            "residual_correlation": _corr(residual[a], residual[b]),
            "rating_signal_correlation": _corr(signals[a], signals[b]),
            "prediction_correlation": _corr(predictions[a], predictions[b]),
            "mean_disagreement": float(np.mean(gap)),
            "sd_disagreement": float(np.std(gap)),
            "rms_disagreement": float(np.sqrt(np.mean(gap**2))),
        }
    return out


def role_signals(
    offense: Mapping[str, FloatArray], defense: Mapping[str, FloatArray], role: str
) -> dict[str, FloatArray]:
    if role == "total":
        return {n: offense[n] + defense[n] for n in offense}
    if role == "offense_only":
        return dict(offense)
    if role == "defense_only":
        return dict(defense)
    raise ValueError(f"Unknown role {role}")


def component_swaps(
    y: FloatArray,
    base: FloatArray,
    offense: Mapping[str, FloatArray],
    defense: Mapping[str, FloatArray],
    clusters: Mapping[str, NDArray[np.int64]],
    references: Sequence[str] = BASE,
) -> dict[str, Any]:
    """Swap one arm's component into a reference, keeping the reference's other component.

    ``defense`` swaps use reference offense plus the arm's defense; ``offense`` swaps the
    reverse. Deltas are swapped minus reference, so negative favours the arm's component.
    """
    out: dict[str, Any] = {}
    for ref in references:
        reference = base + offense[ref] + defense[ref]
        entry: dict[str, Any] = {"defense": {}, "offense": {}}
        for name in offense:
            if name == ref:
                continue
            for component, swapped in (
                ("defense", base + offense[ref] + defense[name]),
                ("offense", base + offense[name] + defense[ref]),
            ):
                entry[component][name] = {
                    "mse": paired_delta(y, swapped, reference, dict(clusters)),
                    "var_mse": m11_v1.paired_var_delta(y, swapped, reference, clusters),
                }
        out[ref] = entry
    return out


def historical_checks(frozen: Mapping[str, Any], current: Mapping[str, Any]) -> dict[str, float]:
    """Gap between each frozen ``signal_correlation`` and the recomputed prediction correlation.

    Keys are ``role:reference:arm``; a frozen pair missing from ``current`` is an error.
    """
    gaps: dict[str, float] = {}
    for role, block in frozen.items():
        if role not in ROLES:
            continue
        for ref, arms in block["versus"].items():
            for name, entry in arms.items():
                pairs = current[role]
                key = f"{name}__{ref}" if f"{name}__{ref}" in pairs else f"{ref}__{name}"
                if key not in pairs:
                    raise ValueError(f"{role} {ref} versus {name}: no recomputed correlation")
                observed = pairs[key]["prediction_correlation"]
                if observed is None:
                    raise ValueError(f"{role} {ref} versus {name}: undefined correlation")
                gaps[f"{role}:{ref}:{name}"] = abs(entry["signal_correlation"] - observed)
    return gaps


def expected_historical() -> set[str]:
    """Every ``cohort:regime:role:reference:arm`` check the frozen analysis must provide."""
    return {
        f"{cohort}:{regime}:{role}:{ref}:{name}"
        for cohort, regimes in HISTORICAL_REGIMES.items()
        for regime in regimes
        for role in ROLES
        for ref in BASE
        for name in ARMS
        if name != ref
    }


def verify_historical(checks: Mapping[str, float]) -> dict[str, Any]:
    """Require exact historical coverage and every gap within the replay tolerance."""
    expected = expected_historical()
    missing, extra = sorted(expected - set(checks)), sorted(set(checks) - expected)
    if missing or extra:
        raise ValueError(
            f"Historical correlation coverage differs: {len(missing)} missing "
            f"{missing[:3]}, {len(extra)} unexpected {extra[:3]}"
        )
    for key, gap in checks.items():
        if not np.isfinite(gap) or gap > TOLERANCE:
            raise ValueError(f"Historical correlation {key} differs by {gap}")
    worst = max(checks, key=lambda k: checks[k])
    return {
        "regimes": len({k.rsplit(":", 3)[0] for k in checks}),
        "pairs": len(checks),
        "max_gap": checks[worst],
    }


def common_panel(previous: Mapping[str, Table], current: Mapping[str, Table]) -> dict[str, Any]:
    """Year-to-year correlations on the players every arm rates at both endpoints."""
    names = list(previous)
    ids = sorted(
        set.intersection(*(set(previous[n]) & set(current[n]) for n in names))
    )  # fmt: skip
    arms: dict[str, Any] = {}
    for name in names:
        before = np.asarray([previous[name][p] for p in ids], dtype=np.float64)
        after = np.asarray([current[name][p] for p in ids], dtype=np.float64)
        arms[name] = {
            role: _corr(before[:, col], after[:, col])
            for col, role in enumerate(("offense", "defense", "total"))
        }
    ranking = sorted(
        names, key=lambda n: (-(arms[n]["total"] if arms[n]["total"] is not None else -2.0), n)
    )
    return {"players": len(ids), "arms": arms, "ranking_by_total": ranking}


def per_arm_panel(previous: Mapping[str, Table], current: Mapping[str, Table]) -> dict[str, Any]:
    """The historical per-arm intersection (coverage diagnostic)."""
    out = {}
    for name in previous:
        ids = sorted(set(previous[name]) & set(current[name]))
        before = np.asarray([previous[name][p] for p in ids], dtype=np.float64)
        after = np.asarray([current[name][p] for p in ids], dtype=np.float64)
        out[name] = {"players": len(ids), "total": _corr(before[:, 2], after[:, 2])}
    return out


def arc_correction(results: Mapping[str, Any], signal: Mapping[str, Any]) -> dict[str, Any]:
    """The ARC v2 EBV ablation for the mechanism table, and its verdict under plan section 6."""
    ablation = results["ablation_paired_possessions"]
    cohorts = {
        label: {
            view: ablation[label]["arc_vs_arc_box_reg"][view]
            for view in ("calibrated", "demeaned", "matched")
        }
        for label in (m11_final.GOLD, m11_final.SILVER)
    }
    gold = cohorts[m11_final.GOLD]["calibrated"]
    gain = bool(gold["ci95_game"][1] < 0)
    orthogonal = bool(signal["arc"]["orthogonal"])
    if orthogonal and gain:
        verdict = "promote"
    elif orthogonal or gain:
        verdict = "test_in_m12"
    else:
        verdict = "do_not_promote"
    low, high = gold["ci95_game"]
    return {
        "mechanism": "possession_scarcity_action_ev",
        "arm": "arc",
        "historical_ablation": m11_final.MECHANISMS["possession_scarcity_action_ev"]["ablation"],
        "historical_source": "arc-loki-validation.md section 3.1 (#459 v1 rescore), superseded",
        "ablation": f"arc minus arc_box_reg (ARC v2), calibrated possession "
        f"{gold['delta']:+.2f} [{low:+.2f}, {high:+.2f}]",
        "source": "arc-loki-validation-v3.json ablation_paired_possessions (arc-loki-freeze-v2)",
        "cohorts": cohorts,
        "ablation_gain": gain,
        "carrying_arm_orthogonal": orthogonal,
        "verdict": verdict,
    }


# --- run ---------------------------------------------------------------------------------------


def _residual_regimes(
    y: FloatArray,
    base: FloatArray,
    offense: Mapping[str, FloatArray],
    defense: Mapping[str, FloatArray],
    masks: Mapping[str, BoolArray],
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for regime, mask in masks.items():
        if not mask.any():
            continue
        block: dict[str, Any] = {"possessions": int(mask.sum())}
        off = {n: v[mask] for n, v in offense.items()}
        dfn = {n: v[mask] for n, v in defense.items()}
        for role in ROLES:
            signals = role_signals(off, dfn, role)
            predictions = {n: base[mask] + s for n, s in signals.items()}
            block[role] = pair_statistics(y[mask], predictions, signals)
        out[regime] = block
    return out


def run(data: Path, benchmark: Path, analysis_path: Path) -> dict[str, Any]:
    from bil.models.darko import validation as darko
    from bil.models.expected_impact_outer import ADDENDUM, parse_config
    from bil.models.refresh_cadence import _published_games
    from bil.models.team_outcomes import BoxIndex

    bound = bind(data, benchmark, analysis_path)
    frozen, frozen_analysis, report = bound["frozen"], bound["analysis"], bound["report"]
    bench = read_json(benchmark / "benchmark.json")["cohorts"]
    manifest = read_json(benchmark / "manifest.json")
    heads = manifest["heads"]
    if json.loads(json.dumps(heads)) != report["m11"]["heads"]:
        raise ValueError("Game heads differ from the published M11 final report")
    sets = m11_final.ensembles()
    if {k: list(v) for k, v in sets.items()} != frozen_analysis["development"]["members"]:
        raise ValueError("Ensemble members differ from the frozen analysis")
    game_weights = {
        k: np.asarray(w, dtype=np.float64)
        for k, w in frozen_analysis["development"]["game_weights"].items()
    }
    context = read_json(m11_run.CONTEXT_FREEZE)
    head = ContextHead(
        context["level"], np.asarray(context["gamma"]), date.fromisoformat(context["fit_through"])
    )
    _, captures = archived_inputs(data, m11_final._path(data, "baseline"))
    logs, games = darko._load_all_logs_and_games(data / "raw", parse_config(ADDENDUM.read_text()))
    index = BoxIndex.build(logs)
    pace = float(_published_games(data / "processed")[0]["pace"])
    sources = m11_final.canonical(data, frozen)
    replay = m11_final._path(data, "cache") / "replay.duckdb"
    gaps: dict[str, float] = {}
    historical: dict[str, float] = {}
    annual: dict[int, dict[str, Table]] = {}
    cohorts: dict[str, Any] = {}

    for label, (seasons, _) in COHORTS.items():
        with m11_final.loaders(data, frozen):
            arms = {
                n: load_rating_adapter(n, data, replay, seasons, canonical=sources.get(n))
                for n in ARMS
            }
        with TemporaryDirectory(prefix="m11-supplement-rows-") as tmp:
            rows = load_rows(data / "processed", seasons, Path(tmp))
        selected = match_possessions(rows, captures[label])
        actual_games = match_games(games, captures[label], seasons)
        checkpoints = {s: max(g.day for g in actual_games if g.season == s) for s in seasons}
        for season in seasons:
            annual[season] = {
                n: m11_run._player_table(a.snapshot(season, checkpoints[season]))
                for n, a in arms.items()
            }
        playoff = np.flatnonzero(rows.playoff)
        playoff_games = [
            g
            for g in games
            if g.season in seasons and g.playoff and g.home is not None and g.away is not None
        ]
        cuts: dict[str, Any] = {"regular": (selected, None)}
        if playoff.size and playoff_games:
            cuts["playoffs"] = (playoff, checkpoints)
        for cut, (keys, held) in cuts.items():
            key = label if cut == "regular" else f"{label}_playoffs"
            offense: dict[str, FloatArray] = {}
            defense: dict[str, FloatArray] = {}
            for name, adapter in arms.items():
                source = adapter if held is None else HeldRatings(adapter, held)
                pred = possession_ratings(rows, keys, source)
                offense[name], defense[name] = pred.offense_signal, pred.defense_signal
            y = rows.y[keys]
            cluster = rows.game[keys]
            clusters = {"game": cluster, "week": week_clusters(rows.day[keys])}
            base = head.level + head.offset(rows, keys)
            for name in ARMS:
                gaps[f"{key}:context_matched:{name}"] = m11_final._reproduce(
                    float(np.mean((y - base - offense[name] - defense[name]) ** 2)),
                    bench[key]["possessions"]["context_matched"]["mse"][name],
                    f"{key} {name} matched",
                )
            masks: dict[str, BoolArray] = {"all": np.ones(keys.size, dtype=bool)}
            if cut == "regular":
                segments = m11_run._segments(
                    rows.season[keys], rows.day[keys], rows.offense[keys], rows.defense[keys], index
                )
                masks |= {s: segments[s] for s in m11_final.SEGMENTS}
                masks |= m11_final.lineup_regimes(
                    rows.season[keys],
                    rows.offense[keys],
                    rows.defense[keys],
                    rows.context[keys],
                    logs,
                )
            regimes = _residual_regimes(y, base, offense, defense, masks)
            for regime, block in frozen_analysis["cohorts"][key]["regimes"].items():
                if regime not in regimes:
                    raise ValueError(f"{key} {regime}: no recomputed regime")
                for pair, gap in historical_checks(block, regimes[regime]).items():
                    historical[f"{key}:{regime}:{pair}"] = gap
            entry: dict[str, Any] = {
                "possessions": int(y.size),
                "regimes": regimes,
                "component_swaps": {
                    regime: component_swaps(
                        y[mask],
                        base[mask],
                        {n: v[mask] for n, v in offense.items()},
                        {n: v[mask] for n, v in defense.items()},
                        {c: v[mask] for c, v in clusters.items()},
                    )
                    for regime, mask in masks.items()
                    if mask.any()
                },
            }
            if cut == "playoffs":
                entry["games"] = playoff_games_block(
                    playoff_games, arms, index, pace, heads, held, bench[key]["games"], gaps,
                    key, game_weights, sets,
                )  # fmt: skip
            cohorts[key] = entry
            print(f"supplement {key}", flush=True)
        del rows

    replayed = verify_historical(historical)
    stability = {}
    published = report["results"]["player_diagnostics"]
    for season in sorted(annual)[1:]:
        previous, current = annual[season - 1], annual[season]
        per_arm = per_arm_panel(previous, current)
        for name, value in per_arm.items():
            frozen_value = published[str(season)]["year_to_year"][name]
            if value["total"] is None:
                raise ValueError(f"{season} {name}: constant year-to-year ratings")
            gaps[f"year_to_year:{season}:{name}"] = m11_final._reproduce(
                float(value["total"]),
                float(frozen_value["pairs"]["current__previous"]["total"]["pearson"]),
                f"{season} {name} year-to-year",
            )
            if value["players"] != frozen_value["players"]:
                raise ValueError(f"{season} {name}: per-arm year-to-year pool differs")
        stability[f"{season - 1}_to_{season}"] = {
            "common_panel": common_panel(previous, current),
            "per_arm_panel": per_arm,
        }

    return {
        "version": "m11-final-supplement-v1",
        "issue": 520,
        "evidence": "Experimental and post hoc. Gold 2023-25 previously inspected; Silver "
        "2025-26 development-exposed. No model, weight, head or registered verdict was refit.",
        "binding": bound["record"],
        "conventions": {
            "residual": "actual minus predicted (y - prediction), shared context_matched head",
            "rating_signal_correlation": "correlation of on-court rating signals (sum O minus "
            "sum D, or the role component) without the shared head",
            "prediction_correlation": "correlation of full predictions including the shared "
            "level and context offset; equals the historical regimes.*.versus.*.signal_"
            "correlation field of m11-final-benchmark.json",
            "disagreement": "first arm's rating signal minus the second's, points per 100",
            "component_swap": "reference arm with one component replaced by another arm's; "
            "delta is swapped minus reference (negative favours the swapped component)",
            "year_to_year_common_panel": "players rated by all ten arms at both endpoints",
        },
        "reproduction": {
            "checks": len(gaps),
            "max_gap": max(gaps.values()),
            "historical_prediction_correlation_checks": replayed["regimes"],
            "historical_prediction_correlation_max_gap": replayed["max_gap"],
        },
        "cohorts": cohorts,
        "year_to_year": stability,
        "arc_mechanism_correction": arc_correction(bound["arc_results"], report["orthogonality"]),
    }


def playoff_games_block(
    cut_games: Sequence[Any],
    arms: Mapping[str, Any],
    index: Any,
    pace: float,
    heads: Mapping[str, Any],
    held: Mapping[int, date],
    published: Mapping[str, Any],
    gaps: dict[str, float],
    key: str,
    game_weights: Mapping[str, FloatArray],
    sets: Mapping[str, Sequence[str]],
) -> dict[str, Any]:
    """Playoff game errors and the registered projected-game ensemble tests (plan section 5)."""
    margin = np.asarray([g.margin for g in cut_games], dtype=np.float64)
    days = np.asarray([g.day.toordinal() for g in cut_games], dtype=np.int64)
    clusters = {"game": np.arange(margin.size, dtype=np.int64), "week": week_clusters(days)}
    out: dict[str, Any] = {
        "games": int(margin.size),
        "weeks": int(np.unique(clusters["week"]).size),
        "week_note": "few playoff weeks: week-clustered intervals are unreliable",
    }
    raws: dict[str, tuple[FloatArray]] = {}
    for slot in GAME_SLOTS:
        predictions = {}
        for name, adapter in arms.items():
            raw, _ = game_raw(cut_games, index, HeldRatings(adapter, dict(held)), pace, view=slot)
            if slot == "projected":
                raws[name] = (raw,)
            predictions[name] = calibrate(raw, heads[slot][name])[0]
            gaps[f"{key}:{slot}:{name}"] = m11_final._reproduce(
                float(np.sqrt(np.mean((margin - predictions[name]) ** 2))),
                published[slot]["arms"][name]["margin_rmse"],
                f"{key} {name} {slot} RMSE",
            )
        out[slot] = {
            "error_correlation": m11_final.correlation_matrix(
                {n: margin - p for n, p in predictions.items()}
            ),
            "prediction_correlation": m11_final.correlation_matrix(predictions),
        }
    stacked = {
        k: m11_final.apply_weights(w, m11_final._columns(raws, sets[k]))
        for k, w in game_weights.items()
    }
    out["ensembles"] = {
        "scores": {
            k: {"margin_mse": float(np.mean((margin - p) ** 2))} for k, p in stacked.items()
        },
        "tests": m11_final.ensemble_tests(margin, stacked, clusters, var_mse=False),
    }
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--benchmark", type=Path, default=m11_final.OUTPUT / "m11")
    parser.add_argument("--analysis", type=Path, default=m11_final.OUTPUT / "analysis.json")
    parser.add_argument("--output", type=Path, default=SUPPLEMENT)
    args = parser.parse_args()
    write_json(args.output, run(args.data.resolve(), args.benchmark, args.analysis))


if __name__ == "__main__":
    main()
