"""Fit the registered #249 tracking comparisons on a shared complete-feature cohort."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.models.spm import CANDIDATES, CODES, DEFENSE, Candidate, FloatArray, fit_candidate
from bil.models.spm_build import checked_file, read_json
from bil.models.spm_evaluation import PriorPair, predict_pair
from bil.models.tracking_spm import (
    ALL_CODES,
    EVALUATED,
    REFERENCE,
    TRACK,
    check_reference,
    spm_reference,
)

TRACKING_MANIFEST = "236795ae5b296215d3233de9ee61b94c9828798e86d4a596c9caa8fe620b5962"
SCORE_MODELS = ("box", "box_matched", "unshrunk", "shrunk", "recency")


def tracking_reference(processed: Path) -> tuple[Path, dict[str, Any]]:
    """Bind the archive anchors to #38 and verify every artifact listed in that manifest."""
    directory = processed / "tracking_spm" / "issue-38-v1"
    manifest = read_json(checked_file(directory / "manifest.json", TRACKING_MANIFEST))
    for name, digest in manifest["outputs"].items():
        checked_file(directory / name, digest)
    spm_reference(processed)
    return directory, manifest


def fit_tracking_models(
    box: FloatArray,
    raw: FloatArray,
    shrunk: FloatArray,
    recency: FloatArray,
    labels: FloatArray,
    exposure: FloatArray,
    forward: NDArray[np.bool_],
    *,
    year: int,
    spm_dir: Path,
    original_dir: Path,
) -> tuple[dict[str, PriorPair], NDArray[np.bool_]]:
    """Check original coefficients before fitting matched variants with fixed box offense."""
    if year not in EVALUATED or any(
        values.shape != (len(box), 3) for values in (raw, shrunk, recency)
    ):
        raise ValueError("training rate arrays do not match a registered #249 fold")
    box_model = fit_candidate(box, labels, exposure, forward, CANDIDATES["full"])
    fold = f"{REFERENCE}-{year}"
    check_reference({"full": box_model}, read_json(spm_dir / fold / "fit.json"))
    raw_design = np.column_stack([box, raw])
    augmented = Candidate((), DEFENSE + TRACK)
    original = fit_candidate(raw_design, labels, exposure, forward, augmented)[1]
    archived = read_json(original_dir / fold / "fit.json")["candidates"]["full_tracking"]["defense"]
    if archived["features"] != [ALL_CODES[i] for i in original.features] or any(
        not np.allclose(getattr(original, key), archived[key], rtol=0, atol=1e-10)
        for key in ("mean", "scale", "coefficients", "intercept")
    ):
        raise ValueError(f"{year} raw tracking anchor does not match #38")

    common = np.isfinite(np.column_stack((raw, shrunk, recency))).all(axis=1)
    if not common.any():
        raise ValueError(f"{year} has no complete-feature tracking training support")
    fit_y, fit_n, fit_support = labels[common], exposure[common], forward[common]
    models = {"box": box_model, "reference_tracking": (box_model[0], original)}
    for name, values, columns in (
        ("box_matched", box, DEFENSE),
        ("unshrunk", raw_design, DEFENSE + TRACK),
        ("shrunk", np.column_stack([box, shrunk]), DEFENSE + TRACK),
        ("recency", np.column_stack([box, recency]), DEFENSE + TRACK),
    ):
        _, fitted = fit_candidate(values[common], fit_y, fit_n, fit_support, Candidate((), columns))
        models[name] = (box_model[0], fitted)
    return models, common


def predict_tracking_models(
    models: Mapping[str, PriorPair],
    box: FloatArray,
    raw: FloatArray,
    shrunk: FloatArray,
    recency: FloatArray,
) -> tuple[dict[str, FloatArray], NDArray[np.bool_]]:
    """Use exact archived box defense for each incomplete tracking vector on common keys."""
    if box.shape[1] != len(CODES) or any(x.shape != (len(box), 3) for x in (raw, shrunk, recency)):
        raise ValueError("projection rate arrays do not match the registered feature width")
    projected = {name: predict_pair(models[name], box) for name in ("box", "box_matched")}
    complete = np.isfinite(np.column_stack((raw, shrunk, recency))).all(axis=1)
    for name, tracking in (("unshrunk", raw), ("shrunk", shrunk), ("recency", recency)):
        defense = projected["box"][:, 1].copy()
        if complete.any():
            design = np.column_stack([box[complete], tracking[complete]])
            defense[complete] = models[name][1].predict(design)
        projected[name] = np.column_stack((projected["box"][:, 0], defense))
    return projected, complete
