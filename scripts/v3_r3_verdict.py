"""Apply the registered #133 revision-3 limits to saved outputs (ADR-0044).

The limits are those of docs/research/v3-event-path-protocol-r3.md §4. Every input is a file
the registered runs already wrote. Nothing is rebuilt, and the verdict follows from the files
alone. The script also assigns ADR-0044 tiers: possessions contradicted by a corroborating
source are quarantined, games with more than ``MAX_GAME_CONTRADICTIONS`` contradictions or
without both corroborating sources are T3, quarantined builds are T4, and the remaining
accepted games are T2.

    python scripts/v3_r3_verdict.py SEASON QUALITY_DIR BUILD_DIR ROWS_DIR FLOPPING.json \
        CORROBORATION.json OUT.json
"""

from __future__ import annotations

import argparse
import csv
import json
from hashlib import sha256
from pathlib import Path
from typing import Any

import duckdb

from bil.data.pilot_check import control_conflicts
from bil.models.rapm.expanded_inputs import _excluded_control_keys

# Registered limits (protocol §4).
MAX_CONTROL_CONFLICTS = 0.0001  # R3: #138 control-contradicted share of accepted possessions
MIN_C1_COMPARED = 0.99  # R5: share of positive-span single-lineup possessions compared
MIN_C1_AGREEMENT = 0.999  # R5
MIN_C2_MATCHED = 0.90  # R6: matched share of the build's unique decisive-event keys
MIN_C2_OWNERSHIP = 0.999  # R6
MIN_C2_LINEUP = 0.999  # R6
STABLE_SHARE = (0.80, 0.92)  # R7: single-lineup share of accepted possessions
POSSESSIONS_PER_GAME = (187.2, 207.0)  # R7: ±5% of the 2023–25 V3 development mean, 197.1
MIN_T2_GAMES = 0.97  # R8: T2 share of expected games, per season type
MAX_GAME_CONTRADICTIONS = 3  # tiering: more than this makes an accepted game T3


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def verdict(
    season: str,
    quality: Path,
    build: Path,
    rows: Path,
    flopping: Any,
    corroboration: Any,
) -> dict[str, Any]:
    with (quality / "m1_classification.csv").open(encoding="utf-8", newline="") as stream:
        [row] = [r for r in csv.DictReader(stream) if r["season"] == season]
    if row["invariants_failed"] == "":
        raise SystemExit("season_quality ran without --run-checks; R1 cannot be read")
    with duckdb.connect() as connection:
        connection.read_parquet(str(rows / "possession_disposition.parquet")).create_view("d")
        connection.read_parquet(str(rows / "game_reconciliation.parquet")).create_view("g")
        accepted, stable, games = connection.execute(
            "select count(*), count(*) filter (lineup_pairs = 1), count(distinct game_id) "
            "from d where pilot_status = 'accepted'"
        ).fetchall()[0]
        by_type = dict(
            connection.execute(
                "select season_type, list(distinct game_id) from d group by 1"
            ).fetchall()
        )
        expected = dict(
            connection.execute("select season_type, count(*) from g group by 1").fetchall()
        )
    c1, c2 = corroboration["c1"], corroboration["c2"]
    # R5 universe: every accepted positive-span single-lineup possession, including those in
    # games the rotation file lacks.
    c1_universe = (
        c1.get("compared", 0) + c1.get("ambiguous_instant", 0) + c1.get("no_rotation_game", 0)
    )
    results: dict[str, dict[str, Any]] = {
        "R1": {"invariants_failed": int(row["invariants_failed"])},
        "R2": {"hard_failures": row["hard_failures"]},
        "R3": {"control_conflicts": control_conflicts(build)},
        "R4": {"flopping_failures": flopping["failures"], "classes": flopping.get("classes")},
        "R5": {
            "compared_share": c1.get("compared", 0) / c1_universe if c1_universe else 0.0,
            "agreement": c1.get("agreement"),
        },
        "R6": {
            "matched_share": c2.get("matched_share"),
            "ownership_agreement": c2.get("ownership_agreement"),
            "lineup_agreement": c2.get("lineup_agreement"),
        },
        "R7": {"stable_share": stable / accepted, "possessions_per_game": accepted / games},
    }
    results["R1"]["pass"] = results["R1"]["invariants_failed"] == 0
    results["R2"]["pass"] = row["hard_failures"] == ""
    results["R3"]["share"] = results["R3"]["control_conflicts"] / accepted
    results["R3"]["pass"] = (
        results["R3"]["control_conflicts"] >= 0 and results["R3"]["share"] <= MAX_CONTROL_CONFLICTS
    )
    results["R4"]["unmatched"] = flopping["in_accepted_games"] - flopping["matched_events"]
    results["R4"]["pass"] = not flopping["failures"] and results["R4"]["unmatched"] == 0
    results["R5"]["pass"] = (
        results["R5"]["compared_share"] >= MIN_C1_COMPARED
        and (c1.get("agreement") or 0.0) >= MIN_C1_AGREEMENT
    )
    results["R6"]["pass"] = (
        (c2.get("matched_share") or 0.0) >= MIN_C2_MATCHED
        and (c2.get("ownership_agreement") or 0.0) >= MIN_C2_OWNERSHIP
        and (c2.get("lineup_agreement") or 0.0) >= MIN_C2_LINEUP
    )
    results["R7"]["pass"] = (
        STABLE_SHARE[0] <= results["R7"]["stable_share"] <= STABLE_SHARE[1]
        and POSSESSIONS_PER_GAME[0]
        <= results["R7"]["possessions_per_game"]
        <= POSSESSIONS_PER_GAME[1]
    )

    corroborated = set(corroboration["corroborated_games"])
    contradictions = {
        game: sum(v for k, v in counts.items() if k != "c1_ambiguous")
        for game, counts in corroboration["per_game"].items()
    }
    flop_failures = set(flopping["failed_games"])
    tiers: dict[str, dict[str, int]] = {}
    t3: list[str] = []
    for kind, accepted_games in by_type.items():
        t2 = 0
        for game in accepted_games:
            if (
                game in corroborated
                and contradictions.get(game, 0) <= MAX_GAME_CONTRADICTIONS
                and game not in flop_failures
            ):
                t2 += 1
            else:
                t3.append(game)
        tiers[kind] = {
            "expected": int(expected.get(kind, 0)),
            "accepted": len(accepted_games),
            "t2": t2,
            "t3": len(accepted_games) - t2,
            "t4": int(expected.get(kind, 0)) - len(accepted_games),
        }
    results["R8"] = {
        "tiers": tiers,
        "pass": all(t["t2"] >= MIN_T2_GAMES * t["expected"] for t in tiers.values()),
    }
    t3_set = set(t3)
    # #138: modeled possessions that a decisive control event contradicts are quarantined too.
    owned = [
        [game, seq]
        for game, _revision, seq in _excluded_control_keys(build, rows / "model_row.parquet")
    ]
    results["R3"]["modeled_conflicts"] = len(owned)
    quarantine = sorted(
        {(game, seq) for game, seq in [*corroboration["quarantine"], *owned] if game not in t3_set}
    )
    serialized = "".join(f"{game},{seq}\n" for game, seq in quarantine)
    quarantine_keys = [[game, seq] for game, seq in quarantine]
    return {
        "season": season,
        "limits": results,
        "pass": all(item["pass"] for item in results.values()),
        "t3_games": sorted(t3),
        "quarantined_possessions": len(quarantine),
        "quarantine_sha256": sha256(serialized.encode()).hexdigest(),
        "quarantine": quarantine_keys,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("season")
    parser.add_argument("quality", type=Path)
    parser.add_argument("build", type=Path)
    parser.add_argument("rows", type=Path)
    parser.add_argument("flopping", type=Path)
    parser.add_argument("corroboration", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = verdict(
        args.season,
        args.quality,
        args.build,
        args.rows,
        _load(args.flopping),
        _load(args.corroboration),
    )
    args.output.write_text(json.dumps(result, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {key: result[key] for key in ("season", "pass")}
            | {name: item["pass"] for name, item in result["limits"].items()}
        )
    )


if __name__ == "__main__":
    main()
