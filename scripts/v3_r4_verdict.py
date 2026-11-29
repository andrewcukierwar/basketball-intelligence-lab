"""Apply the registered revision-4 limits to one qualification stage (#191, ADR-0047).

Revision 4 keeps every revision-3 limit and threshold (``v3_r3_verdict``). It adds two things:

- **R4 covers both penalties.** The semantic checks cover flopping and bench
  non-unsportsmanlike technicals. Each check's output comes from
  ``scripts/v3_semantic_flopping.py``, run with the default subtype and with ``--subtype Bench``.
- **Staging.** ``--stage regular`` or ``--stage playoffs`` requires every expected game in the
  row set to be of that season type. So a stage's verdict depends on its own games alone.
  ``--stage all`` (development only) keeps both types.

The output also counts accepted games by revision-4 provenance stratum. That is how the
evaluation shows game-level provenance: which games used the liveData fallback, the blank
jump-ball rule, the liveData-clock retry, team heaves or bench technicals.

    python scripts/v3_r4_verdict.py SEASON QUALITY_DIR BUILD_DIR ROWS_DIR FLOPPING.json \
        BENCH.json CORROBORATION.json OUT.json --stage regular
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

import duckdb
from v3_r3_verdict import verdict as r3_verdict

PROVENANCE = (
    "no_livedata",
    "v3_native_fallback",
    "v3_blank_jump_rule",
    "v3_livedata_clock",
    "v3_team_heave",
    "v3_bench_technical",
)


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def combine(semantics: dict[str, Any]) -> dict[str, Any]:
    """One R4 input from several semantic-check outputs, keyed by V3 subtype."""
    failures: Counter[str] = Counter()
    for result in semantics.values():
        failures.update(result["failures"])
    return {
        "failures": dict(failures),
        "classes": {
            f"{subtype}:{name}": count
            for subtype, result in semantics.items()
            for name, count in result["classes"].items()
        },
        "unmatched_in_accepted": sorted(
            {item for result in semantics.values() for item in result["unmatched_in_accepted"]}
        ),
        "failed_games": sorted(
            {game for result in semantics.values() for game in result["failed_games"]}
        ),
    }


def stage_types(rows: Path) -> set[str]:
    with duckdb.connect() as connection:
        found = connection.execute(
            "select distinct season_type from read_parquet(?)",
            [str(rows / "game_reconciliation.parquet")],
        ).fetchall()
    return {str(kind) for (kind,) in found}


def provenance(build: Path) -> dict[str, dict[str, int]]:
    with duckdb.connect() as connection:
        counts = connection.execute(
            "select season_type, s, count(*) from (select season_type, unnest(strata) s "
            "from read_parquet(?) where accepted) group by all",
            [str(build / "game_review.parquet")],
        ).fetchall()
    out: dict[str, dict[str, int]] = {}
    for kind, stratum, count in counts:
        if stratum in PROVENANCE:
            out.setdefault(str(kind), {})[str(stratum)] = int(count)
    return out


def verdict(
    season: str,
    stage: str,
    quality: Path,
    build: Path,
    rows: Path,
    semantics: dict[str, Any],
    corroboration: Any,
) -> dict[str, Any]:
    types = stage_types(rows)
    if stage != "all" and types != {stage}:
        raise SystemExit(f"Stage {stage} needs only {stage} games; the row set has {sorted(types)}")
    result = r3_verdict(season, quality, build, rows, combine(semantics), corroboration)
    result["limits"]["R4"]["by_subtype"] = {
        subtype: {key: value[key] for key in ("failures", "classes", "unmatched_in_accepted")}
        for subtype, value in semantics.items()
    }
    return {"stage": stage, "season_types": sorted(types), "provenance": provenance(build)} | result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("season")
    parser.add_argument("quality", type=Path)
    parser.add_argument("build", type=Path)
    parser.add_argument("rows", type=Path)
    parser.add_argument("flopping", type=Path)
    parser.add_argument("bench", type=Path)
    parser.add_argument("corroboration", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--stage", choices=("regular", "playoffs", "all"), required=True)
    args = parser.parse_args()
    result = verdict(
        args.season,
        args.stage,
        args.quality,
        args.build,
        args.rows,
        {"Flopping": _load(args.flopping), "Bench": _load(args.bench)},
        _load(args.corroboration),
    )
    args.output.write_text(json.dumps(result, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {key: result[key] for key in ("season", "stage", "pass")}
            | {name: item["pass"] for name, item in result["limits"].items()}
        )
    )


if __name__ == "__main__":
    main()
