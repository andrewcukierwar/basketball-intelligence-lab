"""Read registered action flags and define pre-possession garbage time."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.models.rapm.final_history_inputs import _dates
from bil.models.rapm.multiseason import SeasonLoad
from bil.models.spm_build import checked_file, read_json

KEYS = ("game_id", "game_revision", "stream_revision", "possession_seq")
Mask = NDArray[np.bool_]


def _disposition(
    data: Path, load: SeasonLoad, *, first_event: bool = False
) -> tuple[Mask, Mask | None]:
    name = "possession_disposition.parquet"
    base = data / "processed" / load.pin.label
    expected = next(
        a["sha256"] for a in load.row_manifest["output_artifacts"] if a["filename"] == name
    )
    path = checked_file(base / load.pin.row_set / name, expected)
    pilot = base / load.pin.pilot_build
    manifest = read_json(checked_file(pilot / "manifest.json", load.pin.pilot_manifest_sha256))
    stream = "game_stream.parquet"
    pin = next(a["sha256"] for a in manifest["output_artifacts"] if a["filename"] == stream)
    streams = checked_file(pilot / stream, pin)
    keys = {key: np.asarray(load.data[key]) for key in KEYS}
    position = np.arange(keys["game_id"].size, dtype=np.int64)
    columns = (
        ", coalesce(d.first_event_kind = 'period_end', false) AS period_end" if first_event else ""
    )
    with duckdb.connect() as db:
        db.register("eligible", {**keys, "position": position})
        result = db.execute(
            f"""
            SELECT e.position, d.action_events = 0 AS no_action{columns}
            FROM eligible e
            LEFT JOIN read_parquet(?) s ON e.game_id = s.game_id
                AND e.stream_revision = s.revision AND e.game_revision = s.official_game_revision
            LEFT JOIN read_parquet(?) d ON d.game_id = s.game_id
                AND d.stream_revision = s.revision AND e.possession_seq = d.possession_seq
                AND d.exposure = 1
            ORDER BY e.position
            """,
            [str(streams), str(path)],
        ).fetchnumpy()
    if (
        not np.array_equal(result["position"], position)
        or np.ma.getmaskarray(result["no_action"]).any()
    ):
        raise ValueError("disposition flags do not match canonical keys and official revisions")
    no_action = np.asarray(result["no_action"], dtype=bool)
    period_end = np.asarray(result["period_end"], dtype=bool) if first_event else None
    return no_action, period_end


def training_no_action(data: Path, load: SeasonLoad, cutoff: date) -> Mask:
    """Join action flags to strictly earlier eligible training keys."""
    if np.any(_dates(load) >= np.datetime64(cutoff)):
        raise ValueError("training action flags may only read keys before the cutoff")
    return _disposition(data, load)[0]


def scored_action_flags(data: Path, load: SeasonLoad, cutoff: date) -> tuple[Mask, Mask]:
    """Join diagnostic action flags after the caller verifies the frozen forecasts."""
    if "model_points" in load.data or np.any(_dates(load) < np.datetime64(cutoff)):
        raise ValueError("diagnostic action flags require eligible target keys")
    no_action, period_end = _disposition(data, load, first_event=True)
    assert period_end is not None
    return no_action, period_end


def garbage_time(load: SeasonLoad) -> Mask:
    """Classify by absolute unclipped pre-possession margin in period four or later."""
    data = load.data
    margin = np.asarray(data["home_before"], dtype=float) - np.asarray(
        data["away_before"], dtype=float
    )
    return np.asarray((data["period"] >= 4) & (np.abs(margin) >= 20), dtype=bool)
