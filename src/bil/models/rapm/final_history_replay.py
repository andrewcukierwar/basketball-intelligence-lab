"""Exact #36 possession and #39 pregame forecast anchors for #215."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.models.spm_build import checked_file, read_json

EI_MANIFEST = "f74fc2a5e76b7a22964ca8b96736344bc49f3611dd0acf37fbdaeb9ae130a131"
TEAM_MANIFEST = "8486bf8c42a30c708b12717c4955617d43aef044c4cf0cbc5b6da5fa8b1b1cee"
POSSESSION_TOLERANCE = 1e-6
MARGIN_TOLERANCE = 1e-4


def _deltas(
    keys: tuple[str, ...],
    actual: Mapping[str, NDArray[Any]],
    archived: Mapping[str, NDArray[Any]],
    values: tuple[tuple[str, float], ...],
) -> dict[str, float]:
    if not all(np.asarray(actual[field]).ndim == 1 for field in (*keys, *(p[0] for p in values))):
        raise ValueError("incumbent replay requires vector inputs")
    a_order = np.lexsort(tuple(actual[key] for key in reversed(keys)))
    b_order = np.lexsort(tuple(archived[key] for key in reversed(keys)))
    actual_keys = np.rec.fromarrays([actual[key][a_order] for key in keys], names=keys)
    archive_keys = np.rec.fromarrays([archived[key][b_order] for key in keys], names=keys)
    if (
        actual_keys.size == 0
        or np.unique(actual_keys).size != actual_keys.size
        or not np.array_equal(actual_keys, archive_keys)
    ):
        raise ValueError("incumbent replay keys do not exactly match the archived cohort")
    gaps = {}
    for name, tolerance in values:
        try:
            delta = np.asarray(actual[name], dtype=np.float64)[a_order] - archived[name][b_order]
        except IndexError as error:
            raise ValueError("incumbent replay values do not match their keys") from error
        if actual[name].shape != a_order.shape or not np.isfinite(delta).all():
            raise ValueError("incumbent replay requires aligned finite values")
        gap = float(np.max(np.abs(delta)))
        if gap > tolerance:
            raise ValueError(f"incumbent replay gap for {name} is {gap:.9g}, above {tolerance:.9g}")
        gaps[name] = gap
    return gaps


def verify_possession_replay(
    data: Path, origin: str, forecasts: Mapping[str, NDArray[Any]]
) -> dict[str, Any]:
    """Verify all frozen #36 predictions for one outer block without reading points."""
    directory = data / "processed" / "expected_impact" / "issue-36-v1"
    manifest = read_json(checked_file(directory / "manifest.json", EI_MANIFEST))
    pin = manifest["outputs"]["predictions.npz"]
    with np.load(checked_file(directory / "predictions.npz", pin), allow_pickle=False) as archive:
        include = archive["block"] == origin
        expected = {field: archive[field][include] for field in ("game_id", "possession_seq", "ei")}
    return {
        "origin": origin,
        "archived_manifest_sha256": EI_MANIFEST,
        "archived_predictions_sha256": pin,
        "rows": int(include.sum()),
        "maximum_absolute_gap": _deltas(
            ("game_id", "possession_seq"), forecasts, expected, (("ei", POSSESSION_TOLERANCE),)
        ),
    }


def verify_game_replay(data: Path, forecasts: Mapping[str, NDArray[Any]]) -> dict[str, Any]:
    """Verify the frozen #39 outer game pool and calibrated EI and team-ridge margins."""
    directory = data / "processed" / "team_outcomes" / "issue-39-v1"
    manifest = read_json(checked_file(directory / "manifest.json", TEAM_MANIFEST))
    pin = manifest["outputs"]["predictions.csv"]
    path = checked_file(directory / "predictions.csv", pin)
    with duckdb.connect() as connection:
        expected = connection.execute(
            """SELECT game_id, CAST(ei_margin AS DOUBLE) AS ei,
                      CAST(team_rating_margin AS DOUBLE) AS team
               FROM read_csv(?, header = true, all_varchar = true)
               WHERE season IN ('2023', '2024')""",
            [str(path)],
        ).fetchnumpy()
    expected["game_id"] = expected["game_id"].astype(str)
    return {
        "archived_manifest_sha256": TEAM_MANIFEST,
        "archived_predictions_sha256": pin,
        "games": len(expected["game_id"]),
        "maximum_absolute_gap": _deltas(
            ("game_id",),
            forecasts,
            expected,
            (("ei", MARGIN_TOLERANCE), ("team", MARGIN_TOLERANCE)),
        ),
    }
