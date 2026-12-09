"""Scorers for the EPM v2 staged selection (#438). Outcomes are read only from hashed files."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from math import fsum
from pathlib import Path
from typing import Any

import numpy as np

from bil.models.epm.v2_inputs import PRIORS
from bil.models.epm.v2_run import DECAYS, INNER_215, INNER_215_SELECTION, Arm, grid
from bil.models.rapm.final_history_selection import FIXED_RIDGE, PENALTIES, TIE_TOLERANCE
from bil.models.spm_build import checked_file, read_json

PARITY_TOLERANCE = 1e-6


def _load(folder: Path, files: Mapping[str, str], label: str) -> tuple[Any, np.ndarray]:
    forecast = checked_file(folder / f"{label}-forecast.npz", files[f"{label}-forecast.npz"])
    outcome = checked_file(folder / f"{label}-outcome.npz", files[f"{label}-outcome.npz"])
    with np.load(forecast) as f, np.load(outcome) as o:
        keys = {k: f[k] for k in ("game_id", "possession_seq", "game_date", "role")}
        arms = [str(a) for a in f["arms"]]
        prediction = f["prediction"]
        y = o["y"]
    if prediction.shape != (y.size, len(arms)) or not np.isfinite(y).all():
        raise ValueError(f"{label} forecasts and outcomes do not align")
    return {"keys": keys, "arms": arms, "prediction": prediction}, y


def select_penalties(pooled: Mapping[str, float]) -> dict[str, str]:
    """Per (prior, decay) cell: lowest pooled MSE; #215 ties prefer 8000/8000 then list order."""
    order = [(float(o), float(d)) for o, d in PENALTIES]
    fixed = (float(FIXED_RIDGE[0]), float(FIXED_RIDGE[1]))
    out = {}
    for prior in PRIORS:
        for window in DECAYS:
            cell = {
                (a.offense_ridge, a.defense_ridge): pooled[n]
                for n in pooled
                if (a := Arm.parse(n)).prior == prior and a.window == window
            }
            if not cell:
                continue
            best = min(cell.values())
            tied = [pair for pair in order if pair in cell and cell[pair] - best <= TIE_TOLERANCE]
            choice = fixed if fixed in tied else tied[0]
            out[f"{prior}|{window}"] = Arm(prior, window, *choice).name
    return out


def score_stage1(data: Path, run: Path, index_sha256: str) -> dict[str, Any]:
    """Pooled 8-block regular-season MSE per arm, raw parity against #215, and finalists."""
    index = read_json(checked_file(run / "index.json", index_sha256))
    if index["stage"] != "stage1":
        raise ValueError("not a stage-1 run")
    if not {"protocol", "addendum"} <= set(index["verification"]):
        raise ValueError("the stage-1 run did not verify the protocol and addendum")
    names: list[str] = index["arms"]
    if set(names) != {a.name for a in grid()}:
        raise ValueError("stage 1 must run the full 70-configuration grid")
    se: dict[str, list[float]] = defaultdict(list)
    count = 0
    blocks: dict[str, Any] = {}
    playoffs: dict[str, dict[str, float]] = {}
    for season, entries in index["seasons"].items():
        for entry in entries:
            label = entry["label"]
            frozen, y = _load(run / season, entry["files"], label)
            if frozen["arms"] != names:
                raise ValueError("arm order differs inside the run")
            errors = ((frozen["prediction"] - y[:, None]) ** 2).sum(axis=0)
            key = f"{season}-{label}"
            if label == "P":
                playoffs[key] = {n: float(e / y.size) for n, e in zip(names, errors, strict=True)}
                continue
            if set(frozen["keys"]["role"].tolist()) != {"regular"}:
                raise ValueError(f"{key} must score regular-season rows only")
            for n, e in zip(names, errors, strict=True):
                se[n].append(float(e))
            count += y.size
            blocks[key] = {
                "possessions": int(y.size),
                "squared_error": {n: float(e) for n, e in zip(names, errors, strict=True)},
            }
    if len(blocks) != 8:
        raise ValueError("stage 1 needs exactly the eight regular-season blocks")
    pooled = {n: fsum(v) / count for n, v in se.items()}

    # Raw parity against the archived #215 inner receipt (protocol §7, all 35 raw cells).
    selection = read_json(checked_file(data / INNER_215 / "selection.json", INNER_215_SELECTION))
    archived = {b["origin"]: b for b in selection["blocks"]}
    gaps = {}
    for name in names:
        arm = Arm.parse(name)
        if arm.prior != "raw":
            continue
        total = fsum(archived[k]["squared_error_per_arm"][arm.inner_215_name] for k in blocks)
        possessions = sum(archived[k]["possessions"] for k in blocks)
        if possessions != count:
            raise ValueError("#215 and v2 block possession counts differ")
        gaps[name] = abs(total / possessions - pooled[name])
    parity_passed = len(gaps) == 35 and max(gaps.values()) <= PARITY_TOLERANCE
    return {
        "stage": "stage1",
        "index_sha256": index_sha256,
        "possessions": count,
        "blocks": {k: v["possessions"] for k, v in blocks.items()},
        "pooled_regular_mse": pooled,
        "playoff_mse_descriptive": playoffs,
        "raw_parity": {
            "max_abs_gap": max(gaps.values()) if gaps else None,
            "cells": len(gaps),
            "passed": parity_passed,
        },
        "finalists": select_penalties(pooled) if parity_passed else None,
    }
