"""Reproduce the #552 19-season pace/Four Factors reconciliation evidence.

Loads the canonical ``season_sources()`` pilot cohort (box pin + pilot
possession table per season), builds targets with
``bil.data.pace_four_factors``, and writes pooled/per-season
bias, MAE, within-2/3/4 and both-sides-gap statistics to JSON.

    ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
    PYTHONPATH=src "$ROOT/.venv/bin/python" scripts/pace_four_factors_evidence.py \
        --data "$ROOT/data" --output /tmp/pace552/evidence-19-season.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from bil.data.pace_four_factors import (
    build_targets,
    load_box_team_games,
    load_pbp_team_games,
    reconciliation_summary,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seasons", type=int, nargs="+", help="season start years (default: all)")
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError(f"refusing to overwrite evidence: {args.output}")

    from bil.models.lebron.luck import BOX_PINS, season_sources

    targets = []
    for source in season_sources():
        if args.seasons and source.year not in args.seasons:
            continue
        snapshot = BOX_PINS[source.year][0]
        boxes = load_box_team_games(
            args.data / "raw" / source.label / snapshot / "team_game_logs.parquet",
            source="historical_box",
        )
        pbps = load_pbp_team_games(
            args.data / "processed" / source.label / source.pilot_build / "possession.parquet"
        )
        targets.extend(build_targets(boxes, pbps))
        print(f"{source.year} {source.label}: {len(boxes)} box rows, {len(pbps)} PBP rows")
    summary = reconciliation_summary(targets)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    pooled = summary["pooled"]
    print(
        json.dumps(
            {
                "joined_team_games": pooled["joined_team_games"],
                "joined_games": pooled["joined_games"],
                "admitted": pooled["admitted"],
                "est44t": pooled["est44t"],
                "reported": pooled["reported"],
                "est44": pooled["est44"],
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
