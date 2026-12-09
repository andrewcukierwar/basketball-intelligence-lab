"""Outcome-free parity gates for EPM v2 (#438, addendum 1 §1)."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np

from bil.models.epm.v2_inputs import BOUNDARY, DEV_SEASONS, load_skill_inputs, skills_prepared
from bil.models.expected_impact import ROW_SEASONS, fit_informed, predict_informed, prepare
from bil.models.rapm.final_history_inputs import HistorySource
from bil.models.rapm.final_history_run import load_priors
from bil.models.rapm.multiseason import Analysis, Scenario, _prepare, season_blocks
from bil.models.spm_build import checked_file, read_json

SKILLS_MANIFEST = "6d988c3af63c0034674e50824221de030bf64729928c6f93044a8c96bc91c697"
BUNDLE_IDS = {2021: "8dfa245f8ea16c05", 2022: "5ded2d1d85c17423"}
TOLERANCE = 1e-6


def skills_gate(data: Path) -> dict[str, Any]:
    """Reproduce #148's archived 2021-23 block predictions on its own row set (issue-93-v1)."""
    directory = data / "processed" / "expected_impact" / "issue-148-v1"
    manifest = read_json(checked_file(directory / "manifest.json", SKILLS_MANIFEST))
    archive = checked_file(
        directory / "predictions_development.npz",
        manifest["outputs"]["predictions_development.npz"],
    )
    with TemporaryDirectory(prefix="bil-epm-v2-gate-") as temp:
        _, rows, design, row_inputs = _prepare(
            data / "processed", ROW_SEASONS, ROW_SEASONS, Path(temp)
        )
        registry = HistorySource(data, Path(temp)).registry
    blocks = [block for season in DEV_SEASONS for block in season_blocks(rows, season)]
    analysis = Analysis(
        rows, design, Scenario("primary", np.ones(len(rows), dtype=bool)), blocks, []
    )
    scored = {b.label: analysis.scored(b) for b in blocks}
    with np.load(archive) as stored:
        keys = {
            "block": np.concatenate([np.full(scored[b.label].size, b.label) for b in blocks]),
            "game_id": np.asarray(
                [rows.game_ids[g] for b in blocks for g in rows.game[scored[b.label]]]
            ),
            "possession_seq": np.concatenate(
                [rows.possession_seq[scored[b.label]] for b in blocks]
            ),
        }
        if any(not np.array_equal(v, stored[k]) for k, v in keys.items()):
            raise ValueError("possession identities differ from the archived #148 predictions")
        reference = stored["ei"]
    inputs = {season: load_skill_inputs(data, season, SKILLS_MANIFEST) for season in DEV_SEASONS}
    for season, skill in inputs.items():
        if skill.bundle.fit_id != BUNDLE_IDS[season]:
            raise ValueError(f"Skills bundle {season} differs from #148's archived bundle")
    gaps: dict[str, float] = {}
    cursor = 0
    for b in blocks:
        skill = inputs[b.season]
        _, previous, current, _ = load_priors(data, registry, b.season, BOUNDARY)
        base = prepare(
            analysis,
            b.cutoff,
            skill.fit,
            [r for r in previous if r.game_date < b.cutoff],
            [r for r in current if r.game_date < b.cutoff],
        )
        prepared, _ = skills_prepared(analysis, base, skill, b.season)
        fit = fit_informed(analysis, prepared, 8000.0, 8000.0, f"{b.label}:gate")
        index = scored[b.label]
        prediction = predict_informed(analysis, prepared, fit, index)["ei"]
        end = cursor + index.size
        gaps[f"{b.season}-{b.label}"] = float(np.max(np.abs(prediction - reference[cursor:end])))
        cursor = end
    worst = max(gaps.values())
    return {
        "gate": "skills_148_reproduction",
        "manifest_sha256": SKILLS_MANIFEST,
        "row_set": {k: v for k, v in row_inputs.items() if not k.startswith("_")},
        "bundle_fit_ids": {str(s): i.bundle.fit_id for s, i in inputs.items()},
        "spm_fit_ids": {str(s): i.fit.fit_id for s, i in inputs.items()},
        "possessions": int(cursor),
        "max_abs_gap_by_block": gaps,
        "max_abs_gap": worst,
        "passed": bool(worst <= TOLERANCE),
    }
