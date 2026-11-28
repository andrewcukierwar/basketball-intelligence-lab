"""Summarize the possession coverage funnel for the #161 cohort and unregistered seasons.

Reads only possession dispositions and game reconciliation ledgers; it opens no outcome,
label, prediction or EPM data. Each season is reported by where its possessions are lost:
games outside accepted reconciliation (estimated at the season's accepted-game mean),
non-modeled dispositions by reason, the registered #138 ownership exclusions, and the
eligible stable-lineup model rows. Pass extra ``label=row_set`` pairs for seasons outside
the registration, which are reported as unregistered.

    uv run python scripts/possession_coverage_funnel.py data \
        docs/research/expanded-rapm-cohort-v1.json 2023-24=issue-133-v2-rows
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import duckdb


def _funnel(rows: Path) -> dict[str, Any]:
    disposition = rows / "possession_disposition.parquet"
    games = rows / "game_reconciliation.parquet"
    with duckdb.connect() as connection:
        reasons = dict(
            connection.execute(
                "select coalesce(reason, 'modeled'), count(*) from read_parquet(?) "
                "group by 1 order by 1",
                [str(disposition)],
            ).fetchall()
        )
        accepted_games = connection.execute(
            "select count(distinct game_id) from read_parquet(?)", [str(disposition)]
        ).fetchone()
        game_count = connection.execute(
            "select count(*) from read_parquet(?)", [str(games)]
        ).fetchone()
    assert accepted_games is not None and game_count is not None
    total = sum(reasons.values())
    return {
        "accepted_games": int(accepted_games[0]),
        "reconciled_games": int(game_count[0]),
        "accepted_possessions": int(total),
        "dispositions": {str(key): int(value) for key, value in reasons.items()},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data_root", type=Path)
    parser.add_argument("registration", type=Path)
    parser.add_argument("extra", nargs="*", help="label=row_set for unregistered seasons")
    args = parser.parse_args()
    processed = args.data_root / "processed"
    manifest = json.loads(args.registration.read_bytes())
    report: list[dict[str, Any]] = []
    for record in manifest["seasons"]:
        item = _funnel(processed / record["label"] / record["row_set"])
        expected = sum(kind["expected_games"] for kind in record["coverage"].values())
        if not item["accepted_games"]:
            raise ValueError(f"{record['label']} has no accepted games")
        mean = item["accepted_possessions"] / item["accepted_games"]
        item.update(
            label=record["label"],
            registered=True,
            expected_games=expected,
            missing_games_possessions_est=round((expected - item["accepted_games"]) * mean),
            ownership_excluded=record["control_conflicts_modeled"],
            eligible_rows=record["usable_rows"],
        )
        report.append(item)
    for pair in args.extra:
        label, row_set = pair.split("=", 1)
        item = _funnel(processed / label / row_set)
        item.update(label=label, registered=False, row_set=row_set)
        report.append(item)
    print(json.dumps(report, indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
