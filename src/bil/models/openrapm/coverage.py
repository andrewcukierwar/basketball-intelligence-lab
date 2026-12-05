"""Audit pinned model-row availability without reading scoring outcomes."""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path
from typing import Any

import duckdb

from bil.data.pilot_sources import sha256_file
from bil.models.ei_2025_silver_replay import SILVER_2025_PIN
from bil.models.openrapm import RESEARCH, UPSTREAM_REVISION
from bil.models.rapm.expanded_inputs import REGISTRATION_SHA256
from bil.models.rapm.multiseason import SEASON_PINS, SeasonPin

DEFAULT_REGISTRATION = RESEARCH / "expanded-rapm-cohort-v1.json"
OUTER_END = date(2026, 7, 1)
DEV_END = date(2023, 7, 1)


def _pinned_table(directory: Path, manifest_pin: str, table: str) -> Path:
    manifest = directory / "manifest.json"
    if sha256_file(manifest) != manifest_pin:
        raise ValueError(f"Unexpected manifest revision at {manifest}")
    records = json.loads(manifest.read_text())["output_artifacts"]
    wanted = next(item["sha256"] for item in records if item["filename"] == table)
    path = directory / table
    if sha256_file(path) != wanted:
        raise ValueError(f"Unexpected source revision at {path}")
    return path


def _registered_pins(registration: Path) -> dict[int, SeasonPin]:
    if sha256_file(registration) != REGISTRATION_SHA256:
        raise ValueError("Unexpected expanded history registration")
    payload = json.loads(registration.read_text())
    years = set(payload["nested_cohorts"]["conditional_16"]["seasons"])
    pre_modern = {
        s["year"]: SeasonPin(
            s["label"],
            s["row_manifest_sha256"],
            s["pilot_build"],
            s["pilot_manifest_sha256"],
            s["row_set"],
        )
        for s in payload["seasons"]
        if s["year"] in years and s["year"] < 2018
    }
    return pre_modern | SEASON_PINS | {2025: SILVER_2025_PIN}


def audit(processed: Path, registration: Path = DEFAULT_REGISTRATION) -> dict[str, Any]:
    """Report upper bounds before the common evaluation ends, using both receipt clocks.

    The pre-2018 manifests precede the later control-conflict exclusions. Counting them
    here can only overstate coverage. No scoring outcomes or player features are read.
    """
    season_results = {}
    with duckdb.connect() as db:
        db.execute("SET TimeZone = 'America/New_York'")
        for season, pin in sorted(_registered_pins(registration).items()):
            folder = processed / pin.label
            model = _pinned_table(
                folder / pin.row_set, pin.row_manifest_sha256, "model_row.parquet"
            )
            games = _pinned_table(
                folder / pin.pilot_build, pin.pilot_manifest_sha256, "game.parquet"
            )
            results = db.execute(
                """
                WITH cover AS (
                    SELECT m.game_id, m.game_date, m.season_type, g.available_at AS game_receipt,
                        m.stream_available_at AS stream_receipt,
                        CASE WHEN g.available_at IS NOT NULL AND m.stream_available_at IS NOT NULL
                        THEN greatest(g.available_at, m.stream_available_at) END AS received
                    FROM read_parquet(?) m LEFT JOIN read_parquet(?) g
                    ON m.game_id = g.game_id AND m.game_revision = g.revision
                    WHERE m.season_start_year = ?
                )
                SELECT count(*) AS model_rows, count(DISTINCT game_id) AS games,
                    count(*) FILTER (WHERE received IS NULL) AS unknown_receipts,
                    min(received) AS earliest_model_receipt, max(received) AS latest_model_receipt,
                    count(*) FILTER (WHERE game_date < ? AND received < CAST(? AS TIMESTAMPTZ))
                        AS eligible_before_development_end,
                    count(*) FILTER (WHERE game_date < ? AND received < CAST(? AS TIMESTAMPTZ))
                        AS eligible_before_outer_end,
                    count(*) FILTER (WHERE received < CAST(game_date + 1 AS TIMESTAMPTZ))
                        AS eligible_next_calendar_day
                FROM cover
                """,
                [str(model), str(games), season, DEV_END, DEV_END, OUTER_END, OUTER_END],
            )
            row = results.fetchone()
            assert row is not None
            season_results[pin.label] = dict(
                zip((v[0] for v in results.description), row, strict=True)
            )
    return {
        "upstream_revision": UPSTREAM_REVISION,
        "development_end": DEV_END.isoformat(),
        "outer_end": OUTER_END.isoformat(),
        "method": "Upper bound from both game and model-stream receipt clocks; no outcomes read",
        "seasons": season_results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--processed", type=Path, default=Path("data/processed"))
    parser.add_argument("--registration", type=Path, default=DEFAULT_REGISTRATION)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = audit(args.processed, args.registration)
    args.output.write_text(json.dumps(result, indent=2, default=str) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
