"""Fit-and-freeze runners for the EPM v2 staged selection (#438).

Each origin fits every requested arm on strictly earlier rows of one in-memory universe,
writes and hashes its forecasts, and only then advances the outcome clock. The block runner
(stage 1) and the daily runner (stages 2 and 3) share this loop; only their origins and
score windows differ.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any, cast

import numpy as np
from numpy.typing import NDArray

from bil.data.pilot_sources import sha256_file, write_json
from bil.models.epm.v2_inputs import BOUNDARY, DEV_SEASONS, PRIORS, SeasonUniverse
from bil.models.expected_impact import Ratings, as_of_ratings, cold_prior, predict_informed
from bil.models.rapm.baseline import _peak_memory_mib
from bil.models.rapm.final_history import fit_history
from bil.models.rapm.final_history_selection import PENALTIES
from bil.models.rapm.multiseason import REPO_ROOT, verify_addendum
from bil.models.rapm.targets import verify_protocol
from bil.models.spm_build import checked_file, read_json

PROTOCOL = REPO_ROOT / "docs/research/epm-v2-protocol.md"
PROTOCOL_SHA256 = "4caacaf6d4e17309251d22681a512b931a61e012e275cb65c062f02b8cfffa31"
ADDENDUM = REPO_ROOT / "docs/research/epm-v2-addendum-1.md"
ADDENDUM_SHA256 = "6176fee2dd113a9c655bf1cc529e7c5c19240e225b72b3f41320633161bec1b8"
DECAYS = ("W2", "W5-H365", "W5-H730", "CAREER-H365", "CAREER-H730")
INNER_215 = "processed/final_rapm_history/issue-230-candidate-v1"
INNER_215_SELECTION = "569f2e833946c2c49607b55f8752c83d8f027ef85288f790fd8133df8907d7a0"
ANCHOR_TOLERANCE = 1e-6
BUDGETS = {"stage1": (720, 90 * 60.0), "stage2": (None, 12 * 3600.0), "stage3": (None, 2 * 3600.0)}
MAX_ARMS = {"stage1": 70, "stage2": 11, "stage3": 1}  # protocol §7 configuration limits
CONVERGED = {0.0, 1.0, 2.0, 4.0, 5.0}  # as multiseason._solver_summary
MAX_RSS_MIB = 6144


@dataclass(frozen=True)
class Arm:
    prior: str
    window: str
    offense_ridge: float
    defense_ridge: float

    @property
    def name(self) -> str:
        return f"{self.prior}|{self.window}|{self.offense_ridge:g}_{self.defense_ridge:g}"

    @property
    def inner_215_name(self) -> str:
        return f"{self.window}__{self.offense_ridge:g}_{self.defense_ridge:g}"

    @staticmethod
    def parse(name: str) -> Arm:
        prior, window, pair = name.split("|")
        offense, defense = pair.split("_")
        arm = Arm(prior, window, float(offense), float(defense))
        if arm.prior not in PRIORS or arm.window not in DECAYS or arm.name != name:
            raise ValueError(f"unregistered arm {name}")
        return arm


V1 = Arm("raw", "W2", 8000.0, 8000.0)


def grid(priors: Sequence[str] = PRIORS) -> tuple[Arm, ...]:
    """The registered 2 x 5 x 7 search space, in protocol order."""
    return tuple(
        Arm(prior, window, float(o), float(d))
        for prior in priors
        for window in DECAYS
        for o, d in PENALTIES
    )


@dataclass
class OriginForecast:
    predictions: NDArray[np.float64]  # (scored, arms)
    ratings: dict[str, Ratings]
    solver: list[dict[str, Any]]
    audit: dict[str, Any]
    # In-memory fit internals for post-fit interventions (stage 3); never serialized.
    analysis: Any = None
    prepared: dict[str, Any] = field(default_factory=dict)
    fits: dict[str, Any] = field(default_factory=dict)
    extra: dict[str, NDArray[Any]] = field(default_factory=dict)  # written with forecasts


def fit_origin(
    universe: SeasonUniverse,
    cutoff: date,
    scored: NDArray[np.int64],
    arms: Sequence[Arm],
) -> OriginForecast:
    """Fit every arm at ``cutoff`` on strictly earlier rows; predict ``scored`` rows."""
    if np.isfinite(universe.rows.y[scored]).any():
        raise ValueError("scored outcomes reached the fitter")
    if scored.size and int(np.min(universe.rows.day[scored])) < cutoff.toordinal():
        raise ValueError("a scored row precedes its origin")
    log: list[dict[str, Any]] = []
    analysis = universe.analysis(log)
    prepared = universe.prepared(analysis, cutoff, sorted({a.prior for a in arms}))
    predictions = np.empty((scored.size, len(arms)), dtype=np.float64)
    ratings: dict[str, Ratings] = {}
    fits: dict[str, Any] = {}
    for column, arm in enumerate(arms):
        prep = prepared[arm.prior]
        fit = fit_history(
            analysis, prep, arm.window, arm.offense_ridge, arm.defense_ridge, label=arm.name
        )
        if fit.info.get("stop") not in CONVERGED:
            raise ValueError(f"{arm.name} did not converge at {cutoff}: {fit.info}")
        if np.intersect1d(universe.rows.game[scored], universe.rows.game[prep.index]).size:
            raise ValueError("a scored game overlaps the fit window")
        if scored.size:
            predictions[:, column] = predict_informed(analysis, prep, fit, scored)["ei"]
        fits[arm.name] = fit
        ratings[arm.name] = as_of_ratings(
            prep,
            fit,
            analysis.design,
            {"cutoff": cutoff.isoformat(), "arm": arm.name, "spm": prep.spm.fit_id},
            cold=cold_prior(prep.spm),
        )
    if not np.isfinite(predictions).all():
        raise ValueError(f"nonfinite forecasts at {cutoff}")
    audit = {prior: prepared[prior].audit for prior in prepared if prior in PRIORS}
    return OriginForecast(predictions, ratings, log, audit, analysis, prepared, fits)


def _keys(universe: SeasonUniverse, scored: NDArray[np.int64]) -> dict[str, NDArray[Any]]:
    local = scored - universe.start
    view = universe.view.data
    return {
        "game_id": np.asarray(view["game_id"])[local].astype(str),
        "possession_seq": np.asarray(view["possession_seq"])[local].astype(np.int64),
        "game_date": universe.days[local].astype("datetime64[D]"),
        "role": universe.role[local],
    }


def _ratings_arrays(ratings: dict[str, Ratings], names: Sequence[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for i, name in enumerate(names):
        r = ratings[name]
        assert r.cold is not None
        out.update(
            {
                f"{i}_player_id": r.player_ids,
                f"{i}_prior": r.prior,
                f"{i}_deviation": r.deviation,
                f"{i}_intercept": np.asarray(r.intercept),
                f"{i}_cold": r.cold,
                f"{i}_box_history": r.box_history,
                f"{i}_exposure": r.exposure,
            }
        )
    return out


def anchor_gap(data: Path, season: int, block: str, rating: Ratings, arm: Arm) -> float:
    """Max abs gap between a raw arm's fitted arrays and #215's archived inner block fit."""
    root = data / INNER_215
    checked_file(root / "selection.json", INNER_215_SELECTION)
    selection = read_json(root / "selection.json")
    origin = f"{season}-{block}"
    record = next(b for b in selection["blocks"] if b["origin"] == origin)
    receipt = read_json(
        checked_file(root / "inner" / origin / "receipt.json", record["forecast_receipt_sha256"])
    )
    entry = receipt["ratings"][arm.inner_215_name]
    path = checked_file(root / "inner" / origin / entry["path"], entry["sha256"])
    with np.load(path) as archived:
        if not np.array_equal(archived["player_id"], rating.player_ids):
            return float("inf")
        return float(
            max(
                np.max(np.abs(archived["prior"] - rating.prior)),
                np.max(np.abs(archived["deviation"] - rating.deviation)),
                abs(float(archived["intercept"]) - rating.intercept),
            )
        )


@dataclass(frozen=True)
class Window:
    """One origin and the rows it forecasts: ``first <= day < stop`` (optionally one role)."""

    label: str
    cutoff: date
    stop: date
    role: str | None
    anchor_block: str | None  # #215 inner block whose fit this origin must reproduce


def block_windows(universe: SeasonUniverse) -> list[Window]:
    cut = universe.block_cutoffs()
    order = ("R1", "R2", "R3", "R4", "P")
    out = []
    for i, block in enumerate(order):
        stop = cut[order[i + 1]] if i + 1 < len(order) else BOUNDARY
        role = "playoffs" if block == "P" else "regular"
        out.append(Window(block, cut[block], stop, role, block if block != "P" else None))
    return out


def daily_windows(universe: SeasonUniverse) -> list[Window]:
    blocks = {c: b for b, c in universe.block_cutoffs().items() if b != "P"}
    missing = set(blocks) - set(universe.daily_calendar())
    if missing:
        # The daily v1 anchor compares fitted arrays at every R cutoff (protocol §7).
        raise ValueError(f"R block cutoffs without a daily origin: {sorted(missing)}")
    return [
        Window(day.isoformat(), day, day + timedelta(days=1), None, blocks.get(day))
        for day in universe.daily_calendar()
    ]


def run_stage(
    data: Path,
    output: Path,
    stage: str,
    arms: Sequence[Arm],
    *,
    seasons: Sequence[int] = DEV_SEASONS,
    skills_manifest: str | None,
    windows_for: Callable[[SeasonUniverse], list[Window]] | None = None,
    repo: Path = REPO_ROOT,
    check_protocol: bool = True,
    addendum_sha256: str = ADDENDUM_SHA256,
    fitter: Callable[..., OriginForecast] | None = None,
) -> str:
    """Fit, freeze and reveal every origin of ``stage``; publish the private index atomically."""
    if output.exists():
        raise FileExistsError(output)
    if stage not in BUDGETS or len({a.name for a in arms}) != len(arms):
        raise ValueError("unknown stage or duplicate arms")
    if len(arms) > MAX_ARMS[stage]:
        raise ValueError(f"{stage} registers at most {MAX_ARMS[stage]} configurations")
    if any(a.prior == "skills" for a in arms) and skills_manifest is None:
        raise ValueError("Skills arms need the pinned #148 manifest")
    protocol = (
        {
            "protocol": verify_protocol(PROTOCOL, PROTOCOL_SHA256, repo),
            "addendum": verify_addendum(ADDENDUM, addendum_sha256, repo),
        }
        if check_protocol
        else {"unverified": True}
    )
    if stage == "stage3" and fitter is None:
        raise ValueError("stage 3 needs the cold-proxy fitter (v2_stage3.proxy_origin)")
    fitter = fitter or fit_origin
    windows_for = windows_for or (block_windows if stage == "stage1" else daily_windows)
    max_fits, max_seconds = BUDGETS[stage]
    names = [a.name for a in arms]
    started = perf_counter()
    fits = 0
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent, prefix=".epm-v2-") as temp:
        stage_dir = Path(temp) / "out"
        stage_dir.mkdir(mode=0o700)
        records: dict[str, Any] = {}
        inputs: dict[str, Any] = {}
        for season in seasons:
            universe = SeasonUniverse(
                data,
                Path(temp),
                season,
                skills_manifest=skills_manifest if any(a.prior == "skills" for a in arms) else None,
            )
            inputs[str(season)] = {
                "rows": len(universe.rows.y),
                "season_rows": int(len(universe.days)),
                "raw_prior": universe.raw_receipt,
                "skills": None
                if universe.skills is None
                else {
                    "fit_id": universe.skills.fit.fit_id,
                    "bundle_fit_id": universe.skills.bundle.fit_id,
                    "box_pins": universe.skills.pins,
                },
            }
            folder = stage_dir / str(season)
            folder.mkdir(mode=0o700)
            entries = []
            for window in windows_for(universe):
                if max_fits is not None and fits + len(arms) > max_fits:
                    raise RuntimeError("registered fit budget exhausted")
                if perf_counter() - started > max_seconds or _peak_memory_mib() > MAX_RSS_MIB:
                    raise RuntimeError("registered wall-clock or memory budget exhausted")
                t0 = perf_counter()
                scored = universe.scored(window.cutoff, window.stop, window.role)
                forecast = fitter(universe, window.cutoff, scored, arms)
                fits += len(arms)
                files: dict[str, str] = {}
                if scored.size:
                    path = folder / f"{window.label}-forecast.npz"
                    arrays: dict[str, Any] = {
                        **_keys(universe, scored),
                        "arms": np.asarray(names),
                        "prediction": forecast.predictions,
                        **forecast.extra,
                    }
                    np.savez_compressed(
                        path,
                        **arrays,
                    )
                    files[path.name] = sha256_file(path)
                anchors = {}
                if window.anchor_block is not None:
                    for arm in arms:
                        if arm.prior == "raw":
                            anchors[arm.name] = anchor_gap(
                                data, season, window.anchor_block, forecast.ratings[arm.name], arm
                            )
                    if any(gap > ANCHOR_TOLERANCE for gap in anchors.values()):
                        raise ValueError(
                            f"#215 anchor parity fails at {season} {window.label}: "
                            f"{max(anchors.values())}"
                        )
                if window.cutoff == universe.opening:
                    path = folder / "opening-ratings.npz"
                    np.savez_compressed(
                        path,
                        arms=np.asarray(names),
                        **_ratings_arrays(forecast.ratings, names),
                    )
                    files[path.name] = sha256_file(path)
                # Forecasts are written and hashed. Only now may this window's outcomes enter.
                revealed = universe.reveal(window.cutoff, window.stop)
                if scored.size:
                    path = folder / f"{window.label}-outcome.npz"
                    np.savez_compressed(path, y=universe.rows.y[scored])
                    files[path.name] = sha256_file(path)
                entries.append(
                    {
                        "label": window.label,
                        "cutoff": window.cutoff.isoformat(),
                        "stop": window.stop.isoformat(),
                        "role": window.role,
                        "scored": int(scored.size),
                        "revealed": int(revealed.size),
                        "files": files,
                        "anchor_gaps": anchors,
                        "solver": [
                            {
                                k: s.get(k)
                                for k in ("label", "temporal", "rows", "iterations", "stop")
                            }
                            for s in forecast.solver
                        ],
                        "audit": forecast.audit,
                        "seconds": perf_counter() - t0,
                    }
                )
            if stage != "stage1" and V1 in arms:
                anchored = [
                    e for e in entries if V1.name in cast(dict[str, float], e["anchor_gaps"])
                ]
                if len(anchored) != 4:
                    raise ValueError(f"{season}: the v1 replay has {len(anchored)} of 4 anchors")
            records[str(season)] = entries
            del universe
        index = {
            "schema_version": 1,
            "stage": stage,
            "arms": names,
            "verification": protocol,
            "inputs": inputs,
            "seasons": records,
            "fits": fits,
            "seconds": perf_counter() - started,
            "peak_rss_mib": _peak_memory_mib(),
        }
        if perf_counter() - started > max_seconds or _peak_memory_mib() > MAX_RSS_MIB:
            raise RuntimeError("registered wall-clock or memory budget exhausted")
        write_json(stage_dir / "index.json", index)
        stage_dir.rename(output)
    return sha256_file(output / "index.json")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=sorted(BUDGETS))
    parser.add_argument("data", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--arms", nargs="*", help="arm names; default: the full grid")
    parser.add_argument("--skills-manifest", default=None)
    args = parser.parse_args()
    arms = [Arm.parse(n) for n in args.arms] if args.arms else list(grid())
    digest = run_stage(
        args.data,
        args.output,
        args.stage,
        arms,
        skills_manifest=args.skills_manifest,
    )
    print(json.dumps({"index_sha256": digest}))


if __name__ == "__main__":
    main()
