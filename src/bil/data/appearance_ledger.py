"""Build a canonical postgame appearance sidecar from a verified #303 box capture."""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

import duckdb

from bil.data.appearance import contract_status
from bil.data.availability_report import classify_injury_reason
from bil.data.espn_box_crosswalk import _verified_object
from bil.data.local_capture import write_immutable_object
from bil.data.mirror_capture import sha256_path

TABLES = ("game_crosswalk", "player_crosswalk", "player_game_logs")
INJURY_TIERS = frozenset({"illness", "minor_soft_tissue", "major_surgery_return"})

JOIN_BOX = """
select g.nba_game_id as game_id, p.nba_player_id as player_id,
       case when b.team_id::varchar = g.espn_home_team_id then g.home_team_id
            when b.team_id::varchar = g.espn_away_team_id then g.away_team_id end as team_id,
       b.game_date, b.did_not_play, b.reason, b.starter, b.minutes, b.athlete_id,
       l.player_id is not null as reconciled_played, l.min as reconciled_minutes
from player_box b
join game_crosswalk g on b.game_id::varchar = g.espn_game_id
  and b.game_date = g.game_date and g.admitted and g.match_status = 'exact'
left join player_crosswalk p on b.athlete_id::varchar = p.espn_athlete_id
  and p.match_status = 'exact'
left join player_game_logs l on l.game_id = g.nba_game_id and l.player_id = p.nba_player_id
  and l.team_id = case when b.team_id::varchar = g.espn_home_team_id then g.home_team_id
                      when b.team_id::varchar = g.espn_away_team_id then g.away_team_id end
where b.season_type = 2
order by g.nba_game_id, b.athlete_id
"""


def box_appearance(
    *, reconciled_played: bool, did_not_play: bool | None, minutes: float | None, reason: str
) -> tuple[str, str]:
    """Classify explicit final box evidence. The ESPN season-box active flag is unreliable."""
    if minutes is not None and (not math.isfinite(minutes) or minutes < 0):
        raise ValueError("Invalid final box minutes")
    if did_not_play and (reconciled_played or (minutes is not None and minutes > 0)):
        raise ValueError("Final box DNP conflicts with playing evidence")
    if reconciled_played:
        return "played", "unknown"
    if did_not_play is not True:
        return "unknown", "unknown"
    text = " ".join(reason.strip().casefold().replace("’", "'").split())
    if text in {"coach's decision", "coaches decision", "coach decision"}:
        return "dnp_cd", "unknown"
    severity = classify_injury_reason(reason)
    return (
        "inactive_injured" if severity in INJURY_TIERS else "unknown",
        severity,
    )


def _clock(value: str) -> datetime:
    clock = datetime.fromisoformat(value)
    if clock.utcoffset() is None:
        raise ValueError("Postgame evidence clocks must include a timezone")
    return clock


def load_appearance_evidence(
    store: Path, capture_manifest: Path, crosswalk: Path
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    capture = json.loads(capture_manifest.read_bytes())
    crosswalk_path = crosswalk / "crosswalk_manifest.json"
    pins = json.loads(crosswalk_path.read_bytes())
    if (
        capture["job"] != "postgame_github"
        or pins["issue"] != "#303"
        or capture["season_end_year"] != pins["season_end_year"]
    ):
        raise ValueError("Expected a #303 crosswalk and postgame capture for the same season")
    entries = [entry for entry in capture["entries"] if entry["key"] == "sdv_espn_player_box"]
    if len(entries) != 1:
        raise ValueError("Expected one ESPN player-box receipt entry")
    box_path, box_digest, _ = _verified_object(store, entries[0])
    if box_digest != pins["inputs"]["sdv_espn_player_box"]["sha256"]:
        raise ValueError("Crosswalk must have reconciled these exact ESPN player box bytes")
    clock = max(_clock(entries[0]["observed_utc"]), _clock(pins["built_utc"]))
    with duckdb.connect() as db:
        for table in TABLES:
            path = crosswalk / f"{table}.parquet"
            if sha256_path(path) != pins["outputs"][path.name]["sha256"]:
                raise ValueError(f"Crosswalk checksum mismatch: {path.name}")
            db.read_parquet(str(path)).create_view(table)
        db.read_parquet(str(box_path)).create_view("player_box")
        cursor = db.execute(JOIN_BOX)
        columns = [column[0] for column in cursor.description]
        facts = [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]
        eligible = db.execute(
            "select count(distinct game_id) from player_box where season_type = 2"
        ).fetchone()
        expected_played = db.execute("select count(*) from player_game_logs").fetchone()

    rows = []
    seen: set[tuple[str, int]] = set()
    exclusions: Counter[str] = Counter()
    for fact in facts:
        if fact["team_id"] is None:
            raise ValueError(f"Final box team disagrees with the crosswalk for {fact['game_id']}")
        if fact["player_id"] is None:
            exclusions["unmapped_athlete"] += 1
            continue
        status, severity = box_appearance(
            reconciled_played=fact["reconciled_played"],
            did_not_play=fact["did_not_play"],
            minutes=fact["minutes"],
            reason=fact["reason"] or "",
        )
        key = (fact["game_id"], int(fact["player_id"]))
        if key in seen:
            raise ValueError(f"Duplicate canonical appearance in final box: {key}")
        seen.add(key)
        rows.append(
            {
                "game_id": key[0],
                "player_id": key[1],
                "team_id": int(fact["team_id"]),
                "observed_date": fact["game_date"].isoformat(),
                "available_at": clock.isoformat(),
                "status": status,
                "contract_status": contract_status(status),
                "started": fact["starter"] if status == "played" else None,
                "minutes": fact["reconciled_minutes"]
                if status == "played"
                else 0.0
                if fact["did_not_play"] is True
                else None,
                "postgame_reason": fact["reason"] if fact["did_not_play"] is True else None,
                "postgame_severity": severity,
                "espn_athlete_id": str(fact["athlete_id"]),
            }
        )
    counts = Counter(row["status"] for row in rows)
    if expected_played is None or counts["played"] != expected_played[0]:
        raise ValueError("Appearance sidecar did not reconcile the canonical played rows")
    summary = {
        "schema_version": 1,
        "scope": "reconciled_regular_season_box_listings",
        "capture_manifest_sha256": sha256_path(capture_manifest),
        "crosswalk_manifest_sha256": sha256_path(crosswalk_path),
        "player_box_sha256": box_digest,
        "regular_espn_box_games": eligible[0] if eligible else 0,
        "games_with_appearances": len({row["game_id"] for row in rows}),
        "status_counts": dict(sorted(counts.items())),
        "excluded_player_rows": dict(sorted(exclusions.items())),
    }
    return rows, summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("store", type=Path)
    parser.add_argument("postgame_manifest", type=Path)
    parser.add_argument("crosswalk", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    rows, summary = load_appearance_evidence(args.store, args.postgame_manifest, args.crosswalk)
    args.output.mkdir(parents=True, exist_ok=False)
    payload = (json.dumps(rows, sort_keys=True, allow_nan=False) + "\n").encode()
    digest, path, _ = write_immutable_object(args.output, payload)
    summary["appearance_sha256"] = digest
    summary["appearance_object"] = str(path.relative_to(args.output))
    manifest = args.output / "manifest.json"
    manifest.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    manifest.chmod(0o444)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
