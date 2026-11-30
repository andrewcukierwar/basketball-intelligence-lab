"""Context action flags bind the ordered model-row keys to official revisions."""

import json
from datetime import date
from types import SimpleNamespace

import duckdb
import numpy as np
import pytest

from bil.data.pilot_sources import sha256_file
from bil.models.rapm.final_context_masks import (
    garbage_time,
    scored_action_flags,
    training_no_action,
)


def _projection(tmp_path):
    base = tmp_path / "processed" / "season"
    pilot, rows = base / "pilot", base / "rows"
    pilot.mkdir(parents=True)
    rows.mkdir()
    streams = pilot / "game_stream.parquet"
    dispositions = rows / "possession_disposition.parquet"
    with duckdb.connect() as db:
        db.execute(
            "COPY (SELECT 'game' AS game_id, 1 AS revision, 2 AS official_game_revision) TO ?",
            [str(streams)],
        )
        db.execute(
            """COPY (SELECT 'game' AS game_id, 1 AS stream_revision, i AS possession_seq,
             i - 1 AS action_events, 1 AS exposure, 'period_end' AS first_event_kind
             FROM range(1, 3) AS t(i)) TO ?""",
            [str(dispositions)],
        )
    manifest = pilot / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "output_artifacts": [{"filename": streams.name, "sha256": sha256_file(streams)}],
            }
        )
    )
    return SimpleNamespace(
        pin=SimpleNamespace(
            label="season",
            pilot_build="pilot",
            row_set="rows",
            pilot_manifest_sha256=sha256_file(manifest),
        ),
        row_manifest={
            "output_artifacts": [
                {"filename": dispositions.name, "sha256": sha256_file(dispositions)}
            ]
        },
        data={
            "game_id": np.array(["game", "game"]),
            "game_revision": np.array([2, 2]),
            "stream_revision": np.array([1, 1]),
            "possession_seq": np.array([2, 1]),
            "game_date": np.array(["2023-01-03", "2023-01-03"], dtype="datetime64[D]"),
            "period": np.array([3, 5]),
            "home_before": np.array([50, 30]),
            "away_before": np.array([25, 50]),
        },
    )


def test_no_action_uses_zero_actions_in_canonical_disposition_and_preserves_order(tmp_path):
    load = _projection(tmp_path)
    assert training_no_action(tmp_path, load, date(2023, 1, 4)).tolist() == [False, True]
    with pytest.raises(ValueError, match="strictly|before"):
        training_no_action(tmp_path, load, date(2023, 1, 3))
    no_action, period_end = scored_action_flags(tmp_path, load, date(2023, 1, 3))
    assert no_action.tolist() == [False, True]
    assert period_end.tolist() == [True, True]
    assert garbage_time(load).tolist() == [False, True]
    load.data["game_revision"][:] += 1
    with pytest.raises(ValueError, match="official revisions"):
        training_no_action(tmp_path, load, date(2023, 1, 4))
