"""In-memory development universe, outcome clock and priors for EPM v2 (#438).

One season's common universe (#161 ``expanded_15`` with the #138 ownership anti-join, as in
#215) is loaded once. Rows before the season opening carry their outcomes. Every row of the
scored season starts with an absent response and enters history only through ``reveal``,
which the runners call after an origin's forecasts are frozen (addendum 1, §2).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.data.pilot_sources import sha256_file
from bil.features.box import Appearance
from bil.features.skill_bundle import SkillBundle, check_bundle
from bil.features.skill_snapshot import SkillParams
from bil.models.expected_impact import Prepared, SpmFit, prepare, spm_fit
from bil.models.expected_impact_skills import skill_prepared
from bil.models.rapm.final_history_inner_score import _scored_points
from bil.models.rapm.final_history_inputs import HistorySource, _dates, _earlier_points, _subset
from bil.models.rapm.final_history_run import load_priors
from bil.models.rapm.multiseason import (
    Analysis,
    Rows,
    Scenario,
    SeasonLoad,
    assemble,
    build_matrix,
)
from bil.models.rapm.multiseason import Design as SparseDesign
from bil.models.spm_build import checked_file, checked_logs, read_json

DEV_SEASONS = (2021, 2022)
BOUNDARY = date(2023, 7, 1)
PRIORS = ("raw", "skills")
SKILLS_RUN = "issue-148-v1"
SKILLS_FITS = {2021: "contiguous@2021-07-21", 2022: "contiguous@2022-06-17"}
SKILLS_APPLIED_RUN = "issue-125-v1"
SKILLS_APPLIED_MANIFEST = "97e083eae593e922a65e36412adc9b1f218a38a34e1dba318c0056f68e5bf529"
FloatArray = NDArray[np.float64]


def _model_path(data: Path, view: SeasonLoad) -> Path:
    return data / "processed" / view.pin.label / view.pin.row_set / "model_row.parquet"


def checked_skills_fit(data: Path, season: int, manifest_sha256: str) -> SpmFit:
    """The dated #148 Skills SPM serving ``season``, under its pinned run manifest."""
    directory = data / "processed" / "expected_impact" / SKILLS_RUN
    manifest = read_json(checked_file(directory / "manifest.json", manifest_sha256))
    fits = read_json(checked_file(directory / "fits.json", manifest["outputs"]["fits.json"]))
    model = spm_fit(fits[SKILLS_FITS[season]])
    if model.origin_cutoff >= date(season, 10, 1):
        raise ValueError("the Skills SPM origin must precede the season opening")
    return model


def checked_bundle(data: Path, season: int, pins: Mapping[str, Any]) -> SkillBundle:
    """Rebuild the archived #125 bundle for ``season`` exactly as ``spm_skills`` does."""
    directory = data / "processed" / "expected_impact" / SKILLS_APPLIED_RUN
    manifest = read_json(checked_file(directory / "manifest.json", SKILLS_APPLIED_MANIFEST))
    results = read_json(
        checked_file(directory / "results.json", manifest["outputs"]["results.json"])
    )
    record = dict(results["bundles"][str(season)])
    record["outcomes_through"] = date.fromisoformat(record["outcomes_through"])
    record["fit_cutoff"] = date.fromisoformat(record["fit_cutoff"])
    record["history_seasons"] = tuple(record["history_seasons"])
    record["params"] = {code: SkillParams(**p) for code, p in record["params"].items()}
    bundle = SkillBundle(**record)
    check_bundle(bundle, bundle.fit_cutoff, season)
    parents = {str(s): pins[str(s)]["snapshot_sha256"] for s in range(season - 3, season)}
    if bundle.source_pins != parents:
        raise ValueError(f"box pins differ for Skills bundle {season}")
    return bundle


@dataclass
class SkillInputs:
    fit: SpmFit
    bundle: SkillBundle
    history: list[Appearance]  # seasons S-3..S, every appearance (filtered per cutoff)
    pins: dict[str, Any]


def load_skill_inputs(data: Path, season: int, manifest_sha256: str) -> SkillInputs:
    logs: dict[int, list[Appearance]] = {}
    pins: dict[str, Any] = {}
    for year in range(season - 3, season + 1):
        logs[year], pins[str(year)] = checked_logs(data / "raw", year)
    return SkillInputs(
        checked_skills_fit(data, season, manifest_sha256),
        checked_bundle(data, season, pins),
        [row for year in range(season - 3, season + 1) for row in logs[year]],
        pins,
    )


def skills_prepared(
    analysis: Analysis,
    base: Prepared,
    skills: SkillInputs,
    season: int,
) -> tuple[Prepared, dict[str, Any]]:
    """#148's construction: Skills SPM on as-of #125 values, S-3..S history rule."""
    if base.spm is not skills.fit:
        raise ValueError("the Skills arm must be prepared with its dated Skills SPM")
    history = [row for row in skills.history if row.game_date < base.cutoff]
    return skill_prepared(base, analysis, history, skills.bundle, season)


class SeasonUniverse:
    """One development season: shared rows and design, with a monotone outcome clock."""

    def __init__(self, data: Path, temp: Path, season: int, *, skills_manifest: str | None):
        if season not in DEV_SEASONS:
            raise ValueError("EPM v2 development uses 2021-22 and 2022-23 only")
        self.data, self.season = data, season
        self.source = HistorySource(data, temp)
        self.opening = date(season, 10, 1)
        views = [self.source._project(year, True) for year in self.source._years(season, "primary")]
        if views[-1].season != season or any(v.season > season for v in views):
            raise ValueError("the universe must end with its scored season")
        materialized = []
        for view in views:
            if view.season < season:
                points = _earlier_points(_model_path(data, view), view, self.opening)
            else:
                points = np.full(len(view.data["game_id"]), np.nan)
            materialized.append(replace(view, data={**view.data, "model_points": points}))
        self.view = views[-1]
        self.start = sum(len(v.data["game_id"]) for v in views[:-1])
        self.rows: Rows = assemble(materialized)
        self.design: SparseDesign = build_matrix(self.rows.offense, self.rows.defense)
        if np.any(_dates(self.view) >= np.datetime64(BOUNDARY)):
            raise ValueError("a development row is on or after the 2023-07-01 boundary")
        self.days = _dates(self.view)
        self.role = np.asarray(self.view.data["season_type"]).astype(str)
        self.revealed_through: date | None = None
        # Raw priors: the #35 dated SPM and box logs, loaded once and filtered per cutoff.
        model, previous, current, receipt = load_priors(
            data, self.source.registry, season, BOUNDARY
        )
        self.raw_fit, self.previous, self.current = model, previous, current
        self.raw_receipt = receipt
        self.skills = load_skill_inputs(data, season, skills_manifest) if skills_manifest else None

    # -- origins --------------------------------------------------------------------------
    def daily_calendar(self) -> list[date]:
        played = sorted({d.item() for d in self.days.astype("datetime64[D]")})
        if played[0] < self.opening:
            raise ValueError("season rows precede the registered opening")
        return [self.opening, *(day for day in played if day != self.opening)]

    def block_cutoffs(self) -> dict[str, date]:
        origins = self.source.registry["origins"]
        return {
            block: date.fromisoformat(origins[f"{self.season}-{block}"]["cutoff"])
            for block in ("R1", "R2", "R3", "R4", "P")
        }

    def scored(self, first: date, stop: date | None, role: str | None = None) -> NDArray[np.int64]:
        """Season rows with ``first <= day < stop`` (and ``role``), as universe indexes."""
        mask = self.days >= np.datetime64(first)
        if stop is not None:
            mask &= self.days < np.datetime64(stop)
        if role is not None:
            mask &= self.role == role
        return (np.flatnonzero(mask) + self.start).astype(np.int64)

    def analysis(self, log: list[dict[str, Any]]) -> Analysis:
        return Analysis(
            self.rows,
            self.design,
            Scenario("epm_v2", np.ones(len(self.rows), dtype=bool)),
            [],
            log,
        )

    # -- outcome clock ----------------------------------------------------------------------
    def reveal(self, first: date, stop: date) -> NDArray[np.int64]:
        """Read outcomes for ``first <= day < stop`` into history. Call only after freezing."""
        if self.revealed_through is not None and first < self.revealed_through:
            raise ValueError("the outcome clock cannot move backwards")
        if first < self.opening:
            raise ValueError("pre-season outcomes are already in history")
        out = np.zeros(0, dtype=np.int64)
        for role in ("regular", "playoffs"):
            keep = (
                (self.days >= np.datetime64(first))
                & (self.days < np.datetime64(stop))
                & (self.role == role)
            )
            if not keep.any():
                continue
            target = np.flatnonzero(keep) + self.start
            if np.isfinite(self.rows.y[target]).any():
                raise ValueError("an outcome was already revealed")
            points, _ = _scored_points(
                _model_path(self.data, self.view), _subset(self.view, keep), first, stop, role
            )
            self.rows.y[target] = points  # already points per 100
            out = np.concatenate([out, target])
        self.revealed_through = stop
        return out

    # -- priors -----------------------------------------------------------------------------
    def prepared(self, analysis: Analysis, cutoff: date, priors: Sequence[str]) -> dict[str, Any]:
        unrevealed = self.scored(cutoff, None)
        if np.isfinite(self.rows.y[unrevealed]).any():
            raise ValueError("a response on or after the cutoff is already in history")
        current = [row for row in self.current if row.game_date < cutoff]
        previous = [row for row in self.previous if row.game_date < cutoff]
        out: dict[str, Any] = {}
        if "raw" in priors:
            out["raw"] = prepare(analysis, cutoff, self.raw_fit, previous, current)
        if "skills" in priors:
            if self.skills is None:
                raise ValueError("Skills inputs were not loaded")
            check_bundle(self.skills.bundle, cutoff, self.season)
            base = prepare(analysis, cutoff, self.skills.fit, previous, current)
            out["skills"], out["skills_audit"] = skills_prepared(
                analysis, base, self.skills, self.season
            )
        return out


def file_pin(path: Path) -> dict[str, str]:
    return {"path": str(path), "sha256": sha256_file(path)}
