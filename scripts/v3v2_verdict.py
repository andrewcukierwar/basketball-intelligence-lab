"""Apply the registered #163 v3-v2slots limits to saved 2017-18 outputs (ADR-0044).

The limits are those of docs/research/2017-18-v3v2-protocol.md. R1-R8 are the #133
revision-3 limits, evaluated by ``scripts/v3_r3_verdict.py`` unchanged. R9 adds a
possession-count limit: possessions in the build's accepted games must be within
``MAX_POSSESSION_GAP`` of the NBA's team ``poss`` totals for the same games. Every input is a
file the registered runs already wrote.

    python scripts/v3v2_verdict.py SEASON QUALITY_DIR BUILD_DIR ROWS_DIR FLOPPING.json \
        CORROBORATION.json TEAM_LOGS.parquet OUT.json
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import duckdb

MAX_POSSESSION_GAP = 0.01  # R9: |build / NBA team poss - 1| in accepted games

_R3 = Path(__file__).resolve().parent / "v3_r3_verdict.py"
_spec = importlib.util.spec_from_file_location("v3_r3_verdict", _R3)
assert _spec is not None and _spec.loader is not None
r3 = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = r3
_spec.loader.exec_module(r3)


def possession_gap(build: Path, team_logs: Path) -> dict[str, Any]:
    """Every possession row of the build's accepted games against the NBA's team estimate."""
    with duckdb.connect() as connection:
        built, nba, games, unmatched = connection.execute(
            """
            with acc as (select game_id from read_parquet(?) where accepted),
            b as (select game_id, count(*) as n from read_parquet(?)
                  where game_id in (select game_id from acc) group by 1),
            t as (select lpad(cast(game_id as varchar), 10, '0') as game_id,
                         sum(poss) as p, count(poss) as k
                  from read_parquet(?) group by 1)
            select coalesce(sum(b.n) filter (where t.k = 2 and b.n is not null), 0),
                   coalesce(sum(t.p) filter (where t.k = 2 and b.n is not null), 0),
                   count(*) filter (where t.k = 2 and b.n is not null),
                   count(*) filter (where t.k is distinct from 2 or b.n is null)
            from acc left join b using (game_id) left join t using (game_id)
            """,
            [str(build / "game_review.parquet"), str(build / "possession.parquet"), str(team_logs)],
        ).fetchall()[0]
    gap = built / nba - 1 if nba else None
    return {
        "build_possessions": int(built),
        "nba_team_poss": int(nba),
        "games": int(games),
        "games_unmatched": int(unmatched),
        "gap": gap,
        # An accepted game without possessions or both team estimates fails the limit.
        "pass": gap is not None and abs(gap) <= MAX_POSSESSION_GAP and unmatched == 0,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("season")
    parser.add_argument("quality", type=Path)
    parser.add_argument("build", type=Path)
    parser.add_argument("rows", type=Path)
    parser.add_argument("flopping", type=Path)
    parser.add_argument("corroboration", type=Path)
    parser.add_argument("team_logs", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = r3.verdict(
        args.season,
        args.quality,
        args.build,
        args.rows,
        r3._load(args.flopping),
        r3._load(args.corroboration),
    )
    result["limits"]["R9"] = possession_gap(args.build, args.team_logs)
    result["pass"] = all(item["pass"] for item in result["limits"].values())
    args.output.write_text(json.dumps(result, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {key: result[key] for key in ("season", "pass")}
            | {name: item["pass"] for name, item in result["limits"].items()}
        )
    )


if __name__ == "__main__":
    main()
